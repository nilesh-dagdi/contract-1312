from __future__ import annotations

import re
from typing import Any

from rapidfuzz import fuzz

from .align import Aligner, match_norm
from .config import get_settings
from .fields import FieldDef
from .models import Candidate, Evidence, FieldResult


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


def _final_value(field: FieldDef, value: str) -> str:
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
            r"(?:shall not|must not|not permitted|not allowed|prohibited|no right|restriction|condition|subject to|"
            r"no\s+(?:assignment|dubbing|sub)|without\s+prior\s+written\s+consent|must\s+confirm|delivery\s+is\s+staged)",
            v, re.I,
        ))
    if field.id == "holdback":
        return bool(re.search(
            r"(?:hold[- ]?back|black[- ]?out|moratorium|not applicable|\d+\s*(?:days?|months?|years?)|"
            r"time\s*bands?|competing|daypart)",
            v, re.I,
        ))
    if field.id == "permitted_languages":
        return bool(_languages(v)) or bool(re.search(r"language", v, re.I))
    if field.id == "kind_of_licensed_rights":
        return bool(re.search(r"(?:rights?|satellite|pay|cable|svod|avod|tvod|vod|ott|stream|broadcast|terrestrial|digital|internet|iptv|theatr|airborne|mobile|clip)", v, re.I))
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


def values_agree(field: FieldDef, a: str, b: str) -> bool:
    if not a or not b:
        return False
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


def _is_composed(c: Candidate) -> bool:
    return c.source == "rule" and c.note.startswith("rule:") and c.note.endswith("-composed")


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
                pages_by_no: dict[int, Any]) -> FieldResult:
    cfg = get_settings()
    cands = [c for c in cands if c.value or c.status in ("not_found", "unclear", "error")]
    realign(cands, aligner, pages_by_no)

    present = [c for c in cands if c.status == "present" and c.value and _shape_ok(field, c.value)]
    scored: list[tuple[float, Candidate]] = []
    for c in present:
        grounded = _grounded(c, field)
        support = value_supported(c.value, _best_haystack(c, pages_by_no)) or _composed_supported(c, field)
        bonus = {"rule": 0.10, "r3_text": 0.08, "r2_vision": 0.06, "judge": 0.05, "human": 0.2}.get(c.source, 0.0)
        if c.source == "rule" and "-block" in c.note and grounded:
            bonus += 0.25  # geometry-anchored label/value pair outranks a flat-excerpt read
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
    }

    if scored:
        _, primary = scored[0]
        composed = next(((s, c) for s, c in scored if _is_composed(c) and _grounded(c, field)), None)
        if composed is not None:
            primary = composed[1]
        lang_row = next(
            (c for _, c in scored
             if c.source == "rule" and "licensed-language-priority" in c.note and _grounded(c, field)),
            None,
        )
        if lang_row is not None:
            primary = lang_row
        composed_authoritative = _is_composed(primary) and _grounded(primary, field)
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
        checks.update(
            quote_located=grounded,
            value_supported=support,
            source_agreement=bool(agree),
            rules_consistent=not rule_conflict,
            conflict=bool(disagree),
            evidence_count=len(_dedup([e for c in ([primary] + agree) for e in c.quotes])),
        )

        strong_absent = [c for c in cands if c.status == "not_found" and c.confidence >= 0.9]
        schedule_ok = any(
            c.source == "rule" and ":schedule:" in c.note and _grounded(c, field) for _, c in scored
        )
        if strong_absent and max(c.confidence for _, c in scored) < 0.75 and not schedule_ok:
            absent = max(strong_absent, key=lambda c: c.confidence)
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
        green = grounded and support and conf >= 0.7 and not disagree and not rule_conflict
        status = "present" if green else "needs_review"
        note = ""
        if not grounded:
            note = "Value found but the supporting quote could not be located on the page; verify manually."
        elif not support:
            note = "Quote located but it does not clearly contain the extracted value; verify manually."
        elif disagree or rule_conflict:
            note = "Sources disagree on this attribute; review the conflicting evidence."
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
    if not_found and not errors:
        conf = sum(c.confidence for c in not_found) / max(1, len(not_found))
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
