from __future__ import annotations

from app.align import Aligner, match_norm
from app.models import Page, Unit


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
