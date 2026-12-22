from __future__ import annotations

import re
from typing import Iterable

from .fields import FIELD_BY_ID, FieldDef
from .ingest import norm, union
from .models import Candidate, Evidence, Page

MAX_VALUE = 1200
MAX_QUOTE = 500


def clean_value(v: str | None, label: str = "") -> str:
    if not v:
        return ""
    v = norm(v)
    if label:
        lv = norm(label).lower().rstrip(":")
        if v.lower().startswith(lv):
            v = v[len(label):].lstrip(" :-")
    v = v.replace("\u2610", " ").replace("\u2611", " ").replace("\u2612", " ")
    v = v.strip(" :-;,.")
    v = re.sub(r"\s+", " ", v)
    if len(v) > MAX_VALUE:
        v = v[: MAX_VALUE - 1].rstrip() + "…"
    return v


def clean_quote(q: str) -> str:
    q = norm(q)
    if len(q) > MAX_QUOTE:
        q = q[: MAX_QUOTE - 1].rstrip() + "…"
    return q


_CLAUSE_NO = re.compile(r"^\d+(?:\.\d+)*[.)]?\s*$")
_ZERO = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def _sentences(page: Page) -> list[str]:
    """Sentences that survive line wrapping: a clause split across lines is rejoined."""
    lines = [_ZERO.sub("", ln).strip() for ln in page.text.splitlines()]
    lines = [ln for ln in lines if ln]
    merged: list[str] = []
    for ln in lines:
        if _CLAUSE_NO.match(ln):
            merged.append("\u00a7" + ln)
            continue
        cont = (
            merged
            and not merged[-1].startswith("\u00a7")
            and not re.search(r"[.;:]$", merged[-1])
            and len(merged[-1]) > 25
        )
        if cont:
            merged[-1] = merged[-1] + " " + ln
        else:
            merged.append(ln)
    text = "\n".join(merged)
    parts = re.split(r"\u00a7|(?<=[.;])\s+(?=[A-Z(])", text)
    out = []
    for p in parts:
        p = _ZERO.sub("", p).strip()
        p = re.sub(r"^\d+(?:\.\d+)*[.)]?\s*\n?", "", p).strip()
        if len(p) > 12:
            out.append(p)
    return out


def _page_candidates(pages: list[Page], pattern: re.Pattern, field: FieldDef, confidence: float,
                     value_group: int = 1, max_hits: int = 3, label: str = "",
                     require_group: bool = True) -> list[Candidate]:
    out: list[Candidate] = []
    for page in pages:
        for s in _sentences(page):
            for m in pattern.finditer(s):
                raw = m.group(value_group) if value_group and m.lastindex and m.lastindex >= value_group else m.group(0)
                val = clean_value(raw, label)
                if require_group and (not raw or len(val) < 2):
                    continue
                if len(val) < 2:
                    continue
                quote = clean_quote(s)
                out.append(
                    Candidate(
                        source="rule",
                        value=val,
                        quotes=[Evidence(page=page.number, quote=quote, method="rule")],
                        confidence=confidence,
                        status="present",
                        note=f"rule:{field.id}",
                    )
                )
                if len(out) >= max_hits:
                    return out
    return out


def _label_pairs(page: Page) -> Iterable[tuple[str, str, str, Evidence]]:
    for table in page.tables:
        rows: dict[int, list] = {}
        for cell in table.cells:
            rows.setdefault(cell.row, []).append(cell)
        for ri, cells in rows.items():
            cells.sort(key=lambda c: c.col)
            if len(cells) < 2:
                continue
            li = 0
            if re.fullmatch(r"\d{1,3}[.)]?", cells[0].text.strip()):
                li = 1
            if li + 1 >= len(cells):
                continue
            a, b = cells[li], cells[li + 1]
            if not a.text or not b.text:
                continue
            if len(a.text) > 90 or a.text == b.text:
                continue
            if len(b.text) > 900:
                continue
            bbox = union([a.bbox, b.bbox])
            ev = Evidence(
                page=page.number,
                bbox=bbox,
                quote=clean_quote(f"{a.text} | {b.text}"),
                method="table",
                score=1.0,
                unit_ids=[f"{table.id}r{ri + 1}"],
            )
            yield a.text, b.text, f"{a.text} | {b.text}", ev


def _table_candidates(pages: list[Page], label_re: re.Pattern, field: FieldDef, confidence: float,
                      max_hits: int = 3, value_join: str | None = None) -> list[Candidate]:
    out: list[Candidate] = []
    for page in pages:
        for label, value, row_text, ev in _label_pairs(page):
            label_key = label.strip().rstrip(" .:")
            if not label_re.search(label_key):
                continue
            val = clean_value(value, label_key)
            if len(val) < 1:
                continue
            if value_join and out:
                if val.lower() not in out[-1].value.lower():
                    out[-1].value = clean_value(out[-1].value + value_join + val)
                    out[-1].quotes[0].quote = clean_quote(out[-1].quotes[0].quote + value_join + row_text)
                    if out[-1].quotes[0].bbox and ev.bbox:
                        out[-1].quotes[0].bbox = union([out[-1].quotes[0].bbox, ev.bbox])
                continue
            out.append(
                Candidate(
                    source="rule",
                    value=val,
                    quotes=[ev],
                    confidence=confidence,
                    status="present",
                    note=f"rule:table:{field.id}:{label[:60]}",
                )
            )
            if len(out) >= max_hits:
                return out
    return out


