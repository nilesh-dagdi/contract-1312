from __future__ import annotations

from app.align import Aligner, match_norm, strip_markers
from app.models import Page, Unit


def test_strip_markers_removes_clause_and_table_scaffolding() -> None:
    assert strip_markers("[[p2 | c3.1]] The Territory is India only") == "The Territory is India only"
    assert strip_markers("[TABLE p1t1] Term | 18 months") == "Term | 18 months"
    assert strip_markers("[[p9 | c5]] [[p9 | c6]]") == ""


def test_align_locates_quote_containing_markers() -> None:
    p = _page()
    a = Aligner([p])
    ev = a.locate("[[p1 | c2]] The Term of this Agreement shall be for a period of 1.5 years.", 1)
    assert ev is not None and ev.score >= 0.99
    assert "[[" not in ev.quote and "p1" not in ev.quote


def _page() -> Page:
    units = [
        Unit(id="p1l1", kind="line", text="Principal Terms", bbox=(0.1, 0.1, 0.5, 0.13)),
        Unit(id="p1l2", kind="line", text="The Term of this Agreement shall be for a period of 1.5 years.",
             bbox=(0.1, 0.2, 0.9, 0.23)),
    ]
    return Page(number=1, width=595, height=842, width_pt=595, height_pt=842,
                has_text=True, text="\n".join(u.text for u in units), units=units)


def test_match_norm_collapses_punctuation() -> None:
    assert match_norm("Non-Exclusive,  Satellite   Pay TV") == "non exclusive satellite pay tv"


def test_align_exact_quote() -> None:
    p = _page()
    a = Aligner([p])
    ev = a.locate("period of 1.5 years", 1)
    assert ev is not None
    assert ev.page == 1
    assert ev.bbox is not None
    assert ev.score >= 0.99
    assert 0.2 <= ev.bbox[1] <= 0.23


def test_align_fuzzy_quote() -> None:
    p = _page()
    a = Aligner([p])
    ev = a.locate("Term of this Agreement shall be for period of 1.5 year", 1)
    assert ev is not None
    assert ev.score > 0.8
