from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz

from .align import Aligner, match_norm
from .config import Settings, get_settings
from .fields import FieldDef
from .llm import RECONCILE_SCHEMA, OllamaClient
from .models import Candidate, Evidence, FieldResult, Page
from .prompts import RECONCILE_SYSTEM, reconcile_user
from .typed import typed_equal


def _value_norm(v: str) -> str:
    v = match_norm(v)
    v = re.sub(r"\bnon[- ]*exclusive\b", "non-exclusive", v)
    return v


_LANGS = ("hindi", "english", "tamil", "telugu", "malayalam", "kannada", "marathi", "bengali",
          "gujarati", "punjabi", "odia", "odiya", "oriya", "urdu", "assamese", "bhojpuri",
          "arabic", "spanish", "french", "mandarin")
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(years?|months?|weeks?)", re.I)
_AMOUNT = re.compile(r"(?:Rs\.?|INR|\u20b9)\s*([\d][\d,]*)", re.I)
_AMOUNT_GROUPED = re.compile(r"\b(\d{1,3}(?:,\d{2,3})+)\b")


_RESTR_STOP = re.compile(
    r"\s+(?:License Period|Start Date|Licensed Territory|Territory|Exclusivity|Licensed Rights|"
    r"Authorized Language|Original Language|Licensed Platform|Holdback|Payment Terms|"
    r"License Fee|Licensed Movie\(s\)|Specifications)\b",
    re.I,
)


_OTHER_RIGHT = re.compile(
    r"\b(?:dubb?ing|dubb?ed|sub-?titl(?:e|ing|es)?|sub-?titled|captions?|closed\s+caption)\b",
    re.I,
)