def _combine(cands: list[Candidate], max_hits: int = 4) -> list[Candidate]:
    seen: set[str] = set()
    out: list[Candidate] = []
    for c in sorted(cands, key=lambda x: -x.confidence):
        key = re.sub(r"\W+", " ", c.value.lower()).strip()[:160]
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(c)
        if len(out) >= max_hits:
            break
    return out


TERM_LABEL = re.compile(
    r"^(?:licen[cs]e\s+)?term(?:\s+and\s+licen[cs]ed\s+runs)?$|^term of (?:the )?(?:agreement|licen[cs]e)$|^duration$",
    re.I,
)
TERM_RE = re.compile(
    r"(?:term of (?:this|the) agreement|term of (?:this|the) licence|licen[cs]e term|agreement shall (?:be|remain|subsist)|period of (?:this|the) agreement)"
    r"[^.]{0,180}?(\d+(?:\.\d+)?\s*(?:years?|months?|weeks?))",
    re.I | re.S,
)
TERM_PERIOD_RE = re.compile(r"(?:for (?:a )?period of|for a term of|for)\s+(\d+(?:\.\d+)?\s*\(?[^)]{0,40}\)?\s*(?:years?|months?|weeks?))", re.I)
DATE_RE = re.compile(r"\b(\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)[,\s]+\d{4})\b", re.I)

TERRITORY_LABEL = re.compile(r"^(territor(?:y|ies)|licensed territor(?:y|ies)|territory of licen[cs]e|territor(?:y|ies) of licen[cs]e)\.?$", re.I)
EXCL_TERR_LABEL = re.compile(r"(excluded territor|territor(?:y|ies) exclud|excluded territor(?:y|ies))", re.I)
LANG_LABEL = re.compile(r"^(licen[cs]ed languages?(?:\s*\(s\))?|permitted languages?|languages?(?:\s*\(s\))?|original language(?: of (?:the )?content)?|dubbing language|language of dubbing(?: rights)?(?: \(if applicable\))?|sub-?titl(?:e|ing) language|language of sub-?titl(?:e|ing))$", re.I)
FEE_LABEL = re.compile(r"^(licen[cs]e fee(?: and payment(?: terms?)?)?|fee|consideration|total consideration|amount|payment(?: terms?| schedule)?|tranches?|install?ments?|remuneration)$", re.I)
DUB_LABEL = re.compile(r"^(?:language of )?dubb?ing(?: rights?| language)?(?: \(if applicable\))?$", re.I)
SUB_LABEL = re.compile(r"^(?:languages? of )?sub-?titl(?:e|ing)?(?: rights?| language)?(?: \(if applicable\))?$", re.I)
EXCL_LABEL = re.compile(r"^(?:non[- ]?)?exclusiv(?:e|ity)(?:\/non[- ]?exclusive)?$", re.I)
HOLD_LABEL = re.compile(r"hold[- ]?back|black[- ]?out|moratorium", re.I)
EXCL_RIGHTS_LABEL = re.compile(r"^excluded rights?$|^rights? excluded$", re.I)
RESTR_LABEL = re.compile(r"^(?:specific )?restrictions?$|^prohibitions?$", re.I)
KIND_LABEL = re.compile(r"^(?:kind of )?(?:licen[cs]ed )?rights(?: and its definition| granted)?$|^nature of rights$|^rights granted$", re.I)
SUB_LICENSEE_LABEL = re.compile(r"^(?:name of (?:the )?)?sub-?licen[cs]ee(?: name)?$|^sub-?distributor(?: name)?$", re.I)
YT_LABEL = re.compile(r"^(?:youtube(?: channels?)?|yt channels?|channel name|youtube channel name)$", re.I)


