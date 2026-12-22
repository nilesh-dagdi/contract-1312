from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .fields import FIELDS, FIELD_BY_ID


@dataclass(frozen=True)
class FieldConfig:
    field_id: str
    keywords: tuple[str, ...]
    synonyms: tuple[str, ...]
    not_found_note: str
    typed_schema: dict[str, Any]
    spec: dict[str, Any] = field(default_factory=dict)


def _candidate_paths() -> list[Path]:
    here = Path(__file__).resolve()
    return [
        here.parents[2] / "config" / "attributes.yaml",
        Path.cwd() / "config" / "attributes.yaml",
        Path.cwd().parent / "config" / "attributes.yaml",
        here.parent / "config" / "attributes.yaml",
    ]


@lru_cache(maxsize=1)
def load_attributes(path: str | None = None) -> dict[str, FieldConfig]:
    file_path = Path(path) if path else next((p for p in _candidate_paths() if p.exists()), None)
    if file_path is None:
        return {
            f.id: FieldConfig(f.id, f.keywords, (), f.not_found_note, {}, {}) for f in FIELDS
        }
    raw = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
    fields = raw.get("fields") or {}
    out: dict[str, FieldConfig] = {}
    for fid, data in fields.items():
        data = data or {}
        base = FIELD_BY_ID.get(fid)
        kws = tuple(str(x) for x in (data.get("keywords") or (base.keywords if base else ())))
        syns = tuple(str(x) for x in (data.get("synonyms") or ()))
        note = str(data.get("not_found_note") or (base.not_found_note if base else ""))
        out[fid] = FieldConfig(
            field_id=fid,
            keywords=kws,
            synonyms=syns,
            not_found_note=note,
            typed_schema=dict(data.get("typed_schema") or {}),
            spec=dict(data.get("spec") or {}),
        )
    return out


def field_keywords(field_id: str) -> list[str]:
    cfg = load_attributes().get(field_id)
    if not cfg:
        f = FIELD_BY_ID[field_id]
        return list(f.keywords)
    seen: list[str] = []
    for k in (*cfg.keywords, *cfg.synonyms):
        k = k.strip().lower()
        if k and k not in seen:
            seen.append(k)
    return seen


def field_typed_schema(field_id: str) -> dict[str, Any]:
    cfg = load_attributes().get(field_id)
    return dict(cfg.typed_schema) if cfg else {}


def field_spec_block(field_id: str) -> str:
    """A rich prompt block for one attribute: definition, where, exclusions, value shape.

    Falls back to the fields.py one-liner when no spec is configured."""
    base = FIELD_BY_ID.get(field_id)
    cfg = load_attributes().get(field_id)
    spec = (cfg.spec if cfg else {}) or {}
    label = base.label if base else field_id
    definition = str(spec.get("definition") or (base.description if base else "")).strip()
    lines = [f"- {field_id} ({label}): {definition}"]
    where = str(spec.get("where") or "").strip()
    notc = str(spec.get("not") or "").strip()
    value = str(spec.get("value") or "").strip()
    if where:
        lines.append(f"  Where: {where}")
    if notc:
        lines.append(f"  Do NOT include: {notc}")
    if value:
        lines.append(f"  Value: {value}")
    return "\n".join(lines)


def render_field_spec(field_ids: list[str] | tuple[str, ...]) -> str:
    return "\n".join(field_spec_block(fid) for fid in field_ids)
