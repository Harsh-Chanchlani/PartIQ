"""
ProtoPilot settings, loaded from environment variables and `.env` files.

Lookup order (later wins): project-root `.env` → `Backend/.env` → real
environment variables. Every value has a safe default so the app and the
tests run in `LLM_MODE=mock` with no configuration at all.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """All ProtoPilot configuration. Field names map to upper-case env vars."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `QDRANT_URL=` means "not set"
        extra="ignore",  # the root .env also holds PartIQ-only variables
    )

    # LLM
    llm_mode: Literal["mock", "live"] = "mock"
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 2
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


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings (call `get_settings.cache_clear()` in tests)."""
    return Settings()