def _label_value_blocks(page: Page, label_re: re.Pattern) -> list[tuple[str, str, BBox, list[Unit]]]:
    """Pair left-column labels with right-column value blocks by vertical proximity.

    Principal-terms tables often put the label in a left column and the value in a
    right column, and the value line can sit slightly above its label. Pairing by
    reading order therefore mismatches rows; pairing by geometry does not.
    """
    lines = sorted(page.units, key=lambda u: (round(u.bbox[1], 3), round(u.bbox[0], 3)))
    labels = [u for u in lines if label_re.search(u.text.strip())]
    if not labels:
        return []
    label_x1 = max(u.bbox[2] for u in labels)
    right = [u for u in lines if u.bbox[0] > label_x1 - 0.02]
    if not right:
        return []
    heights = [u.bbox[3] - u.bbox[1] for u in right if u.bbox[3] > u.bbox[1]]
    line_h = sorted(heights)[len(heights) // 2] if heights else 0.013
    gap_max = max(0.004, 0.5 * line_h)
    blocks: list[list[Unit]] = []
    for u in right:
        if blocks and u.bbox[1] - blocks[-1][-1].bbox[3] <= gap_max:
            blocks[-1].append(u)
        else:
            blocks.append([u])
    out: list[tuple[str, str, BBox, list[Unit]]] = []
    for lab in labels:
        lc = (lab.bbox[1] + lab.bbox[3]) / 2
        best = None
        best_d = 1e9
        for blk in blocks:
            top = min(u.bbox[1] for u in blk)
            bot = max(u.bbox[3] for u in blk)
            d = abs((top + bot) / 2 - lc)
            if d < best_d:
                best_d = d
                best = blk
        if best is None:
            continue
        text = clean_value(" ".join(u.text for u in best))
        if len(text) < 2:
            continue
        out.append((lab.text.strip(), text, union([u.bbox for u in best]), best))
    return out


def _schedule_candidates(pages: list[Page], field: FieldDef, headers: list[re.Pattern],
                         value_ok, confidence: float) -> list[Candidate]:
    out: list[Candidate] = []
    for page in pages:
        for table in page.tables:
            if len(table.rows) < 2:
                continue
            cell_by = {(c.row, c.col): c for c in table.cells}
            for hr in range(min(2, len(table.rows))):
                hrow = table.rows[hr]
                found = False
                for hpat in headers:
                    for ci, header in enumerate(hrow):
                        if not header or not hpat.search(header):
                            continue
                        rows_hit: list[tuple[int, str, str]] = []
                        seen_vals: set[str] = set()
                        for ri in range(hr + 1, len(table.rows)):
                            row = table.rows[ri]
                            if ci >= len(row):
                                continue
                            val = clean_value(row[ci])
                            if not val or not value_ok(val):
                                continue
                            key = val.lower()
                            if key in seen_vals:
                                continue
                            seen_vals.add(key)
                            row_text = " | ".join(x for x in row if x)
                            rows_hit.append((ri, val, row_text))
                        if not rows_hit:
                            continue
                        value = clean_value("; ".join(v for _, v, _ in rows_hit[:6])[:590])
                        hc = cell_by.get((hr, ci))
                        evs: list[Evidence] = []
                        for ri, val, row_text in rows_hit[:5]:
                            vc = cell_by.get((ri, ci))
                            bbox = union([hc.bbox, vc.bbox]) if hc and vc else (hc.bbox if hc else None)
                            evs.append(Evidence(page=page.number, bbox=bbox, quote=clean_quote(row_text), method="table"))
                        out.append(Candidate(
                            source="rule", value=value, confidence=confidence, quotes=evs,
                            status="present", note=f"rule:schedule:{field.id}:{header[:60]}",
                        ))
                        found = True
                        break
                    if found:
                        break
                if found:
                    break
    return out


TERM_BLOCK_LABEL = re.compile(
    r"^(?:licen[cs]e\s+period|licen[cs]e\s+term|term\s+of\s+(?:the\s+)?(?:agreement|licen[cs]e)|term|duration)" 
    r"(?:\s+and\s+licen[cs]ed\s+runs)?\.?$",
    re.I,
)


FEE_BLOCK_LABEL = re.compile(
    r"^(?:licen[cs]e\s*fees?(?:\s*/\s*royalty)?|royalty|payment\s+terms?|payment\s+and\s+delivery\s+terms?|"
    r"payment\s+schedule|fee|consideration|total\s+consideration|amount|remuneration)\.?$",
    re.I,
)

_BULLET = re.compile(r"^[\u2022\u25cf\u25cb\u25aa\u2023\-\u2013]?\s*(?:\d{1,2}[.)])?\s*$")
_ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def _is_bullet(text: str) -> bool:
    return bool(_BULLET.match(_ZERO_WIDTH.sub("", text).strip()))


def _label_block(pages: list[Page], label_re: re.Pattern, note: str,
                 confidence: float = 0.8, min_lines: int = 2) -> list[Candidate]:
    """Capture a whole labelled block: a left label column and a multi-line right value."""
    out: list[Candidate] = []
    for page in pages:
        lines = sorted(page.units, key=lambda u: (round(u.bbox[1], 3), round(u.bbox[0], 3)))
        for u in lines:
            if not label_re.search(u.text.strip()):
                continue
            label_x0, label_x1 = u.bbox[0], u.bbox[2]
            next_y = None
            for v in lines:
                if v is u:
                    continue
                if v.bbox[1] > u.bbox[1] + 0.005 and v.bbox[0] <= label_x0 + 0.05:
                    next_y = v.bbox[1]
                    break
            line_h = max(0.008, u.bbox[3] - u.bbox[1])
            stop_y = (next_y - line_h) if next_y is not None else None
            block = [
                v for v in lines
                if v is not u
                and v.bbox[0] > label_x1 - 0.02
                and v.bbox[1] >= u.bbox[1] - 0.02
                and (stop_y is None or v.bbox[1] < stop_y)
                and not _is_bullet(v.text)
            ]
            if len(block) < min_lines:
                continue
            text = clean_value(" ".join(v.text for v in block))
            if len(text) < 20:
                continue
            bbox = union([v.bbox for v in block])
            out.append(Candidate(
                source="rule",
                value=text,
                quotes=[Evidence(page=page.number, bbox=bbox, quote=clean_quote(text), method="rule")],
                confidence=confidence,
                status="present",
                note=note,
            ))
    return out


def _term_block(pages: list[Page]) -> list[Candidate]:
    """Capture the whole labelled term block, not only its first line.

    The principal-terms table is often laid out as a label on the left and a
    multi-line value on the right. Line-only extraction keeps the headline and
    drops the qualifying clauses that follow it.
    """
    out: list[Candidate] = []
    for page in pages:
        lines = sorted(page.units, key=lambda u: (round(u.bbox[1], 3), round(u.bbox[0], 3)))
        for i, u in enumerate(lines):
            if not TERM_BLOCK_LABEL.search(u.text.strip()):
                continue
            label_x0, label_x1 = u.bbox[0], u.bbox[2]
            next_y = None
            for v in lines:
                if v is u:
                    continue
                if v.bbox[1] > u.bbox[1] + 0.005 and v.bbox[0] <= label_x0 + 0.05:
                    next_y = v.bbox[1]
                    break
            block = [
                v for v in lines
                if v is not u
                and v.bbox[0] > label_x1 - 0.02
                and v.bbox[1] >= u.bbox[1] - 0.02
                and (next_y is None or v.bbox[1] < next_y)
            ]
            if len(block) < 2:
                continue
            text = clean_value(" ".join(v.text for v in block))
            if len(text) < 20:
                continue
            bbox = union([v.bbox for v in block])
            out.append(Candidate(
                source="rule",
                value=text,
                quotes=[Evidence(page=page.number, bbox=bbox, quote=clean_quote(text), method="rule")],
                confidence=0.8,
                status="present",
                note="rule:term-block",
            ))
    return out


AMOUNT_BLOCK_LABEL = re.compile(
    r"^(?:licen[cs]e\s*fees?(?:\s*/\s*royalty)?|royalty|fee|consideration|"
    r"total\s+consideration|amount|remuneration)\.?$",
    re.I,
)
PAYMENT_BLOCK_LABEL = re.compile(
    r"^(?:payment\s+terms?|payment\s+and\s+delivery\s+terms?|payment\s+schedule|"
    r"payment\s+and\s+delivery)\b",
    re.I,
)


def _fee_block(pages: list[Page]) -> list[Candidate]:
    """Capture the fee amount and the full payment-tranche schedule."""
    amounts = _label_block(pages, AMOUNT_BLOCK_LABEL, "rule:fee-amount", confidence=0.82, min_lines=1)
    payments = _label_block(pages, PAYMENT_BLOCK_LABEL, "rule:fee-payment", confidence=0.82, min_lines=1)
    out: list[Candidate] = []
    for a in amounts:
        for p in payments:
            if a.quotes[0].page != p.quotes[0].page:
                continue
            value = clean_value(f"{a.value} | {p.value}")
            bbox = union([a.quotes[0].bbox, p.quotes[0].bbox]) if a.quotes[0].bbox and p.quotes[0].bbox else a.quotes[0].bbox
            out.append(Candidate(
                source="rule",
                value=value,
                quotes=[Evidence(page=a.quotes[0].page, bbox=bbox, quote=clean_quote(value), method="rule")],
                confidence=0.82,
                status="present",
                note="rule:fee-block",
            ))
    if out:
        return out
    return amounts + payments


def _term(pages: list[Page]) -> list[Candidate]:
    field = FIELD_BY_ID["term"]
    cands: list[Candidate] = []
    cands += _term_block(pages)
    cands += _table_candidates(pages, TERM_LABEL, field, 0.85)
    term_headers = [
        re.compile(r"licen[cs]e\s*period|term\s+of\s+(?:the\s+)?(?:agreement|licen[cs]e)|^term$", re.I),
        re.compile(r"^duration$|period", re.I),
    ]
    cands += _schedule_candidates(
        pages, field, term_headers,
        lambda v: bool(re.search(r"(?:\d+\s*(?:years?|months?|weeks?|days?)|perpetuit|\b20\d{2}\b|"
                                 r"\b\d{1,2}\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s*\d{4})", v, re.I))
        and not bool(re.search(r"\bx\s*\d+\s*mins?\b", v, re.I)),
        0.62,
    )
    for pat, conf in ((TERM_RE, 0.82), (TERM_PERIOD_RE, 0.72)):
        cands += _page_candidates(pages, pat, FIELD_BY_ID["term"], conf, value_group=1, max_hits=2)
    for page in pages:
        for s in _sentences(page):
            if not re.search(r"(term|period|commence|start date|end date|expir)", s, re.I):
                continue
            dates = DATE_RE.findall(s)
            if len(dates) >= 1 and re.search(r"\b(term|period|commence|expiry|expire|end)\b", s, re.I):
                cands.append(Candidate(source="rule", value=clean_value(s), confidence=0.55,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                       status="present", note="rule:term-dates"))
                break
    return _combine(cands)


def _territory(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, TERRITORY_LABEL, FIELD_BY_ID["territory"], 0.9)
    line_re = re.compile(r"^\s*(?:licensed\s+)?territor(?:y|ies)\.?\s*[:|\-]?\s*(.{2,160})\s*$", re.I)
    for page in pages:
        for line in page.text.splitlines():
            m = line_re.match(line)
            if not m:
                continue
            val = clean_value(m.group(1), "Territory")
            if len(val) < 2 or re.match(r"^(?:which|shall|is|are|means|intimated|prior|for|of|in|to|and|or|with|where)\b", val, re.I):
                continue
            cands.append(Candidate(source="rule", value=val, confidence=0.86,
                                   quotes=[Evidence(page=page.number, quote=clean_quote(line), method="rule")],
                                   status="present", note="rule:territory-line"))
    pats = [
        (re.compile(r"territor(?:y|ies)[^.]{0,60}?(?:shall be|means|is defined as|is restricted to|is limited to|comprises?)\s*([^.;]{2,160})", re.I), 0.78),
        (re.compile(r"(?:within|in) the territor(?:y|ies) of\s+([^.;]{2,140})", re.I), 0.7),
    ]
    for pat, conf in pats:
        cands += _page_candidates(pages, pat, FIELD_BY_ID["territory"], conf, value_group=1, max_hits=3)
    bad = re.compile(r"^(?:which|shall|is|are|means|intimated|prior|for|of|in|to|and|or|with|where)\b", re.I)
    return _combine([c for c in cands if not bad.match(c.value)])


def _excluded_territory(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, EXCL_TERR_LABEL, FIELD_BY_ID["excluded_territory"], 0.88)
    pats = [
        (re.compile(r"(?:excluding|excluded?|except(?:ing)?|carve[sd]? out)[^.]{0,40}(?:territor(?:y|ies))[^.]{0,20}(?:of|in)?\s*([^.;]{2,140})", re.I), 0.7),
        (re.compile(r"territor(?:y|ies)\s+(?:expressly\s+)?excluded[^.]{0,20}(?:is|are|include[s]?)?\s*([^.;]{2,140})", re.I), 0.72),
    ]
    for pat, conf in pats:
        cands += _page_candidates(pages, pat, FIELD_BY_ID["excluded_territory"], conf, value_group=1, max_hits=2)
    return _combine(cands)


def _languages(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, LANG_LABEL, FIELD_BY_ID["permitted_languages"], 0.88, max_hits=5)
    lang_words = r"(Hindi|English|Tamil|Telugu|Malayalam|Kannada|Marathi|Bengali|Gujarati|Punjabi|Odia|Oriya|Urdu|Assamese|Bhojpuri|Devanagari|Arabic|Spanish|French|Mandarin)"
    pats = [
        (re.compile(rf"(?:dubb(?:ed|ing)|sub-?titl(?:ed|ing)|broadcast|exploit)[^.]{{0,80}}?\bin\s+(?:the\s+)?({lang_words}(?:\s*(?:,|and|&)\s*{lang_words})*)", re.I), 0.7),
        (re.compile(rf"(?:language(?:s)?(?: of the (?:content|programme|program))?|licen[cs]ed languages?)(?:\s*(?:shall be|is|are|:))\s*({lang_words}(?:\s*(?:,|and|&)\s*{lang_words})*)", re.I), 0.72),
    ]
    for pat, conf in pats:
        cands += _page_candidates(pages, pat, FIELD_BY_ID["permitted_languages"], conf, value_group=1, max_hits=3)
    for c in cands:
        note = c.note.lower()
        if "licensed language" in note or "permitted language" in note:
            c.confidence = min(0.95, c.confidence + 0.08)
        elif "original language" in note:
            c.confidence = max(0.4, c.confidence - 0.2)
    return _combine(cands, max_hits=5)


def _fees(pages: list[Page]) -> list[Candidate]:
    field = FIELD_BY_ID["license_fees_payment_tranches"]
    cands: list[Candidate] = []
    cands += _fee_block(pages)
    cands += _table_candidates(pages, FEE_LABEL, field, 0.86, max_hits=6)
    fee_headers = [re.compile(r"licen[cs]e\s*fee|\bfee\b|consideration|amount", re.I)]
    cands += _schedule_candidates(
        pages, field, fee_headers,
        lambda v: bool(re.search(r"(?:Rs\.?|INR|USD|SGD|EUR|GBP|\u20b9|\$)\s*[\d,]+|\d[\d,]{3,}", v, re.I)),
        0.62,
    )
    money = re.compile(
        r"((?:Rs\.?|INR|₹)\s*[\d,]+(?:\.\d+)?(?:\s*(?:lakhs?|lacs?|crores?|cr))?(?:\s*\([^)]{0,40}\))?)",
        re.I,
    )
    for page in pages:
        for s in _sentences(page):
            if "|" in s or len(s) > 700:
                continue
            if not re.search(r"(licen[cs]e\s*fee|fee\s+(?:payable|amount)|total\s+(?:fee|consideration)|"
                             r"consideration|remuneration|payment\s+terms)", s, re.I):
                continue
            if re.search(r"(?:legal|audit|indemnity|damages|interest|shortfall|penalty|costs? and expenses|default)", s, re.I):
                continue
            m = money.search(s)
            if not m or m.start() > 220:
                continue
            cands.append(Candidate(source="rule", value=clean_value(s), confidence=0.7,
                                   quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                   status="present", note="rule:fee-sentence"))
    tranche = re.compile(r"((?:tranche|install?ment|payment)[^.]{0,200}?\d{1,3}(?:\.\d+)?\s*%)", re.I)
    for page in pages:
        for s in _sentences(page):
            m = tranche.search(s)
            if m:
                cands.append(Candidate(source="rule", value=clean_value(m.group(1)), confidence=0.55,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                       status="present", note="rule:tranche"))
    money_check = re.compile(r"(?:Rs\.?|INR|\u20b9)\s*[\d,]+|(?:lakhs?|lacs?|crores?|cr)\b", re.I)
    for c in cands:
        if money_check.search(c.value):
            c.confidence = min(0.95, c.confidence + 0.08)
        if re.search(r"\d{1,3}(?:\.\d+)?\s*%", c.value):
            c.confidence = min(0.95, c.confidence + 0.04)
    return _combine(cands, max_hits=6)


def _dubbing(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, DUB_LABEL, FIELD_BY_ID["dubbing_rights"], 0.85)
    for page in pages:
        for label, value, bbox, units in _label_value_blocks(page, DUB_LABEL):
            quotes = [Evidence(page=page.number, bbox=u.bbox, quote=clean_quote(u.text), method="rule") for u in units]
            quotes.append(Evidence(page=page.number, bbox=bbox, quote=clean_quote(value), method="rule"))
            cands.append(Candidate(source="rule", value=value, confidence=0.86,
                                   quotes=quotes,
                                   status="present", note="rule:dubbing-block"))
    for page in pages:
        lines = [x.strip() for x in page.text.splitlines()]
        for i, line in enumerate(lines):
            if not re.fullmatch(r"dubbing rights?", line, re.I):
                continue
            choices = []
            for j in (i - 1, i + 1):
                if not (0 <= j < len(lines)):
                    continue
                val = clean_value(lines[j])
                if 2 <= len(val) <= 90 and not re.search(r"\b(?:rights?|language)\s*$", val, re.I):
                    choices.append(val)
            if choices:
                val = next((v for v in choices if re.search(r"not allowed|not permitted|prohibited|no right|dub", v, re.I)), choices[0])
                cands.append(Candidate(source="rule", value=val, confidence=0.84,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(line), method="rule")],
                                       status="present", note="rule:dubbing-adjacent"))
    pat = re.compile(r"([^.]{0,120}\bdubb?(?:ed|ing)?\b[^.]{0,240})", re.I)
    for page in pages:
        for s in _sentences(page):
            m = pat.search(s)
            if not m:
                continue
            if re.search(r"(no|not|without|prohibit|restrict)", m.group(1), re.I) or re.search(
                r"(right|permit|allow|entitle|may|shall)", m.group(1), re.I
            ):
                cands.append(Candidate(source="rule", value=clean_value(m.group(1)), confidence=0.62,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                       status="present", note="rule:dubbing"))
    return _combine(cands)


