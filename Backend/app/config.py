"""
ProtoPilot settings, loaded from environment variables and `.env` files.

Lookup order (later wins): project-root `.env` → `Backend/.env` → real
environment variables. Every value has a safe default so the app and the
tests run in `LLM_MODE=mock` with no configuration at all.
"""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent

# Backup LLM providers (all OpenAI-compatible). `model` is the default when LLM_FALLBACK_MODEL is empty: check it
# with `python scripts/list_fallback_models.py`, providers retire ids. effort_* None = no reasoning_effort sent.
FALLBACK_PRESETS: dict[str, dict[str, Any]] = {
    # NVIDIA API catalog (build.nvidia.com, keys start with nvapi-)
    "nvidia": {"label": "NVIDIA", "base_url": "https://integrate.api.nvidia.com/v1", "model": "moonshotai/kimi-k3.1-pro",
               "key_fields": ("nvidia_api_key",), "effort_think": "low", "effort_structured": "low"},
    # xAI Grok: the grok-4 family reasons on its own and rejects reasoning_effort
    "grok": {"label": "Grok", "base_url": "https://api.x.ai/v1", "model": "grok-4-1-fast-reasoning",
             "key_fields": ("xai_api_key", "grok_api_key"), "effort_think": None, "effort_structured": None},
    # Groq (LPU inference, keys start with gsk_). qwen/qwen3-32b was retired; gpt-oss-120b passed our reasoning,
    # json_schema and tool-call checks in < 1 s each (2026-12-09)
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b",
             "key_fields": ("groq_api_key",), "effort_think": "medium", "effort_structured": "low"},
}


