"""
Centralized LLM provider abstraction.

The PartIQ RAG (`services.get("llm")`) now uses `UnifiedLLMProvider`, a thin adapter over the app's single
LLM client (`Backend.app.llm`): HPC vLLM first, the NVIDIA/Grok/Groq backup when it is down (only if configured;
Docs/LLM_FALLBACK.md). The older direct providers below are kept for scripts that build one explicitly.

Never logs or exposes API keys or base URLs.
"""

from __future__ import annotations

import json
import logging
import re
import time
from abc import ABC, abstractmethod
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    OpenAI,
    PermissionDeniedError,
)

log = logging.getLogger(__name__)

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)

HPC_UNREACHABLE_MSG = (
    "Unable to reach the HPC inference server. "
    "Please check that the Slurm inference job is running and the SSH tunnel is active."
)


class LLMError(RuntimeError):
    """Base error for all LLM provider failures."""

    status_code: int = 502


class LLMConnectionError(LLMError):
    status_code = 503


class LLMAuthError(LLMError):
    status_code = 401


class LLMModelNotFoundError(LLMError):
    status_code = 503


class LLMTimeoutError(LLMError):
    status_code = 504


class LLMContextLengthError(LLMError):
    status_code = 400


class LLMResponseError(LLMError):
    status_code = 502


class LLMServerError(LLMError):
    status_code = 502


def _strip_reasoning(text: str) -> str:
    """Reasoning models (e.g. Qwen3) may emit <think>…</think> before the answer."""
    return _THINK.sub("", text or "").strip()


