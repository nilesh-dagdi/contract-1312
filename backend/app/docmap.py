from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .attributes import field_keywords
from .fields import FieldDef
from .models import BBox, Page

log = logging.getLogger("contractzee.docmap")

_HEADING = re.compile(
    r"^\s*(?:(?:article|clause|section|schedule|annexure|additional\s+term)\s+[A-Z0-9]+(?:\.\d+)*\b"
    r"|(?:\d+(?:\.\d+)*\.?)\s+[A-Z][A-Za-z&/(). -]{2,70})\s*$",
    re.I,
)
_NUMBER = re.compile(
    r"^\s*(?:(\d+(?:\.\d+)*)\.?|([A-Z])\.|\(([a-zA-Z0-9]+)\)|"
    r"(additional\s+term\s+\d+)|((?:schedule|annexure)\s*[-:]?\s*[A-Z0-9]+)|"
    r"((?:article|clause|section)\s+\d+(?:\.\d+)*))\b",
    re.I,
)
_DEFINITION = re.compile(
    r"(?:^|[.;]\s+|\n)(?:\"|')?([A-Z][A-Za-z0-9&/(). -]{2,60}?)(?:\"|')?\s+"
    r"(?:means|shall mean|is defined as)\s+([^;]{5,12000}?)(?:\.(?=\s|$)|;|$)",
)
_OVERRIDE = re.compile(
    r"(?:notwithstanding|supersedes?|superseded|amended to read|amends?\s+to\s+read|in lieu of|"
    r"replaced by|deleted|subject to|except as (?:otherwise )?(?:provided|stated)|without prejudice to)",
    re.I,
)
_CLAUSE_REF = re.compile(
    r"\b(?:clause|section|article|para(?:graph)?)\s+(\d+(?:\.\d+)*)\b", re.I
)
_SCHEDULE_REF = re.compile(
    r"\b((?:schedule|annexure)\s*[-:]?\s*[A-Z0-9]+|additional\s+term\s+\d+)\b", re.I
)
_SENT_SPLIT = re.compile(r"(?<=[.;!?])\s+|\n+")
_MAX_CLAUSES = 50000


@dataclass
class Clause:
    id: str
    page: int
    section: str
    text: str
    bbox: BBox
    kind: str = "clause"
    heading: bool = False
    number: str = ""
    parent_id: str = ""
    level: int = 0
    table_id: str = ""
    clause_ids: list[str] = field(default_factory=list)
    ext_ref: str = ""
    heading_text: str = ""
    boxes: list[BBox] = field(default_factory=list)
    doc_id: str = ""


