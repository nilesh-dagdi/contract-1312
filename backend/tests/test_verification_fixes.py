from __future__ import annotations

from pathlib import Path

from app.align import Aligner
from app.fields import FIELD_BY_ID
from app.models import Candidate, Evidence, Page, Unit
from app.readers import _as_candidates
from app.rules import _fee_block, _label_value_blocks, _term_block
from app.rules import DUB_LABEL, SUB_LABEL
from app.rules import _sentences
from app.rules import _excluded_rights
from app.retrieve import excerpt_text
from app.verify import (
    _final_value,
    _fragment_evidence,
    _shape_ok,
    merge_field,
    similar,
    value_supported,
    values_agree,
)


def _page(text: str, units: list[tuple[str, tuple[float, float, float, float]]] | None = None) -> Page:
    if units is None:
        units = [(text, (0.1, 0.1, 0.9, 0.2))]
    us = [Unit(id=f"u{i}", kind="line", text=t, bbox=b) for i, (t, b) in enumerate(units)]
    return Page(number=1, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
                text="\n".join(t for t, _ in units), units=us)


# --- value_supported must not read the candidate's own value -----------------

def test_value_supported_does_not_use_candidate_value() -> None:
    p = _page("Territory | India only")
    a = Aligner([p])
    f = FIELD_BY_ID["territory"]
    c = Candidate(source="r3_text", value="India only and Nepal", confidence=0.95,
                  quotes=[Evidence(page=1, quote="Territory | India only and Nepal")])
    r = merge_field(f, [c], a, {1: p})
    assert r.checks["value_supported"] is False
    assert r.status == "needs_review"


def test_value_supported_true_when_page_really_supports_it() -> None:
    assert value_supported("India only", "Territory | India only")
    assert not value_supported("India only and Nepal", "Territory | India only")


# --- exclusivity must not flip non-exclusive to exclusive --------------------

def test_nonexclusive_never_becomes_exclusive() -> None:
    ex = FIELD_BY_ID["exclusivity"]
    for raw in ("Nonexclusive", "Non-exclusive", "Non exclusive", "The licence is nonexclusive"):
        assert _final_value(ex, raw) == "Non-exclusive", raw
    assert _final_value(ex, "Exclusive") == "Exclusive"


def test_nonexclusive_and_exclusive_do_not_agree() -> None:
    ex = FIELD_BY_ID["exclusivity"]
    assert similar("Nonexclusive", "Exclusive") == 0.0
    assert values_agree(ex, "Nonexclusive", "Exclusive") is False
    assert values_agree(ex, "Non-exclusive", "Non exclusive") is True


# --- excerpt_text must not truncate a page down to its marker ----------------

def test_excerpt_keeps_long_single_line_page() -> None:
    body = "Territory means India only and the Licensee shall not exploit outside India. " * 90
    p = Page(number=1, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
             text=body, llm_text="<PAGE 1>\n" + body)
    ex = excerpt_text([p], [1], char_budget=14000)
    assert "Territory means India only" in ex
    assert len(ex) > 1000


def test_excerpt_respects_budget_without_dropping_first_page() -> None:
    pages = []
    for i in range(1, 6):
        body = "filler " * 900
        pages.append(Page(number=i, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
                          text=body, llm_text=f"<PAGE {i}>\n{body}"))
    ex = excerpt_text(pages, [1, 2, 3, 4, 5], char_budget=12000)
    assert "<PAGE 1>" in ex
    assert len(ex) <= 12000 + 200


# --- judge candidates must carry their quote/page ----------------------------

def test_judge_quote_and_page_become_evidence() -> None:
    obj = {"field_id": "territory", "value": "India", "status": "present", "confidence": 0.9,
           "quote": "Territory | India", "page": 3, "reason": "ok"}
    c = _as_candidates([obj], [], "judge")["territory"]
    assert len(c.quotes) == 1
    assert c.quotes[0].page == 3
    assert c.quotes[0].quote == "Territory | India"


def test_missing_page_is_not_pinned_to_page_one() -> None:
    obj = {"field_id": "territory", "value": "India", "status": "present", "confidence": 0.9,
           "quotes": [{"text": "Territory | India", "page": 0}]}
    c = _as_candidates([obj], [1, 2, 3], "r3_text")["territory"]
    assert c.quotes == []


# --- values_agree must require the whole set, not any overlap ----------------

def test_values_agree_requires_full_set() -> None:
    lang = FIELD_BY_ID["permitted_languages"]
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    term = FIELD_BY_ID["term"]
    assert values_agree(lang, "Hindi, English", "Hindi, Tamil") is False
    assert values_agree(lang, "Hindi, English", "English, Hindi") is True
    assert values_agree(fee, "Rs. 1,00,000", "Rs. 1,00,000 and Rs. 5,00,000") is False
    assert values_agree(term, "3 years", "3 years and 2 years") is False
    assert values_agree(term, "3 years", "36 months") is True


# --- short queries must not locate -------------------------------------------

