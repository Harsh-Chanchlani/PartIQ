"""
LLM client for ProtoPilot.

* live: OpenAI-compatible chat completions (Qwen3-32B on vLLM via SSH tunnel).
* mock: returns `Backend/tests/fixtures/<fixture>.json`, so tests never need the HPC.

Both modes validate output with the caller's Pydantic schema. Catalogue specs
and pins are never taken from the LLM: the design agent validates every part id
and pin name it proposes against the catalogue.

Call styles:
* `think(system, user)`: Qwen3 thinking ON (temperature 0.6, top_p 0.95, top_k 20).
  Returns the answer and the reasoning separately; the reasoning is never shown to users.
* `structured(system, user, schema)`: thinking OFF, temperature 0.2, JSON schema via
  vLLM guided decoding (`response_format: json_schema`), validated, one retry.
* `chat_json` / `chat_text`: the earlier helpers (thinking off), kept for existing callers.

`probe()` (run once at startup in live mode) records which server features exist
(json_schema, tool calls, reasoning_content, context length) and the calls fall
back when one is missing. Error messages and `health()` never include the base
URL or the API key.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from Backend.app.config import Settings, get_settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_INNER = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_FIXTURE_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")
HEALTH_TIMEOUT_SECONDS = 5.0


class LLMError(RuntimeError):
    """Raised when the LLM is unreachable or its output cannot be validated."""


@dataclass
class ThinkResult:
    """A thinking-mode reply: `text` is the answer, `reasoning` the hidden chain (logs/debug only)."""

    text: str
    reasoning: str = ""
    seconds: float = 0.0


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text, as the model wrote it


@dataclass
class TurnReply:
    text: str  # the visible answer (reasoning removed)
    tool_calls: list[ToolCall]


def split_thinking(content: str, reasoning_content: str | None = None) -> tuple[str, str]:
    """(answer, reasoning): vLLM's reasoning_content if present, else the <think> block in the content."""
    if reasoning_content:
        return strip_thinking(content or ""), reasoning_content.strip()
    content = content or ""
    inner = _THINK_INNER.search(content)
    if inner:
        return strip_thinking(content), inner.group(1).strip()
    if "</think>" in content.lower():  # opening tag eaten by the chat template
        cut = content.lower().rfind("</think>")
        return content[cut + len("</think>"):].strip(), content[:cut].strip()
    return content.strip(), ""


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
        # server features (None = not probed yet: assume available, fall back on the first error)
        self.capabilities: dict[str, Any] = {"json_schema": None, "tool_calls": None, "reasoning_content": None,
                                             "max_model_len": None, "probed": False}

    # ── new call styles ──────────────────────────────────────────────────────
    def think(self, system: str, user: str, fixture: str = "think_default", max_tokens: int | None = None,
              timeout: float | None = None) -> ThinkResult:
        """Free-text answer with Qwen3 thinking ON. The reasoning is returned separately, never in `text`."""
        started = time.monotonic()
        if self.settings.llm_mode == "mock":
            try:
                data = json.loads(self._load_fixture(fixture))
                return ThinkResult(str(data["text"]), str(data.get("reasoning", "")), 0.0)
            except (ValueError, KeyError, TypeError) as exc:
                raise LLMError(f"Fixture {fixture!r} must be a JSON object with a 'text' string") from exc
        kwargs: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.6, "top_p": 0.95,
            "max_tokens": max_tokens or self.settings.llm_think_max_tokens,
            "extra_body": {"top_k": 20, "chat_template_kwargs": {"enable_thinking": True}},
        }
        message = self._create(kwargs, timeout)
        content = getattr(message, "content", None) or ""
        reasoning = getattr(message, "reasoning_content", None) or (getattr(message, "model_extra", None) or {}).get(
            "reasoning_content")
        text, reasoning = split_thinking(content, reasoning)
        if not text and reasoning:  # ran out of tokens while thinking: use the tail of the reasoning as notes
            text = reasoning[-1500:]
        if not text:
            raise LLMError("LLM returned an empty reply")
        return ThinkResult(text, reasoning, round(time.monotonic() - started, 1))

    def turn(self, messages: list[dict], tools: list[dict] | None = None, thinking: bool = True,
             max_tokens: int | None = None, timeout: float | None = None) -> "TurnReply":
        """LIVE ONLY: one step of a multi-turn exchange (the design agent's lookup loop).

        `tools` are native OpenAI-style tool schemas (only when the server supports tool calls). The reasoning is
        split off and never returned in `text`; the caller must not send it back to the model."""
        if self.settings.llm_mode == "mock":
            raise LLMError("turn() is live only; the mock lookup loop replays fixtures instead")
        kwargs: dict[str, Any] = {
            "model": self.settings.llm_model, "messages": messages,
            "max_tokens": max_tokens or self.settings.llm_think_max_tokens,
            "extra_body": {"chat_template_kwargs": {"enable_thinking": thinking}},
        }
        if thinking:
            kwargs.update(temperature=0.6, top_p=0.95)
            kwargs["extra_body"]["top_k"] = 20
        else:
            kwargs["temperature"] = 0.2
        if tools:
            kwargs.update(tools=tools, tool_choice="auto")
        message = self._create(kwargs, timeout)
        content = getattr(message, "content", None) or ""
        reasoning = getattr(message, "reasoning_content", None) or (getattr(message, "model_extra", None) or {}).get(
            "reasoning_content")
        text, reasoning = split_thinking(content, reasoning)
        calls = []
        for call in getattr(message, "tool_calls", None) or []:
            function = getattr(call, "function", None)
            if function is not None and getattr(function, "name", None):
                calls.append(ToolCall(id=str(getattr(call, "id", "") or f"call_{len(calls)}"), name=function.name,
                                      arguments=getattr(function, "arguments", None) or "{}"))
        if not text and not calls and reasoning:
            text = reasoning[-1500:]  # ran out of tokens while thinking: the tail of the reasoning as notes
        if not text and not calls:
            raise LLMError("LLM returned an empty reply")
        return TurnReply(text, calls)

    def fixture_json(self, fixture: str) -> Any:
        """MOCK: a fixture as parsed JSON (used by the mock lookup loop)."""
        try:
            return json.loads(self._load_fixture(fixture))
        except ValueError as exc:
            raise LLMError(f"Fixture {fixture!r} is not valid JSON") from exc

    def structured(self, system: str, user: str, schema: type[T], fixture: str,
                   timeout: float | None = None, max_tokens: int | None = None) -> T:
        """Validated `schema` object with thinking OFF and JSON-schema guided decoding (one retry)."""
        if self.settings.llm_mode == "mock":
            raw = self._load_fixture(fixture)
            try:
                return parse_as(raw, schema)
            except (ValueError, ValidationError) as exc:
                raise LLMError(f"Fixture {fixture!r} does not match {schema.__name__}: {exc}") from exc
        schema_json = json.dumps(schema.model_json_schema())
        system = f"{system}\n\nReply with ONE JSON object only, no prose, matching this JSON schema:\n{schema_json}"
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        kwargs: dict[str, Any] = {
            "model": self.settings.llm_model, "temperature": 0.2,
            "max_tokens": max_tokens or self.settings.llm_structured_max_tokens,
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        }

        def call(msgs: list[dict]) -> str:
            use_schema = self.capabilities["json_schema"] is not False
            fmt = ({"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}}
                   if use_schema else {"type": "json_object"})
            try:
                message = self._create({**kwargs, "messages": msgs, "response_format": fmt}, timeout)
            except LLMError as exc:
                if use_schema and "BadRequest" in str(exc):  # server without guided decoding: fall back once
                    log.warning("json_schema response_format rejected; falling back to json_object")
                    self.capabilities["json_schema"] = False
                    message = self._create({**kwargs, "messages": msgs, "response_format": {"type": "json_object"}},
                                           timeout)
                else:
                    raise
            text = strip_thinking(getattr(message, "content", None) or "")
            if not text:
                raise LLMError("LLM returned an empty reply")
            return text

        raw = call(messages)
        try:
            return parse_as(raw, schema)
        except (ValueError, ValidationError) as first_error:
            log.warning("LLM returned invalid %s, retrying once: %s", schema.__name__, str(first_error)[:300])
            retry = messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": f"Your reply was not valid for the schema. Error:\n{first_error}\n"
                                            "Return only the corrected JSON object."},
            ]
            raw = call(retry)
            try:
                return parse_as(raw, schema)
            except (ValueError, ValidationError) as exc:
                raise LLMError(f"LLM output failed {schema.__name__} validation twice: {exc}") from exc

    def probe(self) -> dict[str, Any]:
        """Check (live mode) which features the server supports; results go to `capabilities` and the log."""
        if self.settings.llm_mode == "mock":
            self.capabilities.update(json_schema=True, tool_calls=False, reasoning_content=False, probed=True)
            return dict(self.capabilities)
        caps = self.capabilities
        try:
            resp = httpx.get(f"{self.settings.llm_base_url.rstrip('/')}/models", headers=self._auth_headers(),
                             timeout=HEALTH_TIMEOUT_SECONDS)
            for model in resp.json().get("data", []):
                if model.get("id") == self.settings.llm_model:
                    caps["max_model_len"] = model.get("max_model_len")
        except Exception as exc:  # unreachable: leave everything unknown, calls fall back on errors
            log.warning("LLM probe: server unreachable (%s)", type(exc).__name__)
            return dict(caps)
        base = {"model": self.settings.llm_model, "temperature": 0.0, "max_tokens": 40,
                "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
        try:
            msg = self._create({**base, "messages": [{"role": "user", "content": 'Reply {"ok": true}'}],
                                "response_format": {"type": "json_schema", "json_schema": {"name": "Probe", "schema": {
                                    "type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}}}},
                               timeout=30)
            caps["json_schema"] = isinstance(extract_json(msg.content or ""), dict)
        except Exception:
            caps["json_schema"] = False
        try:
            msg = self._create({**base, "max_tokens": 80, "messages": [{"role": "user", "content": "Call the ping tool."}],
                                "tools": [{"type": "function", "function": {"name": "ping", "description": "Ping",
                                                                            "parameters": {"type": "object", "properties": {}}}}],
                                "tool_choice": "auto"}, timeout=30)
            caps["tool_calls"] = bool(getattr(msg, "tool_calls", None))
        except Exception:
            caps["tool_calls"] = False
        try:
            msg = self._create({**base, "max_tokens": 200, "messages": [{"role": "user", "content": "What is 2+3?"}],
                                "extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}, timeout=60)
            extra = getattr(msg, "model_extra", None) or {}
            caps["reasoning_content"] = bool(getattr(msg, "reasoning_content", None) or extra.get("reasoning_content"))
        except Exception:
            caps["reasoning_content"] = False
        caps["probed"] = True
        log.info("LLM capabilities: %s", {k: v for k, v in caps.items()})
        if caps["max_model_len"] and caps["max_model_len"] < 16384:
            log.warning("LLM context is %s tokens; the design agent needs >= 16384 (see Docs/VLLM_SETTINGS.md)",
                        caps["max_model_len"])
        return dict(caps)

    def probe_in_background(self) -> None:
        if self.settings.llm_mode == "live" and self.settings.llm_probe_on_startup:
            threading.Thread(target=self.probe, name="llm-probe", daemon=True).start()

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
        result["capabilities"] = {k: v for k, v in self.capabilities.items()}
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

    def _create(self, kwargs: dict[str, Any], timeout: float | None = None) -> Any:
        """One chat completion → the first choice's message (errors never include the URL or key)."""
        client = self._openai()
        if timeout is not None and hasattr(client, "with_options"):
            client = client.with_options(timeout=max(5.0, timeout))
        try:
            response = client.chat.completions.create(**kwargs)
        except LLMError:
            raise
        except Exception as exc:  # openai errors may embed the URL; keep messages generic
            raise LLMError(f"LLM request failed ({type(exc).__name__})") from exc
        choices = getattr(response, "choices", None) or []
        if not choices or not choices[0].message:
            raise LLMError("LLM returned no choices")
        return choices[0].message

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
