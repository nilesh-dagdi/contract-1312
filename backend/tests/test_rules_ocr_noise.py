from __future__ import annotations

from app.align import match_norm
from app.fields import FIELD_BY_ID
from app.models import Page, Table, TableCell, Unit
from app.rules import run_rules
from app.verify import _final_value, _shape_ok


def _page(text: str) -> Page:
    units = [Unit(id=f"p1l{i}", kind="line", text=line, bbox=(0.1, 0.1 + i * 0.02, 0.9, 0.11 + i * 0.02))
             for i, line in enumerate(text.splitlines()) if line.strip()]
    return Page(number=1, width=595, height=842, width_pt=595, height_pt=842,
                has_text=True, text=text, units=units)


def test_youtube_rule_ignores_email_handle() -> None:
    p = _page("Non-exclusive rights for 5(five) YouTube Channels and 5(five) Facebook Pages.\n"
              "In case of Licensor: EmailID-vinod.johri(@zee.com CC-sheenaz.patel@zee.com")
    assert run_rules([p])["youtube_channels"] == []


def test_sub_licensee_rule_ignores_generic_clauses() -> None:
    p = _page("The Licensee agrees that the Licensor may appoint a representative to visit the Licensee's and its\n"
              "sub-licensee(s) premises and any storage or transmission facilities used by them for the purpose of\n"
              "If any shortfall in payments is identified during the audit, the Licensee shall immediately pay.")
    assert run_rules([p])["sub_licensee_name"] == []


def test_territory_rule_skips_intimation_clause() -> None:
    p = _page("Licensed Territory Worldwide subject to availability region wise (which shall be intimated prior to execution of this Agreement.)")
    vals = [c.value for c in run_rules([p])["territory"]]
    assert vals
    assert vals[0].startswith("Worldwide")
    assert not any(v.lower().startswith("intimated") for v in vals)


def test_territory_shape_rejects_platform_and_definition_noise() -> None:
    assert _shape_ok(FIELD_BY_ID["territory"], "Pakistan only")
    assert not _shape_ok(
        FIELD_BY_ID["territory"],
        "Pakistan only OTT-Urduflix, YouTube and Facebook for Drama YOUTUBE 2 Nation Drama",
    )
    assert not _shape_ok(
        FIELD_BY_ID["territory"],
        "for reception and viewing in an intelligible form on a Mobile Device where",
    )


def test_exclusivity_final_value_trims_territory_prefix() -> None:
    raw = "For Pakistan only Exclusive AVOD & SVODfor Urduflx Non-exclusive for Youtube and Facebook."
    assert _final_value(FIELD_BY_ID["exclusivity"], raw) == (
        "Exclusive AVOD & SVODfor Urduflx Non-exclusive for Youtube and Facebook"
    )


def test_match_norm_repairs_ocr_amount_zero() -> None:
    assert "12 00 00 000" in match_norm("INR 12,00,00,00O/-")


def test_restrictions_value_stops_at_next_deal_label() -> None:
    raw = "Dubbing Rights Not permitted Sublicensing Rights Not permitted License Period 3 (three) years Start Date"
    assert _final_value(FIELD_BY_ID["specific_restrictions"], raw) == "Dubbing Rights Not permitted Sublicensing Rights Not permitted"


def test_term_shape_rejects_schedule_header_noise() -> None:
    assert not _shape_ok(FIELD_BY_ID["term"], "License Fee (SGD)")
    assert not _shape_ok(FIELD_BY_ID["term"], "See Schedule")
    assert _shape_ok(FIELD_BY_ID["term"], "3 (three) years from the Start Date")


def test_exclusivity_shape_rejects_sublicence_clause() -> None:
    assert not _shape_ok(FIELD_BY_ID["exclusivity"], "FilmKaravan is granted the rights to sub-license the content")
    assert _shape_ok(FIELD_BY_ID["exclusivity"], "Non-Exclusive")


def test_schedule_header_cells_do_not_pair_into_terms() -> None:
    cells = [
        TableCell(row=0, col=0, text="No", bbox=(0.1, 0.1, 0.15, 0.12)),
        TableCell(row=0, col=1, text="Programme Title", bbox=(0.16, 0.1, 0.3, 0.12)),
        TableCell(row=0, col=2, text="Duration", bbox=(0.31, 0.1, 0.4, 0.12)),
        TableCell(row=0, col=3, text="License Fee (SGD)", bbox=(0.41, 0.1, 0.55, 0.12)),
    ]
    table = Table(id="p1t1", bbox=(0.1, 0.1, 0.6, 0.2), n_rows=1, n_cols=4,
                  rows=[["No", "Programme Title", "Duration", "License Fee (SGD)"]], cells=cells)
    page = Page(number=1, width=595, height=842, width_pt=595, height_pt=842,
                has_text=True, text="", tables=[table])
    assert run_rules([page])["term"] == []


