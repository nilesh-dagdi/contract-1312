from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from .config import get_settings

EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "fields": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field_id": {"type": "string"},
                    "value": {"type": ["string", "null"]},
                    "status": {"type": "string", "enum": ["present", "not_found", "unclear"]},
                    "confidence": {"type": "number"},
                    "quotes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "page": {"type": "integer"},
                            },
                            "required": ["text", "page"],
                        },
                    },
                },
                "required": ["field_id", "value", "status", "confidence", "quotes"],
            },
        }
    },
    "required": ["fields"],
}

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "field_id": {"type": "string"},
        "value": {"type": ["string", "null"]},
        "status": {"type": "string", "enum": ["present", "not_found", "unclear"]},
        "confidence": {"type": "number"},
        "quote": {"type": "string"},
        "page": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["field_id", "value", "status", "confidence", "quote", "page", "reason"],
}


class LLMError(RuntimeError):
    pass


def _strip_json(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return text[start : end + 1]
    return text


def parse_json(text: str) -> dict[str, Any]:
    cleaned = _strip_json(text)
    try:
        obj = json.loads(cleaned)
    except json.JSONDecodeError:
        cleaned2 = re.sub(r",\s*([}\]])", r"\1", cleaned)
        try:
            obj = json.loads(cleaned2)
        except json.JSONDecodeError as exc:
            raise LLMError(f"Model returned invalid JSON: {exc}") from exc
    if isinstance(obj, list):
        return {"fields": obj}
    if not isinstance(obj, dict):
        raise LLMError("Model returned non-object JSON")
    return obj


class OllamaClient:
    def __init__(self) -> None:
        cfg = get_settings()
        self.base_url = cfg.ollama_base_url.rstrip("/")
        self.timeout = cfg.ollama_timeout_s

    def _post(self, path: str, payload: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        last: Exception | None = None
        for attempt in range(2):
            try:
                with httpx.Client(timeout=timeout or self.timeout) as client:
                    r = client.post(url, json=payload)
                    if r.status_code >= 400:
                        raise LLMError(f"Ollama {path} HTTP {r.status_code}: {r.text[:300]}")
                    return r.json()
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last = exc
                time.sleep(1.5 * (attempt + 1))
        raise LLMError(f"Ollama unreachable at {url}: {last}")

    def health(self) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=5) as client:
                r = client.get(f"{self.base_url}/api/tags")
                r.raise_for_status()
                tags = r.json()
            names = [m.get("name", "") for m in tags.get("models", [])]
            return {"reachable": True, "models": names}
        except Exception as exc:
            return {"reachable": False, "models": [], "error": str(exc)}

    def has_model(self, name: str) -> bool:
        if not name:
            return False
        info = self.health()
        base = name.split(":")[0]
        return any(m == name or m.split(":")[0] == base for m in info.get("models", []))

    def model_digest(self, name: str) -> str:
        try:
            with httpx.Client(timeout=10) as client:
                r = client.get(f"{self.base_url}/api/tags")
                r.raise_for_status()
                for m in r.json().get("models", []):
                    if m.get("name") == name or m.get("model") == name:
                        return str(m.get("digest", ""))[:16]
        except Exception:
            pass
        return ""

    def chat_json(self, model: str, messages: list[dict[str, Any]], schema: dict[str, Any],
                  num_ctx: int, temperature: float = 0.0, images: list[str] | None = None,
                  num_predict: int = 2200) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "keep_alive": "30m",
            "options": {
                "num_ctx": num_ctx,
                "temperature": temperature,
                "top_p": 0.9,
                "seed": 42,
                "num_predict": num_predict,
            },
        }
        if images:
            payload["messages"] = list(messages)
            payload["messages"][-1] = dict(payload["messages"][-1])
            payload["messages"][-1]["images"] = images
        data = self._post("/api/chat", payload, timeout=self.timeout)
        msg = data.get("message") or {}
        content = msg.get("content") or ""
        if not content:
            raise LLMError("Empty response from Ollama")
        obj = parse_json(content)
        obj["_meta"] = {
            "model": data.get("model", model),
            "eval_count": data.get("eval_count"),
            "prompt_eval_count": data.get("prompt_eval_count"),
            "total_duration": data.get("total_duration"),
        }
        return obj
