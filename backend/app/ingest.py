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


def _image_coverage(page: fitz.Page, width_pt: float, height_pt: float) -> float:
    area = max(1.0, width_pt * height_pt)
    try:
        infos = page.get_image_info(xrefs=True) or []
    except Exception:
        infos = []
    rects = []
    for info in infos:
        try:
            b = info.get("bbox")
            r = fitz.Rect(b)
            r = r & fitz.Rect(0, 0, width_pt, height_pt)
            if r.width > 2 and r.height > 2:
                rects.append(r)
        except Exception:
            continue
    if not rects:
        return 0.0
    union_area = 0.0
    # Merge overlapping image rectangles to avoid double counting.
    rects.sort(key=lambda r: (r.x0, r.y0))
    active: list[fitz.Rect] = []
    for r in rects:
        merged = fitz.Rect(r)
        rest: list[fitz.Rect] = []
        for a in active:
            if merged.intersects(a):
                merged |= a
            else:
                rest.append(a)
        rest.append(merged)
        active = rest
    for r in active:
        union_area += max(0.0, r.width) * max(0.0, r.height)
    return union_area / area


def _page_needs_ocr(page: fitz.Page, native_chars: int, word_count: int,
                    width_pt: float, height_pt: float) -> bool:
    """Per-page OCR trigger: image coverage versus native text coverage.

    A scanned page can carry a native footer or e-signature stamp and still
    have more than 40 native characters, so the old character threshold
    misses it. Trigger OCR when most of the page is image and the text layer
    is sparse.
    """
    if native_chars < 20 and word_count < 8:
        return True
    coverage = _image_coverage(page, width_pt, height_pt)
    if coverage < 0.5:
        return False
    density = native_chars / max(1.0, (width_pt * height_pt) / 10000.0)
    return density < 5.0


def _looks_borderless_tabular(raw_blocks: list[dict]) -> bool:
    """Cheap native heuristic: several lines aligned in multiple x columns."""
    lines: list[tuple[float, float]] = []
    for block in raw_blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            txt = norm("".join(s.get("text", "") for s in line.get("spans", [])))
            if len(txt) < 2:
                continue
            try:
                x0 = float(line.get("bbox", (0, 0, 0, 0))[0])
            except Exception:
                continue
            lines.append((round(x0 / 8.0), len(txt)))
    if len(lines) < 3:
        return False
    clusters: dict[int, int] = {}
    for key, _ in lines:
        clusters[key] = clusters.get(key, 0) + 1
    return sum(1 for count in clusters.values() if count >= 2) >= 2


def _rows_from_lines(line_boxes: list[BBox]) -> list[list[BBox]]:
    rows: list[list[BBox]] = []
    for b in line_boxes:
        placed = False
        cy = (b[1] + b[3]) / 2.0
        for row in rows:
            ry0 = min(x[1] for x in row)
            ry1 = max(x[3] for x in row)
            if ry0 <= cy <= ry1:
                row.append(b)
                placed = True
                break
        if not placed:
            rows.append([b])
    rows.sort(key=lambda r: sum((x[1] + x[3]) / 2.0 for x in r) / len(r))
    return rows


def snap_table_cells_to_words(tables: list[Table], words: list[Word]) -> None:
    """Derive OCR/borderless table cell boxes from the actual word positions."""
    def toks(value: str) -> list[str]:
        return [t for t in re.findall(r"[a-z0-9]+", (value or "").lower()) if t]

    for table in tables:
        if not table.cells:
            continue
        inside_words = [
            w for w in words
            if table.bbox[0] <= (w.bbox[0] + w.bbox[2]) / 2 <= table.bbox[2]
            and table.bbox[1] <= (w.bbox[1] + w.bbox[3]) / 2 <= table.bbox[3]
        ]
        if len(inside_words) < 2:
            continue
        # Row anchors come from the detected table's cell geometry; actual word
        # boxes (never a regular grid) are assigned to rows by nearest center.
        row_boxes: dict[int, list[TableCell]] = {}
        for cell in table.cells:
            row_boxes.setdefault(cell.row, []).append(cell)
        row_centers = {
            ri: sum((c.bbox[1] + c.bbox[3]) / 2 for c in cells) / len(cells)
            for ri, cells in row_boxes.items()
        }
        cell_tokens = {id(c): toks(c.text) for c in table.cells}
        assigned: dict[int, list[Word]] = {}
        for w in inside_words:
            wt = re.sub(r"[^a-z0-9]", "", (w.text or "").lower())
            if not wt:
                continue
            wy = (w.bbox[1] + w.bbox[3]) / 2
            wx = (w.bbox[0] + w.bbox[2]) / 2
            ri = min(row_centers, key=lambda r: (abs(row_centers[r] - wy), r))
            candidates = row_boxes.get(ri) or []
            matches = []
            for c in candidates:
                ct = cell_tokens[id(c)]
                if any(wt == t or wt.startswith(t) or t.startswith(wt) for t in ct):
                    dist = abs((c.bbox[0] + c.bbox[2]) / 2 - wx)
                    matches.append((dist, c))
            if matches:
                chosen = min(matches, key=lambda x: x[0])[1]
            elif candidates:
                chosen = min(
                    candidates,
                    key=lambda c: abs((c.bbox[0] + c.bbox[2]) / 2 - wx),
                )
            else:
                continue
            assigned.setdefault(id(chosen), []).append(w)
        for cell in table.cells:
            ws = assigned.get(id(cell))
            if ws:
                cell.bbox = union([w.bbox for w in ws])