def test_short_query_does_not_locate() -> None:
    p = _page("the territory is india only")
    a = Aligner([p])
    assert a.locate("the", 1) is None
    assert a.locate("India", 1) is not None


# --- a fabricated quote must not borrow a bbox from unrelated text -----------

def test_subset_value_does_not_agree_with_full_value() -> None:
    et = FIELD_BY_ID["excluded_territory"]
    full = ("Air India and airlines originating from Sanctioned countries - North Korea, Russia, "
            "Belarus, and The Donetsk and Luhansk People's Republics, Crimea regions of Ukraine, "
            "Iran, Syria, Sudan, Cuba and Crimea and any other country that might come under "
            "sanction during the License Period")
    assert similar(full, "Air India") < 0.5
    assert values_agree(et, full, "Air India") is False


def test_fragment_evidence_covers_every_clause() -> None:
    p = _page("", units=[
        ("Original Language (Hindi and Tamil)", (0.1, 0.1, 0.9, 0.2)),
        ("English dubbing rights at licensee's cost", (0.1, 0.3, 0.9, 0.4)),
        ("Arabic dubbing rights specific to airlines in UAE", (0.1, 0.5, 0.9, 0.6)),
        ("Subtitling Rights for all international languages", (0.1, 0.7, 0.9, 0.8)),
    ])
    a = Aligner([p])
    value = ("Original Language (Hindi and Tamil), English dubbing rights at licensee's cost, "
             "Arabic dubbing rights specific to airlines in UAE, "
             "Subtitling Rights for all international languages")
    evs = _fragment_evidence(value, a, [])
    assert len(evs) == 4
    assert all(e.bbox for e in evs)


def test_term_block_captures_multiline_value() -> None:
    p = _page("", units=[
        ("License Period", (0.13, 0.36, 0.25, 0.37)),
        ("24 months starting no later than 1st August 2025 to 31st July 2027", (0.39, 0.357, 0.91, 0.371)),
        ("License Period for each Licensed Program(s)", (0.39, 0.383, 0.77, 0.396)),
        ("Maximum 12 months from the date of publishing of each Licensed", (0.39, 0.408, 0.96, 0.421)),
        ("Date of publishing of all Licensed Program should be no later than 31st", (0.39, 0.491, 0.96, 0.505)),
    ])
    cands = _term_block([p])
    assert len(cands) == 1
    assert "24 months" in cands[0].value
    assert "Maximum 12 months" in cands[0].value
    assert "Date of publishing" in cands[0].value


def test_partial_reading_is_not_a_conflict() -> None:
    p = _page("", units=[
        ("License Period", (0.13, 0.36, 0.25, 0.37)),
        ("24 months starting no later than 1st August 2025 to 31st July 2027", (0.39, 0.357, 0.91, 0.371)),
        ("Maximum 12 months from the date of publishing of each Licensed", (0.39, 0.408, 0.96, 0.421)),
    ])
    a = Aligner([p])
    f = FIELD_BY_ID["term"]
    full = "24 months starting no later than 1st August 2025 to 31st July 2027 Maximum 12 months from the date of publishing of each Licensed"
    cands = list(_term_block([p]))
    cands.append(Candidate(source="r3_text", value="24 months starting no later than 1st August 2025 to 31st July 2027",
                           confidence=1.0,
                           quotes=[Evidence(page=1, quote="24 months starting no later than 1st August 2025 to 31st July 2027")]))
    r = merge_field(f, cands, a, {1: p})
    assert r.value == full
    assert r.checks["conflict"] is False
    assert r.status == "present"


def test_fee_block_captures_tranches() -> None:
    p = _page("", units=[
        ("License Fees/Royalty", (0.13, 0.335, 0.30, 0.348)),
        ("USD 73, 000(Net of WHT)", (0.39, 0.328, 0.60, 0.341)),
        ("Payment Terms", (0.13, 0.368, 0.26, 0.381)),
        ("Licensee to pay signing amount of 25% i.e., USD 18,250 within 15 days", (0.39, 0.361, 0.95, 0.374)),
        ("The remaining payments shall be paid in 3 instalments", (0.39, 0.392, 0.82, 0.405)),
        ("1st instalment: USD 18,250 to be paid on or before 10th July 2025", (0.45, 0.406, 0.96, 0.420)),
        ("2nd instalment : USD 18,250 to be paid on or before 10th Sept", (0.45, 0.421, 0.92, 0.435)),
        ("3rd instalment : USD 18,250 to be paid on or before 10th Nov", (0.45, 0.452, 0.92, 0.466)),
        ("All payments are Net of WHT", (0.39, 0.499, 0.62, 0.512)),
        ("Material Delivery Schedule", (0.13, 0.522, 0.34, 0.535)),
        ("The Licensor shall deliver all the movies upon receipt from the Licensee", (0.39, 0.515, 0.96, 0.528)),
    ])
    cands = _fee_block([p])
    assert len(cands) == 1
    v = cands[0].value
    assert "USD 73" in v
    assert "1st instalment" in v
    assert "2nd instalment" in v
    assert "3rd instalment" in v
    assert "Material Delivery" not in v


