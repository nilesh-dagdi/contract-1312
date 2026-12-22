from __future__ import annotations

import re
import threading
import unicodedata
from typing import Any

import numpy as np
from PIL import Image

from .config import get_settings

_engines: dict[str, Any] = {}
_engine_lock = threading.Lock()
_devanagari = re.compile(r"[\u0900-\u097F]")


def paddle_available() -> bool:
    try:
        import paddleocr  # noqa: F401

        return True
    except Exception:
        return False


def _engine(lang: str, rec_model: str):
    key = f"{lang}:{rec_model}"
    with _engine_lock:
        if key in _engines:
            return _engines[key]
        from paddleocr import PaddleOCR

        cfg = get_settings()
        kwargs = dict(
            lang=lang,
            text_detection_model_name=cfg.ocr_det_model,
            text_recognition_model_name=rec_model,
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            device="gpu" if cfg.ocr_use_gpu else "cpu",
        )
        try:
            eng = PaddleOCR(**kwargs)
        except TypeError:
            kwargs.pop("device", None)
            eng = PaddleOCR(**kwargs)
        _engines[key] = eng
        return eng


def _extract_result(res: Any) -> dict[str, Any]:
    obj = res
    js = getattr(obj, "json", None)
    if callable(js):
        try:
            js = js()
        except Exception:
            js = None
    if isinstance(js, dict):
        obj = js
    if isinstance(obj, dict) and isinstance(obj.get("res"), dict):
        obj = obj["res"]
    if not isinstance(obj, dict):
        try:
            obj = dict(obj)
        except Exception:
            return {}
    return obj


def _boxes(obj: dict[str, Any]) -> list[list[float]]:
    polys = obj.get("rec_polys")
    if polys is None:
        polys = obj.get("dt_polys")
    boxes: list[list[float]] = []
    if polys is not None:
        for poly in polys:
            try:
                arr = np.asarray(poly, dtype=float).reshape(-1, 2)
                boxes.append([float(arr[:, 0].min()), float(arr[:, 1].min()), float(arr[:, 0].max()), float(arr[:, 1].max())])
            except Exception:
                boxes.append([0.0, 0.0, 0.0, 0.0])
        return boxes
    raw = obj.get("rec_boxes")
    if raw is not None:
        for b in raw:
            try:
                arr = np.asarray(b, dtype=float).ravel()
                boxes.append([float(arr[0]), float(arr[1]), float(arr[2]), float(arr[3])])
            except Exception:
                boxes.append([0.0, 0.0, 0.0, 0.0])
    return boxes


def run_ocr(img: Image.Image, lang: str = "en", rec_model: str | None = None) -> list[dict[str, Any]]:
    """Return OCR lines: [{text, bbox_px, score, lang}] in image pixel coords."""
    cfg = get_settings()
    rec = rec_model or (cfg.ocr_rec_model_hi if lang == "hi" else cfg.ocr_rec_model)
    eng = _engine(lang, rec)
    arr = np.asarray(img.convert("RGB"))
    try:
        results = eng.predict(arr)
    except Exception:
        results = eng.ocr(arr)
    lines: list[dict[str, Any]] = []
    if results is None:
        return lines
    if not isinstance(results, (list, tuple)):
        results = [results]
    for res in results:
        obj = _extract_result(res)
        texts = obj.get("rec_texts") or obj.get("texts") or []
        scores = obj.get("rec_scores") or obj.get("scores") or []
        boxes = _boxes(obj)
        for i, text in enumerate(texts):
            text = (text or "").strip()
            if not text:
                continue
            score = float(scores[i]) if i < len(scores) else 0.0
            bbox = boxes[i] if i < len(boxes) else [0, 0, 0, 0]
            lines.append({"text": text, "bbox_px": bbox, "score": score, "lang": lang})
    lines.sort(key=lambda x: (round(x["bbox_px"][1], 1), x["bbox_px"][0]))
    return lines


def has_devanagari(text: str) -> bool:
    return bool(_devanagari.search(text))


def ocr_page(img: Image.Image) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    """Run English first; retry with Hindi when it looks like Devanagari or scores are poor.

    Returns (lines, langs_used, warnings).
    """
    cfg = get_settings()
    warnings: list[str] = []
    if not paddle_available():
        warnings.append("PaddleOCR is not installed; scanned pages will be incomplete")
        return [], [], warnings

    en_lines = run_ocr(img, "en", cfg.ocr_rec_model)
    en_text = " ".join(x["text"] for x in en_lines)
    en_scores = [x["score"] for x in en_lines if x["score"] > 0]
    en_mean = sum(en_scores) / len(en_scores) if en_scores else 0.0

    langs = ["en"]
    lang_for_best = ["en"]
    best = en_lines
    if "hi" in cfg.ocr_lang_list and (has_devanagari(en_text) or en_mean < 0.80 or not en_lines):
        try:
            hi_lines = run_ocr(img, "hi", cfg.ocr_rec_model_hi)
            hi_text = " ".join(x["text"] for x in hi_lines)
            hi_scores = [x["score"] for x in hi_lines if x["score"] > 0]
            hi_mean = sum(hi_scores) / len(hi_scores) if hi_scores else 0.0
            langs.append("hi")
            chosen_hi = bool(
                hi_lines
                and (
                    (has_devanagari(hi_text) and not has_devanagari(en_text))
                    or hi_mean > en_mean + 0.02
                    or (not en_lines and hi_lines)
                )
            )
            if chosen_hi:
                best = hi_lines
                lang_for_best = ["hi"]
            elif has_devanagari(en_text) and has_devanagari(hi_text):
                lang_for_best = ["hi"]
        except Exception as exc:  # pragma: no cover - depends on installed models
            warnings.append(f"Hindi OCR pass failed: {exc}")

    return best, lang_for_best, warnings


def normalize_conf(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", text).strip()
