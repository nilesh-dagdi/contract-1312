from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from typing import Any

from .fields import FieldDef
from .models import BBox, Page

_HEADING = re.compile(
    r"^\s*(?:(?:article|clause|section)\s+\d+(?:\.\d+)*|(?:\d+(?:\.\d+)*\.?)\s+[A-Z][A-Za-z&/(). -]{2,70})\s*$",
    re.I,
)
_DEFINITION = re.compile(
    r"\b([A-Z][A-Za-z0-9&/(). -]{2,60})\s+(?:means|shall mean|is defined as)\s+([^.;]{5,320})",
)
_OVERRIDE = re.compile(
    r"(?:notwithstanding|supersedes?|superseded|amended to read|in lieu of|replaced by|subject to|"
    r"except as (?:otherwise )?(?:provided|stated)|without prejudice to)",
    re.I,
)


@dataclass
class Clause:
    id: str
    page: int
    section: str
    text: str
    bbox: BBox
    kind: str = "clause"
    heading: bool = False


@dataclass
class DocMap:
    clauses: list[Clause] = field(default_factory=list)
    sections: list[dict[str, Any]] = field(default_factory=list)
    definitions: list[dict[str, Any]] = field(default_factory=list)
    overrides: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clauses": [asdict(c) for c in self.clauses],
            "sections": self.sections,
            "definitions": self.definitions,
            "overrides": self.overrides,
        }

    def pages_for(self, field_def: FieldDef, pages: list[Page], limit: int = 6) -> list[int]:
        keys = {k.lower() for k in field_def.keywords}
        scored: dict[int, float] = {}
        for c in self.clauses:
            low = c.text.lower()
            score = sum(1.0 for k in keys if k and k in low)
            if c.heading:
                score += 0.4
            if score:
                scored[c.page] = max(scored.get(c.page, 0.0), score)
        for d in self.definitions:
            name = str(d.get("term") or "").lower()
            if any(k in name for k in keys):
                pno = int(d.get("page") or 0)
                if pno:
                    scored[pno] = scored.get(pno, 0.0) + 2.0
        for o in self.overrides:
            pno = int(o.get("page") or 0)
            if pno:
                scored[pno] = scored.get(pno, 0.0) + 0.5
        out = [n for n, _ in sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))][:limit]
        by_num = {p.number: p for p in pages}
        for page in pages[:2] + pages[-2:]:
            if page.number in by_num and page.number not in out:
                out.append(page.number)
        for page in pages:
            if page.tables and page.number not in out:
                out.append(page.number)
                break
        return out[: max(limit, 5)]


def build_docmap(pages: list[Page]) -> DocMap:
    dm = DocMap()
    section = "Front matter"
    section_pages: dict[str, set[int]] = {}
    for page in pages:
        for index, unit in enumerate(page.units):
            text = unit.text.strip()
            if not text:
                continue
            is_heading = bool(_HEADING.match(text)) or (
                len(text) <= 70 and text.isupper() and len(text.split()) >= 2
            )
            if is_heading:
                section = text[:120]
                section_pages.setdefault(section, set()).add(page.number)
                dm.sections.append({"page": page.number, "heading": section})
            dm.clauses.append(
                Clause(
                    id=f"p{page.number}c{index + 1}",
                    page=page.number,
                    section=section,
                    text=text,
                    bbox=unit.bbox,
                    kind=unit.kind,
                    heading=is_heading,
                )
            )
            for match in _DEFINITION.finditer(text):
                term = re.sub(r"\s+", " ", match.group(1)).strip()
                body = re.sub(r"\s+", " ", match.group(2)).strip()
                if len(term) > 70 or len(body) < 5:
                    continue
                dm.definitions.append(
                    {"term": term, "definition": body[:320], "page": page.number, "bbox": unit.bbox}
                )
    for page in pages:
        for sent in re.split(r"(?<=[.;])\s+", page.text):
            if _OVERRIDE.search(sent):
                dm.overrides.append(
                    {"page": page.number, "text": sent[:500], "kind": "precedence"}
                )
    dm.sections = dm.sections[:300]
    dm.definitions = dm.definitions[:500]
    dm.overrides = dm.overrides[:300]
    return dm


def override_notes(docmap: DocMap, field_def: FieldDef) -> list[dict[str, Any]]:
    keys = [k.lower() for k in field_def.keywords]
    out = []
    for item in docmap.overrides:
        low = str(item.get("text") or "").lower()
        if any(k and k in low for k in keys):
            out.append(item)
    return out[:4]
