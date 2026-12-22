from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

BBox = tuple[float, float, float, float]


class Word(BaseModel):
    text: str
    bbox: BBox
    block: int = 0
    line: int = 0


class Unit(BaseModel):
    """A groundable text unit (line or table row/cell) on a page."""

    id: str
    kind: Literal["line", "row", "cell"]
    text: str
    bbox: BBox
    table_id: str | None = None
    row: int | None = None
    col: int | None = None
    confidence: float | None = None
    ocr_low_conf: bool = False
    block: int | None = None


class TableCell(BaseModel):
    row: int
    col: int
    text: str
    bbox: BBox


class Table(BaseModel):
    id: str
    bbox: BBox
    n_rows: int
    n_cols: int
    rows: list[list[str]]
    cells: list[TableCell]


class Page(BaseModel):
    number: int
    width: float
    height: float
    width_pt: float
    height_pt: float
    has_text: bool
    ocr_used: bool = False
    ocr_langs: list[str] = Field(default_factory=list)
    text: str = ""
    llm_text: str = ""
    units: list[Unit] = Field(default_factory=list)
    words: list[Word] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    low_conf_units: list[str] = Field(default_factory=list)
    reading_order_source: str = ""


class DocumentMeta(BaseModel):
    doc_id: str
    filename: str
    sha256: str
    size_bytes: int
    page_count: int
    kind: Literal["native", "scanned", "mixed", "unknown"] = "unknown"
    has_tables: bool = False
    languages: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CanonicalDocument(BaseModel):
    meta: DocumentMeta
    pages: list[Page]
    full_text: str


class Evidence(BaseModel):
    page: int
    bbox: BBox | None = None
    quote: str
    matched_text: str = ""
    method: str = "exact"
    score: float = 0.0
    unit_ids: list[str] = Field(default_factory=list)
    clause_id: str = ""


class Candidate(BaseModel):
    source: Literal[
        "rule", "r3_text", "r2_vision", "judge", "human",
        "pass_f", "pass_t", "reconcile", "full_vision", "vision_verify",
    ]
    value: str
    quotes: list[Evidence] = Field(default_factory=list)
    confidence: float = 0.0
    status: Literal["present", "not_found", "unclear", "error"] = "present"
    note: str = ""
    role: Literal["base", "override", "definition", "schedule", "value", "unclear", "not_found"] = "base"
    clause_ids: list[str] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)
    window_id: str = ""
    notes: str = ""
    model: str = ""

    @field_validator("role", mode="before")
    @classmethod
    def _normalize_role(cls, v: Any) -> str:
        # Legacy role values ("value", and status-flavoured "unclear"/"not_found") collapse
        # to "base"; status now carries present/not_found/unclear.
        return {"value": "base", "unclear": "base", "not_found": "base"}.get(str(v), str(v) or "base")


class FieldResult(BaseModel):
    field_id: str
    label: str
    group: str
    value: str | None = None
    normalized_value: str | None = None
    status: Literal["present", "not_found", "needs_review", "error"] = "needs_review"
    confidence: float = 0.0
    evidence: list[Evidence] = Field(default_factory=list)
    candidates: list[Candidate] = Field(default_factory=list)
    checks: dict[str, Any] = Field(default_factory=dict)
    note: str = ""


class ExtractionResult(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    doc_id: str
    filename: str
    page_count: int
    pipeline_version: str
    prompt_version: str
    model_info: dict[str, str] = Field(default_factory=dict)
    fields: list[FieldResult]
    summary: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    created_at: str


class JobView(BaseModel):
    job_id: str
    doc_id: str
    filename: str = ""
    status: str
    stage: str
    progress: float
    message: str = ""
    error: str = ""
    created_at: str = ""
    updated_at: str = ""


class EditRequest(BaseModel):
    value: str | None = None
    status: Literal["present", "not_found", "needs_review", "error"] | None = None
    note: str = ""
    actor: str = "reviewer"
    accept: bool = False
