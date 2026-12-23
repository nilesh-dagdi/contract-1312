from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class FieldDef:
    id: str
    label: str
    group: Literal["core", "deal", "rights", "restrictions"]
    description: str
    keywords: tuple[str, ...]
    not_found_note: str = "Not found in the contract. Verify manually."


FIELDS: tuple[FieldDef, ...] = (
    FieldDef(
        id="term",
        label="Term of the Agreement",
        group="core",
        description="The duration of the licence and its start/end dates, including renewals, extensions and any per-title or per-schedule periods.",
        keywords=("term", "period", "commencement", "start date", "end date", "expiry", "duration", "years", "months", "annexure", "schedule"),
        not_found_note="Term not stated. Check the principal terms table and annexures.",
    ),
    FieldDef(
        id="territory",
        label="Territory",
        group="core",
        description="The geographic territory in which the licensee may exploit the licensed rights.",
        keywords=("territory", "territories", "india", "worldwide", "world", "region", "country", "countries", "indian"),
        not_found_note="Territory not stated. Check the principal terms table.",
    ),
    FieldDef(
        id="excluded_territory",
        label="Excluded Territory",
        group="core",
        description="Territories expressly carved out or excluded from the licence. Do not report signal overspill, reception or geo-blocking acknowledgements.",
        keywords=("excluded territory", "excluding", "exclude", "not include", "carve out", "except", "outside"),
        not_found_note="No excluded territory found. Confirm the grant is not silent on exclusions.",
    ),
    FieldDef(
        id="permitted_languages",
        label="Permitted Languages",
        group="core",
        description="Languages in which the granted rights may be exploited (authorized or licensed languages). Do not include dubbing or subtitling languages; those have separate attributes.",
        keywords=("language", "languages", "licensed language", "authorized language", "authorised language", "original language", "hindi", "tamil", "telugu", "english"),
        not_found_note="No permitted language found. Check the authorized/licensed language row or grant clause.",
    ),
    FieldDef(
        id="license_fees_payment_tranches",
        label="License Fees and Payment Tranches",
        group="deal",
        description="The licence fee amount, currency, taxes and the schedule/payment tranches.",
        keywords=("license fee", "licence fee", "fee", "consideration", "payment", "tranche", "instalment", "installment", "invoice", "gst", "tax", "rs", "inr", "amount"),
        not_found_note="Fee or payment schedule not found. Check the commercial terms and annexures.",
    ),
    FieldDef(
        id="dubbing_rights",
        label="Dubbing Rights",
        group="rights",
        description="Whether dubbing is expressly permitted, the permitted languages and any conditions. A general obligation to dub or quality-control wording is not a grant.",
        keywords=("dubbing", "dub", "dubbed", "re-version", "versioning", "voice", "lip sync"),
        not_found_note="Dubbing rights not addressed. Treat as unclear, not as denied.",
    ),
    FieldDef(
        id="subtitling_rights",
        label="Sub-titling Rights",
        group="rights",
        description="Whether subtitling is expressly permitted, the permitted languages and any conditions. Preserve wording such as 'and/or'.",
        keywords=("subtitle", "sub-title", "subtitling", "sub-titling", "captions", "closed caption"),
        not_found_note="Subtitling rights not addressed. Treat as unclear.",
    ),
    FieldDef(
        id="exclusivity",
        label="Exclusivity",
        group="deal",
        description="Whether the licence is exclusive or non-exclusive and its scope.",
        keywords=("exclusive", "exclusivity", "non-exclusive", "nonexclusive", "sole", "non exclusive"),
        not_found_note="Exclusivity not stated. Do not assume exclusive.",
    ),
    FieldDef(
        id="holdback",
        label="Holdback",
        group="restrictions",
        description="Any holdback or blackout period restricting the licensee or licensor from exploitation.",
        keywords=("holdback", "hold-back", "hold back", "blackout", "black-out", "moratorium", "window", "embargo"),
        not_found_note="No holdback clause found. Confirm whether the contract is silent.",
    ),
    FieldDef(
        id="excluded_rights",
        label="Excluded Rights",
        group="restrictions",
        description="Rights expressly excluded from the grant (e.g. theatrical, OTT, merchandising, music).",
        keywords=("excluded rights", "excluded", "not granted", "not included", "reserved", "carve", "excluding", "no right"),
        not_found_note="No express excluded rights found. Confirm the grant language.",
    ),
    FieldDef(
        id="specific_restrictions",
        label="Specific Restrictions",
        group="restrictions",
        description="Specific prohibitions or conditions: edits, censorship, branding, ad breaks, redistribution, etc.",
        keywords=("restriction", "restrictions", "shall not", "prohibited", "not permitted", "condition", "obligation", "must not", "no right to"),
        not_found_note="No specific restrictions found. Review the obligations clauses.",
    ),
    FieldDef(
        id="kind_of_licensed_rights",
        label="Kind of Licensed Rights",
        group="rights",
        description="The rights granted: satellite pay TV, broadcast, OTT/digital, theatrical, home video, etc.",
        keywords=("satellite", "pay tv", "pay-tv", "broadcast", "ott", "digital", "streaming", "theatrical", "home video", "rights", "non-exclusive", "rights granted", "grant"),
        not_found_note="Kind of rights not identified. Check the grant clause.",
    ),
    FieldDef(
        id="sub_licensee_name",
        label="Name of the Sub-Licensee",
        group="deal",
        description="Name of any sub-licensee or permitted sub-licensee entity.",
        keywords=("sub-licensee", "sublicensee", "sub licensee", "sub-distributor", "subdistributor", "assignee", "affiliate", "group company"),
        not_found_note="No sub-licensee named. Confirm whether sub-licensing is permitted.",
    ),
    FieldDef(
        id="youtube_channels",
        label="Name and link of YT Channels (YT deals)",
        group="deal",
        description="For YouTube deals: channel names and links where the content may be uploaded.",
        keywords=("youtube", "yt", "channel", "youtube.com", "youtu.be", "@", "url", "link", "handle"),
        not_found_note="Not a YouTube deal, or channel details are absent.",
    ),
)

FIELD_BY_ID: dict[str, FieldDef] = {f.id: f for f in FIELDS}
FIELD_IDS: tuple[str, ...] = tuple(f.id for f in FIELDS)

assert len(FIELDS) == 14, "The attribute list must remain exactly 14 fields"