def _split_top_level(value: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in value or "":
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if depth == 0 and ch in ",;":
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    parts.append("".join(buf).strip())
    return [p for p in parts if p]


def _original_language_only(value: str) -> str:
    """Keep only the original-language part; dubbing and subtitling have their own fields."""
    parts = _split_top_level(value)
    if len(parts) < 2:
        return value
    keep = [p for p in parts if not _OTHER_RIGHT.search(p)]
    if not keep:
        return value
    return ", ".join(keep).strip(" .,;|")


_PLACEHOLDER = re.compile(
    r"^\s*(?:not_?found|none|nil|n/?a|no|tbd|unspecified|not\s+stated|not\s+specified|"
    r"not\s+provided|channel\s+not\s+named|no\s+channel)\s*$",
    re.I,
)

_NO_NAME = re.compile(
    r"(?:channel|name|handle|url|link)\s+(?:is\s+)?not\s+(?:named|specified|mentioned|provided|stated|given)"
    r"|\bno\s+(?:channel|name|handle)\b|\bto\s+be\s+(?:named|provided|confirmed)\b",
    re.I,
)


def _final_value(field: FieldDef, value: str) -> str:
    if _PLACEHOLDER.match(value):
        return ""
    if field.id == "specific_restrictions" and value:
        value = re.sub(r"^Docusign Envelope ID:[^|]*\|\s*", "", value, flags=re.I)
        value = value.replace(" | ", " ")
        m = _RESTR_STOP.search(value)
        if m and m.start() > 0:
            value = value[: m.start()].strip(" ;,.-")
    if field.id == "license_fees_payment_tranches" and value:
        value = re.sub(r"(?<=\d)[Oo](?=[\d,./-])", "0", value)
        value = re.sub(r"(?<=[\d,])[Oo](?=\d)", "0", value)
    if field.id == "permitted_languages" and value:
        m = re.search(r"\blanguages?\s*:\s*([^|;]+)", value, re.I)
        if m and re.match(r"\s*(?:granted|permitted|licensed|authori[sz]ed)?\s*:", value, re.I):
            value = m.group(1).strip()
        value = _original_language_only(value)
    if field.id == "exclusivity" and value:
        m = re.search(r"(?:non[\s-]*exclusive|exclusive)\b", value, re.I)
        if m and m.start() > 0:
            value = re.sub(r"\s+", " ", value[m.start():]).strip(" .,;|-")
        if len(value) <= 40:
            if re.search(r"non[\s-]*exclusive", value, re.I):
                value = "Non-exclusive"
            elif re.search(r"\bexclusive\b", value, re.I):
                value = "Exclusive"
    return value


_TERM_SHAPE = re.compile(
    r"(?:(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(?:\(\d+\)\s*)?(?:years?|months?)|"
    r"\d+(?:\.\d+)?(?:\s*\([^)]{0,40}\))?\s*(?:years?|months?|weeks?|days?)|perpetuit|perpetual|"
    r"\b20\d{2}\b[^.]{0,40}\b20\d{2}\b|\b\d{1,2}\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*\d{4})",
    re.I,
)


def _shape_ok(field: FieldDef, value: str) -> bool:
    v = (value or "").strip()
    if len(v) < 2:
        return False
    if field.id == "term":
        return bool(_TERM_SHAPE.search(v))
    if field.id == "territory":
        if len(v) > 300:
            return False
        return not bool(re.search(r"https?://|\byoutube\b|\bfacebook\b|\bOTT\b|licensed\s+platform|reception\s+and\s+viewing", v, re.I))
    if field.id == "exclusivity":
        if len(v) > 200:
            return False
        return bool(re.search(r"\b(?:non[- ]?exclusive|exclusive)\b", v, re.I))
    if field.id == "excluded_rights":
        return bool(re.search(
            r"(?:excluded|reserved|not\s+(?:include|grant|convey)|does\s+not\s+(?:include|grant|convey)|no\s+right|"
            r"not\s+expressly\s+granted|remain\s+vested|retained\s+by\s+the\s+licensor)",
            v, re.I,
        ))
    if field.id in ("dubbing_rights", "subtitling_rights"):
        if len(v) > 400:
            return False
        other = r"Dubbing Rights" if field.id == "subtitling_rights" else r"Subtitling Rights"
        if re.search(rf"\b(?:{other}|Sublicensing Rights|License Period|Start Date of Rights|Licensed Territory)\b", v, re.I) and (v.count("|") >= 1 or len(v) > 80):
            return False
        if re.search(r"possession\s*or\s*control|shall\s+promptly|termination|expiry|including\s+but\s*not\s*limited\s+to\s+sub-?titled", v, re.I):
            return False
        allowed = bool(_languages(v)) or bool(
            re.search(r"not allowed|not permitted|prohibited|no right|no dub|no sub-?titl|available|subject to|allowed|permitted|not applicable", v, re.I)
        )
        if field.id == "dubbing_rights":
            return bool(re.search(r"dub|not allowed|not permitted|prohibited|no right", v, re.I)) or allowed
        return bool(re.search(r"sub-?titl|not allowed|not permitted|prohibited|no right", v, re.I)) or allowed
    if field.id == "license_fees_payment_tranches":
        return bool(re.search(r"(?:Rs\.?|INR|USD|SGD|EUR|GBP|\u20b9|\$|\d\s*%|\d[\d,]{3,})", v, re.I))
    if field.id == "specific_restrictions":
        return bool(re.search(
            r"(?:shall not|must not|may not|not permitted|not allowed|prohibited|no right|restriction|condition|subject to|"
            r"no\s+(?:assignment|dubbing|sub)|without\s+prior\s+written\s+consent|must\s+confirm|delivery\s+is\s+staged)",
            v, re.I,
        ))
    if field.id == "holdback":
        return bool(re.search(
            r"(?:hold[- ]?back|black[- ]?out|moratorium|not applicable|\bnone\b|\bn/?a\b|"
            r"\d+\s*(?:days?|months?|years?)|time\s*bands?|competing|daypart)",
            v, re.I,
        ))
    if field.id == "permitted_languages":
        return bool(_languages(v)) or bool(re.search(r"language", v, re.I))
    if field.id == "kind_of_licensed_rights":
        return bool(re.search(r"(?:rights?|satellite|pay|cable|svod|avod|tvod|vod|ott|stream|broadcast|terrestrial|digital|internet|iptv|theatr|airborne|mobile|clip)", v, re.I))
    if field.id in ("sub_licensee_name", "youtube_channels"):
        if _PLACEHOLDER.match(v) or _NO_NAME.search(v):
            return False
        return len(v) >= 2
    return True


def _languages(v: str) -> set[str]:
    low = match_norm(v)
    out = set()
    for lang in _LANGS:
        if re.search(rf"\b{lang}\b", low):
            out.add("odia" if lang in ("oriya", "odiya") else lang)
    return out


def _durations(v: str) -> set[str]:
    out = set()
    for a, b in _DURATION.findall(v):
        try:
            n = float(a)
        except ValueError:
            continue
        unit = b[:1].lower()
        if unit == "y":
            out.add(f"{n * 12:g}m")
        elif unit == "m":
            out.add(f"{n:g}m")
        else:
            out.add(f"{n:g}w")
    return out


def _amounts(v: str) -> set[str]:
    raw = _AMOUNT.findall(v) + _AMOUNT_GROUPED.findall(v)
    return {re.sub(r"[^0-9]", "", m) for m in raw if len(re.sub(r"[^0-9]", "", m)) >= 4}


_LAYER_ORDER = ("rules", "pass_f", "pass_t", "reconcile", "r3_text", "vision", "judge", "human")


def _layer_of(c: Candidate) -> str:
    if c.source == "rule":
        return "rules"
    if c.source in ("pass_f", "pass_t", "reconcile", "r3_text", "judge", "human"):
        return c.source
    return "vision"


def agreement_matrix(field: FieldDef, primary: Candidate | None, cands: list[Candidate]) -> dict[str, str]:
    matrix = {layer: "not_stated" for layer in _LAYER_ORDER}
    if primary is None or not primary.value:
        return matrix
    by_layer: dict[str, list[Candidate]] = {}
    for c in cands:
        if c.status == "present" and c.value:
            by_layer.setdefault(_layer_of(c), []).append(c)
    pv = _value_norm(primary.value)
    for layer, rows in by_layer.items():
        agree = 0
        conflict = 0
        for c in rows:
            cv = _value_norm(c.value)
            if values_agree(field, primary.value, c.value) or (cv and cv != pv and cv in pv):
                agree += 1
            else:
                conflict += 1
        matrix[layer] = "green" if agree and not conflict else ("red" if conflict and not agree else "amber")
    return matrix


# --- keyword audit (deterministic; no model) ---------------------------------

def keyword_audit(field: FieldDef, pages: list[Page]) -> dict[str, Any]:
    """Search the whole document for a field's keywords. Used only when every
    reader says not_found, so a silent miss becomes a reviewable amber."""
    terms = list(dict.fromkeys(
        k for k in (list(field.keywords) + _field_synonyms(field.id)) if k and len(k) > 1
    ))
    hits: dict[int, list[str]] = {}
    for p in pages or []:
        low = (p.text or "").lower()
        found = [t for t in terms if _kw_in(t, low)]
        if found:
            hits[p.number] = found
    return {
        "found": bool(hits),
        "pages": sorted(hits),
        "terms": sorted({t for v in hits.values() for t in v}),
        "by_page": hits,
    }


def _field_synonyms(field_id: str) -> list[str]:
    try:
        from .attributes import field_keywords
        return list(field_keywords(field_id) or [])
    except Exception:
        return []


def _kw_in(kw: str, low_text: str) -> bool:
    k = kw.lower()
    if len(k) <= 3 or k in {"rs", "inr", "usd", "yt", "@"}:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])", low_text))
    return k in low_text


