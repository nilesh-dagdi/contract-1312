from __future__ import annotations

from app.attributes import load_attributes
from app.docmap import DocMap, build_docmap, link_family
from app.fields import FIELD_IDS
from app.models import Page, Unit


def _page(number: int, texts: list[str]) -> Page:
    units = []
    for i, text in enumerate(texts):
        y = 0.05 + (i % 40) * 0.022
        units.append(Unit(id=f"p{number}l{i + 1}", kind="line", text=text, bbox=(0.1, y, 0.9, y + 0.015)))
    full = "\n".join(texts)
    return Page(number=number, width=1, height=1, width_pt=1, height_pt=1, has_text=True,
                text=full, llm_text=f"<PAGE {number}>\n{full}", units=units)


def test_clause_tree_numbering_and_parent_links() -> None:
    p = _page(1, [
        "1. GRANT OF RIGHTS",
        "1.1 Territory",
        "The Licensee may exploit the rights in the Territory.",
        "1.2 Term",
        "The Term is 2 years.",
    ])
    dm = build_docmap([p])
    by_text = {c.text: c for c in dm.clauses}
    h1 = by_text["1. GRANT OF RIGHTS"]
    h11 = by_text["1.1 Territory"]
    body = by_text["The Licensee may exploit the rights in the Territory."]
    assert h1.heading and h1.number == "1" and h1.kind == "clause"
    assert h11.heading and h11.number == "1.1" and h11.level == 2
    assert h11.parent_id == h1.id
    assert body.parent_id == h11.id
    assert h11.boxes == [h11.bbox]


def test_docmap_does_not_cap_at_300_clauses() -> None:
    texts = [f"Clause {i}: The Licensee shall comply with obligation number {i}." for i in range(360)]
    dm = build_docmap([_page(1, texts)])
    assert len(dm.clauses) == 360
    assert dm.truncated is False


def test_definitions_are_stored_in_full() -> None:
    long_body = " ".join(["licensed audio visual content"] * 120)
    p = _page(1, [f"Long Term means {long_body}."])
    dm = build_docmap([p])
    d = next(x for x in dm.definitions if x["term"] == "Long Term")
    assert len(d["definition"]) > 2000
    assert d["definition"].endswith("licensed audio visual content")
    assert d["clause_id"]


def test_overrides_link_to_clause_and_crossref_targets() -> None:
    p = _page(1, [
        "5.1 Payment",
        "The Licensee shall pay the fee under Clause 9.2 and Schedule 1.",
        "9.2 Fee",
        "The fee is INR 1,00,000.",
        "Notwithstanding Clause 9.2, the fee is INR 2,00,000.",
        "Schedule 1 - Payment",
        "Payment is due within 30 days.",
    ])
    dm = build_docmap([p])
    cl = {c.text: c for c in dm.clauses}
    cbody = cl["The Licensee shall pay the fee under Clause 9.2 and Schedule 1."]
    c92 = next(c for c in dm.clauses if c.number == "9.2")
    assert dm.resolve_reference("Clause 9.2").id == c92.id
    assert dm.resolve_reference("Article 99") is None
    assert dm.resolve_reference("Schedule 1").text.startswith("Schedule 1")
    assert dm.clauses.index(c92) in dm.crossref_targets(cbody)
    assert any(c.text.startswith("Schedule 1") for c in dm.clauses if c.kind == "schedule")
    ov = [o for o in dm.overrides if "Notwithstanding Clause 9.2" in o["text"]]
    assert ov and c92.id in ov[0]["target_ids"]
    assert ov[0]["clause_id"]


def test_family_linker_later_definition_wins() -> None:
    master = build_docmap([_page(1, [
        "1. DEFINITIONS",
        "Territory means India only.",
        "Fee is INR 1,00,000 under Clause 2.",
        "2. FEE",
        "Fee is INR 1,00,000.",
    ])])
    addendum = build_docmap([_page(2, [
        "1. AMENDMENT",
        "Territory means India and Nepal.",
        "The Fee is amended to read INR 2,00,000.",
    ])])
    combined = link_family([("master", master), ("addendum", addendum)])
    assert combined.documents == ["master", "addendum"]
    d = next(x for x in combined.definitions if x["term"] == "Territory")
    assert d["definition"] == "India and Nepal"
    assert d["doc_id"] == "addendum"
    assert d["overrides_definition_from"] == "master"
    assert all(c.doc_id in ("master", "addendum") for c in combined.clauses)


def test_attributes_yaml_covers_all_14_fields() -> None:
    attrs = load_attributes()
    assert set(attrs) == set(FIELD_IDS)
    for fid in FIELD_IDS:
        f = attrs[fid]
        assert f.keywords and f.synonyms and f.not_found_note and f.typed_schema
