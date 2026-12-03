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
    fixtures_dir: Path = BACKEND_DIR / "tests" / "fixtures"

    # API
    cors_origins: list[str] = ["http://localhost:5173"]


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings (call `get_settings.cache_clear()` in tests)."""
    return Settings()
