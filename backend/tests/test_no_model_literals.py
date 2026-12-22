from __future__ import annotations

import re
from pathlib import Path

MODEL_LITERAL = re.compile(
    r"(qwen[0-9]|qwen2\.5|qwen2\.5vl|llama[0-9]|mistral-[0-9]|gemma[0-9]|phi[0-9]|"
    r"bge-m3|bge-reranker|nomic-embed|snowflake-arctic|mxbai-embed|gte-[a-z0-9]|"
    r"devanagari_PP-OCR|PP-OCRv[0-9])",
    re.I,
)


def test_no_model_literals_in_app_code() -> None:
    app_dir = Path(__file__).resolve().parents[1] / "app"
    offenders: list[str] = []
    for path in app_dir.glob("*.py"):
        if path.name == "config.py":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if MODEL_LITERAL.search(line):
                offenders.append(f"{path.name}:{i}: {line.strip()[:120]}")
    assert not offenders, "Model identifiers must come from env only:\n" + "\n".join(offenders)
