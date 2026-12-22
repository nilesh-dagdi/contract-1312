from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .attributes import render_field_spec
from .config import Settings, get_settings
from .docmap import Clause, DocMap
from .fields import FIELD_BY_ID, FIELDS, FieldDef
from .llm import FULLPASS_SCHEMA, OllamaClient
from .models import Candidate, Evidence, Page
from .prompts import PASS_F_SYSTEM, pass_f_user

# Five requested groups. Pass F asks for all five groups in every window call.
GROUP_FIELDS: dict[str, tuple[str, ...]] = {
    "core": ("term", "territory", "excluded_territory"),
    "languages": ("permitted_languages", "dubbing_rights", "subtitling_rights"),
    "fees": ("license_fees_payment_tranches",),
    "rights": (
        "exclusivity",
        "holdback",
        "excluded_rights",
        "specific_restrictions",
        "kind_of_licensed_rights",
    ),
    "parties_channels": ("sub_licensee_name", "youtube_channels"),
}
GROUP_ORDER_F: tuple[str, ...] = tuple(GROUP_FIELDS)
# Pass T uses a different attribute order (reverse group order and reversed fields).
GROUP_ORDER_T: tuple[str, ...] = tuple(reversed(GROUP_ORDER_F))


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate used for window/excerpt budgets (~4 chars/token)."""
    return max(0, math.ceil(len(text or "") / 4.0))


# Model self-reported confidence is no longer collected (schema dropped it). These are
# deterministic reader priors so the merge stays stable; they are NOT the model's claim.
_MODEL_ROLES = ("base", "override", "definition", "schedule")


def normalize_model_role(raw: Any) -> str:
    role = str(raw or "base").strip().lower()
    if role in ("value", "unclear", "not_found"):
        return "base"
    return role if role in _MODEL_ROLES else "base"


def model_confidence(status: str) -> float:
    return {"present": 0.8, "not_found": 0.6, "unclear": 0.5, "error": 0.0}.get(status, 0.6)


@dataclass
class Block:
    id: str
    text: str
    tokens: int
    page: int
    clause_ids: list[str] = field(default_factory=list)
    table_id: str = ""
    is_table: bool = False
    order: int = 0


@dataclass
class Window:
    id: str
    text: str
    tokens: int
    header: str
    blocks: list[Block]
    shifted: bool = False
    index: int = 0


@dataclass
class FullPassCall:
    window_id: str
    groups: tuple[str, ...]
    field_ids: tuple[str, ...]
    header: str
    part: str
    hint: str
    user: str
    messages: list[dict[str, Any]]
    shifted: bool = False


def clause_marker(clause: Clause) -> str:
    ident = clause.number or clause.id
    return f"[[p{clause.page} | c{ident}]]"


def _split_long_text(text: str, max_tokens: int, marker: str) -> list[str]:
    if estimate_tokens(text) <= max_tokens:
        return [text]
    sentences = re.split(r"(?<=[.;!?])\s+|\n+", text)
    out: list[str] = []
    buf: list[str] = []
    for sent in sentences:
        if not sent.strip():
            continue
        trial = " ".join(buf + [sent])
        if buf and estimate_tokens(f"{marker}\n{trial}") > max_tokens:
            out.append(f"{marker}\n{' '.join(buf)}")
            buf = [sent]
        else:
            buf.append(sent)
    if buf:
        out.append(f"{marker}\n{' '.join(buf)}")
    # Absolute fallback for a single pathological sentence.
    final: list[str] = []
    for part in out:
        if estimate_tokens(part) <= max_tokens:
            final.append(part)
        else:
            words = part.split()
            chunk: list[str] = []
            for w in words:
                if chunk and estimate_tokens(" ".join(chunk + [w])) > max_tokens:
                    final.append(" ".join(chunk))
                    chunk = [w]
                else:
                    chunk.append(w)
            if chunk:
                final.append(" ".join(chunk))
    return final or [marker]


def build_blocks(docmap: DocMap, window_tokens: int) -> list[Block]:
    """Atomic blocks from the clause tree; tables are never split mid-row."""
    blocks: list[Block] = []
    clauses = docmap.clauses
    i = 0
    order = 0
    while i < len(clauses):
        c = clauses[i]
        marker = clause_marker(c)
        if c.table_id:
            # Gather the entire table and never split it unless it exceeds 1.5x budget.
            rows: list[Clause] = []
            tid = c.table_id
            while i < len(clauses) and clauses[i].table_id == tid:
                rows.append(clauses[i])
                i += 1
            text = "\n".join(f"{clause_marker(r)} {r.text}" for r in rows)
            tok = estimate_tokens(text)
            if tok <= int(window_tokens * 1.5) or len(rows) <= 1:
                # Allow a table to grow up to 1.5x the window budget rather than splitting it.
                blocks.append(Block(
                    id=f"tbl-{tid}-{order}", text=text, tokens=tok, page=rows[0].page,
                    clause_ids=[r.id for r in rows], table_id=tid, is_table=True, order=order,
                ))
                order += 1
            else:
                # > 1.5x budget: split rows and repeat the table header row in each piece.
                header = rows[0]
                chunk_rows = [header]
                for r in rows[1:]:
                    trial = "\n".join(f"{clause_marker(x)} {x.text}" for x in chunk_rows + [r])
                    if len(chunk_rows) > 1 and estimate_tokens(trial) > window_tokens:
                        txt = "\n".join(f"{clause_marker(x)} {x.text}" for x in chunk_rows)
                        blocks.append(Block(
                            id=f"tbl-{tid}-{order}", text=txt, tokens=estimate_tokens(txt),
                            page=chunk_rows[0].page, clause_ids=[x.id for x in chunk_rows],
                            table_id=tid, is_table=True, order=order,
                        ))
                        order += 1
                        chunk_rows = [header, r]
                    else:
                        chunk_rows.append(r)
                txt = "\n".join(f"{clause_marker(x)} {x.text}" for x in chunk_rows)
                blocks.append(Block(
                    id=f"tbl-{tid}-{order}", text=txt, tokens=estimate_tokens(txt),
                    page=chunk_rows[0].page, clause_ids=[x.id for x in chunk_rows],
                    table_id=tid, is_table=True, order=order,
                ))
                order += 1
            continue
        body = f"{marker}\n{c.text}"
        pieces = _split_long_text(body, window_tokens, marker) if estimate_tokens(body) > window_tokens else [body]
        for piece in pieces:
            blocks.append(Block(
                id=f"c-{c.id}-{order}", text=piece, tokens=estimate_tokens(piece),
                page=c.page, clause_ids=[c.id], order=order,
            ))
            order += 1
        i += 1
    return blocks


def _pack(blocks: list[Block], budget: int, overlap: int) -> list[list[Block]]:
    out: list[list[Block]] = []
    i = 0
    n = len(blocks)
    prev: list[Block] = []
    while i < n:
        cur: list[Block] = []
        tok = 0
        if prev and overlap > 0:
            carry = prev[-overlap:]
            while carry and (tok + sum(b.tokens for b in carry) + blocks[i].tokens > budget):
                carry = carry[1:]
            cur.extend(carry)
            tok += sum(b.tokens for b in carry)
        start_i = i
        while i < n:
            b = blocks[i]
            if cur and tok + b.tokens > budget:
                break
            cur.append(b)
            tok += b.tokens
            i += 1
            if b.tokens > budget:
                break
        if i == start_i:
            # Carry filled the budget; force forward progress by adding the next block.
            cur.append(blocks[i])
            i += 1
        out.append(cur)
        prev = cur
    return out


def _find_clause(docmap: DocMap, clause_id: str) -> Clause | None:
    return next((c for c in docmap.clauses if c.id == clause_id), None)


def _parties_and_date(pages: list[Page]) -> list[str]:
    early = "\n".join(p.text for p in pages[:3])
    out: list[str] = []
    m = re.search(
        r"\b(?:by\s+and\s+)?between\s+(.{2,140}?)\s+and\s+(.{2,140}?)(?:\s*\(|\.|\n|$)",
        early, re.I,
    )
    if m:
        out.append(f"Parties: {re.sub(r'\\s+', ' ', m.group(1)).strip()} / "
                   f"{re.sub(r'\\s+', ' ', m.group(2)).strip()}")
    for line in early.splitlines():
        low = line.lower()
        if any(k in low for k in ("licensor", "licensee", "party", "parties")) and len(line.strip()) <= 180:
            if any(k in low for k in ("name", "is a", "means", "between", "party", "parties")):
                txt = re.sub(r"\s+", " ", line).strip()
                if txt and txt not in out:
                    out.append(txt)
        if len(out) >= 5:
            break
    dm = re.search(
        r"\b(?:dated|date\s+of\s+(?:this\s+)?agreement|effective\s+date|execution\s+date|start\s+date)"
        r"\s*[:\-]?\s*([A-Za-z0-9][A-Za-z0-9 ,./-]{3,60})",
        early, re.I,
    )
    if dm:
        out.append("Date: " + re.sub(r"\s+", " ", dm.group(1)).strip(" .,"))
    else:
        d2 = re.search(
            r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|"
            r"September|October|November|December)\s+\d{4}\b",
            early, re.I,
        )
        if d2:
            out.append("Date: " + d2.group(0))
    return out


def header_for_window(window_text: str, pages: list[Page], docmap: DocMap, target_tokens: int = 2500) -> str:
    """Global header: parties/date, outline, overrides, schedules, and full matching definitions."""
    limits: list[str] = []
    party_lines = _parties_and_date(pages)
    if party_lines:
        limits.append("Parties and date:\n" + "\n".join(party_lines))
    sections = []
    for s in docmap.sections[:40]:
        h = re.sub(r"\s+", " ", str(s.get("heading") or "")).strip()
        if h:
            sections.append(f"p{s.get('page')}: {h[:120]}")
    if sections:
        limits.append("Outline:\n" + "\n".join(sections))
    overrides = []
    for o in docmap.overrides:
        txt = re.sub(r"\s+", " ", str(o.get("text") or "")).strip()
        if txt:
            overrides.append(f"p{o.get('page')}: {txt}")
    if overrides:
        limits.append("Override / precedence clauses:\n" + "\n".join(overrides[:60]))
    schedules = []
    for c in docmap.clauses:
        if c.kind == "schedule" or re.match(r"^\s*(?:schedule|annexure)\b", c.text, re.I):
            schedules.append(f"p{c.page}: {c.text[:160]}")
    if schedules:
        limits.append("Schedule / annexure index:\n" + "\n".join(schedules[:30]))

    # Full definitions for terms occurring in the window (exact string match, never truncated).
    defs: list[str] = []
    for d in docmap.definitions:
        term = str(d.get("term") or "").strip()
        if not term:
            continue
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", window_text, re.I):
            defs.append(f"{term}: {str(d.get('definition') or '')}")
    def_block = ("Full definitions for terms in this part:\n" + "\n".join(defs)) if defs else ""
    # Budget is soft for full definitions; trim the other context sections instead.
    other = "\n\n".join(limits)
    budget = max(300, target_tokens * 4)
    if def_block:
        remaining = max(0, budget - len(def_block))
        if len(other) > remaining:
            other = other[:remaining].rsplit("\n", 1)[0]
    elif len(other) > budget:
        other = other[:budget].rsplit("\n", 1)[0]
    return (other + ("\n\n" + def_block if def_block else "")).strip()


def build_windows(pages: list[Page], docmap: DocMap, cfg: Settings | None = None) -> list[Window]:
    cfg = cfg or get_settings()
    blocks = build_blocks(docmap, cfg.window_tokens)
    if not blocks:
        return []
    total = sum(b.tokens for b in blocks)
    if total <= cfg.single_pass_max_tokens:
        body = "\n\n".join(b.text for b in blocks)
        return [Window(id="S1", text=body, tokens=estimate_tokens(body), header="", blocks=blocks, shifted=False, index=1)]

    windows: list[Window] = []
    seen: set[tuple[str, ...]] = set()
    a_groups = _pack(blocks, cfg.window_tokens, cfg.window_overlap_blocks)
    b_groups: list[list[Block]] = []
    if cfg.second_window_pass and len(blocks) > 1:
        half = max(1, cfg.window_tokens // 2)
        cum = 0
        shift_idx = 0
        while shift_idx < len(blocks) and cum < half:
            cum += blocks[shift_idx].tokens
            shift_idx += 1
        if 0 < shift_idx < len(blocks):
            b_groups = _pack(blocks[shift_idx:], cfg.window_tokens, cfg.window_overlap_blocks)
    a_count = 0
    b_count = 0
    for shifted_flag, groups in ((False, a_groups), (True, b_groups)):
        for group_blocks in groups:
            sig = tuple(b.id for b in group_blocks)
            if sig in seen:
                continue
            seen.add(sig)
            body = "\n\n".join(b.text for b in group_blocks)
            tokens = estimate_tokens(body)
            if shifted_flag:
                b_count += 1
                wid = f"B{b_count}"
            else:
                a_count += 1
                wid = f"A{a_count}"
            windows.append(Window(
                id=wid, text=body, tokens=tokens, header=header_for_window(body, pages, docmap),
                blocks=group_blocks, shifted=shifted_flag, index=len(windows) + 1,
            ))
    return windows


def _field_spec(fields: Iterable[FieldDef]) -> str:
    return render_field_spec([f.id for f in fields])


def _group_spec(fields: list[FieldDef]) -> str:
    lines: list[str] = []
    for group in GROUP_ORDER_F:
        fs = [f for f in fields if f.id in GROUP_FIELDS[group]]
        if not fs:
            continue
        lines.append(f"Group {group}:")
        lines.append(render_field_spec([f.id for f in fs]))
    return "\n".join(lines)


def _focus_hint(docmap: DocMap, fields: list[FieldDef], window_text: str) -> str:
    # Optional A/B hint only; the prompt always instructs to read the whole part.
    ids: list[str] = []
    for f in fields:
        kws = [k.lower() for k in f.keywords]
        for c in docmap.clauses:
            low = c.text.lower()
            if any(k in low for k in kws) and clause_marker(c) in window_text:
                ids.append(clause_marker(c))
                if len(ids) >= 8:
                    break
        if len(ids) >= 8:
            break
    return "Highest-ranked clauses (read everything anyway): " + ", ".join(dict.fromkeys(ids)) if ids else ""


def build_pass_f_calls(pages: list[Page], docmap: DocMap, fields: list[FieldDef] | None = None,
                       cfg: Settings | None = None, windows: list[Window] | None = None) -> list[FullPassCall]:
    cfg = cfg or get_settings()
    fields = list(fields or FIELDS)
    windows = windows if windows is not None else build_windows(pages, docmap, cfg)
    spec = _group_spec(fields)
    calls: list[FullPassCall] = []
    for w in windows:
        hint = _focus_hint(docmap, fields, w.text) if cfg.focus_hints_enabled else ""
        pages = ", ".join(str(n) for n in sorted({b.page for b in w.blocks}))
        user = pass_f_user(w.header, w.text, spec, hint,
                           idx=w.index, total=len(windows), pages=pages)
        calls.append(FullPassCall(
            window_id=w.id, groups=tuple(GROUP_FIELDS), field_ids=tuple(f.id for f in fields),
            header=w.header, part=w.text, hint=hint, user=user,
            messages=[{"role": "system", "content": PASS_F_SYSTEM}, {"role": "user", "content": user}],
            shifted=w.shifted,
        ))
    return calls


def _parse_evidence(item: dict[str, Any], window: Window) -> list[Evidence]:
    out: list[Evidence] = []
    quotes = item.get("quotes") or []
    if not quotes and item.get("quote"):
        quotes = [{"text": item.get("quote"), "page": item.get("page")}]
    for q in quotes:
        if not isinstance(q, dict):
            continue
        text = str(q.get("text") or "").strip()
        if len(text) < 2:
            continue
        try:
            pno = int(q.get("page") or 0)
        except (TypeError, ValueError):
            pno = 0
        if pno <= 0:
            pno = next((b.page for b in window.blocks if text in b.text), window.blocks[0].page if window.blocks else 0)
        if pno <= 0:
            continue
        out.append(Evidence(
            page=pno, quote=text[:2000], clause_id=str(q.get("clause_id") or ""),
        ))
    return out


def candidates_from_fullpass(obj: dict[str, Any], window: Window, fields: list[FieldDef],
                             model: str = "") -> dict[str, Candidate]:
    raw_fields = obj.get("fields")
    items = raw_fields if isinstance(raw_fields, list) else ([obj] if obj.get("field_id") else [])
    wanted = {f.id for f in fields}
    out: dict[str, Candidate] = {}
    meta = obj.get("_meta") or {}
    model_used = str(meta.get("model") or model or "")
    for item in items:
        if not isinstance(item, dict):
            continue
        fid = str(item.get("field_id") or "").strip()
        if fid not in wanted:
            continue
        status = str(item.get("status") or "not_found").lower()
        if status not in ("present", "not_found", "unclear", "error"):
            status = "unclear"
        value = re.sub(r"\s+", " ", str(item.get("value") or "")).strip()
        role = normalize_model_role(item.get("role"))
        if status != "present":
            value = ""
        elif not value:
            status, role = "unclear", "base"
        notes = str(item.get("notes") or "")[:200]
        references = [str(r).strip() for r in (item.get("references") or []) if str(r).strip()]
        evs = _parse_evidence(item, window)
        clause_ids: list[str] = []
        for q in item.get("quotes") or []:
            if isinstance(q, dict) and q.get("clause_id"):
                clause_ids.append(str(q["clause_id"]))
        for cid in item.get("clause_ids") or []:
            if isinstance(cid, str) and cid:
                clause_ids.append(cid)
        out[fid] = Candidate(
            source="pass_f", value=value, quotes=evs, confidence=model_confidence(status),
            status=status, note=notes or "pass_f", role=role,
            clause_ids=list(dict.fromkeys(clause_ids)), references=references,
            window_id=window.id, notes=notes, model=model_used,
        )
    return out


def run_pass_f(client: OllamaClient, pages: list[Page], docmap: DocMap,
               fields: list[FieldDef] | None = None, languages: list[str] | None = None,
               cfg: Settings | None = None) -> tuple[dict[str, list[Candidate]], list[dict[str, Any]]]:
    cfg = cfg or get_settings()
    fields = list(fields or FIELDS)
    windows = build_windows(pages, docmap, cfg)
    win_by_id = {w.id: w for w in windows}
    calls = build_pass_f_calls(pages, docmap, fields, cfg, windows)
    out: dict[str, list[Candidate]] = {f.id: [] for f in fields}
    call_logs: list[dict[str, Any]] = []
    model = cfg.model_for(languages or [])
    rank = {"low": 0, "medium": 1, "high": 2}
    think = max((cfg.think_for_field(f.id, f.group) for f in fields), key=lambda x: rank.get(x, 1)) if fields else "medium"
    for call in calls:
        win = win_by_id[call.window_id]
        try:
            obj = client.chat_json(
                model, call.messages, FULLPASS_SCHEMA,
                num_ctx=cfg.llm_num_ctx, temperature=cfg.llm_temperature,
                num_predict=cfg.llm_num_predict, think=think, seed=cfg.llm_seed,
                keep_alive=cfg.llm_keep_alive, fallback_model=cfg.llm_fallback_model,
            )
        except Exception as exc:
            for f in fields:
                out[f.id].append(Candidate(
                    source="pass_f", value="", confidence=0.0, status="error",
                    note=f"pass_f failed for {call.window_id}: {exc}"[:200],
                    window_id=call.window_id, model=model,
                ))
            call_logs.append({"window_id": call.window_id, "error": str(exc)[:300], "model": model})
            continue
        parsed = candidates_from_fullpass(obj, win, fields, model)
        meta = obj.get("_meta") or {}
        call_logs.append({
            "window_id": call.window_id, "model": meta.get("model", model),
            "tokens_in": win.tokens, "empty_answer_retry": bool(meta.get("empty_answer_retry")),
        })
        for f in fields:
            if f.id in parsed:
                out[f.id].append(parsed[f.id])
            else:
                out[f.id].append(Candidate(
                    source="pass_f", value="", confidence=0.0, status="error",
                    note=f"pass_f omitted {f.id} in {call.window_id}",
                    window_id=call.window_id, model=str(meta.get("model") or model),
                ))
    return out, call_logs


def window_texts(windows: list[Window]) -> dict[str, str]:
    return {w.id: w.text for w in windows}