def _subtitling(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, SUB_LABEL, FIELD_BY_ID["subtitling_rights"], 0.85)
    for page in pages:
        for label, value, bbox, units in _label_value_blocks(page, SUB_LABEL):
            quotes = [Evidence(page=page.number, bbox=u.bbox, quote=clean_quote(u.text), method="rule") for u in units]
            quotes.append(Evidence(page=page.number, bbox=bbox, quote=clean_quote(value), method="rule"))
            cands.append(Candidate(source="rule", value=value, confidence=0.86,
                                   quotes=quotes,
                                   status="present", note="rule:subtitling-block"))
    for page in pages:
        lines = [x.strip() for x in page.text.splitlines()]
        for i, line in enumerate(lines):
            if not re.fullmatch(r"subtitling rights?", line, re.I):
                continue
            choices = []
            for j in (i - 1, i + 1):
                if not (0 <= j < len(lines)):
                    continue
                val = clean_value(lines[j])
                if 2 <= len(val) <= 120 and not re.search(r"\b(?:rights?|language)\s*$", val, re.I):
                    choices.append(val)
            if choices:
                val = next((v for v in choices if re.search(r"sub-?titl|english|hindi|tamil|telugu|malayalam|arabic|language", v, re.I)), choices[0])
                cands.append(Candidate(source="rule", value=val, confidence=0.84,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(line), method="rule")],
                                       status="present", note="rule:subtitling-adjacent"))
    pat = re.compile(r"([^.]{0,120}sub-?titl(?:e|ed|ing|es)?\b[^.]{0,240})", re.I)
    for page in pages:
        for s in _sentences(page):
            m = pat.search(s)
            if not m:
                continue
            if re.search(r"(no|not|without|prohibit|restrict)", m.group(1), re.I) or re.search(
                r"(right|permit|allow|entitle|may|shall)", m.group(1), re.I
            ):
                cands.append(Candidate(source="rule", value=clean_value(m.group(1)), confidence=0.62,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                       status="present", note="rule:subtitling"))
    return _combine(cands)