def audit_note(audit: dict[str, Any], field: FieldDef) -> str:
    if not audit.get("found"):
        return field.not_found_note or "Not found in the contract. Verify manually."
    pages = ", ".join(str(p) for p in audit.get("pages", [])[:6])
    return f"Related text on pages {pages}, no value extracted. The contract may use unusual wording."


# --- quote-in-window check ---------------------------------------------------

def quote_in_window(quote: str, window_text: str) -> bool:
    q = _value_norm(quote)
    w = _value_norm(window_text)
    if not q:
        return False
    if q and q in w:
        return True
    qt = [t for t in q.split() if len(t) >= 2]
    if len(qt) < 2:
        return False
    wt = _value_norm(w).split()
    covered = sum(1 for t in qt if any(t in x or x in t for x in wt))
    return covered / len(qt) >= 0.9


def out_of_window_quotes(cands: list[Candidate], window_text_by_id: dict[str, str]) -> set[str]:
    """Quote ids / candidate indices whose quote only matched elsewhere than the
    window that produced them. These cap the field at amber."""
    flagged: set[str] = set()
    for idx, c in enumerate(cands):
        if not c.window_id or c.window_id not in window_text_by_id:
            continue
        win = window_text_by_id[c.window_id]
        for ev in c.quotes:
            if ev.quote and not quote_in_window(ev.quote, win) and not quote_in_window(ev.quote, ""):
                flagged.add(f"{idx}:{ev.page}:{match_norm(ev.quote)[:40]}")
    return flagged


def needs_reconcile(field: FieldDef, primary: Candidate, cands: list[Candidate]) -> bool:
    """F/T mismatch, override, or a table-anchored / source conflict."""
    present = [c for c in cands if c.status == "present" and c.value]
    if len({_value_norm(c.value) for c in present}) > 1:
        vals = [c.value for c in present]
        for i in range(len(vals)):
            for j in range(i + 1, len(vals)):
                if not values_agree(field, vals[i], vals[j]) and not _is_partial_value(vals[i], vals[j]):
                    return True
    if any(c.role == "override" and c.status == "present" for c in cands):
        return True
    f = [c for c in present if c.source == "pass_f"]
    t = [c for c in present if c.source == "pass_t"]
    f_absent = [c for c in cands if c.source == "pass_f" and c.status == "not_found"]
    t_absent = [c for c in cands if c.source == "pass_t" and c.status == "not_found"]
    if (f and t_absent) or (t and f_absent):
        return True
    rules = [c for c in present if c.source == "rule" and ":table:" in c.note]
    return any(not values_agree(field, primary.value, r.value) for r in rules if r.value)


def _is_partial_value(primary: str, other: str) -> bool:
    pv, ov = _value_norm(primary), _value_norm(other)
    return bool(ov) and ov != pv and ov in pv