@dataclass
class DocMap:
    clauses: list[Clause] = field(default_factory=list)
    sections: list[dict[str, Any]] = field(default_factory=list)
    definitions: list[dict[str, Any]] = field(default_factory=list)
    overrides: list[dict[str, Any]] = field(default_factory=list)
    crossrefs: list[dict[str, Any]] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "clauses": [asdict(c) for c in self.clauses],
            "sections": self.sections,
            "definitions": self.definitions,
            "overrides": self.overrides,
            "crossrefs": self.crossrefs,
            "documents": self.documents,
            "truncated": self.truncated,
        }

    # -- lookup helpers -----------------------------------------------------
    def _number_lookup(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for i, c in enumerate(self.clauses):
            if c.number:
                out.setdefault(normalize_ref(c.number), i)
        return out

    def _heading_lookup(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for i, c in enumerate(self.clauses):
            if c.heading or c.kind in ("schedule", "definition"):
                out.setdefault(normalize_ref(c.text), i)
                out.setdefault(normalize_ref(c.section), i)
            if c.number:
                out.setdefault(normalize_ref(c.number), i)
        return out

    def resolve_reference(self, ref: str) -> Clause | None:
        key = normalize_ref(ref)
        lookup = self._heading_lookup()
        idx = lookup.get(key)
        if idx is None:
            num = self._number_lookup().get(key)
            idx = num
        if idx is None:
            m_art = re.match(r"(?:article|clause|section)\s+(\d+(?:\.\d+)*)$", key)
            if m_art:
                idx = lookup.get(m_art.group(1)) or self._number_lookup().get(m_art.group(1))
        if idx is None:
            m = re.match(r"(schedule|annexure)\s*[-:]?\s*([a-z0-9]+)$", key)
            if m:
                prefix = "annexure" if m.group(1) == "annexure" else "schedule"
                alt = f"{prefix} {m.group(2)}"
                idx = lookup.get(alt)
        return self.clauses[idx] if idx is not None and 0 <= idx < len(self.clauses) else None

    def clause_index(self, clause: Clause) -> int | None:
        for i, c in enumerate(self.clauses):
            if c.id == clause.id and c.page == clause.page:
                return i
        return None

    def crossref_targets(self, clause: Clause) -> list[int]:
        out: set[int] = set()
        for ref in extract_reference_strings(clause.text):
            target = self.resolve_reference(ref)
            if target:
                idx = self.clause_index(target)
                if idx is not None:
                    out.add(idx)
        for ref in self.crossrefs:
            if ref.get("source_id") == clause.id and ref.get("target_id"):
                target = next((i for i, c in enumerate(self.clauses) if c.id == ref["target_id"]), None)
                if target is not None:
                    out.add(target)
        return sorted(out)

    def unresolved_references(self, clause: Clause) -> list[str]:
        unresolved: list[str] = []
        for ref in extract_reference_strings(clause.text):
            if self.resolve_reference(ref) is None:
                unresolved.append(ref)
        return unresolved

    def clauses_overriding_or_overridden_by(self, clause: Clause) -> list[int]:
        out: set[int] = set()
        cid = clause.id
        num = normalize_ref(clause.number) if clause.number else ""
        for ov in self.overrides:
            if ov.get("clause_id") == cid:
                for tid in ov.get("target_ids") or []:
                    idx = next((i for i, c in enumerate(self.clauses) if c.id == tid), None)
                    if idx is not None:
                        out.add(idx)
            targets = [normalize_ref(str(t)) for t in (ov.get("targets") or [])]
            if cid and (num and num in targets or cid in (ov.get("target_ids") or [])):
                idx = next((i for i, c in enumerate(self.clauses) if c.id == ov.get("clause_id")), None)
                if idx is not None:
                    out.add(idx)
            if ov.get("clause_id") == cid:
                pass
        # Clauses whose text references this clause with override wording are overridden by it.
        if num:
            for i, c in enumerate(self.clauses):
                if i == self.clause_index(clause):
                    continue
                if _OVERRIDE.search(c.text) and num in {normalize_ref(r) for r in extract_reference_strings(c.text)}:
                    out.add(i)
        return sorted(out)

    def definitions_used_in(self, clause: Clause) -> list[int]:
        text = clause.text.lower()
        out: set[int] = set()
        for d in self.definitions:
            term = str(d.get("term") or "").strip().lower()
            if len(term) < 2:
                continue
            if re.search(rf"\b{re.escape(term)}\b", text, re.I):
                idx = d.get("clause_index")
                if idx is None:
                    idx = next(
                        (
                            i for i, c in enumerate(self.clauses)
                            if c.page == d.get("page") and c.kind == "definition"
                            and term in c.text.lower()
                        ),
                        None,
                    )
                if idx is not None:
                    out.add(int(idx))
        return sorted(out)

    def pages_for(self, field_def: FieldDef, pages: list[Page], limit: int = 6) -> list[int]:
        keys = {k.lower() for k in (*field_def.keywords, *field_keywords(field_def.id))}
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


def normalize_ref(ref: str) -> str:
    s = re.sub(r"\s+", " ", (ref or "").strip().lower())
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"\s*[-:]\s*", " ", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip(" .,;")


def extract_reference_strings(text: str) -> list[str]:
    found: list[str] = []
    for m in _CLAUSE_REF.finditer(text or ""):
        found.append(m.group(1))
    for m in _SCHEDULE_REF.finditer(text or ""):
        found.append(m.group(1))
    seen: set[str] = set()
    out: list[str] = []
    for ref in found:
        key = normalize_ref(ref)
        if key and key not in seen:
            seen.add(key)
            out.append(ref.strip())
    return out


def _unit_number(text: str) -> tuple[str, int]:
    m = _NUMBER.match(text or "")
    if not m:
        return "", 0
    val = next((g for g in m.groups() if g), "")
    val = re.sub(r"\s+", " ", val).strip().lower()
    m_art = re.match(r"^(?:article|clause|section)\s+(\d+(?:\.\d+)*)$", val)
    if m_art:
        val = m_art.group(1)
    if re.fullmatch(r"\d+(?:\.\d+)*", val):
        return val, val.count(".") + 1
    return val, 1


def _is_heading(text: str) -> bool:
    if _HEADING.match(text):
        return True
    if len(text) <= 80 and text.isupper() and len(text.split()) >= 2:
        return True
    if re.match(r"^(?:article|clause|section|schedule|annexure|additional\s+term)\s+[A-Z0-9]+", text, re.I):
        return len(text) <= 120
    return False


def build_docmap(pages: list[Page]) -> DocMap:
    dm = DocMap()
    section = "Front matter"
    section_heading_clause: dict[str, str] = {}
    number_stack: list[tuple[str, str]] = []
    last_heading_id = ""
    clause_index_by_page_text: list[tuple[int, str, int]] = []
    for page in pages:
        for index, unit in enumerate(page.units):
            text = (unit.text or "").strip()
            if not text:
                continue
            heading = _is_heading(text)
            number, level = _unit_number(text)
            if heading:
                section = text[:160]
                dm.sections.append({"page": page.number, "heading": section, "clause_id": ""})
            parent_id = ""
            if heading and level > 1 and "." in number:
                prefix = number.rsplit(".", 1)[0]
                for num, cid in reversed(number_stack):
                    if num == prefix or prefix.startswith(num + "."):
                        parent_id = cid
                        break
            if heading and number:
                # Pop stack entries at the same or deeper level.
                while number_stack and (
                    number_stack[-1][0] == number
                    or number_stack[-1][0].startswith(number + ".")
                ):
                    number_stack.pop()
                number_stack.append((number, f"pending-{page.number}-{index}"))
            elif heading and not number:
                number_stack.clear()

            is_def = bool(_DEFINITION.search(text)) or bool(
                re.search(r"\bmeans\b|\bshall mean\b|\bis defined as\b", text, re.I)
            )
            if unit.kind == "row":
                kind = "table"
            elif is_def and not heading:
                kind = "definition"
            elif heading and re.search(r"\b(?:schedule|annexure)\b", text, re.I):
                kind = "schedule"
            elif index == 0 and re.search(r"\b(?:this\s+agreement|license\s+agreement|licence\s+agreement)\b", text, re.I):
                kind = "preamble"
            else:
                kind = "clause"
            if heading and kind == "clause":
                kind = "clause"

            cid = f"p{page.number}c{number if number else index + 1}"
            existing_ids = {c.id for c in dm.clauses}
            base = cid
            suffix = 2
            while cid in existing_ids:
                cid = f"{base}_{suffix}"
                suffix += 1
            if heading and not number and number_stack:
                pass
            if heading and number:
                stack_id = f"{number}@{cid}"
                number_stack[-1] = (number, cid)
            if not parent_id and not heading:
                parent_id = last_heading_id
            clause = Clause(
                id=cid,
                page=page.number,
                section=section,
                text=text,
                bbox=unit.bbox,
                kind=kind,
                heading=heading,
                heading_text=section if heading else "",
                number=number,
                parent_id=parent_id,
                level=level,
                table_id=unit.table_id or "",
                boxes=[unit.bbox],
            )
            if len(dm.clauses) < _MAX_CLAUSES:
                dm.clauses.append(clause)
            else:
                if not dm.truncated:
                    log.warning("Docmap clause cap %d reached; truncating remaining clauses", _MAX_CLAUSES)
                dm.truncated = True
            if heading:
                last_heading_id = cid
                if dm.sections and dm.sections[-1].get("page") == page.number and not dm.sections[-1].get("clause_id"):
                    dm.sections[-1]["clause_id"] = cid
            if unit.kind == "row" and unit.table_id:
                dm.clauses[-1].kind = "table"
            clause_index_by_page_text.append((page.number, text, len(dm.clauses) - 1))

    # Definitions: match across wrapped lines/sentences, store the full definition (no truncation).
    seen_defs: set[str] = set()
    for page in pages:
        full_page = re.sub(r"[ \t]+", " ", page.text or "")
        for match in _DEFINITION.finditer(full_page):
            term = re.sub(r"\s+", " ", match.group(1)).strip(" \"'")
            body = re.sub(r"\s+", " ", match.group(2)).strip()
            if len(term) > 70 or len(body) < 5 or len(term.split()) > 6:
                continue
            key = f"{term.lower()}|{page.number}|{body[:80].lower()}"
            if key in seen_defs:
                continue
            seen_defs.add(key)
            # Attach to the clause whose text contains the term/definition.
            idx = None
            term_low = term.lower()
            for c in dm.clauses:
                if c.page == page.number and term_low in c.text.lower() and (
                    "means" in c.text.lower() or "shall mean" in c.text.lower() or "is defined as" in c.text.lower()
                ):
                    idx = dm.clause_index(c)
                    break
            if idx is None:
                for c in dm.clauses:
                    if c.page == page.number and body[:60].lower() in c.text.lower():
                        idx = dm.clause_index(c)
                        break
            bbox = dm.clauses[idx].bbox if idx is not None else (0.0, 0.0, 0.0, 0.0)
            dm.definitions.append(
                {
                    "term": term,
                    "definition": body,
                    "page": page.number,
                    "bbox": bbox,
                    "clause_id": dm.clauses[idx].id if idx is not None else "",
                    "clause_index": idx,
                }
            )
    # Definitions with their own line/clause are already marked kind=definition; mark more if needed.
    def_terms = {d["term"].lower(): d for d in dm.definitions}
    for c in dm.clauses:
        low = c.text.lower()
        if any(term in low and ("means" in low or "shall mean" in low or "is defined as" in low) for term in def_terms):
            if c.kind == "clause":
                c.kind = "definition"

    # Overrides and precedence clauses with clause linkage and parsed targets.
    seen_override: set[str] = set()
    for page in pages:
        for sent in _SENT_SPLIT.split(page.text or ""):
            sent = re.sub(r"\s+", " ", sent or "").strip()
            if not sent or not _OVERRIDE.search(sent):
                continue
            key = f"{page.number}|{sent[:120].lower()}"
            if key in seen_override:
                continue
            seen_override.add(key)
            # Find owning clause on this page.
            owner = next(
                (c for c in dm.clauses if c.page == page.number and sent[:40].lower() in c.text.lower()),
                None,
            )
            target_ids: list[str] = []
            targets: list[str] = []
            for ref in extract_reference_strings(sent):
                targets.append(ref)
                tgt = dm.resolve_reference(ref)
                if tgt:
                    target_ids.append(tgt.id)
            dm.overrides.append(
                {
                    "page": page.number,
                    "text": sent[:4000],
                    "kind": "precedence",
                    "clause_id": owner.id if owner else "",
                    "targets": targets,
                    "target_ids": target_ids,
                }
            )

    # Cross references from every clause.
    seen_ref: set[tuple[str, str]] = set()
    for clause in dm.clauses:
        for ref in extract_reference_strings(clause.text):
            key = (clause.id, normalize_ref(ref))
            if key in seen_ref:
                continue
            seen_ref.add(key)
            target = dm.resolve_reference(ref)
            dm.crossrefs.append(
                {
                    "source_id": clause.id,
                    "source_number": clause.number,
                    "target": ref,
                    "target_id": target.id if target else "",
                    "page": clause.page,
                }
            )
    return dm


def link_family(documents: list[tuple[str, DocMap]] | list[DocMap]) -> DocMap:
    """Link a master agreement with addenda/side letters; later documents win on conflict."""
    combined = DocMap()
    normalized: list[tuple[str, DocMap]] = []
    for i, item in enumerate(documents):
        if isinstance(item, tuple):
            doc_id, dm = item
        else:
            doc_id, dm = f"doc{i + 1}", item  # type: ignore[misc]
        normalized.append((doc_id, dm))
    combined.documents = [doc_id for doc_id, _ in normalized]
    seen_ids: set[str] = set()
    def_by_term: dict[str, tuple[int, str]] = {}
    for order, (doc_id, dm) in enumerate(normalized, start=1):
        id_map: dict[str, str] = {}
        for clause in dm.clauses:
            new_id = f"{doc_id}:{clause.id}"
            while new_id in seen_ids:
                new_id += "_"
            seen_ids.add(new_id)
            id_map[clause.id] = new_id
            c2 = Clause(**{**asdict(clause), "id": new_id, "doc_id": doc_id})
            combined.clauses.append(c2)
        for section in dm.sections:
            combined.sections.append({**section, "doc_id": doc_id})
        for definition in dm.definitions:
            term_key = str(definition.get("term") or "").lower()
            d2 = {**definition, "page": definition.get("page"), "doc_id": doc_id}
            if definition.get("clause_id") in id_map:
                d2["clause_id"] = id_map[definition["clause_id"]]
            if term_key in def_by_term:
                prev_idx, prev_doc = def_by_term[term_key]
                # Later document wins: replace the earlier definition outright.
                d2["overrides_definition_from"] = prev_doc
                d2["superseded_doc"] = prev_doc
                combined.definitions[prev_idx] = d2
            else:
                combined.definitions.append(d2)
            def_by_term[term_key] = (len(combined.definitions) - 1, doc_id)
        for ov in dm.overrides:
            o2 = {**ov, "doc_id": doc_id, "family_order": order}
            if ov.get("clause_id") in id_map:
                o2["clause_id"] = id_map[ov["clause_id"]]
            o2["target_ids"] = [id_map.get(t, t) for t in (ov.get("target_ids") or [])]
            if order > 1 and not o2.get("target_ids"):
                # Later-document precedence clauses override earlier family clauses by default.
                o2["family_precedence"] = True
            combined.overrides.append(o2)
        for ref in dm.crossrefs:
            r2 = {**ref, "doc_id": doc_id}
            if ref.get("source_id") in id_map:
                r2["source_id"] = id_map[ref["source_id"]]
            if ref.get("target_id") in id_map:
                r2["target_id"] = id_map[ref["target_id"]]
            combined.crossrefs.append(r2)
    # Fix definition clause indices after combining.
    for d in combined.definitions:
        cid = d.get("clause_id")
        d["clause_index"] = next((i for i, c in enumerate(combined.clauses) if c.id == cid), None)
    return combined


def override_notes(docmap: DocMap, field_def: FieldDef) -> list[dict[str, Any]]:
    keys = [k.lower() for k in (*field_def.keywords, *field_keywords(field_def.id))]
    out = []
    for item in docmap.overrides:
        low = str(item.get("text") or "").lower()
        if any(k and k in low for k in keys):
            out.append(item)
    return out[:4]
