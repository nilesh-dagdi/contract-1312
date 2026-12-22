from __future__ import annotations

from app.align import Aligner
from app.docmap import build_docmap
from app.fields import FIELD_BY_ID
from app.models import Candidate, Evidence, Page, Unit
from app.typed import strip_other_rights, typed_equal, typed_value
from app.verify import (
    agreement_matrix,
    crossref_follow,
    keyword_audit,
    merge_field,
    needs_reconcile,
    out_of_window_quotes,
    quote_in_window,
    reconcile_field,
    values_agree,
)


def test_language_aliases_and_original_language_only() -> None:
    pl = FIELD_BY_ID["permitted_languages"]
    assert typed_equal(pl, "Odiya Language", "Odia") is True
    assert typed_equal(pl, "Hindi, English", "English and Hindi") is True
    assert typed_equal(pl, "Hindi, English", "Hindi, Tamil") is False
    assert typed_equal(pl, "all languages", "Hindi and Tamil") is None
    composite = "Original Language (Hindi and Tamil), English dubbing rights"
    assert strip_other_rights(composite) == "Original Language (Hindi and Tamil)"
    assert typed_equal(pl, composite, "Tamil, Hindi") is True


def test_dubbing_and_subtitling_typed_permission_and_languages() -> None:
    dub = FIELD_BY_ID["dubbing_rights"]
    assert typed_equal(dub, "Dubbing not permitted", "No dubbing rights") is True
    assert typed_equal(dub, "Dubbing permitted in Hindi and Tamil", "Hindi and Tamil dubbing allowed") is True
    assert typed_equal(dub, "Dubbing not permitted in Hindi", "Dubbing permitted in Hindi") is False
    assert typed_equal(dub, "Dubbing permitted in Hindi", "Dubbing permitted in Tamil") is False


def test_territory_exclusions_and_wildcards() -> None:
    terr = FIELD_BY_ID["territory"]
    assert typed_equal(terr, "India only", "Territory: India") is True
    assert typed_equal(terr, "India excluding Pakistan", "India except Pakistan") is True
    assert typed_equal(terr, "India excluding Pakistan", "India excluding Nepal") is False
    assert typed_equal(terr, "India", "India and Nepal") is False
    assert typed_equal(terr, "Worldwide", "All countries") is True
    assert typed_equal(terr, "Worldwide excluding India", "All territories except India") is True
    et = FIELD_BY_ID["excluded_territory"]
    full = ("Air India and airlines originating from Sanctioned countries - North Korea, Russia, "
            "Belarus, Iran, Syria, Sudan, Cuba")
    assert values_agree(et, full, "Air India") is False
    assert typed_equal(et, "All countries excluding India", "Worldwide other than India") is True


def test_amounts_currency_and_grouping_are_numeric() -> None:
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    assert typed_equal(fee, "INR 12,90,000 plus taxes", "Rs. 1,290,000 plus taxes") is True
    assert typed_equal(fee, "INR 12,90,000 and USD 5,000", "Rs 1290000 + $5,000") is True
    assert typed_equal(fee, "INR 12,90,000", "INR 12,90,001") is False
    assert typed_equal(fee, "USD 18,250", "INR 18,250") is False
    assert "1290000" in {n for _, n in typed_value(fee, "INR 12,90,000")["amounts"]}
    # Percentages alone are not amounts.
    assert typed_value(fee, "50% payable on signing")["amounts"] == ()


def test_durations_normalize_years_months_and_words() -> None:
    term = FIELD_BY_ID["term"]
    assert typed_equal(term, "1.5 years", "18 months") is True
    assert typed_equal(term, "3 years", "36 months") is True
    assert typed_equal(term, "three years", "3 years") is True
    assert typed_equal(term, "3 years", "3 years and 2 years") is False
    assert typed_equal(term, "perpetual", "in perpetuity") is True
    assert typed_value(term, "1.5 years (18 months)")["durations"] == ("m:18",)


def test_exclusivity_normalization() -> None:
    ex = FIELD_BY_ID["exclusivity"]
    assert typed_equal(ex, "Non exclusive", "Non-exclusive") is True
    assert typed_equal(ex, "Exclusive", "Non-exclusive") is False
    assert values_agree(ex, "Nonexclusive", "Exclusive") is False
    assert values_agree(ex, "Non-exclusive", "Non exclusive") is True


def test_layered_agreement_matrix_is_deterministic_and_typed() -> None:
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    primary = Candidate(source="pass_f", value="INR 12,90,000 plus taxes", confidence=0.8)
    cands = [
        primary,
        Candidate(source="rule", value="Rs. 1,290,000 plus taxes", confidence=0.9),
        Candidate(source="pass_t", value="INR 12,00,000 plus taxes", confidence=0.8),
        Candidate(source="r2_vision", value="Rs. 12,90,000 plus taxes", confidence=0.7),
        Candidate(source="judge", value="INR 1290000 plus taxes", confidence=0.8),
    ]
    m = agreement_matrix(fee, primary, cands)
    assert m["pass_f"] == "green"
    assert m["rules"] == "green"
    assert m["pass_t"] == "red"
    assert m["vision"] == "green"
    assert m["judge"] == "green"
    assert m["r3_text"] == "not_stated"
    assert m["human"] == "not_stated"
    assert agreement_matrix(fee, None, cands) == {k: "not_stated" for k in m}