def parse_json_object(raw: str) -> dict | None:
    raw = (raw or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            value = json.loads(raw[start:end + 1])
        except json.JSONDecodeError:
            return None
    return value if isinstance(value, dict) else None


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (~3 chars/token for dense datasheet tables)."""
    if not text:
        return 0
    return max(1, (len(text) + 2) // 3)


def estimate_messages_tokens(messages: list[dict]) -> int:
    # ~4 tokens overhead per message + ~3 chars/token for content
    return sum(4 + estimate_tokens(str(m.get("content", ""))) for m in messages)


class BaseLLMProvider(ABC):
    provider_name: str = "base"

    @abstractmethod
    def chat(self, messages: list[dict], json_mode: bool = False, max_tokens: int | None = None) -> str:
        ...

    @abstractmethod
    def chat_json(self, messages: list[dict], max_tokens: int | None = None) -> dict | None:
        ...

    @abstractmethod
    def health_check(self) -> dict[str, Any]:
        ...

    def ping(self) -> bool:
        return self.health_check().get("status") == "connected"


class OpenAICompatibleProvider(BaseLLMProvider):
    """OpenAI-compatible Chat Completions client with explicit error mapping and no auto-retries."""

    provider_name = "openai_compatible"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "not-needed",
        temperature: float = 0.2,
        max_tokens: int = 512,
        timeout: float = 300.0,
        max_context_tokens: int = 4096,
        disable_thinking: bool = False,
        provider_name: str | None = None,
    ):
        if provider_name:
            self.provider_name = provider_name
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_context_tokens = max_context_tokens
        self.disable_thinking = disable_thinking

        # Keep API key private; OpenAI SDK requires a non-empty string header.
        effective_key = (api_key or "").strip() or "not-needed"
        # max_retries=0 ensures timed-out expensive inference requests are never retried automatically.
        self.client = OpenAI(base_url=self.base_url, api_key=effective_key, timeout=timeout, max_retries=0)
        self.last_latency_ms: float | None = None
        self.last_usage: dict[str, int] | None = None

    def _extra_body(self) -> dict[str, Any] | None:
        if self.disable_thinking:
            return {"chat_template_kwargs": {"enable_thinking": False}}
        return None

    def _map_api_error(self, exc: Exception) -> LLMError:
        if isinstance(exc, (AuthenticationError, PermissionDeniedError)):
            return LLMAuthError("LLM authentication failed. Check VLLM_API_KEY in the backend .env file.")
        if isinstance(exc, APITimeoutError):
            return LLMTimeoutError(
                f"LLM request timed out after {int(self.timeout)}s. "
                "Try a shorter question or check HPC GPU load."
            )
        if isinstance(exc, APIConnectionError):
            if self.provider_name == "vllm":
                return LLMConnectionError(HPC_UNREACHABLE_MSG)
            return LLMConnectionError(f"Unable to reach LLM server at {self.base_url}.")
        if isinstance(exc, NotFoundError):
            return LLMModelNotFoundError(
                f"Model '{self.model}' was not found or is not loaded on the inference server."
            )
        if isinstance(exc, BadRequestError):
            msg = str(exc).lower()
            if "context" in msg or "maximum" in msg or "token" in msg or "too long" in msg:
                return LLMContextLengthError(
                    f"Prompt exceeded the model's {self.max_context_tokens}-token context limit."
                )
            return LLMServerError(f"Inference server rejected the request: {exc}")
        if isinstance(exc, APIStatusError):
            return LLMServerError(f"Inference server returned HTTP {exc.status_code}.")
        return LLMServerError(f"Unexpected LLM error: {exc}")

    def _create_completion(self, messages: list[dict], json_mode: bool, max_tokens: int | None):
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        extra_body = self._extra_body()
        if extra_body:
            kwargs["extra_body"] = extra_body

        try:
            return self.client.chat.completions.create(**kwargs)
        except BadRequestError as exc:
            # If the running vLLM version does not support chat_template_kwargs, retry once without extra_body.
            if extra_body and "chat_template_kwargs" in str(exc):
                log.warning("vLLM rejected chat_template_kwargs; retrying without extra_body.")
                kwargs.pop("extra_body", None)
                return self.client.chat.completions.create(**kwargs)
            raise

    def chat(self, messages: list[dict], json_mode: bool = False, max_tokens: int | None = None) -> str:
        t0 = time.perf_counter()
        try:
            response = self._create_completion(messages, json_mode=json_mode, max_tokens=max_tokens)
        except LLMError:
            raise
        except Exception as exc:
            raise self._map_api_error(exc) from exc
        finally:
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        usage = getattr(response, "usage", None)
        if usage is not None:
            self.last_usage = {
                "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
                "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
                "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
            }
        else:
            self.last_usage = None

        choices = getattr(response, "choices", None) or []
        if not choices or getattr(choices[0], "message", None) is None:
            raise LLMResponseError("Inference server returned an empty response.")

        content = _strip_reasoning(choices[0].message.content or "")
        if not content:
            raise LLMResponseError("Model returned an empty answer.")
        return content

    def chat_json(self, messages: list[dict], max_tokens: int | None = None) -> dict | None:
        """Ask for a JSON object. Returns None if the model doesn't produce valid JSON."""
        raw = self.chat(messages, json_mode=True, max_tokens=max_tokens)
        return parse_json_object(raw)

    def health_check(self) -> dict[str, Any]:
        """Verify reachability via GET /v1/models and check whether the configured model is loaded."""
        t0 = time.perf_counter()
        base_info = {
            "provider": self.provider_name,
            "configured_model": self.model,
            "available_models": [],
            "model_loaded": False,
            "latency_ms": None,
            "endpoint": self.base_url,
            "max_context_tokens": self.max_context_tokens,
            "error": None,
        }
        try:
            models_page = self.client.models.list()
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            available = [m.id for m in getattr(models_page, "data", []) if getattr(m, "id", None)]
            model_loaded = self.model in available
            if not model_loaded:
                return {
                    **base_info,
                    "status": "model_unavailable",
                    "available_models": available,
                    "model_loaded": False,
                    "latency_ms": latency_ms,
                    "error": f"Model '{self.model}' is not loaded on vLLM. Available: {available or 'none'}.",
                }
            return {
                **base_info,
                "status": "connected",
                "available_models": available,
                "model_loaded": True,
                "latency_ms": latency_ms,
            }
        except (AuthenticationError, PermissionDeniedError):
            return {
                **base_info,
                "status": "auth_error",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "error": "Authentication failed against HPC vLLM. Check VLLM_API_KEY.",
            }
        except (APIConnectionError, APITimeoutError):
            return {
                **base_info,
                "status": "disconnected",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "error": HPC_UNREACHABLE_MSG if self.provider_name == "vllm" else f"Cannot reach {self.base_url}.",
            }
        except Exception as exc:
            return {
                **base_info,
                "status": "error",
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "error": f"LLM health check failed: {exc}",
            }


class VLLMProvider(OpenAICompatibleProvider):
    """Dedicated provider for HPC-hosted vLLM (Qwen3-32B over SSH tunnel)."""

    provider_name = "vllm"


def create_llm_provider(cfg) -> BaseLLMProvider:
    provider = getattr(cfg, "llm_provider", "vllm").lower()
    if provider == "vllm":
        return VLLMProvider(
            base_url=cfg.llm_base_url,
            model=cfg.llm_model,
            api_key=cfg.llm_api_key,
            temperature=cfg.llm_temperature,
            max_tokens=cfg.llm_max_tokens,
            timeout=cfg.llm_timeout,
            max_context_tokens=cfg.llm_max_context_tokens,
            disable_thinking=cfg.llm_disable_thinking,
            provider_name="vllm",
        )
    if provider in {"ollama", "openai", "openai_compatible"}:
        return OpenAICompatibleProvider(
            base_url=cfg.llm_base_url,
            model=cfg.llm_model,
            api_key=cfg.llm_api_key,
            temperature=cfg.llm_temperature,
            max_tokens=cfg.llm_max_tokens,
            timeout=cfg.llm_timeout,
            max_context_tokens=cfg.llm_max_context_tokens,
            disable_thinking=cfg.llm_disable_thinking,
            provider_name=provider,
        )
    raise ValueError(f"Unsupported LLM_PROVIDER: '{provider}'. Expected 'vllm' or 'ollama'.")


class UnifiedLLMProvider(BaseLLMProvider):
    """The PartIQ provider interface (`chat`, `chat_json`, `health_check`) on top of `Backend.app.llm.LLMClient`,
    so PartIQ RAG answers and metadata extraction use the same primary → backup chain as the rest of the app."""

    provider_name = "vllm"

    def __init__(self, temperature: float = 0.2, max_tokens: int = 512, max_context_tokens: int = 4096, llm=None):
        from Backend.app.llm import get_llm

        self._llm = llm or get_llm()
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_context_tokens = max_context_tokens
        self.model = self._llm.settings.primary_model
        self.last_latency_ms: float | None = None
        self.last_usage: dict[str, int] | None = None

    def chat(self, messages: list[dict], json_mode: bool = False, max_tokens: int | None = None) -> str:
        from Backend.app.llm import LLMError as AppLLMError

        t0 = time.perf_counter()
        try:
            text = self._llm.chat_messages(messages, json_mode=json_mode, max_tokens=max_tokens or self.max_tokens,
                                           temperature=self.temperature)
        except AppLLMError as exc:
            raise LLMConnectionError(f"{HPC_UNREACHABLE_MSG} ({exc})") from exc
        finally:
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        served = self._llm.last_served or {}
        self.provider_name = "vllm" if served.get("provider") in (None, "primary", "mock") else served["provider"]
        self.model = served.get("model") or self.model
        return _strip_reasoning(text)

    def chat_json(self, messages: list[dict], max_tokens: int | None = None) -> dict | None:
        return parse_json_object(self.chat(messages, json_mode=True, max_tokens=max_tokens))

    def health_check(self) -> dict[str, Any]:
        h = self._llm.health()
        active = h.get("active")
        return {
            "status": "connected" if h.get("ok") else "disconnected",
            "provider": self._llm.settings.llm_fallback_provider if active == "fallback" else "vllm",
            "configured_model": h.get("model"),
            "available_models": [h["model"]] if h.get("ok") and h.get("model") else [],
            "model_loaded": bool(h.get("ok")),
            "latency_ms": (h.get("primary") or {}).get("latency_ms"),
            "endpoint": None,  # never expose the base URL
            "max_context_tokens": self.max_context_tokens,
            "error": h.get("error"),
            "active": active,
        }
