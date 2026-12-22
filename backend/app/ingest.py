from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Callable

import fitz  # PyMuPDF

from . import layout, ocr
from .config import get_settings
from .models import (
    BBox,
    CanonicalDocument,
    DocumentMeta,
    Page,
    Table,
    TableCell,
    Unit,
    Word,
)


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = (
        s.replace("\u00ad", "")
        .replace("\ufb01", "fi")
        .replace("\ufb02", "fl")
        .replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\xa0", " ")
    )
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*\n\s*", " ", s)
    return s.strip()


def bbox_norm(x0: float, y0: float, x1: float, y1: float, w: float, h: float) -> BBox:
    if w <= 0 or h <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    return (
        round(max(0.0, min(1.0, x0 / w)), 5),
        round(max(0.0, min(1.0, y0 / h)), 5),
        round(max(0.0, min(1.0, x1 / w)), 5),
        round(max(0.0, min(1.0, y1 / h)), 5),
    )


def union(boxes: list[BBox]) -> BBox:
    boxes = [b for b in boxes if b and b[2] > b[0] and b[3] > b[1]]
    if not boxes:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def inside(inner: BBox, outer: BBox, tol: float = 0.002) -> bool:
    cx = (inner[0] + inner[2]) / 2
    cy = (inner[1] + inner[3]) / 2
    return (
        outer[0] - tol <= cx <= outer[2] + tol
        and outer[1] - tol <= cy <= outer[3] + tol
    )


def overlap_ratio(inner: BBox, outer: BBox) -> float:
    ix = max(0.0, min(inner[2], outer[2]) - max(inner[0], outer[0]))
    iy = max(0.0, min(inner[3], outer[3]) - max(inner[1], outer[1]))
    area = max(1e-9, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return (ix * iy) / area


def _line_bbox(bbox: tuple) -> BBox:
    return (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))


def _tokens_with_boxes(text: str, bbox: BBox) -> list[Word]:
    toks = re.findall(r"\S+", text)
    if not toks:
        return []
    x0, y0, x1, y1 = bbox
    total = sum(len(t) for t in toks) or 1
    words: list[Word] = []
    cursor = x0
    span = max(x1 - x0, 1e-6)
    for t in toks:
        w = span * (len(t) / total)
        words.append(Word(text=t, bbox=(round(cursor, 5), y0, round(min(x1, cursor + w), 5), y1)))
        cursor += w
    return words


def _table_text_from_words(words: list[Word], bbox: BBox) -> str:
    hits = [w for w in words if inside(w.bbox, bbox)]
    hits.sort(key=lambda w: (round(w.bbox[1], 2), round(w.bbox[0], 2)))
    return norm(" ".join(w.text for w in hits))


def _extract_tables(page: fitz.Page, pno: int, width_pt: float, height_pt: float,
                    words: list[Word]) -> tuple[list[Table], list[tuple[BBox, int]]]:
    cfg = get_settings()
    tables: list[Table] = []
    exclusions: list[tuple[BBox, int]] = []
    try:
        finder = page.find_tables()
        found = list(getattr(finder, "tables", []) or [])
    except Exception:
        return [], []
    for ti, tab in enumerate(found):
        try:
            tbbox_pt = tuple(float(v) for v in tab.bbox)
        except Exception:
            continue
        if tbbox_pt[2] <= tbbox_pt[0] or tbbox_pt[3] <= tbbox_pt[1]:
            continue
        tbbox = bbox_norm(*tbbox_pt, width_pt, height_pt)
        exclusions.append((tbbox, ti))
        raw_rows = []
        try:
            raw_rows = tab.extract() or []
        except Exception:
            raw_rows = []
        try:
            row_objs = list(getattr(tab, "rows", []) or [])
            n_rows = int(getattr(tab, "row_count", len(raw_rows)) or len(raw_rows))
            n_cols = int(getattr(tab, "col_count", 0) or 0)
        except Exception:
            row_objs, n_rows, n_cols = [], len(raw_rows), 0
        if n_cols <= 0 and raw_rows:
            n_cols = max(len(r) for r in raw_rows)
        cells: list[TableCell] = []
        rows_out: list[list[str]] = []
        for ri, row in enumerate(raw_rows):
            rows_out.append([norm(str(c)) if c is not None else "" for c in row])
        for ri, row in enumerate(row_objs):
            col_rects = list(getattr(row, "cells", []) or [])
            for ci, rect in enumerate(col_rects):
                if rect is None:
                    continue
                rb = bbox_norm(float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3]), width_pt, height_pt)
                text = _table_text_from_words(words, rb)
                if not text and ri < len(rows_out) and ci < len(rows_out[ri]):
                    text = rows_out[ri][ci]
                if not text:
                    continue
                cells.append(TableCell(row=ri, col=ci, text=text, bbox=rb))
                while len(rows_out) <= ri:
                    rows_out.append([])
                while len(rows_out[ri]) <= ci:
                    rows_out[ri].append("")
                if not rows_out[ri][ci]:
                    rows_out[ri][ci] = text
        if not rows_out:
            continue
        tables.append(
            Table(
                id=f"p{pno}t{ti + 1}",
                bbox=tbbox,
                n_rows=max(n_rows, len(rows_out)),
                n_cols=max(n_cols, max((len(r) for r in rows_out), default=0)),
                rows=rows_out,
                cells=cells,
            )
        )
    return tables, exclusions