def _exclusivity(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, EXCL_LABEL, FIELD_BY_ID["exclusivity"], 0.9)
    for page in pages:
        for s in _sentences(page):
            m = re.search(r"\b(non[- ]exclusive|exclusive)\b", s, re.I)
            if not m:
                continue
            if not re.search(r"(right|licen[cs]e|grant|exploit|broadcast|territor)", s, re.I):
                continue
            val = "Non-exclusive" if m.group(1).lower().startswith("non") else "Exclusive"
            if re.search(r"non[- ]exclusive", s, re.I):
                val = "Non-exclusive"
            cands.append(Candidate(source="rule", value=clean_value(val), confidence=0.78,
                                   quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                   status="present", note="rule:exclusivity"))
    for c in cands:
        if re.search(r"non[- ]+exclusive", c.value, re.I):
            c.value = "Non-exclusive"
        elif re.search(r"\bexclusive\b", c.value, re.I):
            c.value = "Exclusive"
    return _combine(cands)


def _holdback(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, HOLD_LABEL, FIELD_BY_ID["holdback"], 0.85)
    pats = [
        re.compile(r"([^.]{0,120}hold[- ]?back[^.]{0,260})", re.I),
        re.compile(r"([^.]{0,80}(?:shall not|not permitted to)\s+(?:exploit|broadcast|telecast|stream|release)[^.]{0,200}(?:for|until|during)[^.]{0,120})", re.I),
    ]
    for pat in pats:
        for page in pages:
            for s in _sentences(page):
                m = pat.search(s)
                if m:
                    cands.append(Candidate(source="rule", value=clean_value(m.group(1)), confidence=0.6,
                                           quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                           status="present", note="rule:holdback"))
    return _combine(cands)