def _mpage(number: int, text: str) -> Page:
    units = [Unit(id=f"p{number}u{i}", kind="line", text=ln, bbox=(0.1, 0.05 * i, 0.9, 0.05 * i + 0.04))
             for i, ln in enumerate(text.split("\n")) if ln.strip()]
    return Page(number=number, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
                text=text, llm_text=text, units=units)


def test_keyword_audit_finds_related_terms_and_reports_pages() -> None:
    pages = [_mpage(1, "The payment of the consideration is governed below."),
             _mpage(2, "Payment of the license fee INR 5,00,000 is due.")]
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    audit = keyword_audit(fee, pages)
    assert audit["found"] is True
    assert audit["pages"] == [1, 2]
    assert "payment" in audit["terms"] or "fee" in audit["terms"]
    absent = keyword_audit(FIELD_BY_ID["youtube_channels"], [_mpage(1, "satellite pay tv rights only")])
    assert absent["found"] is False


def test_quote_in_window_and_out_of_window_flagging() -> None:
    win = "2. GRANT\nThe territory is India only for three years."
    assert quote_in_window("The territory is India only", win) is True
    assert quote_in_window("payment due in Singapore", win) is False
    good = Candidate(source="pass_f", value="India only", confidence=0.8, window_id="A1",
                     quotes=[Evidence(page=1, quote="The territory is India only")])
    bad = Candidate(source="pass_f", value="Singapore", confidence=0.8, window_id="A1",
                    quotes=[Evidence(page=1, quote="payment due in Singapore")])
    flagged = out_of_window_quotes([good, bad], {"A1": win})
    assert not any(x.startswith("0:") for x in flagged)
    assert any(x.startswith("1:") for x in flagged)


class _ReconClient:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def chat_json(self, model, messages, schema, **kwargs):
        self.calls.append({"model": model, "messages": messages, "schema": schema, **kwargs})
        return self.resp


def _recon_cands():
    return [
        Candidate(source="pass_f", value="INR 12,90,000", confidence=0.8,
                  quotes=[Evidence(page=1, quote="License Fee: INR 12,90,000", clause_id="p1c1")]),
        Candidate(source="pass_t", value="INR 15,00,000", confidence=0.7,
                  quotes=[Evidence(page=2, quote="total consideration INR 15,00,000", clause_id="p2c1")]),
    ]


def test_needs_reconcile_fires_on_conflict_and_override() -> None:
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    cands = _recon_cands()
    assert needs_reconcile(fee, cands[0], cands) is True
    agree_only = [
        Candidate(source="pass_f", value="INR 12,90,000", confidence=0.8,
                  quotes=[Evidence(page=1, quote="x", clause_id="c1")]),
        Candidate(source="pass_t", value="Rs. 1,290,000", confidence=0.7,
                  quotes=[Evidence(page=1, quote="x", clause_id="c1")]),
    ]
    assert needs_reconcile(fee, agree_only[0], agree_only) is False
    over = Candidate(source="pass_f", value="INR 15,00,000", confidence=0.8, role="override",
                     quotes=[Evidence(page=1, quote="x", clause_id="c1")])
    assert needs_reconcile(fee, agree_only[0], agree_only + [over]) is True


def test_reconcile_field_uses_only_supplied_quotes_and_never_invents() -> None:
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    cands = _recon_cands()
    client = _ReconClient({
        "field_id": "license_fees_payment_tranches", "value": "INR 12,90,000",
        "status": "present", "supporting_quote_ids": ["q1"], "reason": "principal fee row wins",
        "_meta": {"model": "reconcile-model"},
    })
    out = reconcile_field(fee, cands, client, languages=["en"])
    assert len(client.calls) == 1
    assert client.calls[0]["schema"]["type"] == "object"
    user = client.calls[0]["messages"][1]["content"]
    assert "INR 12,90,000" in user and "INR 15,00,000" in user
    assert out.source == "reconcile" and out.status == "present"
    assert out.value == "INR 12,90,000"
    assert out.quotes and out.quotes[0].quote == "License Fee: INR 12,90,000"
    assert out.model == "reconcile-model"
    # fabricated quote id is ignored -> unclear, never invents evidence
    bad = _ReconClient({"field_id": fee.id, "value": "USD 999", "status": "present",
                         "supporting_quote_ids": ["q99"], "reason": "invented"})
    out2 = reconcile_field(fee, cands, bad, languages=["en"])
    assert out2.status != "present" and out2.quotes == []