def _apply_reading_order(units: list[Unit], blocks: list[tuple[BBox, int]]) -> list[Unit]:
    """Order units by layout block order, preserving intra-block and table order."""
    if not blocks:
        return units
    ordered_blocks = sorted(blocks, key=lambda b: b[1])
    positioned: list[tuple[int, int, int, Unit]] = []
    for idx, u in enumerate(units):
        cx = (u.bbox[0] + u.bbox[2]) / 2.0
        cy = (u.bbox[1] + u.bbox[3]) / 2.0
        rank = len(ordered_blocks)
        for bi, (bb, _) in enumerate(ordered_blocks):
            if bb[0] - 0.005 <= cx <= bb[2] + 0.005 and bb[1] - 0.005 <= cy <= bb[3] + 0.005:
                rank = bi
                break
        positioned.append((rank, idx if rank == len(ordered_blocks) else 0, idx, u))
    positioned.sort(key=lambda x: (x[0], x[1], x[2]))
    return [x[3] for x in positioned]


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


def _ocr_page(page: fitz.Page, pno: int, width_pt: float, height_pt: float):
    from PIL import Image
    import numpy as np

    cfg = get_settings()
    zoom = cfg.pdf_render_dpi / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    lines, langs, warnings = ocr.ocr_page(img)
    units: list[Unit] = []
    words: list[Word] = []
    low_conf: list[str] = []
    for i, ln in enumerate(lines):
        x0, y0, x1, y1 = ln["bbox_px"]
        b = bbox_norm(x0 / zoom, y0 / zoom, x1 / zoom, y1 / zoom, width_pt, height_pt)
        if b[2] <= b[0] or b[3] <= b[1]:
            continue
        text = norm(ln["text"])
        if not text:
            continue
        conf = float(ln.get("score") or 0.0)
        uid = f"p{pno}u{i + 1}"
        is_low = conf < cfg.ocr_line_conf_min
        if is_low:
            low_conf.append(uid)
        units.append(Unit(id=uid, kind="line", text=text, bbox=b, confidence=conf, ocr_low_conf=is_low))
        for w in _tokens_with_boxes(text, b):
            words.append(Word(text=w.text, bbox=w.bbox))
    tables: list[Table] = []
    blocks: list[tuple[BBox, int]] = []
    if units:
        tables, blocks, layout_warnings = layout.structure_blocks_and_tables(np.asarray(img), pno)
        warnings.extend(layout_warnings)
        snap_table_cells_to_words(tables, words)
    if low_conf:
        warnings.append(
            f"Page {pno}: {len(low_conf)} low-confidence OCR line(s) marked for VLM repair"
        )
    ok = bool(units)
    return units, words, langs, warnings, ok, tables, blocks, low_conf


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
            raw_blocks = raw.get("blocks", [])
            for bi, block in enumerate(raw_blocks):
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
                    units.append(Unit(id=f"p{pno}l{li}", kind="line", text=text, bbox=b, block=bi))
                    if ocr.has_devanagari(text):
                        languages.add("hi")

            # Native pages: run layout detection for reading order and for
            # borderless tables whenever the page shows multi-column alignment.
            native_layout_applied = False
            native_multicol = _looks_borderless_tabular(raw_blocks)
            if (
                not tables
                and cfg.layout_native_tables
                and native_multicol
                and layout.structure_available()
            ):
                try:
                    import numpy as np

                    zoom = 150.0 / 72.0
                    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                    from PIL import Image

                    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                    ltables, lblks, lwarn = layout.structure_blocks_and_tables(np.asarray(img), pno)
                    warnings.extend(lwarn)
                    if lblks:
                        units = _apply_reading_order(units, lblks)
                        native_layout_applied = True
                    if ltables:
                        tables = ltables
                        exclusions = [(t.bbox, i) for i, t in enumerate(tables)]
                        snap_table_cells_to_words(tables, words)
                        table_boxes = [t.bbox for t in tables]
                        units = [
                            u for u in units
                            if not any(inside(u.bbox, tb) or overlap_ratio(u.bbox, tb) > 0.5 for tb in table_boxes)
                        ]
                        any_tables = True
                except Exception as exc:
                    warnings.append(f"Page {pno}: layout table detection failed: {exc}")

            ocr_used = False
            ocr_langs: list[str] = []
            low_conf_units: list[str] = []
            reading_source = "layout_blocks" if native_layout_applied else "native_blocks"
            if _page_needs_ocr(page, native_chars, len(words), width_pt, height_pt):
                if cfg.ocr_engine == "paddle":
                    try:
                        o_units, o_words, o_langs, o_warn, ok, o_tables, o_blocks, o_low = _ocr_page(
                            page, pno, width_pt, height_pt
                        )
                        warnings.extend(o_warn)
                        if ok:
                            units = _apply_reading_order(o_units, o_blocks)
                            words = o_words
                            tables = o_tables
                            low_conf_units = o_low
                            ocr_used = True
                            ocr_langs = o_langs
                            reading_source = "layout_blocks" if o_blocks else "ocr_order"
                            scanned_pages += 1
                            for lang in o_langs or ["en"]:
                                languages.add(lang)
                            if "hi" not in (o_langs or []):
                                languages.add("en")
                    except Exception as exc:
                        warnings.append(f"Page {pno}: OCR failed: {exc}")
                if not ocr_used:
                    warnings.append(f"Page {pno}: appears scanned and OCR produced no text")
            else:
                native_pages += 1
                native_text = " ".join(u.text for u in units)
                if any(ch.isascii() and ch.isalpha() for ch in native_text):
                    languages.add("en")
                if ocr.has_devanagari(native_text):
                    languages.add("hi")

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
                    low_conf_units=low_conf_units,
                    reading_order_source=reading_source,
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
