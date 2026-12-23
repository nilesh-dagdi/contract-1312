from __future__ import annotations

from app.align import Aligner
from app.fields import FIELD_BY_ID
from app.llm import OllamaClient
from app.models import Candidate, Evidence, Page, Unit
from app.rules import _combined_av_blocks, _languages, _restrictions, _kind_rights
from app.verify import _final_value, _is_composed, _shape_ok, merge_field


def _page(text: str = "", units: list[tuple[str, tuple[float, float, float, float]]] | None = None) -> Page:
    if units is None:
        units = [(text, (0.1, 0.1, 0.9, 0.2))]
    us = [Unit(id=f"u{i}", kind="line", text=t, bbox=b) for i, (t, b) in enumerate(units)]
    return Page(number=1, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
                text="\n".join(t for t, _ in units), units=us)


def test_combined_dubbing_subtitling_only_grants_subtitling() -> None:
    p = _page(units=[
        ("DUBBING/SUBTITLING", (0.13, 0.30, 0.30, 0.31)),
        ("Licensee shall have the right, at its discretion, to subtitle the Licensed Programme(s) in English and/or Tamil at Licensee's sole cost.", (0.39, 0.30, 0.90, 0.34)),
    ])
    dubs, subs = _combined_av_blocks([p])
    assert dubs and dubs[0].value.startswith("Granted: no")
    assert subs and subs[0].value.startswith("Granted: yes")
    assert "English and/or Tamil" in subs[0].value


def test_authorized_language_label_beats_dubbing_languages() -> None:
    p = _page(
        "AUTHORIZED LANGUAGE(S) : Tamil.\n"
        "DUBBING/SUBTITLING : Licensee shall have the right to subtitle the Licensed Programme(s) in English and/or Tamil."
    )
    cands = _languages([p])
    assert cands
    assert "Tamil" in cands[0].value and "English" not in cands[0].value
    assert cands[0].note == "rule:licensed-language-priority"


def test_deleted_standard_term_clause_is_not_a_specific_restriction() -> None:
    p = _page(
        "The provisions of Clauses 2.3, 3.2(l), 13, 14 and 16 of the Standard Terms and Conditions shall not be applicable to this Agreement.\n"
        "Licensee may not overlay advertisements on top of the terrestrial television Exhibition of the Licensed Programme(s)."
    )
    cands = _restrictions([p])
    values = " ".join(c.value for c in cands)
    assert "shall not be applicable" not in values
    assert "overlay advertisements" in values


def test_structured_permitted_languages_wrapper_is_stripped() -> None:
    pl = FIELD_BY_ID["permitted_languages"]
    raw = "Granted: yes | Languages: Tamil; English | Conditions: subtitling at sole cost"
    assert _final_value(pl, raw) == "Tamil"


class _NoThinkClient(OllamaClient):
    def __init__(self) -> None:
        self._thinking_support = {}
        self.timeout = 30
        self.calls: list[dict] = []

    def supports_thinking(self, name: str) -> bool:
        return False

    def _chat_once(self, payload: dict, num_ctx: int) -> dict:
        self.calls.append(payload)
        return {"message": {"content": "{\"ok\": true}"}, "model": payload["model"]}


def test_chat_json_does_not_send_think_to_non_thinking_model() -> None:
    client = _NoThinkClient()
    out = client.chat_json("ordinary-model", [{"role": "user", "content": "hi"}], {"type": "object"}, 4096, think="medium")
    assert out["ok"] is True
    assert "think" not in client.calls[0]
    assert client.calls[0]["model"] == "ordinary-model"


def test_generic_rule_does_not_outrank_grounded_llm_reading() -> None:
    p = _page(
        "Rights: Free Television Rights.\n"
        "Licensee shall be permitted to broadcast and/or authorise the broadcast of the Licensed Programme(s)."
    )
    f = FIELD_BY_ID["kind_of_licensed_rights"]
    llm = Candidate(
        source="pass_f", value="Free Television Rights", confidence=0.8,
        quotes=[Evidence(page=1, quote="Rights: Free Television Rights")],
    )
    rule = Candidate(
        source="rule", value="broadcast and/or authorise the broadcast of the Licensed Programme(s)", confidence=0.82,
        quotes=[Evidence(page=1, quote="Licensee shall be permitted to broadcast and/or authorise the broadcast of the Licensed Programme(s)")],
        note="rule:kind-rights",
    )
    r = merge_field(f, [rule, llm], Aligner([p]), {1: p})
    assert r.value == "Free Television Rights"