def _excl_item(pages: list[Page], pat: re.Pattern, label: str) -> tuple[str, Evidence | None]:
    for page in pages:
        for s in _sentences(page):
            m = pat.search(s)
            if not m:
                continue
            text = clean_value(m.group(1) if m.lastindex else m.group(0))
            if len(text) < 8:
                continue
            return text, Evidence(page=page.number, quote=clean_quote(s), method="rule")
    return "", None


def _excluded_rights_block(pages: list[Page]) -> list[Candidate]:
    """Compose the reservation clause plus the specific carve-outs it names."""
    umbrella, umbrella_ev = _excl_item(
        pages,
        re.compile(r"(?:the\s+)?rights\s+not\s+expressly\s+granted[^.]{0,200}?(?:reserved|retained)[^.]{0,80}", re.I),
        "umbrella",
    )
    items: list[tuple[str, Evidence]] = []
    checks = [
        (re.compile(r"(?:retain|reserve)s?\s+(?:all\s+)?(?:telecast|broadcast)[^.]{0,200}", re.I),
         "Licensor's retained telecast/platform rights on its own/affiliate/group channels"),
        (re.compile(r"(?:shall|will|do|does)\s+not\s+include[^.]{0,160}(?:exhibition|outside)[^.]{0,120}", re.I),
         "public or commercial exhibition outside aircraft"),
        (re.compile(r"(?:not\s+be\s+permitted|shall\s+not|may\s+not)[^.]{0,120}(?:standalone|stand-alone)[^.]{0,80}", re.I),
         "standalone use of themes and background scores"),
        (re.compile(r"[^.]{0,80}further\s+sub-?licen[cs]e[^.]{0,80}", re.I),
         "no further sub-licensing rights granted by sub-licensees"),
    ]
    for pat, phrase in checks:
        text, ev = _excl_item(pages, pat, phrase)
        if ev is not None:
            items.append((phrase, ev))
    if not umbrella_ev and not items:
        return []
    parts = []
    if umbrella:
        parts.append(umbrella.rstrip("."))
    if items:
        joined = "; ".join(p for p, _ in items[:-1])
        tail = items[-1][0]
        clause = f"including: {joined}{'; and ' if joined else ''}{tail}" if len(items) > 1 else f"including: {tail}"
        parts.append(clause)
    value = clean_value(", ".join(parts))
    quotes = [ev for _, ev in items]
    if umbrella_ev is not None:
        quotes.insert(0, umbrella_ev)
    return [Candidate(source="rule", value=value, confidence=0.86, quotes=quotes,
                      status="present", note="rule:excluded-rights-block")]


