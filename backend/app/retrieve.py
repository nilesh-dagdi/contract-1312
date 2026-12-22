from __future__ import annotations

import re
from dataclasses import dataclass

from .config import get_settings
from .fields import FieldDef
from .models import Page

_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    toks = _TOKEN.findall((text or "").lower())
    out = list(toks)
    for a, b in zip(toks, toks[1:]):
        out.append(a + "_" + b)
    return out


@dataclass
class PageHit:
    page: Page
    score: float
    reasons: list[str]


def _fallback_pages(pages: list[Page]) -> list[int]:
    nums = {p.number for p in pages[:2]}
    nums.update(p.number for p in pages[-3:])
    for p in pages:
        low = p.text.lower()
        if any(k in low for k in ("annexure", "schedule", "principal terms", "deal terms", "commercial terms")):
            nums.add(p.number)
    return sorted(nums)


def rank_pages(pages: list[Page], field: FieldDef, top_k: int | None = None) -> list[PageHit]:
    cfg = get_settings()
    top_k = top_k or cfg.top_k_chunks
    if not pages:
        return []
    try:
        from rank_bm25 import BM25Okapi

        corpus = [tokenize(p.text) for p in pages]
        bm25 = BM25Okapi(corpus)
        query = tokenize(" ".join((field.label, field.description, " ".join(field.keywords))))
        scores = list(bm25.get_scores(query))
    except Exception:
        scores = [0.0 for _ in pages]

    kw = [k.lower() for k in field.keywords]
    hits: list[PageHit] = []
    for page, sc in zip(pages, scores):
        low = page.text.lower()
        reasons: list[str] = []
        boost = 0.0
        for k in kw:
            if k and k in low:
                boost += 0.8
                if len(reasons) < 4:
                    reasons.append(f"kw:{k}")
        if page.tables:
            boost += 0.4
            reasons.append("tables")
        if page.ocr_used:
            reasons.append("ocr")
        hits.append(PageHit(page=page, score=float(sc) + boost, reasons=reasons))

    hits.sort(key=lambda h: (-h.score, h.page.number))
    ranked = hits[:top_k]
    seen = {h.page.number for h in ranked}
    for n in _fallback_pages(pages):
        if n not in seen:
            p = next((x for x in pages if x.number == n), None)
            if p is not None:
                ranked.append(PageHit(page=p, score=0.0, reasons=["fallback"]))
                seen.add(n)
    return ranked


def excerpt_text(pages: list[Page], page_numbers: list[int], char_budget: int = 14000) -> str:
    by_num = {p.number: p for p in pages}
    chunks: list[str] = []
    used = 0
    for n in page_numbers:
        p = by_num.get(n)
        if not p:
            continue
        body = p.llm_text or f"<PAGE {p.number}>\n{p.text}"
        if len(body) > 5000:
            cut = body[:5000]
            head = cut.rsplit("\n", 1)[0]
            body = (head if len(head) >= 200 else cut) + "\n[...truncated...]"
        remaining = char_budget - used
        if remaining <= 0:
            break
        if len(body) > remaining:
            if chunks:
                break
            body = body[:remaining] + "\n[...truncated...]"
        chunks.append(body)
        used += len(body)
    if not chunks and pages:
        chunks.append(pages[0].llm_text or pages[0].text)
    return "\n\n".join(chunks)


def table_pages(pages: list[Page], limit: int = 3) -> list[int]:
    out = [p.number for p in pages if p.tables]
    if not out:
        out = [p.number for p in pages[:2]]
    return out[:limit]


def detect_sections(pages: list[Page]) -> list[dict]:
    sections: list[dict] = []
    for p in pages:
        for line in (p.llm_text or "").splitlines():
            if re.match(r"^\s*(?:article|clause|section)\s+\d+", line, re.I) or re.match(
                r"^\s*\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z ]{3,60}$", line
            ):
                sections.append({"page": p.number, "heading": line.strip()[:120]})
    return sections[:200]