def test_permitted_languages_keeps_only_original_language() -> None:
    pl = FIELD_BY_ID["permitted_languages"]
    composite = ("Original Language (Hindi and Tamil), English dubbing rights at licensee's cost, "
                 "Arabic dubbing rights specific to airlines in UAE, "
                 "Subtitling Rights for all international languages.")
    assert _final_value(pl, composite) == "Original Language (Hindi and Tamil)"
    assert values_agree(pl, composite, "Hindi and Tamil") is True
    assert values_agree(pl, composite, "English") is False


def test_interleaved_label_value_pairs_by_geometry() -> None:
    # value line sits slightly ABOVE its label, so reading order mismatches rows
    p = _page("", units=[
        ("Dubbing Rights", (0.13, 0.223, 0.25, 0.236)),
        ("Arabic and English dubbing rights at licensee's cost", (0.39, 0.216, 0.80, 0.229)),
        ("Subtitling Rights", (0.13, 0.259, 0.26, 0.273)),
        ("Yes, In English at Licensee's cost. Licensor to share English SRT file with", (0.39, 0.252, 0.96, 0.265)),
        ("Licensee. Subtitling Rights for all international languages.", (0.39, 0.268, 0.85, 0.281)),
    ])
    dub = _label_value_blocks(p, DUB_LABEL)
    sub = _label_value_blocks(p, SUB_LABEL)
    assert len(dub) == 1 and "Arabic" in dub[0][1]
    assert len(sub) == 1 and "international languages" in sub[0][1]
    assert "Arabic" not in sub[0][1]


def test_subtitling_shape_accepts_own_label_but_not_dubbing() -> None:
    sub = FIELD_BY_ID["subtitling_rights"]
    assert _shape_ok(sub, "Yes, In English at Licensee's cost. Licensor to share English SRT file with Licensee. Subtitling Rights for all international languages")
    assert not _shape_ok(sub, "Dubbing Rights Yes, In English at Licensee's cost. Licensor to share English SRT file with Licensee.")


def test_wrapped_clause_is_rejoined() -> None:
    p = _page("", units=[
        ("2.2", (0.15, 0.48, 0.18, 0.50)),
        ("The Licensee shall not have any right to dub or sub-title the Licensed", (0.20, 0.489, 0.88, 0.502)),
        ("Movie(s)/Licensed Program(s) in any language except as provided and agreed in the", (0.20, 0.507, 0.88, 0.520)),
        ("Commercial Terms.", (0.20, 0.524, 0.36, 0.537)),
    ])
    sents = _sentences(p)
    joined = [s for s in sents if "dub or sub-title" in s]
    assert joined
    assert "Commercial Terms" in joined[0]


def test_excluded_rights_composes_reservation_and_carveouts() -> None:
    p = _page("", units=[
        ("Notwithstanding any provisions of this Agreement to the contrary, the Licensor shall at all times retain all telecast rights and any rights of the Licensed Movie(s) on any channels/platform owned and/or operated by the Licensor or its affiliates or group companies.", (0.2, 0.09, 0.88, 0.21)),
        ("The rights not expressly granted under the Agreement by the Licensor to the Licensee shall be reserved by the Licensor at all times.", (0.2, 0.26, 0.88, 0.29)),
        ("These rights are limited to use within the aircraft environment, and do not include any public or commercial exhibition outside of the aircraft.", (0.27, 0.29, 0.88, 0.37)),
        ("The Licensee shall not be permitted to use such themes and background score forming a part of the Licensed Program(s) on a standalone basis.", (0.2, 0.84, 0.88, 0.88)),
        ("(v) the terms of the sub-license shall not in any way include the right to any other party and/or the right to further sub-license.", (0.2, 0.86, 0.88, 0.89)),
    ])
    cands = _excluded_rights([p])
    block = [c for c in cands if c.note == "rule:excluded-rights-block"]
    assert block, [c.note for c in cands]
    v = block[0].value
    assert "not expressly granted" in v
    assert "retained telecast" in v
    assert "outside aircraft" in v
    assert "standalone" in v
    assert "further sub-licensing" in v
    assert len(block[0].quotes) >= 4


def test_unlocatable_quote_is_not_replaced_by_value_match() -> None:
    p = _page("", units=[
        ("India is a country in South Asia.", (0.1, 0.1, 0.9, 0.2)),
        ("Territory | Nepal only", (0.1, 0.5, 0.9, 0.6)),
    ])
    a = Aligner([p])
    f = FIELD_BY_ID["territory"]
    c = Candidate(source="r3_text", value="India", confidence=0.95,
                  quotes=[Evidence(page=1, quote="Territory | India only")])
    r = merge_field(f, [c], a, {1: p})
    assert r.status != "present"
    assert r.checks["quote_located"] is False