def _excluded_rights(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, EXCL_RIGHTS_LABEL, FIELD_BY_ID["excluded_rights"], 0.86)
    cands += _excluded_rights_block(pages)
    pats = [
        re.compile(r"([^.]{0,80}excluded rights?[^.]{0,300})", re.I),
        re.compile(r"([^.]{0,80}(?:does not|shall not)\s+(?:include|grant|convey)[^.]{0,240})", re.I),
        re.compile(r"([^.]{0,80}(?:rights? (?:are )?(?:expressly )?(?:excluded|reserved))[^.]{0,260})", re.I),
    ]
    for pat in pats:
        for page in pages:
            for s in _sentences(page):
                m = pat.search(s)
                if m:
                    cands.append(Candidate(source="rule", value=clean_value(m.group(1)), confidence=0.6,
                                           quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                           status="present", note="rule:excluded-rights"))
    return _combine(cands)


def _restrictions(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, RESTR_LABEL, FIELD_BY_ID["specific_restrictions"], 0.8)
    pat = re.compile(r"([^.]{0,80}(?:shall not|must not|not permitted|prohibited|no right to|restriction)[^.]{0,260})", re.I)
    seen: set[str] = set()
    hits: list[Candidate] = []
    for page in pages:
        for s in _sentences(page):
            m = pat.search(s)
            if not m:
                continue
            val = clean_value(m.group(1))
            if val[:1].islower() or len(val) < 25:
                continue
            key = re.sub(r"\W+", " ", val.lower())[:80]
            if key in seen:
                continue
            seen.add(key)
            if re.search(r"\bshall not (?:be required|be unreasonably|be liable|constitute|be deemed|be obligated|be construed)\b", val, re.I):
                continue
            strong = bool(re.search(r"(?:shall not|must not)\b[^.]{0,120}\b(?:assign|transfer|sub-?licen|sublicens|dub|translate|subtitle)", val, re.I))
            hits.append(Candidate(source="rule", value=val, confidence=0.78 if strong else 0.5,
                                  quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                  status="present", note="rule:restrictions"))
            if len(hits) >= 5:
                break
        if len(hits) >= 5:
            break
    return _combine(cands + hits, max_hits=5)


def _kind_gloss(pages: list[Page], kind: str) -> tuple[str, Evidence | None]:
    """Short gloss for a rights type from its definition clause, with its source."""
    if not kind:
        return "", None
    pat = re.compile(rf"{re.escape(kind)}\s*[:\-]?\s*[\"']?{re.escape(kind)}[\"']?\s+(?:shall\s+mean|means|is\s+defined\s+as)\s+(.{{10,400}})", re.I)
    for page in pages:
        for s in _sentences(page):
            m = pat.search(s)
            if not m:
                continue
            body = m.group(1)
            body = re.split(r"\.\s", body)[0]
            body = re.sub(r"^the\s+", "", body.strip(), flags=re.I)
            body = re.sub(r"\s+", " ", body).strip(" .,;")
            if body:
                if len(body) > 110:
                    body = body[:110].rsplit(" ", 1)[0].rstrip(",;")
                return body, Evidence(page=page.number, quote=clean_quote(s), method="rule")
    return "", None


def _kind_count(pages: list[Page]) -> tuple[str, Evidence | None]:
    for page in pages:
        for s in _sentences(page):
            m = re.search(r"\b(\d{1,3})\s+(?:movies?|films?|titles?)\b", s, re.I)
            if m:
                return f"{m.group(1)} movies", Evidence(page=page.number, quote=clean_quote(s), method="rule")
    return "", None


def _sublicensing_yes(pages: list[Page]) -> tuple[str, Evidence | None]:
    for page in pages:
        for label, value, row, ev in _label_pairs(page):
            if re.search(r"^sublicens(?:ing)?\s+rights?$", label.strip(), re.I):
                v = value.strip()
                if re.fullmatch(r"yes|no", v, re.I):
                    return v.upper(), ev
    return "", None


