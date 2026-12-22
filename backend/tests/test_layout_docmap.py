from __future__ import annotations

from pathlib import Path

from app.docmap import build_docmap
from app.fields import FIELD_BY_ID
from app.layout import _tables_from_result, parse_html_table
from app.models import Page, Unit
from app.security import validate_upload


def test_parse_html_table_rows() -> None:
    html = "<table><tr><td>Territory</td><td>India only</td></tr><tr><td colspan='2'>Excluded: Pakistan</td></tr></table>"
    rows = parse_html_table(html)
    assert rows == [["Territory", "India only"], ["Excluded: Pakistan"]]


def test_structure_result_to_table_cells() -> None:
    payload = {
        "width": 1000,
        "height": 2000,
        "parsing_res_list": [
            {
                "block_label": "table",
                "block_bbox": [100, 200, 900, 1000],
                "block_content": "<table><tr><td>Term</td><td>3 years</td></tr>"
                "<tr><td>Territory</td><td>India</td></tr></table>",
            }
        ],
    }
    tables = _tables_from_result(payload, 2)
    assert len(tables) == 1
    table = tables[0]
    assert table.id == "p2t1"
    assert table.n_rows == 2 and table.n_cols == 2
    assert table.rows[1] == ["Territory", "India"]
    assert len(table.cells) == 4
    assert table.cells[0].bbox[0] == 0.1
    assert table.cells[0].bbox[1] == 0.1


def _page() -> Page:
    units = [
        Unit(id="p1l1", kind="line", text="ARTICLE 3 GRANT OF RIGHTS", bbox=(0.1, 0.1, 0.8, 0.12)),
        Unit(
            id="p1l2",
            kind="line",
            text="Territory means India only, excluding Pakistan.",
            bbox=(0.1, 0.2, 0.9, 0.22),
        ),
        Unit(
            id="p1l3",
            kind="line",
            text="Notwithstanding the foregoing, the holdback supersedes the general window.",
            bbox=(0.1, 0.3, 0.9, 0.32),
        ),
    ]
    return Page(
        number=1,
        width=595,
        height=842,
        width_pt=595,
        height_pt=842,
        has_text=True,
        text="\n".join(u.text for u in units),
        units=units,
    )


def test_docmap_sections_definitions_overrides() -> None:
    dm = build_docmap([_page()])
    assert dm.sections
    assert dm.sections[0]["heading"].startswith("ARTICLE 3")
    assert any(d["term"] == "Territory" for d in dm.definitions)
    assert dm.overrides
    assert 1 in dm.pages_for(FIELD_BY_ID["territory"], [_page()])


def test_validate_upload_magic(tmp_path: Path) -> None:
    pdf = tmp_path / "ok.pdf"
    pdf.write_bytes(b"%PDF-1.7\nrest")
    assert validate_upload(pdf, ".pdf") is None
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    assert validate_upload(bad, ".pdf")
    png = tmp_path / "ok.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nrest")
    assert validate_upload(png, ".png") is None