def _ocr_page(page: fitz.Page, pno: int, width_pt: float, height_pt: float) -> tuple[list[Unit], list[Word], list[str], list[str], bool, list[Table]]:
    from PIL import Image
    import numpy as np

    cfg = get_settings()
    zoom = cfg.pdf_render_dpi / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    lines, langs, warnings = ocr.ocr_page(img)
    units: list[Unit] = []
    words: list[Word] = []
    for i, ln in enumerate(lines):
        x0, y0, x1, y1 = ln["bbox_px"]
        b = bbox_norm(x0 / zoom, y0 / zoom, x1 / zoom, y1 / zoom, width_pt, height_pt)
        if b[2] <= b[0] or b[3] <= b[1]:
            continue
        text = norm(ln["text"])
        if not text:
            continue
        units.append(Unit(id=f"p{pno}u{i + 1}", kind="line", text=text, bbox=b))
        for w in _tokens_with_boxes(text, b):
            words.append(Word(text=w.text, bbox=w.bbox))
    tables: list[Table] = []
    if units:
        tables, layout_warnings = layout.structure_tables(np.asarray(img), pno)
        warnings.extend(layout_warnings)
    return units, words, langs, warnings, bool(units), tables


def ingest_pdf(
    doc_id: str,
    pdf_path: Path,
    filename: str,
    sha256: str = "",
    size_bytes: int = 0,
    progress: Callable[[int, int, str], None] | None = None,
) -> CanonicalDocument:
    cfg = get_settings()
    doc = fitz.open(pdf_path)
    if doc.is_encrypted:
        doc.close()
        raise ValueError("Encrypted PDFs are not supported")
    warnings: list[str] = []
    hidden_chars = 0
    pages: list[Page] = []
    scanned_pages = 0
    native_pages = 0
    any_tables = False
    languages: set[str] = set()
    total = doc.page_count
    try:
        if total > cfg.max_pages:
            raise ValueError(f"PDF has {total} pages; limit is {cfg.max_pages}")
        for i in range(total):
            pno = i + 1
            page = doc[i]
            width_pt = float(page.rect.width)
            height_pt = float(page.rect.height)
            raw_words = page.get_text("words") or []
            words: list[Word] = []
            for w in raw_words:
                text = norm(str(w[4]))
                if not text:
                    continue
                b = bbox_norm(float(w[0]), float(w[1]), float(w[2]), float(w[3]), width_pt, height_pt)
                words.append(Word(text=text, bbox=b, block=int(w[5]), line=int(w[6])))
            native_chars = sum(len(w.text) for w in words)

            tables, exclusions = _extract_tables(page, pno, width_pt, height_pt, words)
            any_tables = any_tables or bool(tables)

            units: list[Unit] = []
            raw = page.get_text("dict")
            li = 0
            for block in raw.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    text = norm("".join(span.get("text", "") for span in spans))
                    if not text:
                        continue
                    if any(int(span.get("color", 0) or 0) == 0xFFFFFF for span in spans):
                        hidden_chars += len(text)
                    b = bbox_norm(*_line_bbox(line.get("bbox", (0, 0, 0, 0))), width_pt, height_pt)
                    if any(inside(b, tb) or overlap_ratio(b, tb) > 0.5 for tb, _ in exclusions):
                        continue
                    li += 1
                    units.append(Unit(id=f"p{pno}l{li}", kind="line", text=text, bbox=b))
                    if ocr.has_devanagari(text):
                        languages.add("hi")

            ocr_used = False
            ocr_langs: list[str] = []
            if native_chars < 40 and len(words) < 8:
                if cfg.ocr_engine == "paddle":
                    try:
                        o_units, o_words, o_langs, o_warn, ok, o_tables = _ocr_page(page, pno, width_pt, height_pt)
                        warnings.extend(o_warn)
                        if ok:
                            units = o_units
                            words = o_words
                            tables = o_tables
                            ocr_used = True
                            ocr_langs = o_langs
                            scanned_pages += 1
                            if "hi" in o_langs:
                                languages.add("hi")
                    except Exception as exc:
                        warnings.append(f"Page {pno}: OCR failed: {exc}")
                if not ocr_used:
                    warnings.append(f"Page {pno}: appears scanned and OCR produced no text")
            else:
                native_pages += 1
                languages.add("en" if not any(ocr.has_devanagari(u.text) for u in units) else "hi")

            if tables:
                table_boxes = [t.bbox for t in tables]
                units = [
                    u for u in units
                    if u.kind == "row" or not any(inside(u.bbox, tb) for tb in table_boxes)
                ]
                for table in tables:
                    rows: dict[int, list[TableCell]] = {}
                    for cell in table.cells:
                        rows.setdefault(cell.row, []).append(cell)
                    for ri, cells in rows.items():
                        cells.sort(key=lambda c: c.col)
                        text = " | ".join(c.text for c in cells if c.text)
                        if not text:
                            continue
                        b = union([c.bbox for c in cells])
                        units.append(
                            Unit(
                                id=f"{table.id}r{ri + 1}",
                                kind="row",
                                text=text,
                                bbox=b,
                                table_id=table.id,
                                row=ri,
                            )
                        )
                        if ocr.has_devanagari(text):
                            languages.add("hi")
                any_tables = True

            units.sort(key=lambda u: (round(u.bbox[1], 3), round(u.bbox[0], 3)))

            page_text = "\n".join(u.text for u in units)
            llm_lines = [f"<PAGE {pno}>"]
            table_rows: dict[str, list[str]] = {}
            for u in units:
                if u.kind == "row" and u.table_id:
                    table_rows.setdefault(u.table_id, []).append(f"R{(u.row or 0) + 1}: {u.text}")
                else:
                    llm_lines.append(u.text)
            for tid, rows in table_rows.items():
                llm_lines.append(f"[TABLE {tid}]")
                llm_lines.extend(rows)
            pages.append(
                Page(
                    number=pno,
                    width=width_pt,
                    height=height_pt,
                    width_pt=width_pt,
                    height_pt=height_pt,
                    has_text=bool(units),
                    ocr_used=ocr_used,
                    ocr_langs=ocr_langs,
                    text=page_text,
                    llm_text="\n".join(llm_lines),
                    units=units,
                    words=words,
                    tables=tables,
                )
            )
            if progress:
                progress(pno, total, f"Ingested page {pno}/{total}")
    finally:
        doc.close()

    if scanned_pages and native_pages:
        kind = "mixed"
    elif scanned_pages:
        kind = "scanned"
    elif native_pages:
        kind = "native"
    else:
        kind = "unknown"

    if hidden_chars >= 200:
        warnings.append(
            f"Page text includes {hidden_chars} white/low-contrast characters; verify for forged text layer"
        )
    if not languages:
        languages.add("en")
    full_text = "\n\n".join(f"<PAGE {p.number}>\n{p.text}" for p in pages)
    meta = DocumentMeta(
        doc_id=doc_id,
        filename=filename,
        sha256=sha256,
        size_bytes=size_bytes,
        page_count=len(pages),
        kind=kind,  # type: ignore[arg-type]
        has_tables=any_tables,
        languages=sorted(languages),
        warnings=warnings,
    )
    return CanonicalDocument(meta=meta, pages=pages, full_text=full_text)
