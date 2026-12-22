from __future__ import annotations

import json
from pathlib import Path

from app.align import Aligner
from app.fields import FIELD_BY_ID
from app.models import Candidate, Page
from app.rules import run_rules
from app.verify import merge_field

FIXTURE = Path(__file__).parent / "fixtures" / "siddharth_deal_terms_pages.json"

EXPECTED = {
    "term": (
        "1.5 years (18 months) starting from the Start Date (on signing of the Agreement; "
        "Execution/Effective Date: October 9, 2026) and ending on the date specified in "
        "Annexure - B (Annexure - B in the extract does not list an end date) or until earlier "
        "termination. Runs allowed: 1 single run + 2 natural repeats "
        "(Original Run: Siddharth TV; Repeat: Sidharth Utsav)."
    ),
    "holdback": (
        "Time-band / competing-channel protection (daypart holdback): During the Term, the "
        "Licensor shall not license/authorize/permit telecast in Odia on any competing "
        "Odia-language satellite TV channel in India during: 7:00 PM - 8:00 PM (IST) "
        "(Original Run); 11:00 AM - 12:00 PM (IST) (Natural Repeat 1); "
        "1:00 PM - 2:00 PM (IST) (Natural Repeat 2)."
    ),
    "specific_restrictions": (
        "No assignment, transfer, or sub-licensing without prior written consent of the "
        "Licensor; No dubbing, translating, or subtitling into any other language except as "
        "expressly permitted; Licensee must confirm the Live Date in writing at least 15 days "
        "prior to going live, and confirm Start/End Dates prior to exploitation; Delivery is "
        "staged: 50% of episodes within 7 days of Tranche 1 receipt; 50% within 7 days of "
        "Tranche 2 receipt"
    ),
    "kind_of_licensed_rights": (
        "Non-exclusive Satellite Pay TV Rights for 1 cinematographic series "
        "(Baal Shiv, 215 episodes of 30 minutes each)."
    ),
    "permitted_languages": "Odiya Language",
    "license_fees_payment_tranches": (
        "License Fee: INR 12,90,000/- plus applicable taxes (Rs. 6,000/- per episode). "
        "Payment tranches: 50% payable upon execution of this Agreement; 50% payable within "
        "60 days from the payment of the first tranche. Delivery tranches: 50% of episodes "
        "within 7 days of Tranche 1 receipt; 50% within 7 days of Tranche 2 receipt."
    ),
    "excluded_rights": (
        "All rights in and to the Licensed Content, not expressly granted under this "
        "Agreement, shall at all times remain vested in and be retained by the Licensor"
    ),
}


def _pages() -> list[Page]:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [Page.model_validate(p) for p in raw]


def _merge(fid: str, pages: list[Page], extra: list[Candidate] | None = None):
    rules = run_rules(pages)
    cands = list(rules.get(fid, [])) + list(extra or [])
    return merge_field(FIELD_BY_ID[fid], cands, Aligner(pages), {p.number: p for p in pages})


def test_siddharth_all_seven_fields_exact_and_present() -> None:
    pages = _pages()
    for fid, expected in EXPECTED.items():
        result = _merge(fid, pages)
        assert result.status == "present", (fid, result.status, result.note)
        assert result.value == expected, (fid, result.value)
        assert result.note == "", (fid, result.note)
        assert result.checks["rules_consistent"] is True, fid
        assert result.checks["conflict"] is False, fid
        assert result.checks["quote_located"] is True, fid
        assert result.checks["value_supported"] is True, fid
        assert result.evidence, fid
        assert all(ev.bbox for ev in result.evidence), fid


def test_siddharth_composers_emit_grounded_rule_candidates() -> None:
    pages = _pages()
    rules = run_rules(pages)
    for fid in ("term", "holdback", "specific_restrictions",
                "kind_of_licensed_rights", "license_fees_payment_tranches"):
        composed = [c for c in rules[fid] if c.note.startswith("rule:") and c.note.endswith("-composed")]
        assert len(composed) == 1, (fid, [c.note for c in rules[fid]])
        assert composed[0].confidence >= 0.9
        assert composed[0].quotes


def test_siddharth_language_priority_suppresses_superset_conflict() -> None:
    pages = _pages()
    rivals = [
        Candidate(
            source="r3_text",
            value="[Hindi Language, Odiya Language]",
            confidence=1.0,
            quotes=[],
            status="present",
            note="r3_text",
        ),
        Candidate(
            source="r2_vision",
            value="Hindi Language",
            confidence=0.99,
            quotes=[],
            status="present",
            note="r2_vision",
        ),
    ]
    result = _merge("permitted_languages", pages, rivals)
    assert result.status == "present"
    assert result.value == "Odiya Language"
    assert result.checks["conflict"] is False
    assert result.checks["rules_consistent"] is True
    assert result.note == ""


def test_siddharth_composed_fee_suppresses_table_rule_conflict() -> None:
    pages = _pages()
    rival = Candidate(
        source="rule",
        value="INR 12,90,000/-",
        confidence=0.9,
        quotes=[],
        status="present",
        note="rule:table:fees:License Fee",
    )
    result = _merge("license_fees_payment_tranches", pages, [rival])
    assert result.status == "present"
    assert result.value == EXPECTED["license_fees_payment_tranches"]
    assert result.checks["rules_consistent"] is True
    assert result.checks["conflict"] is False


def test_specific_restrictions_has_four_items() -> None:
    result = _merge("specific_restrictions", _pages())
    assert result.value is not None
    assert result.value.startswith(
        "No assignment, transfer, or sub-licensing without prior written consent of the Licensor; "
    )
    assert "; No dubbing, translating, or subtitling into any other language except as expressly permitted; " in result.value
    assert "; Licensee must confirm the Live Date in writing at least 15 days prior to going live, " in result.value
    assert "; Delivery is staged: 50% of episodes within 7 days of Tranche 1 receipt; " in result.value
