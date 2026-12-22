from __future__ import annotations

from pathlib import Path

import pytest

import app.readers as readers
from app.fields import FIELD_BY_ID, FIELDS
from app.models import Candidate, Evidence, Page, Unit


def _unit_page():
    u1 = Unit(id="p1u1", kind="line", text="INR 12,9O,OQQ", bbox=(0.1, 0.1, 0.9, 0.13), ocr_low_conf=True)
    u2 = Unit(id="p1u2", kind="line", text="clear text", bbox=(0.1, 0.14, 0.9, 0.17), ocr_low_conf=False)
    p = Page(number=1, width=1, height=1, width_pt=1, height_pt=1, has_text=False, ocr_used=True,
             text="INR 12,9O,OQQ\nclear text", llm_text="x", units=[u1, u2], low_conf_units=["p1u1"])
    return [p]


class _VlmClient:
    def __init__(self, transcription="INR 12,90,000", supports=True, has=True):
        self._t = transcription
        self._s = supports
        self._has = has
        self.image_calls = []

    def has_model(self, name):
        return self._has

    def chat_json(self, model, messages, schema, **kwargs):
        self.image_calls.append(kwargs.get("images"))
        if schema is readers.VISION_VERIFY_SCHEMA:
            return {"transcription": self._t, "supports": self._s, "reason": "r"}
        return {"fields": [{"field_id": f.id, "value": "INR 12,90,000", "status": "present",
                            "confidence": 0.8, "quotes": [{"text": self._t, "page": 1}]}
                           for f in FIELDS]}


@pytest.fixture(autouse=True)
def _fake_crop(monkeypatch):
    monkeypatch.setattr(readers, "crop_b64", lambda *a, **k: "ZmFrZQ==")


def test_ocr_repair_replaces_low_conf_units_then_applies() -> None:
    pages = _unit_page()
    client = _VlmClient(transcription="INR 12,90,000")
    warnings, repl = readers.ocr_repair(client, Path("."), Path("x.pdf"), pages, cfg=readers.get_settings(), max_units=5)
    assert repl == {(1, "p1u1"): "INR 12,90,000"}
    assert client.image_calls[0] == ["ZmFrZQ=="]
    n = readers.apply_ocr_replacements(pages, repl)
    assert n == 1
    assert pages[0].units[0].text == "INR 12,90,000"
    assert "12,90,000" in pages[0].text
    assert pages[0].low_conf_units == []


def test_ocr_repair_skips_without_vision_model() -> None:
    pages = _unit_page()
    client = _VlmClient(has=False)
    warnings, repl = readers.ocr_repair(client, Path("."), Path("x.pdf"), pages, cfg=readers.get_settings())
    assert repl == {}
    assert any("unavailable" in w for w in warnings)


def test_vision_verify_confirm_and_contradict() -> None:
    p = _unit_page()[0]
    f = FIELD_BY_ID["license_fees_payment_tranches"]
    cand = Candidate(source="pass_f", value="INR 12,90,000", confidence=0.8,
                     quotes=[Evidence(page=1, quote="INR 12,90,000", bbox=(0.1, 0.1, 0.9, 0.13), clause_id="p1u1")])
    ok = readers.vision_verify(_VlmClient(supports=True), Path("."), Path("x.pdf"), f, cand, [p], cfg=readers.get_settings())
    assert ok is not None and ok.source == "vision_verify" and ok.status == "present"
    bad = readers.vision_verify(_VlmClient(supports=False), Path("."), Path("x.pdf"), f, cand, [p], cfg=readers.get_settings())
    assert bad is not None and bad.status == "unclear" and bad.value == ""
    # no bbox -> nothing to verify
    nob = Candidate(source="pass_f", value="x", quotes=[Evidence(page=1, quote="x")])
    assert readers.vision_verify(_VlmClient(), Path("."), Path("x.pdf"), f, nob, [p], cfg=readers.get_settings()) is None


def test_vision_verify_cannot_tell_is_neutral() -> None:
    p = _unit_page()[0]
    f = FIELD_BY_ID["license_fees_payment_tranches"]
    cand = Candidate(source="pass_f", value="INR 12,90,000", confidence=0.8,
                     quotes=[Evidence(page=1, quote="INR 12,90,000", bbox=(0.1, 0.1, 0.9, 0.13), clause_id="p1u1")])
    client = _VlmClient(supports="cannot_tell")
    out = readers.vision_verify(client, Path("."), Path("x.pdf"), f, cand, [p], cfg=readers.get_settings())
    assert out is not None and out.status == "present" and "cannot_tell" in out.note


def test_full_vision_pass_respects_flag_and_groups() -> None:
    pages = [Page(number=n, width=1, height=1, width_pt=1, height_pt=1, has_text=False, text="t", llm_text="t")
             for n in range(1, 6)]
    client = _VlmClient()
    cfg = readers.get_settings().model_copy(update={"full_vision_pass": True})
    out = readers.read_full_vision(client, Path("."), Path("x.pdf"), pages, list(FIELDS), cfg=cfg, pages_per_call=2)
    assert "term" in out and out["term"].source == "full_vision"
    # 5 pages in groups of two -> 3 vision calls
    assert len(client.image_calls) == 3
    off = readers.get_settings().model_copy(update={"full_vision_pass": False})
    assert readers.read_full_vision(_VlmClient(), Path("."), Path("x.pdf"), pages, list(FIELDS), cfg=off) == {}