class Settings(BaseSettings):
    """All ProtoPilot configuration. Field names map to upper-case env vars."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `QDRANT_URL=` means "not set"
        extra="ignore",  # the root .env also holds PartIQ-only variables
    )

    # LLM. Live mode tries the PRIMARY (HPC vLLM Qwen3-32B) first and fails over to the FALLBACK (NVIDIA, Grok or Groq;
    # OpenAI-compatible endpoint) when the primary is unreachable, times out, returns 5xx or does not serve the
    # model (Docs/LLM_FALLBACK.md). The older LLM_BASE_URL / LLM_MODEL / LLM_API_KEY / LLM_TIMEOUT_SECONDS names
    # still work: they are the primary's settings unless the LLM_PRIMARY_* names are set.
    llm_mode: Literal["mock", "live"] = "mock"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 2  # primary transport retries when no fallback is configured (0 with a fallback)
    vllm_base_url: str | None = None  # the PartIQ RAG's older names, used last
    vllm_model: str | None = None
    vllm_api_key: SecretStr | None = None
    llm_primary_base_url: str | None = None
    llm_primary_model: str | None = None
    llm_primary_api_key: SecretStr | None = None
    llm_primary_connect_timeout_s: float = 4.0
    llm_primary_timeout_s: float | None = None  # None: LLM_TIMEOUT_SECONDS
    llm_primary_retry_after_s: float = 60.0  # circuit breaker: skip the primary this long after it fails
    # backup: any OpenAI-compatible provider from FALLBACK_PRESETS (nvidia, grok = xAI, groq). Base URL, model and
    # reasoning effort default to the provider's preset; set them here only to override it.
    llm_fallback_enabled: bool = True  # only used when the provider's API key is set too
    llm_fallback_provider: Literal["nvidia", "grok", "groq"] = "nvidia"
    llm_fallback_base_url: str | None = None  # None: the provider's preset URL
    llm_fallback_model: str | None = None  # None: the provider's preset model
    llm_fallback_api_key: SecretStr | None = None  # None: the provider's own key name below
    nvidia_api_key: SecretStr | None = None
    xai_api_key: SecretStr | None = None  # Grok (xAI); GROK_API_KEY also works
    grok_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    llm_fallback_timeout_s: float = 90.0
    llm_fallback_reasoning_effort_think: str | None = None  # None: preset; "off": never send reasoning_effort
    llm_fallback_reasoning_effort_structured: str | None = None
    llm_fallback_max_tokens: int = 4096  # floor for the backup's max_tokens (thinking tokens count against it)
    llm_fallback_daily_request_limit: int = 500
    llm_think_max_tokens: int = 4096  # think(): Qwen3 thinking on (reasoning + answer)
    llm_structured_max_tokens: int = 2048  # structured(): thinking off, JSON only
    llm_probe_on_startup: bool = True  # live mode: check json_schema / tool calls / reasoning_content support

    # Design agent (design/agent.py). Off = the earlier decomposition flow (Mode A/B) for new projects.
    design_agent: bool = True
    agent_budget_seconds: float = 120.0  # wall-clock budget for one agent run / one chat message (incl. lookups)
    agent_think_max_tokens: int = 1536  # thinking budget per agent step (keeps a run near the time budget)
    agent_max_revisions: int = 2
    # lookup tools (design/tools.py): relaxed defaults for better answers; tighten for speed
    agent_tool_calls_per_step: int = 15
    agent_tool_calls_per_turn: int = 40
    agent_tool_result_chars: int = 12000  # ≈ 3000 tokens per tool result
    agent_passage_chars: int = 1200  # per datasheet passage
    agent_datasheet_timeout_seconds: float = 30.0
    # False (default): relaxed trust rules (citations to any page of a looked-up datasheet are kept, numbers found
    # in lookups may appear in replies, datasheet/catalogue conflicts are review notes without forcing "needs
    # review"). True: exact-page citations only, numbers only from the facts, conflicts force review.
    agent_strict_trust: bool = False
    preload_retrieval: bool = True  # load BGE-M3, Qdrant and the reranker in the background at API start

    # Vector store (set one of URL or PATH; used for datasheet citations)
    qdrant_url: str | None = None
    qdrant_path: str | None = None
    qdrant_collection: str = "component_documents"
    qdrant_timeout_seconds: float = 5.0

    # Embeddings (same model as PartIQ ingestion: vectors must match the collection)
    embed_model: str = "BAAI/bge-m3"
    embed_device: str = "auto"  # auto | cpu | cuda | mps
    embed_batch_size: int = 4
    embed_local_files_only: bool = True

    # Data
    data_dir: Path = BACKEND_DIR / "data"
    # DEMO ONLY: JSON overlay (capabilities, interfaces, test parts) applied on top of components.json,
    # e.g. tests/fixtures/modeb_overlay.json, until the workbook has those columns. Unset = real catalogue only.
    catalogue_overlay: Path | None = None
    fixtures_dir: Path = BACKEND_DIR / "tests" / "fixtures"

    # API
    cors_origins: list[str] = ["http://localhost:5173"]

    # Persistence (projects, versions, artifacts). Relative paths are resolved against Backend/.
    database_url: str = "sqlite:///data/runtime/protopilot.db"
    runtime_dir: Path = Path("data/runtime")  # artifact files: <runtime_dir>/projects/<project>/<version>/
    datasheet_max_mb: int = 25  # uploaded datasheet PDFs (stored in <runtime_dir>/datasheets/)

    def resolved_database_url(self) -> str:
        """DATABASE_URL with a relative SQLite path made absolute under Backend/."""
        prefix = "sqlite:///"
        if self.database_url.startswith(prefix) and not self.database_url.startswith(prefix + "/") \
                and self.database_url != prefix + ":memory:":
            return prefix + str(BACKEND_DIR / self.database_url[len(prefix):])
        return self.database_url

    def resolved_runtime_dir(self) -> Path:
        return self.runtime_dir if self.runtime_dir.is_absolute() else BACKEND_DIR / self.runtime_dir

    # ── LLM providers (new LLM_PRIMARY_* names win over the older LLM_* names) ──
    @property
    def primary_base_url(self) -> str | None:
        return self.llm_primary_base_url or self.llm_base_url or self.vllm_base_url

    @property
    def primary_model(self) -> str | None:
        return self.llm_primary_model or self.llm_model or self.vllm_model

    @property
    def primary_api_key(self) -> str:
        key = self.llm_primary_api_key or self.llm_api_key or self.vllm_api_key
        return key.get_secret_value() if key else ""

    @property
    def primary_timeout(self) -> float:
        return self.llm_primary_timeout_s or self.llm_timeout_seconds

    @property
    def fallback_preset(self) -> dict[str, Any]:
        return FALLBACK_PRESETS[self.llm_fallback_provider]

    @property
    def fallback_label(self) -> str:
        return self.fallback_preset["label"]

    @property
    def fallback_base_url(self) -> str:
        return self.llm_fallback_base_url or self.fallback_preset["base_url"]

    @property
    def fallback_model(self) -> str | None:
        return self.llm_fallback_model or self.fallback_preset["model"]

    @property
    def fallback_api_key(self) -> str:
        """The backup's key: LLM_FALLBACK_API_KEY, else the provider's own name (NVIDIA_API_KEY, XAI_API_KEY ...)."""
        keys = [self.llm_fallback_api_key, *(getattr(self, f) for f in self.fallback_preset["key_fields"])]
        key = next((k for k in keys if k), None)
        return key.get_secret_value() if key else ""

    def fallback_reasoning_effort(self, think: bool) -> str | None:
        """reasoning_effort for the backup (None = do not send it)."""
        value = self.llm_fallback_reasoning_effort_think if think else self.llm_fallback_reasoning_effort_structured
        if value is None:
            value = self.fallback_preset["effort_think" if think else "effort_structured"]
        return None if value in (None, "", "off") else value

    @property
    def fallback_configured(self) -> bool:
        """Fallback switched on AND usable (key and model set)."""
        return bool(self.llm_fallback_enabled and self.fallback_api_key and self.fallback_model
                    and self.fallback_base_url)


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings (call `get_settings.cache_clear()` in tests)."""
    return Settings()
