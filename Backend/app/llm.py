"""
LLM client for ProtoPilot.

* live: OpenAI-compatible chat completions. The PRIMARY (Qwen3-32B on the HPC vLLM server, SSH tunnel) is
  tried first; when it is unreachable, times out, returns 5xx or does not serve the model, the same request goes
  to the FALLBACK (NVIDIA, Grok or Groq, OpenAI-compatible endpoint; Backend/app/llm_providers.py). A circuit breaker
  skips the primary for LLM_PRIMARY_RETRY_AFTER_S after a failure, then tries it again. Which provider answered
  is recorded (`served_scope` / `served_by`) and shown in the UI. Docs/LLM_FALLBACK.md.
* mock: returns `Backend/tests/fixtures/<fixture>.json`, so tests never need the HPC.

All LLM traffic (this app and the older PartIQ RAG via Backend/generation/llm_provider.py) goes through this
one client.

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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from Backend.app.config import Settings, get_settings
from Backend.app.llm_providers import FallbackOpenAICompat, LLMError, PrimaryVLLM, ProviderDown

__all__ = ["LLMClient", "LLMError", "ThinkResult", "ToolCall", "TurnReply", "extract_json", "get_llm", "parse_as",
           "served_by", "served_scope", "split_thinking", "strip_thinking"]

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_INNER = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_FIXTURE_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")
HEALTH_TIMEOUT_SECONDS = 5.0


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
    # the assistant message to append when the loop continues: the backup's message exactly as returned (all fields,
    # incl. thought signatures); for the primary a rebuilt one without the reasoning
    assistant_message: dict = field(default_factory=dict)


# ── which provider answered (per thread: one request runs on one worker thread) ─────────────────────────────────
_tls = threading.local()


@contextmanager
def served_scope() -> Iterator[None]:
    """Record the providers that answer LLM calls made inside this block (read with `served_by()`)."""
    previous = getattr(_tls, "served", None)
    _tls.served = []
    try:
        yield
    finally:
        _tls.served = previous


def served_by() -> dict | None:
    """{provider, model, calls} for the current `served_scope` (None if no LLM call was made).

    `provider` is "primary" (HPC), the backup's id ("nvidia", "grok", "groq") or "mock". If both answered parts
    of one request, the
    backup is reported (the notable case) and `calls` has the per-provider counts."""
    entries = getattr(_tls, "served", None)
    if not entries:
        return None
    calls: dict[str, int] = {}
    for e in entries:
        calls[e["provider"]] = calls.get(e["provider"], 0) + 1
    main = next((e for e in reversed(entries) if _is_backup(e["provider"])), entries[-1])
    return {"provider": main["provider"], "model": main["model"], "calls": calls}


def _is_backup(provider: str | None) -> bool:
    return provider not in (None, "primary", "mock")


def _note_served(provider: str, model: str | None) -> None:
    _tls.last = provider
    if getattr(_tls, "sticky", 0) and _is_backup(provider):
        _tls.pin_fallback = True  # the rest of this step stays on the backup
    entries = getattr(_tls, "served", None)
    if entries is not None:
        entries.append({"provider": provider, "model": model or provider})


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
    """Same interface in mock and live mode. Live: primary (HPC vLLM) first, the backup on failure."""

    def __init__(self, settings: Settings | None = None, client: Any | None = None,
                 fallback_client: Any | None = None, sleep: Any = time.sleep):
        self.settings = settings or get_settings()
        self.primary = PrimaryVLLM(self.settings, client)  # `client`: injectable OpenAI-like client (tests)
        self.fallback = FallbackOpenAICompat(self.settings, fallback_client, sleep=sleep)
        # primary server features (None = not probed yet: assume available, fall back on the first error)
        self.capabilities: dict[str, Any] = {"json_schema": None, "tool_calls": None, "reasoning_content": None,
                                             "max_model_len": None, "probed": False}
        self._lock = threading.Lock()
        self._down_until = 0.0  # circuit breaker: skip the primary until this monotonic time
        self._primary_down = False
        self.primary_last_error: str | None = None
        self.primary_latency_ms: float | None = None
        self.last_served: dict | None = None

    # ── routing ──────────────────────────────────────────────────────────────
    @contextmanager
    def sticky(self) -> Iterator[None]:
        """Keep one step on one provider: once the backup answers inside this block, later calls (the repair
        retry, the next tool-loop turn) stay on it instead of switching back mid-step."""
        depth = getattr(_tls, "sticky", 0)
        _tls.sticky = depth + 1
        try:
            yield
        finally:
            _tls.sticky = depth
            if depth == 0:
                _tls.pin_fallback = False

    def primary_skipped(self) -> bool:
        """True while the circuit breaker skips the primary (and a backup is configured)."""
        return self.fallback.configured and time.monotonic() < self._down_until

    def _order(self) -> list:
        fallback = self.fallback if self.fallback.configured else None
        if fallback and getattr(_tls, "pin_fallback", False):
            return [fallback]
        if not self.primary.configured:
            if fallback:
                return [fallback]
            raise LLMError("LLM_BASE_URL (or LLM_PRIMARY_BASE_URL) and LLM_MODEL must be set when LLM_MODE=live")
        if fallback and self.primary_skipped():
            return [fallback]
        return [self.primary, fallback] if fallback else [self.primary]

    def native_tools(self) -> bool:
        """Can the next call use native tool calls? The backup always can; the primary if its probe said so."""
        order = self._order()
        return order[0] is self.fallback or self.capabilities.get("tool_calls") is True

    def _create(self, kwargs: dict[str, Any], timeout: float | None = None, kind: str = "text") -> Any:
        """One chat completion → the first choice's message, from the first provider that answers."""
        error: LLMError | None = None
        for provider in self._order():
            started = time.monotonic()
            try:
                message = provider.create(kwargs, kind, timeout)
            except ProviderDown as exc:  # primary only: trip the breaker and try the backup
                self._trip(exc)
                error = exc
                continue
            self._answered(provider, started)
            return message
        raise error or LLMError("No LLM provider is available")

    def _trip(self, exc: ProviderDown) -> None:
        cause = type(exc.__cause__).__name__ if exc.__cause__ else "error"
        with self._lock:
            first = not self._primary_down
            self._primary_down = True
            self._down_until = time.monotonic() + self.settings.llm_primary_retry_after_s
            self.primary_last_error = f"request failed ({cause})"
        if first and self.fallback.configured:
            log.warning("LLM: HPC primary unavailable (%s); using the %s backup (%s), retrying the primary in "
                        "%.0f s", cause, self.fallback.label, self.fallback.model, self.settings.llm_primary_retry_after_s)
        elif first:
            log.warning("LLM: HPC primary unavailable (%s) and no backup is configured", cause)

    def _answered(self, provider: Any, started: float) -> None:
        if provider is self.primary:
            with self._lock:
                recovered, self._primary_down = self._primary_down, False
                self.primary_last_error = None
                self.primary_latency_ms = round((time.monotonic() - started) * 1000.0, 1)
            if recovered:
                log.info("LLM: HPC primary is answering again; back from the %s backup", self.fallback.label)
                if not self.capabilities["probed"]:
                    self.probe_in_background()
        self.last_served = {"provider": provider.name, "model": provider.model}
        _note_served(provider.name, provider.model)

    def _mock(self) -> None:
        _note_served("mock", "mock")

    # ── new call styles ──────────────────────────────────────────────────────
    def think(self, system: str, user: str, fixture: str = "think_default", max_tokens: int | None = None,
              timeout: float | None = None) -> ThinkResult:
        """Free-text answer with Qwen3 thinking ON. The reasoning is returned separately, never in `text`."""
        started = time.monotonic()
        if self.settings.llm_mode == "mock":
            try:
                data = json.loads(self._load_fixture(fixture))
                self._mock()
                return ThinkResult(str(data["text"]), str(data.get("reasoning", "")), 0.0)
            except (ValueError, KeyError, TypeError) as exc:
                raise LLMError(f"Fixture {fixture!r} must be a JSON object with a 'text' string") from exc
        kwargs: dict[str, Any] = {
            "model": self.settings.primary_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.6, "top_p": 0.95,
            "max_tokens": max_tokens or self.settings.llm_think_max_tokens,
            "extra_body": {"top_k": 20, "chat_template_kwargs": {"enable_thinking": True}},
        }
        message = self._create(kwargs, timeout, kind="think")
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

        `tools` are native OpenAI-style tool schemas. The reasoning is split off and never returned in `text`.
        Continue the exchange by appending `assistant_message` (not a message rebuilt from text/tool_calls):
        the backup needs its own message back exactly as sent (all provider fields), and the primary's
        never carries the reasoning."""
        if self.settings.llm_mode == "mock":
            raise LLMError("turn() is live only; the mock lookup loop replays fixtures instead")
        kwargs: dict[str, Any] = {
            "model": self.settings.primary_model, "messages": messages,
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
        message = self._create(kwargs, timeout, kind="think" if thinking else "text")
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
        if _is_backup(getattr(_tls, "last", None)) and hasattr(message, "model_dump"):
            assistant = {k: v for k, v in message.model_dump(exclude_none=True).items() if k != "reasoning_content"}
            assistant["role"] = "assistant"
        else:
            assistant = {"role": "assistant", "content": text}
            if calls:
                assistant["tool_calls"] = [{"id": c.id, "type": "function",
                                            "function": {"name": c.name, "arguments": c.arguments}} for c in calls]
        return TurnReply(text, calls, assistant)

    def fixture_json(self, fixture: str) -> Any:
        """MOCK: a fixture as parsed JSON (used by the mock lookup loop)."""
        try:
            data = json.loads(self._load_fixture(fixture))
        except ValueError as exc:
            raise LLMError(f"Fixture {fixture!r} is not valid JSON") from exc
        self._mock()
        return data

    def structured(self, system: str, user: str, schema: type[T], fixture: str,
                   timeout: float | None = None, max_tokens: int | None = None) -> T:
        """Validated `schema` object with thinking OFF and JSON-schema guided decoding (one repair retry, on the
        same provider)."""
        if self.settings.llm_mode == "mock":
            raw = self._load_fixture(fixture)
            try:
                result = parse_as(raw, schema)
            except (ValueError, ValidationError) as exc:
                raise LLMError(f"Fixture {fixture!r} does not match {schema.__name__}: {exc}") from exc
            self._mock()
            return result
        schema_json = json.dumps(schema.model_json_schema())
        system = f"{system}\n\nReply with ONE JSON object only, no prose, matching this JSON schema:\n{schema_json}"
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        kwargs: dict[str, Any] = {
            "model": self.settings.primary_model, "temperature": 0.2,
            "max_tokens": max_tokens or self.settings.llm_structured_max_tokens,
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        }

        def call(msgs: list[dict]) -> str:
            use_schema = self.capabilities["json_schema"] is not False
            fmt = ({"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}}
                   if use_schema else {"type": "json_object"})
            try:
                message = self._create({**kwargs, "messages": msgs, "response_format": fmt}, timeout, "structured")
            except LLMError as exc:
                # the primary without guided decoding: fall back once (the backup handles its own schema
                # fallback, and its errors never say "BadRequest")
                if use_schema and "BadRequest" in str(exc):
                    log.warning("json_schema response_format rejected; falling back to json_object")
                    self.capabilities["json_schema"] = False
                    message = self._create({**kwargs, "messages": msgs, "response_format": {"type": "json_object"}},
                                           timeout, "structured")
                else:
                    raise
            text = strip_thinking(getattr(message, "content", None) or "")
            if not text:
                raise LLMError("LLM returned an empty reply")
            return text

        with self.sticky():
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
        """Check (live mode) which features the PRIMARY supports; results go to `capabilities` and the log.
        Talks to the primary directly (never the backup, never the circuit breaker)."""
        if self.settings.llm_mode == "mock":
            self.capabilities.update(json_schema=True, tool_calls=False, reasoning_content=False, probed=True)
            return dict(self.capabilities)
        caps = self.capabilities
        if not self.primary.configured:
            return dict(caps)
        try:
            resp = httpx.get(f"{self.settings.primary_base_url.rstrip('/')}/models", headers=self._auth_headers(),
                             timeout=HEALTH_TIMEOUT_SECONDS)
            for model in resp.json().get("data", []):
                if model.get("id") == self.settings.primary_model:
                    caps["max_model_len"] = model.get("max_model_len")
        except Exception as exc:  # unreachable: leave everything unknown, calls fall back on errors
            log.warning("LLM probe: server unreachable (%s)", type(exc).__name__)
            return dict(caps)
        create = self.primary.create
        base = {"model": self.settings.primary_model, "temperature": 0.0, "max_tokens": 40,
                "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
        try:
            msg = create({**base, "messages": [{"role": "user", "content": 'Reply {"ok": true}'}],
                          "response_format": {"type": "json_schema", "json_schema": {"name": "Probe", "schema": {
                              "type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}}}},
                         timeout=30)
            caps["json_schema"] = isinstance(extract_json(msg.content or ""), dict)
        except Exception:
            caps["json_schema"] = False
        try:
            msg = create({**base, "max_tokens": 80, "messages": [{"role": "user", "content": "Call the ping tool."}],
                          "tools": [{"type": "function", "function": {"name": "ping", "description": "Ping",
                                                                      "parameters": {"type": "object", "properties": {}}}}],
                          "tool_choice": "auto"}, timeout=30)
            caps["tool_calls"] = bool(getattr(msg, "tool_calls", None))
        except Exception:
            caps["tool_calls"] = False
        try:
            msg = create({**base, "max_tokens": 200, "messages": [{"role": "user", "content": "What is 2+3?"}],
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

        `structured=True` passes the JSON schema as `response_format: json_schema`, so enums in the schema
        constrain decoding. Live mode retries once (same provider) with the validation error, then raises LLMError.
        """
        if self.settings.llm_mode == "mock":
            raw = self._load_fixture(fixture)
            try:
                result = parse_as(raw, schema)
            except (ValueError, ValidationError) as exc:
                raise LLMError(f"Fixture {fixture!r} does not match {schema.__name__}: {exc}") from exc
            self._mock()
            return result

        schema_json = json.dumps(schema.model_json_schema())
        if schema_json not in system:  # callers may already embed it (saves tokens in a 4096 context)
            system = f"{system}\n\nReply with ONE JSON object only, no prose, matching this JSON schema:\n{schema_json}"
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        response_format = ({"type": "json_schema", "json_schema": {"name": schema.__name__,
                                                                   "schema": schema.model_json_schema()}}
                           if structured else None)
        with self.sticky():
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
            self._mock()
            return text
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return self._complete(messages, json_mode=False)

    def chat_messages(self, messages: list[dict], json_mode: bool = False, max_tokens: int | None = None,
                      temperature: float = 0.2) -> str:
        """LIVE ONLY: a reply to ready-made chat messages (the older PartIQ RAG uses this)."""
        if self.settings.llm_mode == "mock":
            raise LLMError("LLM_MODE=mock: set LLM_MODE=live to use the datasheet Q&A model")
        return self._complete(messages, json_mode=json_mode, max_tokens=max_tokens, temperature=temperature)

    def health(self) -> dict[str, Any]:
        """{mode, ok, model, error, primary, fallback, active}: never a URL or key.

        `active` is the provider the next request goes to: "primary", "fallback" or "none"."""
        s = self.settings
        if s.llm_mode == "mock":
            return {"mode": "mock", "ok": True, "model": "mock", "error": None, "primary": None, "fallback": None,
                    "active": "none"}
        primary = self._primary_health()
        fallback = {"provider": s.llm_fallback_provider, "enabled": s.llm_fallback_enabled, "ok": False,
                    "model": s.fallback_model, "requests_today": self.fallback.requests_today(),
                    "limit": s.llm_fallback_daily_request_limit, "error": None}
        if s.llm_fallback_enabled:
            fallback.update(self._fallback_health())
        else:
            fallback["error"] = "disabled (LLM_FALLBACK_ENABLED=false)"
        if primary["ok"] and not (self.primary_skipped() and fallback["ok"]):
            active = "primary"
        elif fallback["ok"]:
            active = "fallback"
        else:
            active = "none"
        result: dict[str, Any] = {
            "mode": "live", "ok": active != "none", "active": active,
            "model": s.fallback_model if active == "fallback" else s.primary_model,
            "error": None if active != "none" else primary["last_error"],
            "primary": primary, "fallback": fallback,
        }
        if primary["ok"]:
            result["capabilities"] = dict(self.capabilities)
        return result

    _fallback_cache: tuple[float, dict] | None = None

    def _fallback_health(self) -> dict[str, Any]:
        """Backup /models check, cached (5 min when ok, 1 min when not) so the UI's 30 s poll stays cheap."""
        now = time.monotonic()
        if self._fallback_cache and now < self._fallback_cache[0]:
            return dict(self._fallback_cache[1])
        result = self.fallback.health()
        self._fallback_cache = (now + (300 if result["ok"] else 60), result)
        return dict(result)

    def _primary_health(self) -> dict[str, Any]:
        s = self.settings
        out: dict[str, Any] = {"ok": False, "model": s.primary_model, "latency_ms": None,
                               "last_error": self.primary_last_error}
        if not self.primary.configured:
            out["last_error"] = "LLM_BASE_URL and LLM_MODEL must be set in live mode"
            return out
        started = time.monotonic()
        try:
            resp = httpx.get(f"{s.primary_base_url.rstrip('/')}/models", headers=self._auth_headers(),
                             timeout=HEALTH_TIMEOUT_SECONDS)
        except httpx.TimeoutException:
            out["last_error"] = "LLM server timed out (is the SSH tunnel up?)"
            return out
        except httpx.HTTPError:
            out["last_error"] = "LLM server unreachable (is the SSH tunnel up and the vLLM job running?)"
            return out
        out["latency_ms"] = round((time.monotonic() - started) * 1000.0, 1)
        if resp.status_code in (401, 403):
            out["last_error"] = "LLM server rejected the API key"
            return out
        if resp.status_code != 200:
            out["last_error"] = f"LLM server returned HTTP {resp.status_code}"
            return out
        try:
            served = [m.get("id") for m in resp.json().get("data", [])]
        except (ValueError, AttributeError):
            out["last_error"] = "LLM server returned an unexpected /models response"
            return out
        if s.primary_model not in served:
            out["last_error"] = f"Model {s.primary_model!r} is not served (available: {served})"
            return out
        out["ok"] = True
        if self.primary_skipped():
            out["last_error"] = self.primary_last_error  # reachable again; requests return after the cool-down
        return out

    # ── internals ────────────────────────────────────────────────────────────
    def _auth_headers(self) -> dict[str, str]:
        key = self.settings.primary_api_key
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _load_fixture(self, fixture: str) -> str:
        if not _FIXTURE_NAME.match(fixture):
            raise LLMError(f"Invalid fixture name {fixture!r}")
        path = self.settings.fixtures_dir / f"{fixture}.json"
        if not path.is_file():
            raise LLMError(f"Mock fixture not found: {path.name}")
        return path.read_text(encoding="utf-8")

    def _complete(self, messages: list[dict], json_mode: bool, response_format: dict | None = None,
                  max_tokens: int | None = None, temperature: float = 0.2) -> str:
        kwargs: dict[str, Any] = {
            "model": self.settings.primary_model,
            "messages": messages,
            "temperature": temperature,
            "extra_body": {"chat_template_kwargs": {"enable_thinking": False}},
        }
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        if response_format:
            kwargs["response_format"] = response_format
        elif json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        message = self._create(kwargs, None, "structured" if json_mode else "text")
        text = strip_thinking(getattr(message, "content", None) or "")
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
