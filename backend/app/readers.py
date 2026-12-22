from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Iterable

from .config import get_settings
from .docmap import DocMap, override_notes
from .fields import FieldDef
from .ingest import norm
from .llm import EXTRACT_SCHEMA, JUDGE_SCHEMA, OllamaClient
from .models import Candidate, Evidence, Page
from .render import page_data_url
from .retrieve import excerpt_text, rank_pages, table_pages

SYSTEM_TEXT = """You are a meticulous media-rights contract analyst. You extract only what the contract says.
Rules:
- Use ONLY the provided contract excerpts. Never use outside knowledge or assumptions.
- Prefer the principal/deal-terms table and defined terms; they control over general clauses.
- Values must preserve the contract's own wording and precision (amounts, currencies, dates, percentages, durations).
- For each value you must give one or more VERBATIM quotes copied from the excerpt, each with the page number shown in <PAGE n>.
- If a table provides the value, quote the row as "Label | Value" or the exact cell text.
- If the contract genuinely does not address the attribute, set status "not_found" and value null.
- If the contract is ambiguous or only partially addresses it, set status "unclear" and explain via the value/quote.
- Never return a value without a supporting quote. Do not guess.
Output JSON only, matching the required schema."""

SYSTEM_VISION = """You are a meticulous media-rights contract analyst reading scanned or native page images.
Rules:
- Read tables carefully: a label cell and the adjacent value cell form the term (e.g. Territory | India only).
- Use ONLY what is visible in the attached pages. Never use outside knowledge.
- Preserve amounts, currencies, dates, percentages, durations and defined party names exactly.
- Quotes must be VERBATIM text visible on the page; use "Label | Value" for table rows and state the page number.
- If an attribute is absent, set status "not_found" and value null. If ambiguous, set "unclear".
- Never return a value without a supporting quote.
Output JSON only, matching the required schema."""


def _field_spec(fields: Iterable[FieldDef]) -> str:
    lines = []
    for f in fields:
        lines.append(f"- {f.id} ({f.label}): {f.description}")
    return "\n".join(lines)


def _as_candidates(items: list[dict], pages: list[int], source: str) -> dict[str, Candidate]:
    allowed = set(pages) if pages else set()
    out: dict[str, Candidate] = {}
    for item in items:
        fid = str(item.get("field_id", "")).strip()
        if not fid:
            continue
        status = str(item.get("status", "present")).lower()
        if status not in ("present", "not_found", "unclear", "error"):
            status = "unclear"
        value = norm(str(item.get("value") or ""))
        try:
            conf = float(item.get("confidence", 0.5))
        except (TypeError, ValueError):
            conf = 0.5
        conf = max(0.0, min(1.0, conf))
        quotes = item.get("quotes")
        if not quotes and item.get("quote"):
            quotes = [{"text": item.get("quote"), "page": item.get("page")}]
        evs: list[Evidence] = []
        for q in quotes or []:
            if not isinstance(q, dict):
                continue
            text = norm(str(q.get("text") or ""))
            if len(text) < 2:
                continue
            try:
                pno = int(q.get("page") or 0)
            except (TypeError, ValueError):
                pno = 0
            if pno <= 0:
                continue
            evs.append(Evidence(page=pno, quote=text[:500], method=source))
        if status == "present" and not value:
            status = "unclear"
        out[fid] = Candidate(
            source=source,  # type: ignore[arg-type]
            value=value,
            quotes=evs,
            confidence=conf,
            status=status,  # type: ignore[arg-type]
            note=source,
        )
    return out


def _parse_items(obj: dict) -> list[dict]:
    fields = obj.get("fields")
    if isinstance(fields, list):
        return [x for x in fields if isinstance(x, dict)]
    if isinstance(obj, dict) and obj.get("field_id"):
        return [obj]
    return []


def read_text(client: OllamaClient, pages: list[Page], fields: list[FieldDef],
              batch_size: int = 4, docmap: DocMap | None = None) -> dict[str, Candidate]:
    cfg = get_settings()
    out: dict[str, Candidate] = {}
    for i in range(0, len(fields), batch_size):
        batch = fields[i : i + batch_size]
        ranked: dict[int, float] = {}
        for f in batch:
            for hit in rank_pages(pages, f, top_k=4):
                ranked[hit.page.number] = max(ranked.get(hit.page.number, 0.0), hit.score)
            if docmap:
                for pno in docmap.pages_for(f, pages, limit=4):
                    ranked[pno] = max(ranked.get(pno, 0.0), 1.0)
        order = [n for n, _ in sorted(ranked.items(), key=lambda kv: -kv[1])][:8]
        order_sorted = sorted(order)
        budget = min(36000, cfg.llm_num_ctx * 2)
        excerpts = excerpt_text(pages, order_sorted, char_budget=budget)
        context_lines: list[str] = []
        if docmap:
            keys = {k.lower() for f in batch for k in f.keywords}
            for definition in docmap.definitions:
                if any(k in str(definition.get("term") or "").lower() for k in keys):
                    context_lines.append(
                        f"- definition p.{definition.get('page')}: {definition.get('term')} means "
                        f"{definition.get('definition')}"
                    )
            for f in batch:
                for note in override_notes(docmap, f):
                    context_lines.append(f"- precedence p.{note.get('page')}: {note.get('text')}")
        structure = (
            "\n\nDocument structure hints (verify against the excerpts):\n" + "\n".join(context_lines[:24])
            if context_lines else ""
        )
        user = (
            f"Attribute definitions to extract:\n{_field_spec(batch)}\n\n"
            f"Contract excerpts (page markers are authoritative):\n{excerpts}"
            f"{structure}\n\n"
            "Return one entry per attribute in the schema, in the same order. "
            "For status not_found/unclear, value must be null and quotes may be empty."
        )
        messages = [{"role": "system", "content": SYSTEM_TEXT}, {"role": "user", "content": user}]
        try:
            obj = client.chat_json(
                cfg.llm_model,
                messages,
                EXTRACT_SCHEMA,
                num_ctx=cfg.llm_num_ctx,
                temperature=cfg.extract_temperature,
                num_predict=2400,
            )
        except Exception as exc:
            for f in batch:
                out[f.id] = Candidate(source="r3_text", value="", confidence=0.0, status="error",
                                      note=f"text reader failed: {exc}")
            continue
        parsed = _as_candidates(_parse_items(obj), [p.number for p in pages], "r3_text")
        for f in batch:
            if f.id in parsed:
                out[f.id] = parsed[f.id]
            else:
                out[f.id] = Candidate(source="r3_text", value="", confidence=0.0, status="error",
                                      note="text reader omitted this attribute")
    return out


