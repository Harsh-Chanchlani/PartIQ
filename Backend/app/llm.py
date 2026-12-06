"""
LLM client for ProtoPilot.

* live: OpenAI-compatible chat completions (Qwen3-32B on vLLM via SSH tunnel).
* mock: returns `Backend/tests/fixtures/<fixture>.json`, so tests never need the HPC.

Both modes validate output with the caller's Pydantic schema. The LLM only
extracts requirements and writes explanations; it never decides specs or pins.
Error messages and `health()` never include the base URL or the API key.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from Backend.app.config import Settings, get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_FIXTURE_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")
HEALTH_TIMEOUT_SECONDS = 5.0


class LLMError(RuntimeError):
    """Raised when the LLM is unreachable or its output cannot be validated."""


def strip_thinking(text: str) -> str:
    """Remove Qwen3 `<think>…</think>` blocks, including a dangling closing tag."""
    text = _THINK_BLOCK.sub("", text or "")
    if "</think>" in text.lower():  # opening tag lost in the template
        text = text[text.lower().rfind("</think>") + len("</think>"):]
    return text.strip()


def extract_json(text: str) -> Any:
    """Parse JSON from a model reply that may carry think tags, ``` fences or chatter."""
    text = strip_thinking(text)
    fenced = _FENCE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        return json.loads(text[start:end + 1])


def parse_as(text: str, schema: type[T]) -> T:
    """Parse `text` as JSON and validate it with `schema` (raises ValueError subclasses)."""
    return schema.model_validate(extract_json(text))


class LLMClient:
    """Small wrapper with the same interface in mock and live mode."""

    def __init__(self, settings: Settings | None = None, client: Any | None = None):
        self.settings = settings or get_settings()
        self._client = client  # injectable OpenAI-like client for tests

    # ── public API ───────────────────────────────────────────────────────────
    def chat_json(self, system: str, user: str, schema: type[T], fixture: str, structured: bool = False) -> T:
        """Return the model's reply validated as `schema`.

        `structured=True` passes the JSON schema to vLLM structured output
        (`response_format: json_schema`), so enums in the schema constrain decoding.
        Live mode retries once with the validation error appended, then raises LLMError.
        """
        if self.settings.llm_mode == "mock":
            raw = self._load_fixture(fixture)
            try:
                return parse_as(raw, schema)
            except (ValueError, ValidationError) as exc:
                raise LLMError(f"Fixture {fixture!r} does not match {schema.__name__}: {exc}") from exc

        schema_json = json.dumps(schema.model_json_schema())
        if schema_json not in system:  # callers may already embed it (saves tokens in a 4096 context)
            system = f"{system}\n\nReply with ONE JSON object only, no prose, matching this JSON schema:\n{schema_json}"
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        response_format = ({"type": "json_schema", "json_schema": {"name": schema.__name__,
                                                                   "schema": schema.model_json_schema()}}
                           if structured else None)
        raw = self._complete(messages, json_mode=True, response_format=response_format)
        try:
            return parse_as(raw, schema)
        except (ValueError, ValidationError) as first_error:
            log.warning("LLM returned invalid %s, retrying once: %s", schema.__name__, first_error)
            messages += [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": (
                    f"Your reply was not valid for the schema. Error:\n{first_error}\n"
                    "Return only the corrected JSON object."
                )},
            ]
            raw = self._complete(messages, json_mode=True, response_format=response_format)
            try:
                return parse_as(raw, schema)
            except (ValueError, ValidationError) as exc:
                raise LLMError(f"LLM output failed {schema.__name__} validation twice: {exc}") from exc

    def chat_text(self, system: str, user: str, fixture: str) -> str:
        """Return a plain-text reply (fixture format: `{"text": "..."}`)."""
        if self.settings.llm_mode == "mock":
            try:
                data = json.loads(self._load_fixture(fixture))
                text = data["text"]
            except (ValueError, KeyError, TypeError) as exc:
                raise LLMError(f"Fixture {fixture!r} must be a JSON object with a 'text' string") from exc
            if not isinstance(text, str):
                raise LLMError(f"Fixture {fixture!r}: 'text' must be a string")
            return text
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return self._complete(messages, json_mode=False)

    def health(self) -> dict[str, Any]:
        """Report `{mode, ok, model, error}` without exposing the URL or key."""
        s = self.settings
        if s.llm_mode == "mock":
            return {"mode": "mock", "ok": True, "model": "mock", "error": None}
        result: dict[str, Any] = {"mode": "live", "ok": False, "model": s.llm_model, "error": None}
        if not s.llm_base_url or not s.llm_model:
            result["error"] = "LLM_BASE_URL and LLM_MODEL must be set in live mode"
            return result
        try:
            resp = httpx.get(
                f"{s.llm_base_url.rstrip('/')}/models",
                headers=self._auth_headers(),
                timeout=HEALTH_TIMEOUT_SECONDS,
            )
        except httpx.TimeoutException:
            result["error"] = "LLM server timed out (is the SSH tunnel up?)"
            return result
        except httpx.HTTPError:
            result["error"] = "LLM server unreachable (is the SSH tunnel up and the vLLM job running?)"
            return result
        if resp.status_code in (401, 403):
            result["error"] = "LLM server rejected the API key"
            return result
        if resp.status_code != 200:
            result["error"] = f"LLM server returned HTTP {resp.status_code}"
            return result
        try:
            served = [m.get("id") for m in resp.json().get("data", [])]
        except (ValueError, AttributeError):
            result["error"] = "LLM server returned an unexpected /models response"
            return result
        if s.llm_model not in served:
            result["error"] = f"Model {s.llm_model!r} is not served (available: {served})"
            return result
        result["ok"] = True
        return result

    # ── internals ────────────────────────────────────────────────────────────
    def _auth_headers(self) -> dict[str, str]:
        key = self.settings.llm_api_key.get_secret_value() if self.settings.llm_api_key else ""
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _load_fixture(self, fixture: str) -> str:
        if not _FIXTURE_NAME.match(fixture):
            raise LLMError(f"Invalid fixture name {fixture!r}")
        path = self.settings.fixtures_dir / f"{fixture}.json"
        if not path.is_file():
            raise LLMError(f"Mock fixture not found: {path.name}")
        return path.read_text(encoding="utf-8")

    def _openai(self) -> Any:
        if self._client is None:
            s = self.settings
            if not s.llm_base_url or not s.llm_model:
                raise LLMError("LLM_BASE_URL and LLM_MODEL must be set when LLM_MODE=live")
            from openai import OpenAI

            key = s.llm_api_key.get_secret_value() if s.llm_api_key else ""
            self._client = OpenAI(
                base_url=s.llm_base_url,
                api_key=key or "not-needed",
                timeout=s.llm_timeout_seconds,
                max_retries=s.llm_max_retries,
            )
        return self._client

    def _complete(self, messages: list[dict], json_mode: bool, response_format: dict | None = None) -> str:
        kwargs: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": messages,
            "temperature": 0.2,
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        }
        if response_format:
            kwargs["response_format"] = response_format
        elif json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            response = self._openai().chat.completions.create(**kwargs)
        except LLMError:
            raise
        except Exception as exc:  # openai errors may embed the URL; keep messages generic
            raise LLMError(f"LLM request failed ({type(exc).__name__})") from exc
        choices = getattr(response, "choices", None) or []
        content = choices[0].message.content if choices and choices[0].message else None
        text = strip_thinking(content or "")
        if not text:
            raise LLMError("LLM returned an empty reply")
        return text


_default: LLMClient | None = None


def get_llm() -> LLMClient:
    """Process-wide client (FastAPI dependency; override in tests)."""
    global _default
    if _default is None:
        _default = LLMClient()
    return _default
