from __future__ import annotations

from pathlib import Path

import fitz
import pytest
from PIL import Image as PILImage

from app import ingest, layout, ocr
from app.models import Table, TableCell, Unit, Word


def _pdf_with_image_and_footer(tmp_path: Path) -> Path:
    img = tmp_path / "scan.png"
    PILImage.new("RGB", (600, 840), "white").save(img)
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, filename=str(img))
    page.insert_text(
        (40, 810),
        "Docusign Envelope ID: 12345678-aaaa-bbbb-cccc-1234567890ab footer text long enough for native layer",
        fontsize=9,
    )
    path = tmp_path / "scan_footer.pdf"
    doc.save(path)
    doc.close()
    return path


def test_page_needs_ocr_when_image_covers_page_even_with_native_footer(tmp_path: Path) -> None:
    pdf = _pdf_with_image_and_footer(tmp_path)
    doc = fitz.open(pdf)
    page = doc[0]
    words = page.get_text("words") or []
    chars = sum(len(str(w[4])) for w in words)
    assert chars >= 40
    assert ingest._page_needs_ocr(page, chars, len(words), page.rect.width, page.rect.height)
    doc.close()


def test_page_needs_ocr_false_for_native_text_page(tmp_path: Path) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    for i in range(12):
        page.insert_text((50, 80 + i * 20), "Native contract clause with sufficiently many characters on this page.")
    path = tmp_path / "native.pdf"
    doc.save(path)
    doc.close()
    doc = fitz.open(path)
    page = doc[0]
    words = page.get_text("words") or []
    chars = sum(len(str(w[4])) for w in words)
    assert chars > 200
    assert not ingest._page_needs_ocr(page, chars, len(words), page.rect.width, page.rect.height)
    doc.close()


def test_reading_order_uses_layout_block_order_not_y_coordinates() -> None:
    left_block = (0.0, 0.0, 0.45, 1.0)
    right_block = (0.50, 0.0, 1.0, 1.0)
    left = Unit(id="left", kind="line", text="left column first", bbox=(0.05, 0.70, 0.40, 0.73))
    right = Unit(id="right", kind="line", text="right column second", bbox=(0.55, 0.10, 0.90, 0.13))
    ordered = ingest._apply_reading_order([right, left], [(right_block, 1), (left_block, 0)])
    assert [u.id for u in ordered] == ["left", "right"]


def test_snap_table_cells_to_word_positions_not_regular_grid() -> None:
    table = Table(
        id="p1t1",
        bbox=(0.05, 0.05, 0.95, 0.95),
        n_rows=2,
        n_cols=2,
        rows=[["Territory", "India only"], ["Term", "3 years"]],
        cells=[
            TableCell(row=0, col=0, text="Territory", bbox=(0.10, 0.10, 0.20, 0.20)),
            TableCell(row=0, col=1, text="India only", bbox=(0.50, 0.10, 0.60, 0.20)),
            TableCell(row=1, col=0, text="Term", bbox=(0.10, 0.30, 0.20, 0.40)),
            TableCell(row=1, col=1, text="3 years", bbox=(0.50, 0.30, 0.60, 0.40)),
        ],
    )
    words = [
        Word(text="Territory", bbox=(0.08, 0.12, 0.22, 0.145)),
        Word(text="India", bbox=(0.55, 0.215, 0.62, 0.235)),
        Word(text="only", bbox=(0.64, 0.215, 0.72, 0.235)),
        Word(text="Term", bbox=(0.09, 0.61, 0.18, 0.64)),
        Word(text="3", bbox=(0.53, 0.715, 0.56, 0.74)),
        Word(text="years", bbox=(0.58, 0.715, 0.70, 0.74)),
    ]
    ingest.snap_table_cells_to_words([table], words)
    by_text = {c.text: c for c in table.cells}
    assert by_text["India only"].bbox == (0.55, 0.215, 0.72, 0.235)
    assert by_text["3 years"].bbox == (0.53, 0.715, 0.70, 0.74)
    assert by_text["Territory"].bbox == (0.08, 0.12, 0.22, 0.145)