def _img_b64(data_url: str) -> str:
    return data_url.split(",", 1)[1] if "," in data_url else data_url


def read_vision(client: OllamaClient, doc_dir: Path, pdf_path: Path, pages: list[Page],
                fields: list[FieldDef], max_pages: int = 2, docmap: DocMap | None = None) -> dict[str, Candidate]:
    cfg = get_settings()
    if not cfg.vision_crosscheck_enabled:
        return {}
    ranked: dict[int, float] = {}
    for f in fields:
        for hit in rank_pages(pages, f, top_k=3):
            ranked[hit.page.number] = max(ranked.get(hit.page.number, 0.0), hit.score)
        if docmap:
            for pno in docmap.pages_for(f, pages, limit=3):
                ranked[pno] = ranked.get(pno, 0.0) + 1.0
    for n in table_pages(pages, limit=2):
        ranked[n] = ranked.get(n, 0.0) + 2.0
    chosen = [n for n, _ in sorted(ranked.items(), key=lambda kv: -kv[1])][:max_pages]
    chosen = sorted(chosen)
    if not chosen:
        return {}
    images = []
    for n in chosen:
        try:
            images.append(_img_b64(page_data_url(doc_dir, pdf_path, n)))
        except Exception:
            pass
    if not images:
        return {}
    user = (
        f"The attached images are pages {chosen} of the contract, in that order.\n"
        f"Extract these attributes:\n{_field_spec(fields)}\n\n"
        "Read the principal terms table cell-by-cell. For each attribute return its exact value, "
        "a verbatim quote visible on one of these pages, and that page number. "
        "If absent from these pages, use status not_found and value null."
    )
    messages = [{"role": "system", "content": SYSTEM_VISION}, {"role": "user", "content": user}]
    try:
        obj = client.chat_json(
            cfg.vlm_model,
            messages,
            EXTRACT_SCHEMA,
            num_ctx=cfg.vlm_num_ctx,
            temperature=0.1,
            images=images,
            num_predict=1800,
        )
    except Exception as exc:
        return {f.id: Candidate(source="r2_vision", value="", confidence=0.0, status="error",
                               note=f"vision reader failed: {exc}") for f in fields}
    parsed = _as_candidates(_parse_items(obj), [p.number for p in pages], "r2_vision")
    return {f.id: parsed[f.id] for f in fields if f.id in parsed}


def judge_field(client: OllamaClient, field: FieldDef, candidates: list[Candidate],
                excerpts: str, docmap: DocMap | None = None) -> Candidate | None:
    cfg = get_settings()
    if not cfg.judge_enabled:
        return None
    lines = []
    for c in candidates:
        if not c.value:
            continue
        quotes = " || ".join(f"[p{e.page}] {e.quote}" for e in c.quotes[:2] if e.quote)
        lines.append(f"- source={c.source} value={c.value!r} quotes={quotes}")
    if not lines:
        return None
    precedence = ""
    if docmap:
        notes = override_notes(docmap, field)
        if notes:
            precedence = "\n\nPrecedence clues (quote support still required):\n" + "\n".join(
                f"- p.{n.get('page')}: {n.get('text')}" for n in notes
            )
    user = (
        f"Attribute: {field.label} ({field.id}). Meaning: {field.description}\n\n"
        f"Candidate extractions:\n" + "\n".join(lines) + "\n\n"
        f"Contract excerpts:\n{excerpts}{precedence}\n\n"
        "Decide which candidate value the contract actually supports. Prefer the candidate whose quote "
        "is verbatim and complete. If candidates disagree, choose the best-supported one and give its quote "
        "and page. If none is supported, return not_found. Do not introduce a new value."
    )
    messages = [{"role": "system", "content": SYSTEM_TEXT}, {"role": "user", "content": user}]
    try:
        obj = client.chat_json(
            cfg.llm_model, messages, JUDGE_SCHEMA, num_ctx=cfg.llm_num_ctx,
            temperature=0.0, num_predict=600,
        )
    except Exception:
        return None
    items = _parse_items({**obj, "fields": [obj]})
    if not items:
        return None
    cand = _as_candidates(items, [], "judge").get(field.id)
    if not cand:
        return None
    cand.source = "judge"
    return cand