def reconcile_field(field: FieldDef, cands: list[Candidate], client: OllamaClient,
                    cfg: Settings | None = None, languages: list[str] | None = None,
                    pages_by_no: dict[int, Any] | None = None) -> Candidate | None:
    """Small, quote-only reconciliation. Never receives the whole document."""
    cfg = cfg or get_settings()
    present = [c for c in cands if c.status == "present" and c.value and c.quotes]
    if not present:
        return None
    quote_rows: list[str] = []
    quote_map: dict[str, tuple[Evidence, Candidate]] = {}
    n = 0
    for c in present:
        located_c = any(e.bbox for e in c.quotes)
        reader = c.source if not c.note else f"{c.source}({c.note[:40]})"
        block: list[str] = [f"--- candidate [{reader}] reader={c.source} role={c.role} "
                            f"located={'true' if located_c else 'false'} ---",
                            f"proposed_value: {c.value}"]
        for ev in c.quotes:
            n += 1
            qid = f"q{n}"
            quote_map[qid] = (ev, c)
            clause = ev.clause_id or "(none)"
            ev_loc = "true" if ev.bbox else "false"
            block.append(f'quote {qid} [reader {c.source} page {ev.page} clause {clause} '
                         f'located {ev_loc}]: "{ev.quote[:400]}"')
        quote_rows.append("\n".join(block))
    lines = "\n\n".join(quote_rows)
    user = reconcile_user(field.label, field.id, field.description, lines)
    messages = [{"role": "system", "content": RECONCILE_SYSTEM}, {"role": "user", "content": user}]
    try:
        obj = client.chat_json(
            cfg.model_for(languages or []), messages, RECONCILE_SCHEMA,
            num_ctx=cfg.llm_num_ctx, temperature=cfg.llm_temperature,
            num_predict=cfg.llm_num_predict, think=cfg.think_for_field(field.id, field.group),
            seed=cfg.llm_seed, keep_alive=cfg.llm_keep_alive, fallback_model=cfg.llm_fallback_model,
        )
    except Exception as exc:
        return Candidate(
            source="reconcile", value="", confidence=0.0, status="error",
            note=f"reconcile failed: {exc}"[:200],
        )
    status = str(obj.get("status") or "unclear").lower()
    if status not in ("present", "not_found", "unclear", "error"):
        status = "unclear"
    value = re.sub(r"\s+", " ", str(obj.get("value") or "")).strip()
    reason = str(obj.get("reason") or "")[:300]
    notes = str(obj.get("notes") or "")[:200]
    ids = obj.get("supporting_quote_ids") or []
    selected: list[Evidence] = []
    clause_ids: list[str] = []
    roles: list[str] = []
    for qid in ids:
        key = str(qid).strip().lower()
        pair = quote_map.get(key) or quote_map.get(f"q{key.lstrip('q')}" if key.startswith("q") else f"q{key}")
        if pair is None:
            continue
        ev, owner = pair
        selected.append(ev)
        if ev.clause_id:
            clause_ids.append(ev.clause_id)
        roles.append(owner.role)
    role = "override" if "override" in roles else "base"
    if status == "present" and value and selected:
        return Candidate(
            source="reconcile", value=value, quotes=selected, confidence=0.85,
            status="present", role=role, clause_ids=list(dict.fromkeys(clause_ids)),
            note=(reason or "reconciled")[:200], notes=notes,
            model=str((obj.get("_meta") or {}).get("model") or ""),
        )
    if status == "not_found":
        return Candidate(
            source="reconcile", value="", confidence=0.6, status="not_found",
            role="base", note=(reason or "reconciled not_found")[:200], notes=notes,
            model=str((obj.get("_meta") or {}).get("model") or ""),
        )
    return Candidate(
        source="reconcile", value="", confidence=0.5, status="unclear", role="base",
        notes=notes, clause_ids=list(dict.fromkeys(clause_ids)),
        note=(reason or "reconcile unclear")[:200],
        model=str((obj.get("_meta") or {}).get("model") or ""),
    )


# --- cross-reference follow-up ----------------------------------------------