def test_ocr_page_marks_low_confidence_lines_and_stores_scores(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    monkeypatch.setattr(
        ocr,
        "ocr_page",
        lambda img: (
            [
                {"text": "blurry clause", "bbox_px": [10, 10, 200, 40], "score": 0.42, "lang": "en"},
                {"text": "clear clause", "bbox_px": [10, 60, 200, 90], "score": 0.97, "lang": "en"},
            ],
            ["en"],
            [],
        ),
    )
    monkeypatch.setattr(layout, "structure_blocks_and_tables", lambda img, pno: ([], [], []))
    units, words, langs, warnings, ok, tables, blocks, low = ingest._ocr_page(page, 1, 595, 842)
    assert ok and langs == ["en"]
    assert low == [units[0].id]
    assert units[0].ocr_low_conf is True and units[0].confidence == 0.42
    assert units[1].ocr_low_conf is False and units[1].confidence == 0.97
    assert any("1 low-confidence OCR line" in w for w in warnings)
    doc.close()


def test_borderless_native_table_runs_layout_and_builds_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    for i, (x, text) in enumerate(
        [
            (60, "Territory"),
            (320, "India only"),
            (60, "Term"),
            (320, "3 years"),
            (60, "License Fee"),
            (320, "Rs 1,00,000"),
            (60, "Language"),
            (320, "Hindi"),
        ]
    ):
        page.insert_text((x, 100 + i * 25), text)
    path = tmp_path / "borderless.pdf"
    doc.save(path)
    doc.close()

    table = Table(
        id="p1t1",
        bbox=(0.05, 0.05, 0.95, 0.65),
        n_rows=2,
        n_cols=2,
        rows=[["Territory", "India only"], ["Term", "3 years"]],
        cells=[
            TableCell(row=0, col=0, text="Territory", bbox=(0.1, 0.1, 0.2, 0.12)),
            TableCell(row=0, col=1, text="India only", bbox=(0.5, 0.1, 0.6, 0.12)),
            TableCell(row=1, col=0, text="Term", bbox=(0.1, 0.14, 0.2, 0.16)),
            TableCell(row=1, col=1, text="3 years", bbox=(0.5, 0.14, 0.6, 0.16)),
        ],
    )
    blocks = [((0.05, 0.05, 0.95, 0.65), 0), ((0.05, 0.70, 0.95, 0.90), 1)]
    monkeypatch.setattr(layout, "structure_available", lambda: True)
    monkeypatch.setattr(layout, "structure_blocks_and_tables", lambda img, pno: ([table], blocks, []))
    canonical = ingest.ingest_pdf("doc1", path, "borderless.pdf")
    p = canonical.pages[0]
    assert canonical.meta.has_tables is True
    assert p.reading_order_source == "layout_blocks"
    row_units = [u for u in p.units if u.kind == "row"]
    assert [u.text for u in row_units] == ["Territory | India only", "Term | 3 years"]
    assert row_units[0].table_id == "p1t1"


def test_hindi_ocr_retry_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr, "paddle_available", lambda: True)
    calls: list[str] = []

    def fake_run(img, lang="en", rec_model=None):
        calls.append(lang)
        if lang == "hi":
            return [{"text": "नमस्ते अनुबंध", "bbox_px": [0, 0, 100, 20], "score": 0.95, "lang": "hi"}]
        return [{"text": "garbled ???", "bbox_px": [0, 0, 100, 20], "score": 0.4, "lang": "en"}]

    monkeypatch.setattr(ocr, "run_ocr", fake_run)
    img = PILImage.new("RGB", (200, 100), "white")
    lines, langs, warnings = ocr.ocr_page(img)
    assert calls == ["en", "hi"]
    assert langs == ["hi"]
    assert lines[0]["text"].startswith("नमस्ते")
    assert warnings == []
