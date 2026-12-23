from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from .config import get_settings

log = logging.getLogger("contractzee.llm")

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
                    "notes": {"type": "string", "maxLength": 200},
                    "quotes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "page": {"type": "integer"},
                                "clause_id": {"type": "string"},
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

FULLPASS_SCHEMA: dict[str, Any] = {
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
                    "role": {"type": "string", "enum": ["base", "override", "definition", "schedule"]},
                    "references": {"type": "array", "items": {"type": "string"}},
                    "quotes": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {
                                    "type": "string",
                                    "description": "verbatim contract text; MUST NOT contain [[pN | cX]] or [TABLE ...] markers",
                                },
                                "page": {"type": "integer"},
                                "clause_id": {"type": "string"},
                            },
                            "required": ["text", "page"],
                        },
                    },
                    "notes": {"type": "string", "maxLength": 200},
                },
                "required": ["field_id", "value", "status", "role", "quotes"],
            },
        }
    },
    "required": ["fields"],
}

RECONCILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "field_id": {"type": "string"},
        "value": {"type": ["string", "null"]},
        "status": {"type": "string", "enum": ["present", "unclear", "not_found"]},
        "supporting_quote_ids": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
        "notes": {"type": "string", "maxLength": 200},
    },
    "required": ["field_id", "value", "status", "supporting_quote_ids", "reason"],
}

VISION_VERIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "transcription": {"type": "string"},
        "supports": {"enum": [True, False, "cannot_tell"]},
        "difference": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["transcription", "supports", "reason"],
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
        self._thinking_support: dict[str, bool] = {}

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

    def supports_thinking(self, name: str) -> bool:
        """Return whether the model advertises Ollama's thinking capability.

        Unknown/older servers are treated as unsupported: dropping the think
        option is safe for reasoning models while avoiding hard HTTP 400s for
        ordinary models.
        """
        if not name:
            return False
        key = name.strip()
        if key in self._thinking_support:
            return self._thinking_support[key]
        supported = False
        try:
            with httpx.Client(timeout=5) as client:
                r = client.post(f"{self.base_url}/api/show", json={"model": key})
                if r.status_code < 400:
                    caps = r.json().get("capabilities")
                    supported = isinstance(caps, list) and "thinking" in [str(c).lower() for c in caps]
        except Exception:
            supported = False
        self._thinking_support[key] = supported
        return supported

    def _payload(self, model: str, messages: list[dict[str, Any]], schema: dict[str, Any],
                 num_ctx: int, temperature: float, seed: int, num_predict: int,
                 think: str | None, keep_alive: str,
                 images: list[str] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "keep_alive": keep_alive,
            "options": {
                "num_ctx": num_ctx,
                "temperature": temperature,
                "top_p": 0.9,
                "seed": seed,
                "num_predict": num_predict,
            },
        }
        if think:
            payload["think"] = think
        if images:
            payload["messages"] = list(messages)
            payload["messages"][-1] = dict(payload["messages"][-1])
            payload["messages"][-1]["images"] = images
        return payload

    def _chat_once(self, payload: dict[str, Any], num_ctx: int) -> dict[str, Any]:
        data = self._post("/api/chat", payload, timeout=self.timeout)
        msg = data.get("message") or {}
        content = msg.get("content") or ""
        thinking = msg.get("thinking") or data.get("thinking") or ""
        if not content and thinking:
            bigger = min(max(int(payload["options"]["num_predict"]) * 2, 4096), max(4096, num_ctx // 2))
            log.warning("Empty answer with reasoning (%d chars); retrying with num_predict=%d", len(thinking), bigger)
            retry_payload = dict(payload)
            retry_payload["options"] = dict(payload["options"], num_predict=bigger)
            data2 = self._post("/api/chat", retry_payload, timeout=self.timeout)
            msg2 = data2.get("message") or {}
            if msg2.get("content"):
                data2["_empty_answer_retry"] = True
                return data2
            data = data2
            msg = msg2
            content = msg.get("content") or ""
        if not content:
            raise LLMError("Empty response from Ollama")
        return data

    def chat_json(self, model: str, messages: list[dict[str, Any]], schema: dict[str, Any],
                  num_ctx: int, temperature: float = 0.0, images: list[str] | None = None,
                  num_predict: int = 2200, think: str | None = None,
                  seed: int | None = None, keep_alive: str | None = None,
                  fallback_model: str | None = None) -> dict[str, Any]:
        cfg = get_settings()
        use_seed = cfg.llm_seed if seed is None else seed
        use_keep_alive = keep_alive or cfg.llm_keep_alive
        use_think = think if (think and self.supports_thinking(model)) else None
        payload = self._payload(model, messages, schema, num_ctx, temperature,
                                use_seed, num_predict, use_think, use_keep_alive, images)
        used_model = model
        fallback_used = False
        retries = 1 if cfg.llm_fallback_enabled else 0
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                data = self._chat_once(payload, num_ctx)
                break
            except LLMError as exc:
                last = exc
                msg_low = str(exc).lower()
                if payload.get("think") and "think" in msg_low and (
                    "support" in msg_low or "unknown" in msg_low
                ):
                    log.warning("Model %s rejected thinking; retrying without it", used_model)
                    self._thinking_support[used_model] = False
                    payload = dict(payload)
                    payload.pop("think", None)
                    try:
                        data = self._chat_once(payload, num_ctx)
                        break
                    except LLMError as exc2:
                        last = exc2
                        exc = exc2
                if attempt < retries and fallback_model and fallback_model != used_model:
                    log.warning("Text model %s failed (%s); retrying with fallback %s",
                                used_model, str(exc)[:160], fallback_model)
                    used_model = fallback_model
                    fallback_used = True
                    payload = dict(payload, model=fallback_model)
                    if payload.get("think") and not self.supports_thinking(fallback_model):
                        payload.pop("think", None)
                    continue
                raise
        else:  # pragma: no cover
            raise last or LLMError("Ollama call failed")
        msg = data.get("message") or {}
        content = msg.get("content") or ""
        if not content:
            raise LLMError("Empty response from Ollama")
        obj = parse_json(content)
        obj["_meta"] = {
            "model": data.get("model", used_model),
            "requested_model": model,
            "fallback_used": fallback_used,
            "empty_answer_retry": bool(data.get("_empty_answer_retry")),
            "eval_count": data.get("eval_count"),
            "prompt_eval_count": data.get("prompt_eval_count"),
            "total_duration": data.get("total_duration"),
        }
        return obj