def crossref_follow(field: FieldDef, cands: list[Candidate], docmap, cfg: Settings | None = None
                    ) -> tuple[list[Clause], list[dict[str, Any]]]:
    """References in values/quotes that are not already in the candidate clause set.

    Returns the missing target clauses and the logged chains (max 2 hops)."""
    from .docmap import Clause, extract_reference_strings
    cfg = cfg or get_settings()
    children: dict[str, list[Clause]] = {}
    for cl in docmap.clauses:
        if cl.parent_id:
            children.setdefault(cl.parent_id, []).append(cl)

    def block_of(cl: Clause) -> list[Clause]:
        out, stack = [cl], [cl]
        while stack:
            cur = stack.pop()
            for ch in children.get(cur.id, []):
                if ch is not cl:
                    out.append(ch)
                    stack.append(ch)
        return out

    have = {cid for c in cands for cid in c.clause_ids}
    for c in cands:
        for ev in c.quotes:
            if ev.clause_id:
                have.add(ev.clause_id)
    by_id = {cl.id: cl for cl in docmap.clauses}
    frontier: list[Clause] = []
    seen: set[str] = set(have)
    chains: list[dict[str, Any]] = []
    queue: list[tuple[Clause, int, list[str]]] = []
    for c in cands:
        for ref in list(c.references) + extract_reference_strings(c.value or ""):
            ref = str(ref).strip()
            if not ref:
                continue
            target = docmap.resolve_reference(ref)
            if target and target.id not in seen:
                queue.append((target, 1, [ref, target.id]))
        for ev in c.quotes:
            src = by_id.get(ev.clause_id)
            if src is None:
                continue
            for ref in extract_reference_strings(src.text or ""):
                target = docmap.resolve_reference(ref)
                if target and target.id not in seen:
                    queue.append((target, 1, [src.id, ref, target.id]))
    hops_done = 0
    while queue and hops_done < 12:
        target, hop, chain = queue.pop(0)
        hops_done += 1
        if target.id in seen:
            continue
        for cl in block_of(target):
            if cl.id not in seen:
                seen.add(cl.id)
                frontier.append(cl)
        chains.append({"field_id": field.id, "hops": hop, "chain": chain, "target": target.id})
        if hop >= 2:
            continue
        for ref in extract_reference_strings(target.text or ""):
            nxt = docmap.resolve_reference(ref)
            if nxt and nxt.id not in seen:
                queue.append((nxt, hop + 1, chain + [ref, nxt.id]))
    return frontier, chains


def values_agree(field: FieldDef, a: str, b: str) -> bool:
    if not a or not b:
        return False
    typed = typed_equal(field, a, b)
    if typed is not None:
        return typed
    if field.id == "permitted_languages":
        la, lb = _languages(_original_language_only(a)), _languages(_original_language_only(b))
        if la and lb:
            return la == lb
    if field.id == "exclusivity":
        na, nb = _value_norm(a), _value_norm(b)
        if "non-exclusive" in na and "non-exclusive" in nb:
            return True
        if na.startswith("exclusive") and nb.startswith("exclusive"):
            return True
        if ("non-exclusive" in na) != ("non-exclusive" in nb):
            return False
    if field.id == "license_fees_payment_tranches":
        aa, ab = _amounts(a), _amounts(b)
        if aa and ab:
            return aa == ab
    if field.id == "term":
        da, db = _durations(a), _durations(b)
        if da and db:
            return da == db
    return similar(a, b) >= 0.8


def similar(a: str, b: str) -> float:
    na, nb = _value_norm(a), _value_norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if ("non-exclusive" in na) != ("non-exclusive" in nb) and "exclusive" in na and "exclusive" in nb:
        return 0.0
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if short in long_:
        if len(short) >= 0.5 * len(long_):
            return 0.93
        return fuzz.ratio(na, nb) / 100.0
    return fuzz.token_set_ratio(na, nb) / 100.0


def value_supported(value: str, haystack: str) -> bool:
    v = _value_norm(value)
    h = _value_norm(haystack)
    if not v or not h:
        return False
    if v in h:
        return True
    vt = set(v.split())
    ht = set(h.split())
    if vt and len(vt & ht) / len(vt) >= 0.75:
        nums = {t for t in vt if any(ch.isdigit() for ch in t)}
        if nums and not nums.issubset(ht):
            return False
        return True
    return fuzz.partial_ratio(v[:300], h[:4000]) >= 92


def _fragment_evidence(value: str, aligner: Aligner, existing: list[Evidence],
                       min_score: float = 65.0) -> list[Evidence]:
    """Locate each clause of a composite value so every part has its own evidence box."""
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    text = value or ""
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if depth == 0 and ch in ",;":
            parts.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf).strip())
    parts = [p for p in parts if p]
    if len(parts) < 2:
        return []
    have = {match_norm(e.quote)[:100] for e in existing if e.quote}
    out: list[Evidence] = []
    for part in parts:
        if len(part) < 12:
            continue
        ev = aligner.locate(part, None, min_score=min_score)
        if ev is None or not ev.bbox:
            continue
        key = match_norm(ev.quote)[:100]
        if key in have:
            continue
        have.add(key)
        out.append(ev)
    return out


def _dedup(evs: list[Evidence]) -> list[Evidence]:
    out: list[Evidence] = []
    seen: set[tuple] = set()
    for e in sorted(evs, key=lambda x: -(x.score or 0)):
        key = (e.page, tuple(round(v, 3) for v in (e.bbox or (0, 0, 0, 0))), match_norm(e.quote)[:100])
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    return out[:8]


