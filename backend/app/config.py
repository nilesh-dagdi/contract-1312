from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. All model identifiers come from the environment.

    No model name may be hardcoded in application code; see
    tests/test_no_model_literals.py.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        protected_namespaces=("settings_",),
    )

    # service
    environment: str = "dev"
    host: str = "127.0.0.1"
    port: int = 8096
    log_level: str = "INFO"
    data_dir: Path = Path("./data")

    # retention
    keep_originals: bool = True
    keep_canonical: bool = True
    render_cache_ttl_hours: int = 24
    retention_interval_minutes: int = 15
    disk_guard_gb: int = 10

    # upload / render
    max_upload_mb: int = 100
    max_pages: int = 500
    max_image_pixels: int = 200_000_000
    pdf_render_dpi: int = 300
    webp_quality: int = 85
    thumb_width: int = 200

    # worker
    run_mode: str = "thread"
    worker_concurrency: int = 1

    # provider
    model_provider: str = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_timeout_s: int = 300
    ollama_max_loaded_models: int = 2
    ollama_num_parallel: int = 1

    # LLMs (required, env only)
    vlm_model: str
    vlm_num_ctx: int = 20000
    vlm_timeout_s: int = 300
    llm_model: str
    llm_num_ctx: int = 16384
    llm_fallback_model: str = ""

    # OCR
    ocr_engine: str = "paddle"
    ocr_use_gpu: bool = False
    ocr_det_model: str
    ocr_rec_model: str
    ocr_rec_model_hi: str
    ocr_langs: str = "en,hi"
    ocr_line_conf_min: float = 0.90
    layout_engine: str = "pp-structure"

    # retrieval
    retrieval_mode: str = "bm25"
    embedding_provider: str = "none"
    rerank_enabled: bool = False

    # extraction
    full_context_max_tokens: int = 30000
    extract_temperature: float = 0.0
    self_consistency_n: int = 1
    self_consistency_temperature: float = 0.3
    top_k_chunks: int = 10
    ground_min_sim: float = 0.90
    judge_enabled: bool = True
    vision_crosscheck_enabled: bool = True
    confidence_auto_accept: float = 0.95

    pipeline_version: str = "1.0.0"
    prompt_version: str = "v1"

    @property
    def ocr_lang_list(self) -> list[str]:
        return [s.strip() for s in self.ocr_langs.split(",") if s.strip()]

    @property
    def docs_dir(self) -> Path:
        return self.data_dir / "documents"

    def doc_dir(self, doc_id: str) -> Path:
        return self.docs_dir / doc_id

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand(cls, v):
        return Path(str(v)).expanduser()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


_MODEL_LITERAL = re.compile(
    r"(qwen[0-9]|qwen2\.5|qwen2\.5vl|llama[0-9]|mistral-[0-9]|gemma[0-9]|phi[0-9]|"
    r"\bbge-m3\b|\bbge-reranker|\bnomic-embed|\bsnowflake-arctic|\bmxbai-embed|"
    r"\bgte-[a-z0-9]|devanagari_PP-OCR|PP-OCRv[0-9])",
    re.I,
)


def settings_are_env_only() -> bool:
    """Guard used by tests and /health: reject model IDs embedded in source."""
    app_dir = Path(__file__).resolve().parent
    for path in app_dir.glob("*.py"):
        if path.name == "config.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if _MODEL_LITERAL.search(text):
            return False
    return True
