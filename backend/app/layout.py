from __future__ import annotations

import re
import threading
import unicodedata
from html.parser import HTMLParser
from typing import Any

import numpy as np
from PIL import Image

from .config import get_settings
from .models import BBox, Table, TableCell

_engine: Any = None
_engine_lock = threading.Lock()


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("\u00ad", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def structure_available() -> bool:
    try:
        from paddleocr import PPStructureV3  # noqa: F401

        return True
    except Exception:
        return False


def _get_engine():
    global _engine
    if _engine is not None:
        return _engine
    with _engine_lock:
        if _engine is not None:
            return _engine
        from paddleocr import PPStructureV3

        cfg = get_settings()
        kwargs = dict(
            lang="en",
            text_detection_model_name=cfg.ocr_det_model,
            text_recognition_model_name=cfg.ocr_rec_model,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            use_formula_recognition=False,
            use_chart_recognition=False,
            use_seal_recognition=False,
            use_table_recognition=True,
            device="gpu" if cfg.ocr_use_gpu else "cpu",
        )
        try:
            _engine = PPStructureV3(**kwargs)
        except TypeError:
            kwargs.pop("device", None)
            _engine = PPStructureV3(**kwargs)
        return _engine


class _TableHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(_norm("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if any(self._row):
                self.rows.append(self._row)
            self._row = None


def parse_html_table(markup: str) -> list[list[str]]:
    parser = _TableHTML()
    try:
        parser.feed(markup or "")
        parser.close()
    except Exception:
        return []
    return [row for row in parser.rows if any(cell for cell in row)]


def _json_result(res: Any) -> dict:
    obj = getattr(res, "json", None)
    if callable(obj):
        obj = obj()
    if not isinstance(obj, dict):
        return {}
    inner = obj.get("res")
    return inner if isinstance(inner, dict) else obj


def _bbox(value, width: float, height: float) -> BBox:
    try:
        x0, y0, x1, y1 = (float(v) for v in value[:4])
    except Exception:
        return (0.0, 0.0, 0.0, 0.0)
    if width <= 0 or height <= 0:
        return (0.0, 0.0, 0.0, 0.0)
    return (
        round(max(0.0, min(1.0, x0 / width)), 5),
        round(max(0.0, min(1.0, y0 / height)), 5),
        round(max(0.0, min(1.0, x1 / width)), 5),
        round(max(0.0, min(1.0, y1 / height)), 5),
    )


def _tables_from_result(obj: dict, page_no: int) -> list[Table]:
    width = float(obj.get("width") or 0)
    height = float(obj.get("height") or 0)
    blocks = obj.get("parsing_res_list") or []
    out: list[Table] = []
    for block in blocks:
        if not isinstance(block, dict) or block.get("block_label") != "table":
            continue
        rows = parse_html_table(str(block.get("block_content") or ""))
        if not rows:
            continue
        tbox = _bbox(block.get("block_bbox") or [], width, height)
        if tbox[2] <= tbox[0] or tbox[3] <= tbox[1]:
            continue
        n_rows = len(rows)
        n_cols = max((len(r) for r in rows), default=0)
        if n_cols <= 0:
            continue
        x0, y0, x1, y1 = tbox
        cw = (x1 - x0) / n_cols
        rh = (y1 - y0) / n_rows
        cells: list[TableCell] = []
        clean_rows: list[list[str]] = []
        for ri, row in enumerate(rows):
            prow: list[str] = []
            for ci, text in enumerate(row):
                text = _norm(text)
                prow.append(text)
                if not text:
                    continue
                cb = (x0 + cw * ci, y0 + rh * ri, x0 + cw * (ci + 1), y0 + rh * (ri + 1))
                cells.append(
                    TableCell(
                        row=ri,
                        col=ci,
                        text=text,
                        bbox=(round(cb[0], 5), round(cb[1], 5), round(cb[2], 5), round(cb[3], 5)),
                    )
                )
            clean_rows.append(prow)
        out.append(
            Table(
                id=f"p{page_no}t{len(out) + 1}",
                bbox=tbox,
                n_rows=n_rows,
                n_cols=n_cols,
                rows=clean_rows,
                cells=cells,
            )
        )
    return out


def _fit_for_structure(arr: np.ndarray, max_side: int = 1600) -> np.ndarray:
    h, w = arr.shape[:2]
    if max(h, w) <= max_side:
        return arr
    scale = max_side / max(h, w)
    size = (max(1, int(w * scale)), max(1, int(h * scale)))
    img = Image.fromarray(arr).resize(size, Image.Resampling.LANCZOS)
    return np.asarray(img)


def _blocks_from_result(obj: dict) -> list[tuple[BBox, int]]:
    width = float(obj.get("width") or 0)
    height = float(obj.get("height") or 0)
    out: list[tuple[BBox, int]] = []
    for order, block in enumerate(obj.get("parsing_res_list") or []):
        if not isinstance(block, dict):
            continue
        bb = _bbox(block.get("block_bbox") or [], width, height)
        if bb[2] <= bb[0] or bb[3] <= bb[1]:
            continue
        out.append((bb, order))
    return out


def _predict(image: Any) -> tuple[dict, np.ndarray] | None:
    if not structure_available():
        return None
    arr = np.asarray(image)
    if arr.ndim != 3:
        return None
    arr = _fit_for_structure(arr)
    engine = _get_engine()
    results = engine.predict(arr)
    for res in results or []:
        obj = _json_result(res)
        if obj:
            return obj, arr
    return None


def structure_blocks_and_tables(image: Any, page_no: int) -> tuple[list[Table], list[tuple[BBox, int]], list[str]]:
    cfg = get_settings()
    if cfg.layout_engine.lower() not in ("pp-structure", "ppstructure", "paddle"):
        return [], [], []
    try:
        pred = _predict(image)
        if pred is None:
            return [], [], []
        obj, _ = pred
        tables = _tables_from_result(obj, page_no)
        blocks = _blocks_from_result(obj)
        return tables, blocks, []
    except Exception as exc:
        return [], [], [f"PP-Structure layout pass unavailable: {exc}"]


def structure_tables(image: Any, page_no: int) -> tuple[list[Table], list[str]]:
    tables, _blocks, warnings = structure_blocks_and_tables(image, page_no)
    return tables, warnings
