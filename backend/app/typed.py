from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from .fields import FieldDef

_LANG_ALIASES: dict[str, str] = {
    "hindi": "hi", "english": "en", "tamil": "ta", "telugu": "te",
    "odia": "or", "odiya": "or", "oriya": "or", "malayalam": "ml",
    "kannada": "kn", "marathi": "mr", "bengali": "bn", "bangla": "bn",
    "gujarati": "gu", "punjabi": "pa", "urdu": "ur", "assamese": "as",
    "bhojpuri": "bho", "arabic": "ar", "spanish": "es", "french": "fr",
    "mandarin": "zh", "chinese": "zh", "nepali": "ne", "sanskrit": "sa",
    "konkani": "kok", "kashmiri": "ks", "sindhi": "sd", "manipuri": "mni",
    "dogri": "doi", "maithili": "mai", "tulu": "tcy", "rajasthani": "raj",
    "haryanvi": "bgc", "bengali": "bn", "telugu": "te", "tamil": "ta",
}

_COUNTRY_ALIASES: dict[str, str] = {
    "india": "IN", "indian": "IN", "pakistan": "PK", "nepal": "NP",
    "bangladesh": "BD", "sri lanka": "LK", "bhutan": "BT", "maldives": "MV",
    "united states": "US", "united states of america": "US", "usa": "US",
    "u.s.a.": "US", "america": "US", "united kingdom": "GB", "uk": "GB",
    "u.k.": "GB", "great britain": "GB", "uae": "AE", "united arab emirates": "AE",
    "singapore": "SG", "canada": "CA", "australia": "AU", "new zealand": "NZ",
    "china": "CN", "japan": "JP", "south korea": "KR", "korea": "KR",
    "malaysia": "MY", "indonesia": "ID", "thailand": "TH", "vietnam": "VN",
    "south africa": "ZA", "nigeria": "NG", "kenya": "KE", "saudi arabia": "SA",
    "qatar": "QA", "kuwait": "KW", "bahrain": "BH", "oman": "OM",
    "turkey": "TR", "turkiye": "TR", "russia": "RU", "ukraine": "UA",
    "belarus": "BY", "iran": "IR", "iraq": "IQ", "syria": "SY", "sudan": "SD",
    "cuba": "CU", "north korea": "KP", "crimea": "UA-CR", "hong kong": "HK",
    "taiwan": "TW", "europe": "EU", "asia": "AS", "africa": "AF",
    "worldwide": "WORLD", "world wide": "WORLD", "world": "WORLD",
    "global": "WORLD", "globe": "WORLD", "international": "WORLD",
    "all territories": "WORLD", "all countries": "WORLD",
}

_WORD_NUM: dict[str, float] = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}

_DURATION_RE = re.compile(
    r"\b(?:(\d+(?:\.\d+)?)\s*|"
    r"(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|"
    r"fifty|sixty|seventy|eighty|ninety|hundred|a|an)\s+)"
    r"(years?|yrs?|months?|mos?|weeks?|days?)\b",
    re.I,
)
_AMT_PREFIX_RE = re.compile(
    r"(?:(?:rs\.?|inr|usd|eur|gbp|sgd|aed|aud|cad|\u20b9|\$|\u20ac|\u00a3)\s*)"
    r"(\d[\d,]*(?:\.\d+)?)",
    re.I,
)
_AMT_GROUPED_RE = re.compile(r"\b(\d{1,3}(?:,\d{2,3})+)\b")
_CURRENCY_RE = re.compile(r"(?:(rs\.?|inr|\u20b9)|(usd|\$)|(eur|\u20ac)|(gbp|\u00a3)|(sgd|s\$)|(aed|aud|cad))", re.I)


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