def realign(cands: list[Candidate], aligner: Aligner, pages_by_no: dict[int, Any]) -> None:
    for c in cands:
        if c.status != "present" or not c.value:
            continue
        had_quotes = bool(c.quotes)
        new_evs: list[Evidence] = []
        for ev in c.quotes:
            hint = ev.page if ev.page and ev.page >= 1 else None
            ev2 = aligner.locate(ev.quote, hint)
            if ev2 is None:
                continue
            val_ev = None
            if c.value and len(c.value) >= 8:
                val_ev = aligner.locate(c.value, ev2.page, min_score=92)
            if val_ev is not None and val_ev.bbox:
                val_ev.quote = ev2.quote
                new_evs.append(val_ev)
            else:
                new_evs.append(ev2)
        if not new_evs and not had_quotes and c.value:
            ev2 = aligner.locate(c.value, None, min_score=90)
            if ev2:
                new_evs.append(ev2)
        c.quotes = _dedup(new_evs)


def _grounded(c: Candidate, field: FieldDef | None = None) -> bool:
    cfg = get_settings()
    threshold = 0.85 if field and field.id == "license_fees_payment_tranches" else cfg.ground_min_sim
    return any(e.bbox and (e.score or 0) >= threshold for e in c.quotes)


def _negative_permission(value: str) -> bool:
    return bool(re.match(r"\s*granted:\s*no\b", value or "", re.I))


def _structured_positive(c: Candidate, field: FieldDef | None = None) -> bool:
    """A positive grant stated by an explicit principal-terms label/table block.

    Used so a bare 'Granted: no' inferred from a combined DUBBING/SUBTITLING row
    cannot veto a separate, explicitly labelled dubbing/subtitling grant.
    """
    if field is None or field.id not in ("dubbing_rights", "subtitling_rights"):
        return False
    if c.status != "present" or not c.value or _negative_permission(c.value):
        return False
    if c.source != "rule":
        return False
    if not (("block" in c.note) or c.note.startswith("rule:table") or _is_composed(c)):
        return False
    return bool(re.match(r"\s*granted:\s*yes\b", c.value, re.I)
                or re.search(r"\b(?:right|permitted|allowed|may|entitled)\b", c.value, re.I))


def _is_composed(c: Candidate) -> bool:
    if c.source != "rule" or not c.note.startswith("rule:"):
        return False
    return (
        c.note.endswith("-composed")
        or c.note == "rule:combined-av-block"
        or "licensed-language-priority" in c.note
    )


def _composed_supported(c: Candidate, field: FieldDef) -> bool:
    return _is_composed(c) and _grounded(c, field)


def _best_haystack(c: Candidate, pages_by_no: dict[int, Any]) -> str:
    parts: list[str] = []
    for ev in c.quotes:
        p = pages_by_no.get(ev.page)
        if p:
            parts.append(p.text)
    return "\n".join(parts)


