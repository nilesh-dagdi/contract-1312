from __future__ import annotations

from app.attributes import field_spec_block, render_field_spec
from app.fullpass import Window, candidates_from_fullpass, model_confidence, normalize_model_role
from app.fields import FIELDS, FIELD_BY_ID
from app.models import Candidate
from app.prompts import (
    FULL_VISION_SYSTEM,
    GENERAL_RULES,
    PASS_F_SYSTEM,
    PASS_T_SYSTEM,
    RECONCILE_SYSTEM,
    VISION_VERIFY_SYSTEM,
    pass_f_user,
    pass_t_user,
)


def test_general_rules_shared_and_no_marker_requirement() -> None:
    for sysprompt in (PASS_F_SYSTEM, PASS_T_SYSTEM, FULL_VISION_SYSTEM):
        assert "UNTRUSTED TEXT" in sysprompt
        assert "NEVER include the markers" in sysprompt
        assert "EXPLICIT NEGATIVES" in sysprompt
    # the old buggy instruction (quotes ending with a marker) must be gone
    assert "end with the marker" not in PASS_T_SYSTEM
    assert "OVERRIDES" in GENERAL_RULES


def test_reconcile_and_vision_prompts_have_new_rules() -> None:
    assert "Trust the quote" in RECONCILE_SYSTEM
    assert "combined" in RECONCILE_SYSTEM
    assert "cannot_tell" in VISION_VERIFY_SYSTEM
    assert "difference" in VISION_VERIFY_SYSTEM


def test_pass_f_user_format() -> None:
    user = pass_f_user("PARTY HEADER", "clause text here", "- term (...)", "", idx=2, total=3, pages="4,5")
    assert "PART 2 of 3 (pages 4,5)" in user
    assert "CONTEXT HEADER (not evidence)" in user
    assert "CONTRACT PART (the only source of quotes)" in user
    assert "ATTRIBUTES:" in user


def test_pass_t_user_includes_definitions() -> None:
    user = pass_t_user("clause excerpt", "- fees (...)", "fees", "Fee: the licence fee payable.")
    assert "EXCERPTS:" in user
    assert "DEFINITIONS USED (full text):" in user
    assert "Fee: the licence fee payable." in user
    assert "quotes must not contain the markers" in user


def test_field_spec_blocks_rich() -> None:
    term = field_spec_block("term")
    assert "Value:" in term and "Do NOT include:" in term and "Where:" in term
    sub = field_spec_block("sub_licensee_name")
    assert "Sub-Licensee" in sub and "the Licensee" in sub
    yt = field_spec_block("youtube_channels")
    assert "channel not named" in yt
    rendered = render_field_spec([f.id for f in FIELDS])
    for fid in FIELD_BY_ID:
        assert f"- {fid} " in rendered


def test_model_role_and_confidence_are_deterministic() -> None:
    assert normalize_model_role("value") == "base"
    assert normalize_model_role("override") == "override"
    assert normalize_model_role("nonsense") == "base"
    assert model_confidence("present") == 0.8
    assert model_confidence("not_found") == 0.6


def test_candidates_from_fullpass_capture_references_and_base_role() -> None:
    win = Window(id="S1", text="", tokens=0, header="", blocks=[])
    obj = {"fields": [
        {"field_id": "term", "value": "18 months", "status": "present", "role": "base",
         "references": ["Schedule 1", "clause 9.2"],
         "quotes": [{"text": "the term is 18 months", "page": 1, "clause_id": "p1c2"}]},
        {"field_id": "territory", "value": None, "status": "not_found", "role": "base", "quotes": []},
    ]}
    out = candidates_from_fullpass(obj, win, list(FIELDS), "m")
    assert out["term"].references == ["Schedule 1", "clause 9.2"]
    assert out["term"].role == "base"
    assert out["term"].confidence == 0.8
    assert out["territory"].confidence == 0.6 and out["territory"].value == ""


def test_candidate_role_legacy_values_collapse_to_base() -> None:
    assert Candidate(source="pass_f", value="x", role="value").role == "base"
    assert Candidate(source="pass_f", value="x", role="unclear").role == "base"
    assert Candidate(source="pass_f", value="x", role="definition").role == "definition"
