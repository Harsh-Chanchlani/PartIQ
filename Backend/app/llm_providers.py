"""
The two live LLM providers behind `LLMClient` (Backend/app/llm.py), both reached with the `openai` client:

* `PrimaryVLLM`: Qwen3-32B on the HPC vLLM server (SSH tunnel). Sends vLLM options (chat_template_kwargs, top_k).
* `FallbackOpenAICompat`: the backup, used only when the primary is down: NVIDIA (API catalog), xAI Grok or Groq through
  their OpenAI-compatible endpoints (LLM_FALLBACK_PROVIDER, presets in config.FALLBACK_PRESETS). Requests are
  translated: vLLM-only options are removed, `reasoning_effort` is set per call type (if the provider takes it),
  JSON schemas are inlined (no $ref/$defs, no recursion), 429/503s are retried with backoff, and every request
  counts against a daily limit kept in SQLite.

Both expose `create(kwargs, kind, timeout) -> message` (the first choice's message). `kind` is "think" (thinking
on), "structured" (JSON) or "text". `LLMClient` builds the request (prompts, schema, tools), routes it (primary
first, circuit breaker, failover) and parses the reply, so every call style (chat_text, think, structured, the
tool loop) works with either provider. Errors and logs never contain URLs, keys or prompts.
"""

from __future__ import annotations

import copy
import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx

from Backend.app.config import Settings

log = logging.getLogger(__name__)

CallKind = Literal["think", "structured", "text"]

# options only vLLM understands: never sent to the backup
VLLM_ONLY = ("extra_body", "top_k", "min_p", "repetition_penalty", "chat_template_kwargs", "skip_special_tokens")
BACKUP_SYSTEM_LINE = "Return only the requested output; no preamble."
# JSON-schema keywords a backup's structured output may reject; dropped (and logged) only after a rejection
RISKY_KEYWORDS = ("default", "title", "additionalProperties", "pattern", "format", "examples", "const",
                         "minLength", "maxLength", "minItems", "maxItems", "exclusiveMinimum", "exclusiveMaximum",
                         "uniqueItems", "discriminator", "propertyNames", "minProperties", "maxProperties")
BACKOFF_SECONDS = (1.0, 2.0, 4.0)


class LLMError(RuntimeError):
    """Raised when the LLM is unreachable or its output cannot be validated."""


class ProviderDown(LLMError):
    """The primary failed in a way that should fail over: unreachable, timed out, HTTP 5xx or model not found."""


def is_failover_error(exc: BaseException) -> bool:
    """Connection refused / connect or read timeout / HTTP 5xx / 404 → fail over. Our own 4xx bugs do not."""
    from openai import APIConnectionError, APIStatusError, NotFoundError  # APITimeoutError ⊂ APIConnectionError

    if isinstance(exc, (APIConnectionError, NotFoundError, httpx.TransportError)):
        return True
    return isinstance(exc, APIStatusError) and exc.status_code >= 500


def first_message(response: Any) -> Any:
    choices = getattr(response, "choices", None) or []
    if not choices or not choices[0].message:
        raise LLMError("LLM returned no choices")
    return choices[0].message


# ── primary: HPC vLLM ────────────────────────────────────────────────────────
class PrimaryVLLM:
    name = "primary"

    def __init__(self, settings: Settings, client: Any | None = None):
        self.settings = settings
        self._client = client  # injectable OpenAI-like client for tests

    @property
    def model(self) -> str | None:
        return self.settings.primary_model

    @property
    def configured(self) -> bool:
        return bool(self.settings.primary_base_url and self.settings.primary_model)

    def _timeout(self, seconds: float) -> httpx.Timeout:
        return httpx.Timeout(seconds, connect=self.settings.llm_primary_connect_timeout_s)

    def client(self) -> Any:
        if self._client is None:
            s = self.settings
            if not self.configured:
                raise LLMError("LLM_BASE_URL (or LLM_PRIMARY_BASE_URL) and LLM_MODEL must be set when LLM_MODE=live")
            from openai import OpenAI

            self._client = OpenAI(base_url=s.primary_base_url, api_key=s.primary_api_key or "not-needed",
                                  timeout=self._timeout(s.primary_timeout),
                                  # with a backup, fail over at once instead of retrying a dead tunnel
                                  max_retries=0 if s.fallback_configured else s.llm_max_retries)
        return self._client

    def create(self, kwargs: dict[str, Any], kind: CallKind = "text", timeout: float | None = None) -> Any:
        client = self.client()
        if timeout is not None and hasattr(client, "with_options"):
            client = client.with_options(timeout=self._timeout(max(5.0, timeout)))
        try:
            response = client.chat.completions.create(**kwargs)
        except LLMError:
            raise
        except Exception as exc:  # openai errors may embed the URL; keep messages generic
            error = ProviderDown if is_failover_error(exc) else LLMError
            raise error(f"LLM request failed ({type(exc).__name__})") from exc
        return first_message(response)