def test_schedule_table_extracts_term_and_fee() -> None:
    headers = ["No", "Programme Title", "Duration", "License Fee (SGD)", "License Period (FTA)"]
    data = ["1.", "Karuppu", "1 x 150 mins", "$17,000.00", "04 November 2026 - 03 November 2029"]
    cells = []
    for ri, row in enumerate([headers, data]):
        for ci, text in enumerate(row):
            cells.append(TableCell(row=ri, col=ci, text=text,
                                   bbox=(0.1 + ci * 0.15, 0.1 + ri * 0.03, 0.2 + ci * 0.15, 0.12 + ri * 0.03)))
    table = Table(id="p1t1", bbox=(0.1, 0.1, 0.9, 0.2), n_rows=2, n_cols=5,
                  rows=[headers, data], cells=cells)
    page = Page(number=1, width=595, height=842, width_pt=595, height_pt=842,
                has_text=True, text="", tables=[table])
    rules = run_rules([page])
    assert any("17,000" in c.value for c in rules["license_fees_payment_tranches"])
    assert any("2026" in c.value and "2029" in c.value for c in rules["term"])


def test_spaced_non_exclusive_stays_non_exclusive() -> None:
    assert _final_value(FIELD_BY_ID["exclusivity"], "Non- Exclusive") == "Non-exclusive"
    cells = [
        TableCell(row=0, col=0, text="Exclusivity", bbox=(0.1, 0.1, 0.3, 0.12)),
        TableCell(row=0, col=1, text="Non- Exclusive", bbox=(0.31, 0.1, 0.5, 0.12)),
    ]
    table = Table(id="p1t1", bbox=(0.1, 0.1, 0.5, 0.2), n_rows=1, n_cols=2,
                  rows=[["Exclusivity", "Non- Exclusive"]], cells=cells)
    page = Page(number=1, width=595, height=842, width_pt=595, height_pt=842,
                has_text=True, text="", tables=[table])
    assert [c.value for c in run_rules([page])["exclusivity"]] == ["Non-exclusive"]


def test_adjacent_value_prefers_language_for_subtitling() -> None:
    p = _page("Dubbing Rights\nNot permitted\nSubtitling Rights\nEnglish subject to availability\nSublicensing Rights\nNot permitted")
    vals = [c.value for c in run_rules([p])["subtitling_rights"]]
    assert "English subject to availability" in vals
    assert "Not permitted" not in vals


def test_flat_table_right_noise_rejected() -> None:
    assert not _shape_ok(FIELD_BY_ID["subtitling_rights"],
                         "Dubbing Rights Not permitted Subtitling Rights English subject to availability Sublicensing Rights Not permitted License Period 3 (three) years")


def test_strong_sub_license_restriction_is_present() -> None:
    p = _page("The Licensee shall not assign, transfer, or sub-license the Licensed Content, in whole or in part, to any third party without the prior written consent of the Licensor.")
    vals = run_rules([p])["specific_restrictions"]
    assert any("shall not assign" in c.value for c in vals)
    assert max(c.confidence for c in vals) >= 0.75


def test_consent_not_required_is_not_a_restriction() -> None:
    p = _page("Provided always that the Licensee's consent shall not be required for an assignment by the Licensor to any affiliate of the Licensor or to any successor by way of amalgamation or merger.")
    assert run_rules([p])["specific_restrictions"] == []

def test_subtitling_shape_accepts_language_and_rejects_termination_noise() -> None:
    assert _shape_ok(FIELD_BY_ID["subtitling_rights"], "English subject to availability")
    assert _shape_ok(FIELD_BY_ID["subtitling_rights"], "Not permitted")
    assert not _shape_ok(
        FIELD_BY_ID["subtitling_rights"],
        "alinLicensee's possessionorcontrolwhich hasbeencreatedduring theLicensed PeriodofthisAgreementincluding "
        "butnot limitedtosubtitled or dubbedversions,or in the possession orcontrolofany sub-Licensee",
    )
    assert not _shape_ok(
        FIELD_BY_ID["subtitling_rights"],
        "Dubbing Rights | Not permitted Subtitling Rights | English subject to availability",
    )