def test_combined_av_negative_beats_grounded_llm() -> None:
    # A DUBBING/SUBTITLING row that only subtitler grants must flip dubbing to no,
    # even when a grounded LLM read says dubbing is granted.
    p = _page(units=[
        ("DUBBING/SUBTITLING", (0.13, 0.30, 0.30, 0.31)),
        ("Licensee shall have the right, at its discretion, to subtitle the Licensed Programme(s) in English and/or Tamil at Licensee's sole cost.", (0.39, 0.30, 0.90, 0.34)),
        ("Licensee shall, where necessary, dub or subtitle the Licensed Programme(s).", (0.13, 0.50, 0.90, 0.53)),
    ])
    f = FIELD_BY_ID["dubbing_rights"]
    dubs, _ = _combined_av_blocks([p])
    assert dubs and _is_composed(dubs[0])
    llm_yes = Candidate(
        source="pass_f", value="Granted: yes | Languages: all | Conditions: where necessary", confidence=0.8,
        quotes=[Evidence(page=1, quote="Licensee shall, where necessary, dub or subtitle the Licensed Programme(s).")],
    )
    r = merge_field(f, dubs + [llm_yes], Aligner([p]), {1: p})
    assert r.value.startswith("Granted: no")


def test_placeholder_values_are_not_reported_as_found() -> None:
    sln = FIELD_BY_ID["sub_licensee_name"]
    assert _final_value(sln, "not_found") == ""
    assert _final_value(sln, "N/A") == ""
    assert _final_value(sln, "Vasantham") == "Vasantham"


def test_explicit_dubbing_block_beats_combined_negative() -> None:
    # A separate, explicitly labelled "Dubbing Rights: Yes" row must override the
    # inferred "Granted: no" from a DUBBING/SUBTITLING combined row.
    p = _page(units=[
        ("DUBBING/SUBTITLING", (0.13, 0.30, 0.30, 0.31)),
        ("Licensee shall have the right to subtitle the Licensed Programme(s).", (0.39, 0.30, 0.90, 0.33)),
        ("Dubbing Rights", (0.13, 0.50, 0.30, 0.52)),
        ("Yes, dubbing in Hindi and Tamil", (0.39, 0.50, 0.90, 0.53)),
    ])
    dubs, _ = _combined_av_blocks([p])
    assert dubs and dubs[0].value.startswith("Granted: no")
    f = FIELD_BY_ID["dubbing_rights"]
    positive = Candidate(
        source="rule", value="Granted: yes | Languages: Hindi and Tamil | Conditions: n/a", confidence=0.86,
        quotes=[Evidence(page=1, quote="Yes, dubbing in Hindi and Tamil")], note="rule:dubbing-block",
    )
    r = merge_field(f, dubs + [positive], Aligner([p]), {1: p})
    assert r.value.startswith("Granted: yes")


def test_labeled_exclusivity_row_beats_generic_grant_clause() -> None:
    from app.rules import _exclusivity
    p = _page(
        "5. EXCLUSIVE/NON-EXCLUSIVE RIGHTS : Non-Exclusive Rights\n"
        "The Licensor hereby grants an exclusive license of the Rights in the Territory."
    )
    cands = _exclusivity([p])
    assert cands and cands[0].value == "Non-exclusive"
    assert cands[0].note == "rule:exclusivity-row"


def test_youtube_no_name_placeholder_is_rejected() -> None:
    yt = FIELD_BY_ID["youtube_channels"]
    assert not _shape_ok(yt, "YouTube deal | channel not named")
    assert _shape_ok(yt, "youtube.com/@vasantham")


def test_rights_deal_row_beats_generic_broadcast_prose() -> None:
    p = _page(units=[
        ("RIGHTS", (0.13, 0.40, 0.30, 0.412)),
        ("Free Television Rights (including Simulcast of terrestrial television on cable, IPTV and meWATCH platforms. - geoblocked)", (0.39, 0.40, 0.90, 0.45)),
        ("Licensee shall at all times during the Term be permitted to, in addition to the Rights granted hereunder, broadcast and/or authorise the broadcast of the Licensed Programme(s).", (0.13, 0.60, 0.90, 0.66)),
    ])
    cands = _kind_rights([p])
    block = next(c for c in cands if c.note == "rule:kind-block")
    assert "Free Television Rights" in block.value
    prose = [c for c in cands if c.note == "rule:kind-rights"]
    assert prose
    f = FIELD_BY_ID["kind_of_licensed_rights"]
    r = merge_field(f, cands + prose, Aligner([p]), {1: p})
    assert "Free Television Rights" in r.value
