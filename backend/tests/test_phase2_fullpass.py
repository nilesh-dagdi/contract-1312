from __future__ import annotations

from app.config import get_settings
from app.docmap import build_docmap
from app.fields import FIELD_BY_ID, FIELD_IDS, FIELDS
from app.fullpass import (
    GROUP_FIELDS,
    GROUP_ORDER_F,
    build_blocks,
    build_pass_f_calls,
    build_windows,
    estimate_tokens,
    run_pass_f,
)
from app.models import Page, Unit, Word
from app.targeted import (
    _ordered_fields_t,
    build_targeted_excerpt,
    expand,
    rank_clauses,
    run_pass_t,
    targeted_selection,
)


def _page(number: int, texts: list[str], rows: list[tuple[str, str, str]] | None = None) -> Page:
    units: list[Unit] = []
    y = 0.05
    for i, text in enumerate(texts):
        units.append(Unit(id=f"p{number}l{i + 1}", kind="line", text=text, bbox=(0.1, y, 0.9, y + 0.015)))
        y += 0.02
    for j, (tid, rid, text) in enumerate(rows or []):
        units.append(Unit(id=rid, kind="row", text=text, bbox=(0.1, y, 0.9, y + 0.015), table_id=tid, row=j))
        y += 0.02
    full = "\n".join([t for t in texts] + [t for _, _, t in (rows or [])])
    return Page(number=number, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
                text=full, llm_text=f"<PAGE {number}>\n{full}", units=units)


def _long_doc() -> tuple[list[Page], object]:
    texts = [
        "1. DEFINITIONS",
        "Territory means India and Nepal.",
        "2. GRANT",
    ]
    for i in range(12):
        texts.append(f"2.{i + 1} The Licensee may exploit the Licensed Rights in the Territory under clause {i + 1}.")
    texts.append("Notwithstanding any other clause, the Licensee may not exploit the rights outside India.")
    p = _page(1, texts)
    return [p], build_docmap([p])


def test_single_pass_threshold_has_one_window_and_no_header() -> None:
    pages, dm = _long_doc()
    cfg = get_settings().model_copy(update={"single_pass_max_tokens": 100000, "window_tokens": 8000})
    windows = build_windows(pages, dm, cfg)
    assert len(windows) == 1
    assert windows[0].id == "S1"
    assert windows[0].header == ""
    assert "Territory means India and Nepal" in windows[0].text


def test_windowed_pass_has_overlap_second_shifted_pass_and_global_header() -> None:
    pages, dm = _long_doc()
    cfg = get_settings().model_copy(update={
        "single_pass_max_tokens": 200, "window_tokens": 150, "window_overlap_blocks": 1,
        "second_window_pass": True,
    })
    windows = build_windows(pages, dm, cfg)
    assert len(windows) >= 3
    assert any(w.id.startswith("A") for w in windows)
    assert any(w.id.startswith("B") for w in windows)
    assert all(w.header for w in windows)
    terr = next(w for w in windows if "The Licensee may exploit" in w.text)
    assert "Territory: India and Nepal" in terr.header
    assert "Override / precedence clauses" in terr.header
    assert "Parties" in terr.header or "Outline" in terr.header or "Full definitions" in terr.header
    # Overlap: neighbouring A windows share at least one clause marker.
    a_windows = [w for w in windows if w.id.startswith("A")]
    if len(a_windows) >= 2:
        ids0 = {b.id for b in a_windows[0].blocks}
        ids1 = {b.id for b in a_windows[1].blocks}
        assert ids0 & ids1


def test_table_is_atomic_and_never_split_inside_one_block() -> None:
    p = _page(1, ["1. TERMS"], rows=[("p1t1", "r0", "Territory | India only"), ("p1t1", "r1", "Term | 3 years")])
    dm = build_docmap([p])
    blocks = build_blocks(dm, 8000)
    table_blocks = [b for b in blocks if b.is_table]
    assert len(table_blocks) == 1
    assert "Territory | India only" in table_blocks[0].text
    assert "Term | 3 years" in table_blocks[0].text
    assert len(table_blocks[0].clause_ids) == 2


def test_every_group_and_attribute_runs_on_every_pass_f_window() -> None:
    pages, dm = _long_doc()
    cfg = get_settings().model_copy(update={
        "single_pass_max_tokens": 200, "window_tokens": 150, "second_window_pass": False,
    })
    windows = build_windows(pages, dm, cfg)
    calls = build_pass_f_calls(pages, dm, list(FIELDS), cfg, windows)
    assert len(calls) == len(windows) >= 2
    assert set(GROUP_FIELDS) == set(GROUP_ORDER_F)
    assert set(fid for group in GROUP_FIELDS.values() for fid in group) == set(FIELD_IDS)
    for call in calls:
        assert call.groups == GROUP_ORDER_F
        for fid in FIELD_IDS:
            assert fid in call.part or fid in call.user
            assert fid in call.user


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def chat_json(self, model, messages, schema, **kwargs):
        self.calls.append({"model": model, "messages": messages, "schema": schema, **kwargs})
        return {
            "fields": [
                {
                    "field_id": f.id,
                    "value": f"value-{f.id}",
                    "status": "present",
                    "role": "override" if f.id == "term" else "value",
                    "confidence": 0.8,
                    "notes": "n" * 250,
                    "quotes": [{"text": "Territory means India and Nepal.", "page": 1, "clause_id": "p1c1"}],
                }
                for f in FIELDS
            ],
            "_meta": {"model": model},
        }


