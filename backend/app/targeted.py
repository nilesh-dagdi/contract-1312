from __future__ import annotations

import re
from typing import Any, Iterable

from .attributes import field_keywords, render_field_spec
from .config import Settings, get_settings
from .docmap import Clause, DocMap
from .fields import FIELDS, FieldDef
from .fullpass import (
    GROUP_FIELDS,
    GROUP_ORDER_T,
    clause_marker,
    estimate_tokens,
    model_confidence,
    normalize_model_role,
)
from .llm import FULLPASS_SCHEMA, OllamaClient
from .models import Candidate, Evidence, Page
from .prompts import PASS_T_SYSTEM, pass_t_user
from .retrieve import tokenize as tok


def _normalize(values: list[float]) -> list[float]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi <= lo:
        return [1.0 if hi > 0 else 0.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def rank_scores(clauses: list[Clause], field: FieldDef) -> list[float]:
    """Hybrid BM25 + field lexicon + structural prior scores per clause."""
    if not clauses:
        return []
    try:
        from rank_bm25 import BM25Okapi

        corpus = [tok(((c.heading_text or "") + " " + (c.text or ""))) for c in clauses]
        bm = BM25Okapi(corpus)
        query = tok(f"{field.label} {field.description} {' '.join(field_keywords(field.id) or field.keywords)}")
        bm_s = _normalize([float(x) for x in bm.get_scores(query)])
    except Exception:
        bm_s = [0.0 for _ in clauses]
    kws = [k.lower() for k in (field_keywords(field.id) or list(field.keywords)) if k]
    lex_raw = [float(sum(1 for kw in kws if kw in (c.text or "").lower())) for c in clauses]
    lex_s = _normalize(lex_raw)
    struct = [0.4 if c.kind in ("table", "schedule", "definition") else 0.0 for c in clauses]
    return [b + 0.5 * l + s for b, l, s in zip(bm_s, lex_s, struct)]


def rank_clauses(clauses: list[Clause], field: FieldDef, k: int = 6) -> list[int]:
    scores = rank_scores(clauses, field)
    order = sorted(range(len(clauses)), key=lambda i: (-scores[i], i))
    return order[: max(0, k)]


def expand(clauses: list[Clause], picked: Iterable[int], docmap: DocMap) -> list[Clause]:
    """Expand picked clauses with neighbours, overrides, definitions and crossrefs."""
    if not clauses:
        return []
    id_to_idx = {c.id: i for i, c in enumerate(clauses)}

    def dm_to_local(dm_idx: int) -> int | None:
        if 0 <= dm_idx < len(docmap.clauses):
            target = docmap.clauses[dm_idx]
            if target.id in id_to_idx:
                return id_to_idx[target.id]
            if 0 <= dm_idx < len(clauses) and clauses[dm_idx].text == target.text:
                return dm_idx
        return None

    out: set[int] = set()
    for i in picked:
        if not (0 <= i < len(clauses)):
            continue
        out.add(i)
        if i - 1 >= 0:
            out.add(i - 1)
        if i + 1 < len(clauses):
            out.add(i + 1)
        c = clauses[i]
        for dm_idx in docmap.clauses_overriding_or_overridden_by(c):
            local = dm_to_local(dm_idx)
            if local is not None:
                out.add(local)
        for dm_idx in docmap.definitions_used_in(c):
            local = dm_to_local(dm_idx)
            if local is not None:
                out.add(local)
        for dm_idx in docmap.crossref_targets(c):
            local = dm_to_local(dm_idx)
            if local is not None:
                out.add(local)
    return [clauses[i] for i in sorted(out) if 0 <= i < len(clauses)]


def _excerpt(clauses: list[Clause], indices: Iterable[int]) -> str:
    return "\n\n".join(
        f"{clause_marker(clauses[i])}\n{clauses[i].text}"
        for i in sorted(set(indices)) if 0 <= i < len(clauses)
    )


def _select_for_budget(clauses: list[Clause], expanded: list[Clause], mandatory: set[int],
                       scores_by_id: dict[str, float], budget_tokens: int) -> list[int]:
    idx_by_key = {(c.id, c.text): i for i, c in enumerate(clauses)}
    selected = {idx_by_key[(c.id, c.text)] for c in expanded if (c.id, c.text) in idx_by_key}
    mandatory_idx = {i for i in mandatory if 0 <= i < len(clauses)}
    while selected and estimate_tokens(_excerpt(clauses, selected)) > budget_tokens:
        removable = [i for i in selected if i not in mandatory_idx]
        if not removable:
            break  # never drop the top-ranked clauses
        drop = min(removable, key=lambda i: (scores_by_id.get(clauses[i].id, 0.0), -i))
        selected.remove(drop)
    return sorted(selected)


def targeted_selection(docmap: DocMap, field: FieldDef, budget_tokens: int | None = None,
                       top_k: int | None = None) -> list[Clause]:
    cfg = get_settings()
    budget_tokens = cfg.targeted_max_tokens if budget_tokens is None else budget_tokens
    top_k = cfg.targeted_top_clauses if top_k is None else top_k
    clauses = docmap.clauses
    if not clauses:
        return []
    scores = rank_scores(clauses, field)
    order = sorted(range(len(clauses)), key=lambda i: (-scores[i], i))
    picked = set(order[: max(1, top_k)])
    expanded = expand(clauses, picked, docmap)
    by_id = {c.id: float(scores[i]) for i, c in enumerate(clauses)}
    chosen = _select_for_budget(clauses, expanded, picked, by_id, budget_tokens)
    return [clauses[i] for i in chosen]


def build_targeted_excerpt(docmap: DocMap, field: FieldDef, budget_tokens: int | None = None,
                           top_k: int | None = None) -> str:
    cfg = get_settings()
    budget_tokens = cfg.targeted_max_tokens if budget_tokens is None else budget_tokens
    clauses = docmap.clauses
    chosen = targeted_selection(docmap, field, budget_tokens, top_k)
    by_key = {(c.id, c.text): c for c in clauses}
    indices = [i for i, c in enumerate(clauses) if any(c is x or (c.id == x.id and c.text == x.text) for x in chosen)]
    return _excerpt(clauses, indices)


# Alias for tests/callers that use the shorter name.
targeted_excerpt = build_targeted_excerpt


def _ordered_fields_t(fields: list[FieldDef], group: str) -> list[FieldDef]:
    by_id = {f.id: f for f in fields}
    return [by_id[fid] for fid in reversed(GROUP_FIELDS.get(group, ())) if fid in by_id]


def _field_spec(fields: Iterable[FieldDef]) -> str:
    return render_field_spec([f.id for f in fields])


def _group_excerpt(docmap: DocMap, fields: list[FieldDef], budget_tokens: int,
                   top_k: int) -> str:
    clauses = docmap.clauses
    if not clauses or not fields:
        return ""
    mandatory: set[int] = set()
    expanded_local: list[Clause] = []
    scores_by_id: dict[str, float] = {}
    for f in fields:
        scores = rank_scores(clauses, f)
        order = sorted(range(len(clauses)), key=lambda i: (-scores[i], i))
        picked = set(order[: max(1, top_k)])
        mandatory.update(picked)
        for i, c in enumerate(clauses):
            scores_by_id[c.id] = max(scores_by_id.get(c.id, 0.0), scores[i])
        expanded_local.extend(expand(clauses, picked, docmap))
    # Union by id/text; budget drops lowest-scored expansions first.
    seen: set[tuple[str, str]] = set()
    union: list[Clause] = []
    for c in expanded_local:
        key = (c.id, c.text)
        if key not in seen:
            seen.add(key)
            union.append(c)
    chosen = _select_for_budget(clauses, union, mandatory, scores_by_id, budget_tokens)
    return _excerpt(clauses, chosen)


def build_targeted_group_excerpt(docmap: DocMap, fields: list[FieldDef],
                                 budget_tokens: int | None = None,
                                 top_k: int | None = None) -> str:
    cfg = get_settings()
    budget_tokens = cfg.targeted_max_tokens if budget_tokens is None else budget_tokens
    top_k = cfg.targeted_top_clauses if top_k is None else top_k
    ordered = []
    for group in GROUP_ORDER_T:
        ordered.extend(_ordered_fields_t(fields, group))
    return _group_excerpt(docmap, ordered, budget_tokens, top_k)


def _parse_evidence(item: dict[str, Any]) -> list[Evidence]:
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
            continue
        out.append(Evidence(page=pno, quote=text[:2000], clause_id=str(q.get("clause_id") or "")))
    return out


def _parse_pass_t(obj: dict[str, Any], fields: list[FieldDef], group: str, model: str) -> dict[str, Candidate]:
    items = obj.get("fields") if isinstance(obj.get("fields"), list) else ([obj] if obj.get("field_id") else [])
    wanted = {f.id for f in fields}
    out: dict[str, Candidate] = {}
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
        clause_ids: list[str] = []
        for q in item.get("quotes") or []:
            if isinstance(q, dict) and q.get("clause_id"):
                clause_ids.append(str(q["clause_id"]))
        for cid in item.get("clause_ids") or []:
            if isinstance(cid, str) and cid:
                clause_ids.append(cid)
        out[fid] = Candidate(
            source="pass_t", value=value, quotes=_parse_evidence(item),
            confidence=model_confidence(status),
            status=status, note=notes or f"pass_t:{group}", role=role,
            clause_ids=list(dict.fromkeys(clause_ids)), references=references,
            window_id=f"T:{group}", notes=notes, model=model,
        )
    return out


def _definitions_block(docmap: DocMap, excerpt: str, limit: int = 20) -> str:
    low = (excerpt or "").lower()
    lines: list[str] = []
    for d in docmap.definitions:
        term = str(d.get("term") or "").strip()
        if len(term) >= 2 and re.search(rf"(?<![a-z0-9]){re.escape(term.lower())}(?![a-z0-9])", low):
            lines.append(f"{term}: {str(d.get('definition') or '').strip()}")
        if len(lines) >= limit:
            break
    return "\n".join(lines)


def run_pass_t(client: OllamaClient, pages: list[Page], docmap: DocMap,
               fields: list[FieldDef] | None = None, languages: list[str] | None = None,
               cfg: Settings | None = None) -> tuple[dict[str, list[Candidate]], list[dict[str, Any]]]:
    cfg = cfg or get_settings()
    fields = list(fields or FIELDS)
    out: dict[str, list[Candidate]] = {f.id: [] for f in fields}
    logs: list[dict[str, Any]] = []
    if not cfg.targeted_pass_enabled:
        return out, logs
    model = cfg.model_for(languages or [])
    rank = {"low": 0, "medium": 1, "high": 2}
    for group in GROUP_ORDER_T:
        gfields = _ordered_fields_t(fields, group)
        if not gfields:
            continue
        excerpt = _group_excerpt(docmap, gfields, cfg.targeted_max_tokens, cfg.targeted_top_clauses)
        defs = _definitions_block(docmap, excerpt)
        user = pass_t_user(excerpt, _field_spec(gfields), group, defs)
        messages = [{"role": "system", "content": PASS_T_SYSTEM}, {"role": "user", "content": user}]
        think = max((cfg.think_for_field(f.id, f.group) for f in gfields), key=lambda x: rank.get(x, 1))
        try:
            obj = client.chat_json(
                model, messages, FULLPASS_SCHEMA,
                num_ctx=cfg.llm_num_ctx, temperature=cfg.llm_temperature,
                num_predict=cfg.llm_num_predict, think=think, seed=cfg.llm_seed,
                keep_alive=cfg.llm_keep_alive, fallback_model=cfg.llm_fallback_model,
            )
        except Exception as exc:
            for f in gfields:
                out[f.id].append(Candidate(
                    source="pass_t", value="", confidence=0.0, status="error",
                    note=f"pass_t failed for {group}: {exc}"[:200], window_id=f"T:{group}",
                    model=model,
                ))
            logs.append({"group": group, "error": str(exc)[:300], "model": model})
            continue
        parsed = _parse_pass_t(obj, gfields, group, str((obj.get("_meta") or {}).get("model") or model))
        logs.append({
            "group": group, "model": (obj.get("_meta") or {}).get("model", model),
            "field_order": [f.id for f in gfields], "tokens": estimate_tokens(excerpt),
        })
        for f in gfields:
            if f.id in parsed:
                out[f.id].append(parsed[f.id])
            else:
                out[f.id].append(Candidate(
                    source="pass_t", value="", confidence=0.0, status="error",
                    note=f"pass_t omitted {f.id} in group {group}", window_id=f"T:{group}",
                    model=str((obj.get("_meta") or {}).get("model") or model),
                ))
    return out, logs


def followup_excerpt(clauses: list[Clause]) -> str:
    return "\n\n".join(f"{clause_marker(c)}\n{c.text}" for c in clauses if (c.text or "").strip())


def run_followups(client: OllamaClient, pages: list[Page], docmap: DocMap,
                  cands_by_field: dict[str, list[Candidate]],
                  fields: list[FieldDef] | None = None,
                  languages: list[str] | None = None,
                  cfg: Settings | None = None) -> tuple[dict[str, list[Candidate]], list[dict[str, Any]]]:
    """Cross-reference follow-up: resolve references in current candidates and, for any
    referenced block not yet read, run a short targeted call on just that block (max 2 hops)."""
    from .verify import crossref_follow

    cfg = cfg or get_settings()
    fields = list(fields or FIELDS)
    extra: dict[str, list[Candidate]] = {}
    chains: list[dict[str, Any]] = []
    model = cfg.model_for(languages or [])
    for f in fields:
        cands = cands_by_field.get(f.id) or []
        if not cands:
            continue
        targets, links = crossref_follow(f, cands, docmap, cfg)
        for link in links:
            chains.append(link)
        new_targets = [t for t in targets if all(t.id not in (c.clause_ids or []) for c in cands)]
        if not new_targets:
            continue
        excerpt = followup_excerpt(new_targets)
        if not excerpt.strip():
            continue
        user = pass_t_user(excerpt, _field_spec([f]), "crossref")
        messages = [{"role": "system", "content": PASS_T_SYSTEM}, {"role": "user", "content": user}]
        try:
            obj = client.chat_json(
                model, messages, FULLPASS_SCHEMA, num_ctx=cfg.llm_num_ctx,
                temperature=cfg.llm_temperature, num_predict=cfg.llm_num_predict,
                think=cfg.think_for_field(f.id, f.group), seed=cfg.llm_seed,
                keep_alive=cfg.llm_keep_alive, fallback_model=cfg.llm_fallback_model,
            )
        except Exception as exc:
            chains.append({"field_id": f.id, "error": str(exc)[:200]})
            continue
        parsed = _parse_pass_t(obj, [f], "crossref", str((obj.get("_meta") or {}).get("model") or model))
        if f.id in parsed:
            c = parsed[f.id]
            c.window_id = f"X:{f.id}"
            c.source = "pass_t"
            extra.setdefault(f.id, []).append(c)
    return extra, chains