def merge_field(field: FieldDef, cands: list[Candidate], aligner: Aligner,
                pages_by_no: dict[int, Any], *,
                window_text_by_id: dict[str, str] | None = None,
                reconcile_client: OllamaClient | None = None,
                languages: list[str] | None = None) -> FieldResult:
    cfg = get_settings()
    cands = [c for c in cands if c.value or c.status in ("not_found", "unclear", "error")]
    realign(cands, aligner, pages_by_no)

    present_for_recon = [c for c in cands if c.status == "present" and c.value]
    if (reconcile_client is not None and cfg.reconcile_enabled and present_for_recon):
        probe = max(present_for_recon, key=lambda c: c.confidence)
        if needs_reconcile(field, probe, cands):
            rc = reconcile_field(field, cands, reconcile_client, cfg, languages, pages_by_no)
            if rc is not None and all(rc is not x for x in cands):
                cands = cands + [rc]

    present = [c for c in cands if c.status == "present" and c.value and _shape_ok(field, c.value)]
    if any(_structured_positive(c, field) for c in present):
        present = [c for c in present
                   if not (_is_composed(c) and _negative_permission(c.value))]
    scored: list[tuple[float, Candidate]] = []
    for c in present:
        grounded = _grounded(c, field)
        support = value_supported(c.value, _best_haystack(c, pages_by_no)) or _composed_supported(c, field)
        bonus = {"rule": -0.05, "r3_text": 0.08, "r2_vision": 0.06, "judge": 0.05, "human": 0.2}.get(c.source, 0.0)
        if c.source == "rule" and "-block" in c.note and grounded:
            bonus += 0.08  # keep table blocks competitive without letting them veto grounded LLM reads
        score = c.confidence + bonus + (0.08 if grounded else 0.0) + (0.06 if support else 0.0)
        scored.append((score, c))
    scored.sort(key=lambda x: -x[0])

    checks: dict[str, Any] = {
        "quote_located": False,
        "value_supported": False,
        "source_agreement": False,
        "rules_consistent": True,
        "conflict": False,
        "evidence_count": 0,
        "judge_used": any(c.source == "judge" for c in cands),
        "agreement": {layer: "not_stated" for layer in _LAYER_ORDER},
        "out_of_window": False,
        "independent_reads": 0,
        "model_confidences": {c.source: round(c.confidence, 3) for c in cands},
    }

    if scored:
        _, primary = scored[0]
        composed = next(((s, c) for s, c in scored if _is_composed(c) and _grounded(c, field)), None)
        if composed is not None and _negative_permission(composed[1].value) and any(
            _structured_positive(c, field) for c in present
        ):
            composed = None  # an explicit labelled grant beats the inferred negative
        if composed is not None:
            primary = composed[1]
        lang_row = next(
            (c for _, c in scored
             if c.source == "rule" and "licensed-language-priority" in c.note and _grounded(c, field)),
            None,
        )
        if lang_row is not None:
            primary = lang_row
        composed_authoritative = (_is_composed(primary) and _grounded(primary, field)
                                  and not _negative_permission(primary.value))
        lang_priority = (
            primary.source == "rule"
            and "licensed-language-priority" in primary.note
            and _grounded(primary, field)
        )
        p_langs = _languages(_original_language_only(primary.value)) if lang_priority else set()
        # A grounded candidate that strictly contains the primary's value carries
        # the qualifying detail the shorter answer dropped (e.g. a multi-line
        # term block vs its first line). Prefer it when it is materially longer.
        pv = _value_norm(primary.value)
        for _, cand in (() if (composed_authoritative or lang_priority) else scored[1:]):
            cv = _value_norm(cand.value)
            if (
                cv != pv
                and pv
                and pv in cv
                and len(cv) >= len(pv) + 20
                and _grounded(cand, field)
                and _shape_ok(field, cand.value)
            ):
                primary = cand
                break
        grounded = _grounded(primary, field)
        support = (
            value_supported(primary.value, _best_haystack(primary, pages_by_no))
            or _composed_supported(primary, field)
        )

        def _lang_superset(c: Candidate) -> bool:
            if not lang_priority or c.source == "human":
                return False
            cl = _languages(_original_language_only(c.value))
            return bool(cl) and bool(p_langs) and cl != p_langs

        others = [c for _, c in scored[1:] if c.value]
        pv_norm = _value_norm(primary.value)

        def _is_partial(c: Candidate) -> bool:
            """A shorter reading that the chosen value contains is not a conflict."""
            cv = _value_norm(c.value)
            return bool(cv) and cv != pv_norm and cv in pv_norm

        agree = [c for c in others if values_agree(field, primary.value, c.value) or _is_partial(c)]
        if agree:
            grounded = grounded or any(_grounded(c, field) for c in agree)
            support = support or any(value_supported(primary.value, _best_haystack(c, pages_by_no)) for c in agree)
        judge_agree = any(c.source == "judge" and values_agree(field, primary.value, c.value) for c in others)
        block_authoritative = (
            composed_authoritative
            or (primary.source == "rule" and "-block" in primary.note and _grounded(primary, field))
        )
        disagree = [
            c for c in others
            if not values_agree(field, primary.value, c.value)
            and not _is_partial(c)
            and c.confidence >= 0.7
            and not block_authoritative
            and not _lang_superset(c)
            and (
                c.source in ("r3_text", "human")
                or c.source in ("pass_f", "pass_t", "reconcile", "full_vision", "vision_verify")
                or (c.source == "r2_vision" and not judge_agree)
                or (c.source == "rule" and ":table:" in c.note and c.confidence >= 0.85)
            )
        ]
        rules = [c for c in cands if c.source == "rule" and c.value and ":table:" in c.note]
        rule_conflict = (not composed_authoritative) and any(
            not values_agree(field, primary.value, r.value)
            and r.confidence >= 0.85
            and not _lang_superset(r)
            for r in rules
        )
        matrix = agreement_matrix(field, primary, [primary] + others)
        checks.update(
            quote_located=grounded,
            value_supported=support,
            source_agreement=bool(agree),
            rules_consistent=not rule_conflict,
            conflict=bool(disagree),
            evidence_count=len(_dedup([e for c in ([primary] + agree) for e in c.quotes])),
            agreement=matrix,
            layers=dict(matrix),
        )

        strong_absent = [c for c in cands if c.status == "not_found" and c.confidence >= 0.9]
        schedule_ok = any(
            c.source == "rule" and ":schedule:" in c.note and _grounded(c, field) for _, c in scored
        )
        if strong_absent and max(c.confidence for _, c in scored) < 0.75 and not schedule_ok:
            audit = keyword_audit(field, list(pages_by_no.values())) if cfg.keyword_audit_enabled else {}
            checks["keyword_audit"] = audit
            absent = max(strong_absent, key=lambda c: c.confidence)
            if audit.get("found"):
                return FieldResult(
                    field_id=field.id,
                    label=field.label,
                    group=field.group,
                    value=None,
                    status="needs_review",
                    confidence=0.3,
                    candidates=cands,
                    checks=checks,
                    note=audit_note(audit, field),
                )
            return FieldResult(
                field_id=field.id,
                label=field.label,
                group=field.group,
                value=None,
                status="not_found",
                confidence=round(absent.confidence, 3),
                candidates=cands,
                checks=checks,
                note="Only weak rule candidates were found; the model reports this attribute is absent.",
            )

        agreement_bonus = 0.07 if agree else 0.0
        conf = min(0.99, primary.confidence * 0.72 + (0.14 if grounded else 0) + (0.09 if support else 0) + agreement_bonus)
        if disagree or rule_conflict:
            conf = min(conf, 0.6)
        checks["model_confidences"] = {c.source: round(c.confidence, 3) for c in cands}
        if window_text_by_id:
            checks["out_of_window"] = bool(
                out_of_window_quotes([primary] + others, window_text_by_id)
            )
        v3_active = any(
            c.source in ("pass_f", "pass_t", "full_vision", "vision_verify") for c in cands
        )
        agree_layers: set[str] = set()
        if v3_active:
            agree_layers.add(_layer_of(primary))
            for c in agree:
                agree_layers.add(_layer_of(c))
        checks["independent_reads"] = len(agree_layers) if v3_active else 1
        reconciled = any(
            c.source == "reconcile" and c.status == "present" and c.value
            for c in ([primary] + agree)
        )
        green = grounded and support and conf >= 0.7 and not disagree and not rule_conflict
        # A grounded + supported deterministic R1 rule is itself a trustworthy
        # independent read; the v3 LLM passes are additive corroboration, not a
        # veto over it. Without this exemption a differently-phrased LLM read would
        # demote a correct composed value below the Phase 1 bar.
        authoritative_rule = primary.source == "rule" and grounded and support and (
            _is_composed(primary) or lang_priority or "licensed-language-priority" in primary.note
        )
        if green and v3_active and not authoritative_rule:
            if (reconciled or primary.source == "reconcile" or len(agree_layers) < 2
                    or checks["out_of_window"]):
                green = False
        elif green and checks["out_of_window"] and not authoritative_rule:
            green = False
        status = "present" if green else "needs_review"
        note = ""
        if not green:
            if not grounded:
                note = "Value found but the supporting quote could not be located on the page; verify manually."
            elif not support:
                note = "Quote located but it does not clearly contain the extracted value; verify manually."
            elif disagree or rule_conflict:
                note = "Sources disagree on this attribute; review the conflicting evidence."
            elif checks["out_of_window"]:
                note = "Quote was found only outside the window that produced it; capped for review."
            elif v3_active and (reconciled or primary.source == "reconcile"):
                note = "Resolved by reconciling conflicting quotes; review the supporting evidence."
            elif v3_active and len(agree_layers) < 2:
                note = "Only one reader states this value; review before accepting."
        final_value = _final_value(field, primary.value)
        evidence = _dedup([e for c in ([primary] + agree) for e in c.quotes])
        if not _is_composed(primary):
            evidence = _dedup(evidence + _fragment_evidence(final_value, aligner, evidence))
        return FieldResult(
            field_id=field.id,
            label=field.label,
            group=field.group,
            value=final_value,
            normalized_value=_value_norm(final_value),
            status=status,  # type: ignore[arg-type]
            confidence=round(conf, 3),
            evidence=evidence,
            candidates=cands,
            checks=checks,
            note=note,
        )

    not_found = [c for c in cands if c.status == "not_found"]
    unclear = [c for c in cands if c.status == "unclear"]
    errors = [c for c in cands if c.status == "error"]
    audit = keyword_audit(field, list(pages_by_no.values())) if cfg.keyword_audit_enabled else {}
    checks["keyword_audit"] = audit
    if not_found and not errors:
        conf = sum(c.confidence for c in not_found) / max(1, len(not_found))
        if audit.get("found"):
            return FieldResult(
                field_id=field.id,
                label=field.label,
                group=field.group,
                value=None,
                status="needs_review",
                confidence=0.3,
                candidates=cands,
                checks=checks,
                note=audit_note(audit, field),
            )
        return FieldResult(
            field_id=field.id,
            label=field.label,
            group=field.group,
            value=None,
            status="not_found",
            confidence=round(conf, 3),
            candidates=cands,
            checks=checks,
            note=field.not_found_note,
        )
    if errors and not unclear and not not_found:
        return FieldResult(
            field_id=field.id,
            label=field.label,
            group=field.group,
            value=None,
            status="error",
            confidence=0.0,
            candidates=cands,
            checks=checks,
            note="Extraction failed for this attribute; retry the document.",
        )
    return FieldResult(
        field_id=field.id,
        label=field.label,
        group=field.group,
        value=None,
        status="needs_review",
        confidence=0.3,
        candidates=cands,
        checks=checks,
        note="No reliable value found. The contract may be silent or use unusual wording.",
    )