def _split_top_level(value: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in value or "":
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if depth == 0 and ch in ",;":
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    parts.append("".join(buf).strip())
    return [p for p in parts if p]


def strip_other_rights(value: str) -> str:
    parts = _split_top_level(value)
    if len(parts) < 2:
        return value
    keep = [p for p in parts if not re.search(r"\b(?:dubb?ing|dubb?ed|sub-?titl(?:e|ing|es)?|sub-?titled|captions?)\b", p, re.I)]
    return ", ".join(keep).strip(" .,;|") if keep else value


def _languages(value: str) -> set[str]:
    low = _nfkc(value).lower()
    out: set[str] = set()
    for name, code in _LANG_ALIASES.items():
        if re.search(rf"\b{re.escape(name)}\b", low):
            out.add(code)
    if re.search(r"\b(?:all|any|every)\s+(?:international\s+)?languages?\b|\binternational\s+languages?\b|\ball\s+languages?\b", low):
        out = {"*"}
    return out


def _territories(value: str) -> tuple[set[str], set[str]]:
    low = _nfkc(value).lower()
    base_txt = low
    excl_txt = ""
    m = re.search(r"\b(?:excluding|except(?:ing)?|other\s+than|not\s+including|carve[- ]?out(?:s)?|outside)\b", low)
    if m:
        base_txt, excl_txt = low[: m.start()], low[m.start():]
    base: set[str] = set()
    excl: set[str] = set()
    for target, txt in ((base, base_txt), (excl, excl_txt)):
        for name, code in sorted(_COUNTRY_ALIASES.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", txt):
                target.add(code)
    return base, excl


def _num_norm(raw: str) -> str:
    s = raw.replace(",", "")
    try:
        d = Decimal(s)
        if d == d.to_integral_value():
            return format(d.quantize(Decimal(1)), "f")
        return format(d.normalize(), "f")
    except (InvalidOperation, ValueError):
        return s


def _amounts(value: str) -> set[tuple[str, str]]:
    text = _nfkc(value)
    out: set[tuple[str, str]] = set()
    seen_spans: list[tuple[int, int]] = []
    for m in _AMT_PREFIX_RE.finditer(text):
        start = m.start(1)
        end = m.end(1)
        seen_spans.append((m.start(), end))
        prefix = text[max(0, m.start()):start]
        cm = _CURRENCY_RE.search(prefix)
        cur = ""
        if cm:
            if cm.group(1):
                cur = "INR"
            elif cm.group(2):
                cur = "USD"
            elif cm.group(3):
                cur = "EUR"
            elif cm.group(4):
                cur = "GBP"
            elif cm.group(5):
                cur = "SGD"
            elif cm.group(6):
                cur = "AED"
        out.add((cur, _num_norm(m.group(1))))
    for m in _AMT_GROUPED_RE.finditer(text):
        if any(a <= m.start() < b for a, b in seen_spans):
            continue
        out.add(("", _num_norm(m.group(1))))
    return out


def _durations(value: str) -> set[str]:
    text = _nfkc(value)
    out: set[str] = set()
    for m in _DURATION_RE.finditer(text):
        raw = m.group(1)
        if raw is None:
            raw = str(_WORD_NUM.get((m.group(2) or "").lower(), ""))
            if not raw:
                continue
        try:
            n = float(raw)
        except ValueError:
            continue
        unit = m.group(3).lower()
        if unit.startswith("y"):
            out.add(f"m:{n * 12:g}")
        elif unit.startswith("m"):
            out.add(f"m:{n:g}")
        elif unit.startswith("w"):
            out.add(f"d:{n * 7:g}")
        else:
            out.add(f"d:{n:g}")
    if re.search(r"\b(?:perpetuit(?:y|ies)|perpetual|in\s+perpetuity)\b", text, re.I):
        out.add("m:inf")
    return out


def _exclusivity(value: str) -> str:
    low = _nfkc(value).lower()
    if re.search(r"\b(?:non[\s-]*exclusive|nonexclusive|not\s+exclusive)\b", low):
        return "non-exclusive"
    if re.search(r"\bexclusive\b", low):
        return "exclusive"
    return ""


def _permission(value: str) -> str:
    low = _nfkc(value).lower()
    if re.search(r"\b(?:no\s+(?:\w+\s+){0,4}rights?|no\s+right|not\s+permitted|not\s+allowed|prohibited|shall\s+not|must\s+not|"
                 r"do(?:es)?\s+not\s+(?:include|grant|convey)|without\s+right)\b", low):
        return "not_permitted"
    if re.search(r"\b(?:permitted|allowed|may\s+(?:dub|sub|exploit|use)|yes\b|right\s+to\s+(?:dub|sub))", low):
        return "permitted"
    return ""


def typed_value(field: FieldDef | str, value: str) -> dict[str, Any]:
    fid = field.id if isinstance(field, FieldDef) else field
    text = _nfkc(value)
    if fid == "permitted_languages":
        return {"languages": tuple(sorted(_languages(strip_other_rights(text))))}
    if fid in ("territory", "excluded_territory"):
        base, excl = _territories(text)
        if fid == "excluded_territory":
            return {"base": tuple(sorted(base)), "excluded": tuple(sorted(excl or base))}
        return {"base": tuple(sorted(base)), "excluded": tuple(sorted(excl))}
    if fid == "license_fees_payment_tranches":
        return {"amounts": tuple(sorted(_amounts(text)))}
    if fid == "term":
        return {"durations": tuple(sorted(_durations(text)))}
    if fid == "exclusivity":
        return {"exclusivity": _exclusivity(text)}
    if fid in ("dubbing_rights", "subtitling_rights"):
        return {"permission": _permission(text), "languages": tuple(sorted(_languages(text)))}
    if fid == "holdback":
        return {
            "durations": tuple(sorted(_durations(text))),
            "territory": tuple(sorted(_territories(text)[0])),
        }
    return {"text": re.sub(r"\s+", " ", text.lower()).strip()}


# Public aliases used by verification code and tests.
normalize_typed_value = typed_value


def typed_equal(field: FieldDef | str, a: str, b: str) -> bool | None:
    fid = field.id if isinstance(field, FieldDef) else field
    va, vb = typed_value(fid, a), typed_value(fid, b)
    if fid == "permitted_languages":
        la, lb = set(va["languages"]), set(vb["languages"])
        if not la or not lb:
            return None
        if "*" in la or "*" in lb:
            if "*" in la and "*" in lb:
                return True
            return None
        return la == lb
    if fid in ("territory", "excluded_territory"):
        ba, bb = set(va["base"]), set(vb["base"])
        ea, eb = set(va["excluded"]), set(vb["excluded"])
        if not (ba or ea) or not (bb or eb):
            return None
        return ba == bb and ea == eb
    if fid == "license_fees_payment_tranches":
        aa, ab = set(va["amounts"]), set(vb["amounts"])
        if aa and ab:
            return aa == ab
        return None
    if fid == "term":
        da, db = set(va["durations"]), set(vb["durations"])
        if da and db:
            return da == db
        return None
    if fid == "exclusivity":
        if va["exclusivity"] and vb["exclusivity"]:
            return va["exclusivity"] == vb["exclusivity"]
        return None
    if fid in ("dubbing_rights", "subtitling_rights"):
        pa, pb = va["permission"], vb["permission"]
        la, lb = set(va["languages"]), set(vb["languages"])
        if pa and pb and pa != pb:
            return False
        if pa and pb and pa == pb:
            if not la or not lb:
                return True
            if "*" in la or "*" in lb:
                return True
            return la == lb
        return None
    if fid == "holdback":
        da, db = set(va["durations"]), set(vb["durations"])
        ta, tb = set(va["territory"]), set(vb["territory"])
        if da and db and da != db:
            return False
        if ta and tb and ta != tb:
            return False
        if da and db and ta == tb:
            return True
        return None
    return None
