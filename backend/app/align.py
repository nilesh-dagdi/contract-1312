from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz

from .models import BBox, Evidence, Page, Unit


# Scaffolding we inject into the LLM view of the document (clause markers and table/page
# labels). These characters are NOT in the PDF/OCR text, so any quote that still carries a
# marker fails to locate. Strip them defensively before matching and before storing evidence.
_MARKER_RE = re.compile(r"\[\[.*?\]\]|\[\s*(?:TABLE|PAGE)\b[^\]]*\]", re.I)


def strip_markers(s: str) -> str:
    return _MARKER_RE.sub(" ", s or "").strip()


def match_norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"(?<=\d)o(?=[\d,./-]|\b|$)", "0", s)
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def tokens(s: str) -> list[str]:
    return match_norm(s).split()


@dataclass
class Span:
    start: int
    end: int
    unit: Unit


class PageIndex:
    def __init__(self, page: Page):
        self.page = page
        parts: list[str] = []
        self.spans: list[Span] = []
        pos = 0
        for unit in page.units:
            t = match_norm(unit.text)
            if not t:
                continue
            if pos:
                parts.append(" ")
                pos += 1
            start = pos
            parts.append(t)
            pos += len(t)
            self.spans.append(Span(start, pos, unit))
        self.text = "".join(parts)
        self.table_by_id = {t.id: t for t in page.tables}

    def units_in(self, start: int, end: int) -> list[Unit]:
        out: list[Unit] = []
        for span in self.spans:
            if span.end > start and span.start < end:
                out.append(span.unit)
        return out


class Aligner:
    def __init__(self, pages: list[Page]):
        self.pages = pages
        self.index = {p.number: PageIndex(p) for p in pages}
        self.unit_page: dict[str, int] = {}
        for p in pages:
            for u in p.units:
                self.unit_page[u.id] = p.number

    def _refine_cells(self, unit: Unit, q_tokens: set[str]) -> list[BBox]:
        if unit.kind != "row" or not unit.table_id:
            return [unit.bbox]
        pno = self.unit_page.get(unit.id)
        if not pno:
            return [unit.bbox]
        table = self.index[pno].table_by_id.get(unit.table_id)
        if not table:
            return [unit.bbox]
        cells = [c for c in table.cells if c.row == unit.row]
        if not cells:
            return [unit.bbox]
        chosen = []
        best = None
        best_count = 0
        for c in cells:
            ct = set(tokens(c.text))
            if not ct:
                continue
            hit = len(ct & q_tokens)
            covered = hit / max(1, len(q_tokens))
            if hit > best_count:
                best, best_count = c.bbox, hit
            if covered >= 0.5 and hit >= min(2, len(q_tokens)):
                chosen.append(c.bbox)
        if chosen:
            return chosen
        if best is not None and best_count >= 2:
            return [best]
        return [unit.bbox]

    def locate(self, quote: str, page_hint: int | None = None,
               min_score: float = 82.0) -> Evidence | None:
        clean = strip_markers(quote)
        q = match_norm(clean)[:1200]
        if len(q) < 4 or not any(ch.isalnum() for ch in q):
            return None
        q_tokens = q.split()
        order = []
        if page_hint and page_hint in self.index:
            order.append(page_hint)
        order.extend(n for n in self.index if n != page_hint)

        best: tuple[float, int, int, int] | None = None  # score, page, start, end
        for pno in order:
            idx = self.index[pno]
            if not idx.text:
                continue
            start = idx.text.find(q)
            if start >= 0:
                score = 100.0
                cand = (score, pno, start, start + len(q))
                if page_hint == pno:
                    best = cand
                    break
                if best is None or score > best[0]:
                    best = cand
                continue
            if len(q) < 6:
                continue
            try:
                align = fuzz.partial_ratio_alignment(q, idx.text, score_cutoff=min_score)
            except Exception:
                align = None
            if not align or align.score < min_score:
                continue
            cand = (float(align.score), pno, int(align.dest_start), int(align.dest_end))
            if best is None or cand[0] > best[0]:
                best = cand
            if cand[0] >= 98:
                break

        if best is None:
            return None
        score, pno, start, end = best
        idx = self.index[pno]
        units = idx.units_in(start, end)
        if units:
            qset0 = set(q_tokens)
            focused = []
            for u in units:
                ut = set(tokens(u.text))
                if ut and len(ut & qset0) / max(1, len(ut)) >= 0.5:
                    focused.append(u)
            if focused:
                units = focused
        if not units:
            near = self._nearest_unit(idx, start, end)
            units = [near] if near else []
        if not units:
            return None
        boxes: list[BBox] = []
        qset = set(q_tokens)
        for u in units:
            boxes.extend(self._refine_cells(u, qset))
        boxes = [b for b in boxes if b[2] > b[0] and b[3] > b[1]]
        if not boxes:
            return None
        bbox: BBox = (
            round(min(b[0] for b in boxes), 5),
            round(min(b[1] for b in boxes), 5),
            round(max(b[2] for b in boxes), 5),
            round(max(b[3] for b in boxes), 5),
        )
        matched = " ".join(u.text for u in units)
        method = "exact" if score >= 99.5 else "fuzzy"
        return Evidence(
            page=pno,
            bbox=bbox,
            quote=clean[:1200],
            matched_text=matched[:600],
            method=method,
            score=round(min(1.0, score / 100.0), 3),
            unit_ids=[u.id for u in units],
        )

    def _nearest_unit(self, idx: PageIndex, start: int, end: int) -> Unit | None:
        best = None
        best_dist = 10**9
        mid = (start + end) // 2
        for span in idx.spans:
            dist = 0 if span.start <= mid <= span.end else min(abs(mid - span.start), abs(mid - span.end))
            if dist < best_dist:
                best_dist = dist
                best = span.unit
        return best