def test_run_pass_f_calls_client_and_parses_candidates() -> None:
    pages, dm = _long_doc()
    cfg = get_settings().model_copy(update={"single_pass_max_tokens": 100000})
    client = _FakeClient()
    out, logs = run_pass_f(client, pages, dm, list(FIELDS), languages=["hi"], cfg=cfg)
    assert len(client.calls) == 1
    assert client.calls[0]["model"] == cfg.model_for(["hi"])
    assert client.calls[0]["num_predict"] == cfg.llm_num_predict
    assert client.calls[0]["seed"] == cfg.llm_seed
    assert len(logs) == 1
    for f in FIELDS:
        cand = out[f.id][0]
        assert cand.source == "pass_f" and cand.window_id == "S1"
        assert cand.value == f"value-{f.id}" and len(cand.notes) == 200
        assert cand.quotes and cand.quotes[0].page == 1
    assert out["term"][0].role == "override"


def _payment_doc():
    p = _page(1, [
        "1. GRANT OF RIGHTS",
        "1.1 Payment",
        "The Licensee shall pay the License Fee under Clause 1.4.",
        "1.2 Reporting",
        "This neighboring clause discusses reporting obligations only.",
        "1.3 Fee Definition",
        "Fee means the license fee payable under this Agreement.",
        "1.4 Fee Amount",
        "Notwithstanding Clause 1.4, the Fee is INR 2,00,000.",
    ])
    return [p], build_docmap([p])


def test_rank_clauses_prefers_fee_clauses() -> None:
    _, dm = _payment_doc()
    f = FIELD_BY_ID["license_fees_payment_tranches"]
    picked = rank_clauses(dm.clauses, f, 3)
    texts = [dm.clauses[i].text for i in picked]
    assert any("License Fee" in t or "Fee is INR" in t or t.startswith("Fee means") for t in texts)


def test_expand_adds_neighbors_override_definition_and_crossref() -> None:
    _, dm = _payment_doc()
    idx = next(i for i, c in enumerate(dm.clauses) if "shall pay the License Fee" in c.text)
    fee_idx = next(i for i, c in enumerate(dm.clauses) if c.number == "1.4")
    expanded = expand(dm.clauses, [idx, fee_idx], dm)
    texts = {c.text for c in expanded}
    assert any("1.1 Payment" == t for t in texts)
    assert any("1.2 Reporting" == t for t in texts)
    assert any(c.text.startswith("Fee means") for c in expanded)
    assert any("Notwithstanding Clause 1.4" in c.text for c in expanded)
    assert any("Fee is INR 2,00,000" in c.text for c in expanded)


def test_targeted_excerpt_budget_drops_only_low_ranked_expansions() -> None:
    texts = []
    for i in range(14):
        texts.append(
            f"{i + 1}. Payment obligation {i + 1}: the Licensee shall pay the License Fee and "
            f"tranche amount INR {1000 + i}, subject to invoice and tax conditions."
        )
    p = _page(1, texts)
    dm = build_docmap([p])
    f = FIELD_BY_ID["license_fees_payment_tranches"]
    full = targeted_selection(dm, f, budget_tokens=100000, top_k=2)
    picked_idx = set(rank_clauses(dm.clauses, f, 2))
    picked_ids = {dm.clauses[i].id for i in picked_idx}
    picked_tokens = estimate_tokens(
        "\n\n".join(f"[[p1 | c{dm.clauses[i].number}]]\n{dm.clauses[i].text}" for i in picked_idx)
    )
    small = targeted_selection(dm, f, budget_tokens=picked_tokens + 15, top_k=2)
    small_ids = {c.id for c in small}
    assert picked_ids <= small_ids
    assert len(small) < len(full)
    excerpt = build_targeted_excerpt(dm, f, budget_tokens=picked_tokens + 15, top_k=2)
    assert len(excerpt) <= (picked_tokens + 15) * 4 + 10
    for i in picked_idx:
        assert dm.clauses[i].text in excerpt


def test_pass_t_has_five_group_calls_with_different_order_from_f() -> None:
    _, dm = _payment_doc()
    fids = [f.id for f in FIELDS]
    assert [f.id for f in _ordered_fields_t(list(FIELDS), "parties_channels")] == [
        "youtube_channels", "sub_licensee_name"
    ]
    client = _FakeClient()
    out, logs = run_pass_t(client, [dm.clauses[0]] and _payment_doc()[0], dm, list(FIELDS), cfg=get_settings())
    # Fake returns all 14 fields; only the group's fields are accepted per call.
    assert len(client.calls) == 5
    assert len(logs) == 5
    first_user = client.calls[0]["messages"][1]["content"]
    assert first_user.index("youtube_channels") < first_user.index("sub_licensee_name")
    assert first_user.index("parties_channels")
    # Out has candidates from the final group for its fields.
    assert out["youtube_channels"][0].source == "pass_t"
    assert any(fid in out for fid in fids)