# ── fallback: NVIDIA / Grok / Groq (OpenAI-compatible endpoints) ─────────────
def inline_schema(schema: dict) -> dict:
    """Pydantic JSON schema → the same schema with every $ref inlined, $defs removed and recursion cut."""
    defs = {**schema.get("definitions", {}), **schema.get("$defs", {})}

    def walk(node: Any, seen: frozenset[str]) -> Any:
        if isinstance(node, list):
            return [walk(x, seen) for x in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            name = str(node["$ref"]).rsplit("/", 1)[-1]
            rest = {k: walk(v, seen) for k, v in node.items() if k not in ("$ref", "$defs", "definitions")}
            if name in seen or name not in defs:  # recursive (or unknown) reference: an open object instead
                log.warning("Backup schema: cut recursive reference %s", name)
                return {"type": "object", **rest}
            return {**walk(defs[name], seen | {name}), **rest}
        return {k: walk(v, seen) for k, v in node.items() if k not in ("$defs", "definitions")}

    return walk(schema, frozenset())


def drop_keywords(schema: Any, keywords: set[str], in_properties: bool = False) -> Any:
    """Remove JSON-schema keywords (never property NAMES, which live under "properties")."""
    if isinstance(schema, list):
        return [drop_keywords(x, keywords) for x in schema]
    if not isinstance(schema, dict):
        return schema
    if in_properties:
        return {name: drop_keywords(sub, keywords) for name, sub in schema.items()}
    return {k: drop_keywords(v, keywords, in_properties=(k == "properties"))
            for k, v in schema.items() if k not in keywords}


def used_keywords(schema: Any, keywords: tuple[str, ...], in_properties: bool = False) -> set[str]:
    found: set[str] = set()
    if isinstance(schema, list):
        for x in schema:
            found |= used_keywords(x, keywords)
    elif isinstance(schema, dict):
        for k, v in schema.items():
            if in_properties:
                found |= used_keywords(v, keywords)
                continue
            if k in keywords:
                found.add(k)
            found |= used_keywords(v, keywords, in_properties=(k == "properties"))
    return found


class DailyCounter:
    """Requests per provider per UTC day, in a small SQLite file (survives restarts)."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=5)
        con.execute("CREATE TABLE IF NOT EXISTS llm_requests (day TEXT NOT NULL, provider TEXT NOT NULL, "
                    "requests INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, provider))")
        return con

    @staticmethod
    def today() -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def count(self, provider: str) -> int:
        with self._lock, self._connect() as con:
            row = con.execute("SELECT requests FROM llm_requests WHERE day = ? AND provider = ?",
                              (self.today(), provider)).fetchone()
        return int(row[0]) if row else 0

    def add(self, provider: str) -> int:
        with self._lock, self._connect() as con:
            con.execute("INSERT INTO llm_requests (day, provider, requests) VALUES (?, ?, 1) "
                        "ON CONFLICT(day, provider) DO UPDATE SET requests = requests + 1", (self.today(), provider))
            row = con.execute("SELECT requests FROM llm_requests WHERE day = ? AND provider = ?",
                              (self.today(), provider)).fetchone()
        return int(row[0])


class _Rejected(LLMError):
    """The backup answered HTTP 400 (the request itself was not accepted)."""

    def __init__(self, detail: str, label: str = "backup"):
        super().__init__(f"Backup LLM ({label}) rejected the request (HTTP 400)")
        self.detail = detail  # API error text: used to pick keywords to drop, never shown or logged in full


class FallbackOpenAICompat:
    """The backup provider. `name` is the provider id ("nvidia", "grok", "groq"): it is what `served_by` reports
    and the key of the daily counter."""

    def __init__(self, settings: Settings, client: Any | None = None, counter: DailyCounter | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.settings = settings
        self._client = client  # injectable OpenAI-like client for tests
        self.counter = counter or DailyCounter(settings.resolved_runtime_dir() / "llm_usage.sqlite3")
        self._sleep = sleep
        self._no_effort = False  # set if the model rejects reasoning_effort (then it is no longer sent)
        self.name = settings.llm_fallback_provider
        self.label = settings.fallback_label

    @property
    def model(self) -> str | None:
        return self.settings.fallback_model

    @property
    def configured(self) -> bool:
        return self.settings.fallback_configured

    @property
    def limit(self) -> int:
        return self.settings.llm_fallback_daily_request_limit

    def requests_today(self) -> int:
        try:
            return self.counter.count(self.name)
        except sqlite3.Error:
            return 0

    def client(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            s = self.settings
            self._client = OpenAI(base_url=s.fallback_base_url, api_key=s.fallback_api_key,
                                  timeout=httpx.Timeout(s.llm_fallback_timeout_s, connect=10.0), max_retries=0)
        return self._client

    # ── request translation ──────────────────────────────────────────────────
    def translate(self, kwargs: dict[str, Any], kind: CallKind) -> dict[str, Any]:
        """A vLLM request → a backup request (same prompts and schema; no vLLM-only options)."""
        s = self.settings
        req = {k: copy.deepcopy(v) for k, v in kwargs.items() if k not in VLLM_ONLY and not k.startswith("guided_")}
        req["model"] = self.model
        req["max_tokens"] = max(int(req.get("max_tokens") or 0), s.llm_fallback_max_tokens)
        effort = s.fallback_reasoning_effort(think=kind == "think")
        if effort and not self._no_effort:
            req["reasoning_effort"] = effort
        messages = [{k: v for k, v in m.items() if k != "reasoning_content"} for m in req.get("messages", [])]
        system = next((m for m in messages if m.get("role") == "system"), None)
        if system is None:
            messages.insert(0, {"role": "system", "content": BACKUP_SYSTEM_LINE})
        elif isinstance(system.get("content"), str):
            system["content"] = f"{system['content']}\n\n{BACKUP_SYSTEM_LINE}"
        req["messages"] = messages
        fmt = req.get("response_format")
        if isinstance(fmt, dict) and fmt.get("type") == "json_schema":
            spec = fmt.get("json_schema") or {}
            req["response_format"] = {"type": "json_schema", "json_schema": {
                "name": spec.get("name", "Reply"), "schema": inline_schema(spec.get("schema") or {})}}
        return req

    # ── sending ──────────────────────────────────────────────────────────────
    def create(self, kwargs: dict[str, Any], kind: CallKind = "text", timeout: float | None = None) -> Any:
        req = self.translate(kwargs, kind)
        fmt = req.get("response_format") or {}
        if fmt.get("type") != "json_schema":
            return self._send(req, timeout)
        try:  # 1) inlined schema
            return self._send(req, timeout)
        except _Rejected as exc:
            schema = fmt["json_schema"]["schema"]
            named = {k for k in RISKY_KEYWORDS if k in exc.detail}
            drop = (named or used_keywords(schema, RISKY_KEYWORDS)) & used_keywords(schema, RISKY_KEYWORDS)
            if drop:  # 2) without the keywords it may not support
                log.warning("%s rejected the JSON schema; retrying without: %s", self.label, ", ".join(sorted(drop)))
                stripped = {**req, "response_format": {"type": "json_schema", "json_schema": {
                    **fmt["json_schema"], "schema": drop_keywords(schema, drop)}}}
                try:
                    return self._send(stripped, timeout)
                except _Rejected:
                    pass
        # 3) plain JSON mode: the schema is already in the system prompt and the reply is validated by the caller
        log.warning("%s rejected the JSON schema; using json_object mode with the schema in the prompt", self.label)
        return self._send({**req, "response_format": {"type": "json_object"}}, timeout)

    def _send(self, req: dict[str, Any], timeout: float | None) -> Any:
        from openai import BadRequestError, RateLimitError

        client = self.client()
        if timeout is not None and hasattr(client, "with_options"):
            client = client.with_options(timeout=httpx.Timeout(min(max(5.0, timeout), self.settings.llm_fallback_timeout_s),
                                                               connect=10.0))
        for attempt in range(len(BACKOFF_SECONDS) + 1):
            self._count_request()
            try:
                return first_message(client.chat.completions.create(**req))
            except BadRequestError as exc:
                detail = str(getattr(exc, "body", None) or exc)
                if "reasoning" in detail.lower() and "reasoning_effort" in req and not self._no_effort:
                    log.warning("%s model %s rejected reasoning_effort; sending requests without it", self.label, self.model)
                    self._no_effort = True
                    req = {k: v for k, v in req.items() if k != "reasoning_effort"}
                    continue
                raise _Rejected(detail, self.label) from exc
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                limited = isinstance(exc, RateLimitError) or status == 429 or "RESOURCE_EXHAUSTED" in str(exc)
                # 503 = "model is experiencing high demand" / over capacity: temporary, so back off like a 429
                busy = status == 503 or "UNAVAILABLE" in str(getattr(exc, "body", "") or "")
                if limited or busy:
                    what = "rate-limited (429)" if limited else "overloaded (503 high demand)"
                    if attempt < len(BACKOFF_SECONDS):
                        log.warning("%s %s; retrying in %.0f s", self.label, what, BACKOFF_SECONDS[attempt])
                        self._sleep(BACKOFF_SECONDS[attempt])
                        continue
                    hint = "" if limited else " or choose another LLM_FALLBACK_MODEL"
                    raise LLMError(f"Backup LLM ({self.label}) is {what}; try again in a minute{hint}") from exc
                raise LLMError(f"Backup LLM ({self.label}) request failed ({type(exc).__name__})") from exc
        raise LLMError(f"Backup LLM ({self.label}) is rate-limited (429); try again in a minute")

    def _count_request(self) -> None:
        try:
            used = self.counter.count(self.name)
        except sqlite3.Error as exc:  # a broken counter must not stop requests
            log.warning("Backup request counter unavailable (%s)", type(exc).__name__)
            return
        if used >= self.limit:
            raise LLMError(f"Backup LLM ({self.label}) daily request limit reached ({self.limit}); "
                           "raise LLM_FALLBACK_DAILY_REQUEST_LIMIT or wait until tomorrow (UTC)")
        try:
            self.counter.add(self.name)
        except sqlite3.Error:
            pass

    def health(self) -> dict[str, Any]:
        """GET <base>/models with the key (never returned): is the configured model available?"""
        out: dict[str, Any] = {"ok": False, "error": None}
        if not self.configured:
            out["error"] = f"not configured (set {self.settings.fallback_preset['key_fields'][0].upper()})"
            return out
        if self.requests_today() >= self.limit:
            out["error"] = f"daily request limit reached ({self.limit})"
            return out
        key = self.settings.fallback_api_key
        try:
            resp = httpx.get(f"{self.settings.fallback_base_url.rstrip('/')}/models",
                             headers={"Authorization": f"Bearer {key}"}, timeout=5.0)
        except httpx.HTTPError:
            out["error"] = f"{self.label} API unreachable"
            return out
        if resp.status_code in (400, 401, 403):
            out["error"] = f"{self.label} API rejected the key"
            return out
        if resp.status_code != 200:
            out["error"] = f"{self.label} API returned HTTP {resp.status_code}"
            return out
        try:
            ids = {str(m.get("id", "")) for m in resp.json().get("data", [])}
        except (ValueError, AttributeError):
            out["error"] = "unexpected /models response"
            return out
        if self.model not in ids and f"models/{self.model}" not in ids:
            out["error"] = f"model {self.model!r} is not available to this key (see scripts/list_fallback_models.py)"
            return out
        out["ok"] = True
        return out