def _kind_rights(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, KIND_LABEL, FIELD_BY_ID["kind_of_licensed_rights"], 0.9)
    for c in cands:
        c.note = "rule:kind-block"
        base = re.sub(r"\s+only$", "", c.value.strip(), flags=re.I)
        kind = base if re.search(r"rights?$", base, re.I) else f"{base} Rights"
        gloss, gloss_ev = _kind_gloss(pages, kind)
        count, count_ev = _kind_count(pages)
        sub, sub_ev = _sublicensing_yes(pages)
        parts = [f"{kind} ({gloss})" if gloss else kind]
        if count:
            parts.append(f"for {count}")
        if sub:
            parts.append(f"with sublicensing rights permitted ({sub})" if sub == "YES" else f"with sublicensing rights ({sub})")
        c.value = clean_value(", ".join(parts))
        c.quotes = [q for q in c.quotes if q.bbox]
        for ev in (gloss_ev, count_ev, sub_ev):
            if ev is not None:
                c.quotes.append(ev)
    rights = r"(satellite pay[ -]?tv|pay[ -]?tv|satellite|terrestrial|cable|dth|iptv|ott|digital|streaming|broadcast|theatrical|home video|video on demand|vod|svod|avod|free tv|linear|airborne)"
    pats = [
        re.compile(rf"(non[- ]exclusive\s+)?({rights}(?:\s*(?:,|and|&|/)\s*{rights})*)\s+rights", re.I),
        re.compile(rf"(?:rights?(?: granted| licen[cs]ed)[^.]{{0,80}}?)({rights}[^.]{{0,80}})", re.I),
    ]
    for pat in pats:
        for page in pages:
            for s in _sentences(page):
                if re.search(r"\b(?:means|shall mean|is defined as)\b", s, re.I):
                    continue  # a definition of a rights type, not the grant
                m = pat.search(s)
                if not m:
                    continue
                if not re.search(r"right|grant|licen[cs]e|exploit|broadcast", s, re.I):
                    continue
                val = clean_value(m.group(0))
                cands.append(Candidate(source="rule", value=val, confidence=0.82,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                       status="present", note="rule:kind-rights"))
    return _combine(cands)


def _sub_licensee(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, SUB_LICENSEE_LABEL, FIELD_BY_ID["sub_licensee_name"], 0.85)
    pats = [
        re.compile(r"\bname of (?:the )?sub-?licen[cs]ee\b\s*[:|\-]\s*([A-Za-z0-9&.,'() -]{2,90})", re.I),
        re.compile(r"\bsub-?licen[cs]ee\b[^.]{0,60}?\b(?:shall be|is|means|namely)\b\s+([A-Za-z0-9&.,'() -]{2,90})", re.I),
    ]
    for pat in pats:
        cands += _page_candidates(pages, pat, FIELD_BY_ID["sub_licensee_name"], 0.68, value_group=1, max_hits=2)
    out = []
    for c in _combine(cands):
        if not c.value or not c.value[:1].isupper():
            continue
        if re.match(r"^(?:permitted|allowed|entitled|required|responsible|liable|solely|not|any|the|a|an)\b", c.value, re.I):
            continue
        out.append(c)
    return out


def _youtube(pages: list[Page]) -> list[Candidate]:
    cands = _table_candidates(pages, YT_LABEL, FIELD_BY_ID["youtube_channels"], 0.8)
    url_re = re.compile(r"((?:https?://)?(?:www\.)?(?:youtube\.com|youtu\.be)/[^\s,;)\]\"]+)", re.I)
    handle_re = re.compile(r"(?<![\w.])@([A-Za-z0-9_-]{3,40})\b")
    for page in pages:
        for s in _sentences(page):
            if not re.search(r"youtube|yt channel|youtu\.be", s, re.I):
                continue
            for m in url_re.finditer(s):
                cands.append(Candidate(source="rule", value=clean_value(m.group(1)), confidence=0.72,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                       status="present", note="rule:youtube"))
            if re.search(r"email|e-mail|@[A-Za-z0-9_.-]+\.(?:com|in|org|net|co)\b", s, re.I):
                continue
            for m in handle_re.finditer(s):
                if s[m.end():m.end() + 1] == ".":
                    continue
                cands.append(Candidate(source="rule", value=clean_value("@" + m.group(1)), confidence=0.7,
                                       quotes=[Evidence(page=page.number, quote=clean_quote(s), method="rule")],
                                       status="present", note="rule:youtube-handle"))
    return _combine(cands, max_hits=6)


def run_rules(pages: list[Page]) -> dict[str, list[Candidate]]:
    fns = {
        "term": _term,
        "territory": _territory,
        "excluded_territory": _excluded_territory,
        "permitted_languages": _languages,
        "license_fees_payment_tranches": _fees,
        "dubbing_rights": _dubbing,
        "subtitling_rights": _subtitling,
        "exclusivity": _exclusivity,
        "holdback": _holdback,
        "excluded_rights": _excluded_rights,
        "specific_restrictions": _restrictions,
        "kind_of_licensed_rights": _kind_rights,
        "sub_licensee_name": _sub_licensee,
        "youtube_channels": _youtube,
    }
    out: dict[str, list[Candidate]] = {}
    for field_id, fn in fns.items():
        try:
            out[field_id] = fn(pages)
        except Exception as exc:  # rules must never take the pipeline down
            out[field_id] = []
            out.setdefault("_errors", []).append(f"{field_id}: {exc}")  # type: ignore[list-item]
    return out