def test_crossref_follow_resolves_two_hops_and_logs_chain() -> None:
    p = Page(number=1, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
             text="1.1 Grant\nThe rights are in the Territory as per Clause 5.\n5. Territory\nTerritory means India.",
             llm_text="x", units=[
                 Unit(id="u1", kind="line", text="1.1 Grant", bbox=(0.1, 0.1, 0.9, 0.12)),
                 Unit(id="u2", kind="line", text="The rights are in the Territory as per Clause 5.", bbox=(0.1, 0.13, 0.9, 0.15)),
                 Unit(id="u3", kind="line", text="5. Territory", bbox=(0.1, 0.17, 0.9, 0.19)),
                 Unit(id="u4", kind="line", text="Territory means India.", bbox=(0.1, 0.2, 0.9, 0.22)),
             ])
    dm = build_docmap([p])
    grant = next(c for c in dm.clauses if "as per Clause 5" in c.text)
    cand = Candidate(source="pass_f", value="rights in Territory", confidence=0.8,
                     quotes=[Evidence(page=1, quote=grant.text, clause_id=grant.id)])
    targets, chains = crossref_follow(FIELD_BY_ID["territory"], [cand], dm)
    assert any("India" in t.text for t in targets)
    assert chains and chains[0]["hops"] == 1
    assert chains[0]["target"] in {t.id for t in targets}


def test_merge_field_caps_single_v3_read_and_honours_reconcile() -> None:
    p = _mpage(1, "License Fee: INR 12,90,000 plus taxes.")
    a = Aligner([p])
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    only_f = [Candidate(source="pass_f", value="INR 12,90,000 plus taxes", confidence=0.9,
                         quotes=[Evidence(page=1, quote="License Fee: INR 12,90,000 plus taxes", clause_id="p1u1")])]
    r1 = merge_field(fee, only_f, a, {1: p})
    assert r1.checks["independent_reads"] == 1
    assert r1.status == "needs_review"
    # two independent reads (pass_f + rule table) that agree -> green
    two = only_f + [Candidate(source="rule", value="INR 12,90,000 plus taxes", confidence=0.92,
                               note="rule:table:fee",
                               quotes=[Evidence(page=1, quote="License Fee: INR 12,90,000 plus taxes", clause_id="p1u1")])]
    r2 = merge_field(fee, two, a, {1: p})
    assert r2.checks["independent_reads"] >= 2
    assert r2.status == "present"


def test_grounded_rule_stays_present_under_v3_despite_llm_phrasing() -> None:
    p = _mpage(1, "License Fee: INR 12,90,000 plus taxes.")
    a = Aligner([p])
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    rule = Candidate(source="rule", value="INR 12,90,000 plus taxes", confidence=0.92,
                     note="rule:fees-composed",
                     quotes=[Evidence(page=1, quote="License Fee: INR 12,90,000 plus taxes")])
    pass_f = Candidate(source="pass_f", value="USD 150,000", confidence=0.8, window_id="S1",
                       quotes=[Evidence(page=1, quote="USD 150,000")])
    pass_t = Candidate(source="pass_t", value="the licence fee", confidence=0.7, window_id="T:fees",
                       quotes=[Evidence(page=1, quote="License Fee")])
    win = {"S1": "USD 150,000 License Fee: INR 12,90,000 plus taxes.", "T:fees": "USD 150,000 License Fee: INR 12,90,000 plus taxes."}
    r = merge_field(fee, [rule, pass_f, pass_t], a, {1: p}, window_text_by_id=win)
    assert r.status == "present"
    assert r.value == "INR 12,90,000 plus taxes"
    assert r.note == ""
    assert r.checks["conflict"] is False
    assert r.checks["independent_reads"] < 2


def test_merge_field_triggers_reconcile_on_conflict() -> None:
    p = _mpage(1, "License Fee: INR 12,90,000 plus taxes.\nTotal consideration INR 15,00,000 elsewhere.")
    a = Aligner([p])
    fee = FIELD_BY_ID["license_fees_payment_tranches"]
    conflict = [
        Candidate(source="pass_f", value="INR 12,90,000 plus taxes", confidence=0.8,
                  quotes=[Evidence(page=1, quote="License Fee: INR 12,90,000 plus taxes")]),
        Candidate(source="pass_t", value="INR 15,00,000", confidence=0.8,
                  quotes=[Evidence(page=1, quote="Total consideration INR 15,00,000")]),
    ]
    no_recon = merge_field(fee, conflict, a, {1: p})
    assert no_recon.checks["conflict"] is True
    assert no_recon.status == "needs_review"

    client = _ReconClient({
        "field_id": fee.id, "value": "INR 12,90,000 plus taxes", "status": "present",
        "supporting_quote_ids": ["q1"], "reason": "principal fee row is the licence fee",
        "_meta": {"model": "recon"},
    })
    out = merge_field(fee, list(conflict), a, {1: p}, reconcile_client=client, languages=["en"])
    assert len(client.calls) == 1
    assert any(c.source == "reconcile" for c in out.candidates)
    # Reconcile resolves to amber, never silently green.
    assert out.status == "needs_review"


