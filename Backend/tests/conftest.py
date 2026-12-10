"""Force mock mode so the suite never touches the HPC, whatever `.env` says.

Every test also gets its own temporary projects database and runtime folder, so
tests never write to the developer's Backend/data/runtime/.
"""

import pytest

from Backend.app import catalogue
from Backend.app.config import get_settings
from Backend.app.project import api as project_api
from Backend.app.uploads import api as uploads_api
from Backend.app.uploads.registry import DatasheetRegistry


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch, tmp_path_factory):
    runtime = tmp_path_factory.mktemp("runtime")
    monkeypatch.setenv("LLM_MODE", "mock")
    # the existing suite covers the decomposition flow; the design agent is exercised by the smoke run
    monkeypatch.setenv("DESIGN_AGENT", "false")
    monkeypatch.setenv("PRELOAD_RETRIEVAL", "false")  # no model loading at app start in tests
    monkeypatch.setenv("USE_RERANKER", "false")  # never load the real cross-encoder (tests use a fake one)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{runtime / 'protopilot.db'}")
    monkeypatch.setenv("RUNTIME_DIR", str(runtime))
    # live-mode tests build their own Settings: no provider settings may leak in from the developer's
    # environment (the PartIQ config's load_dotenv exports the root .env's VLLM_* names into os.environ)
    for name in ("VLLM_BASE_URL", "VLLM_MODEL", "VLLM_API_KEY", "NVIDIA_API_KEY", "XAI_API_KEY", "GROK_API_KEY",
                 "GROQ_API_KEY", "LLM_FALLBACK_API_KEY", "LLM_FALLBACK_PROVIDER", "LLM_FALLBACK_MODEL",
                 "LLM_FALLBACK_BASE_URL", "LLM_FALLBACK_REASONING_EFFORT_THINK",
                 "LLM_FALLBACK_REASONING_EFFORT_STRUCTURED", "LLM_PRIMARY_BASE_URL", "LLM_PRIMARY_MODEL",
                 "LLM_PRIMARY_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    # app startup (TestClient used as a context manager) would sync the datasheet registry in a thread that outlives
    # the test and can cache Settings built from the NEXT test's half-restored environment: run nothing in the
    # background here (the registry tests call sync_curated directly)
    monkeypatch.setattr(DatasheetRegistry, "sync_in_background", lambda self: None)
    monkeypatch.setattr(project_api, "_service", None)
    monkeypatch.setattr(uploads_api, "_service", None)
    get_settings.cache_clear()
    catalogue.default_catalogue.cache_clear()
    yield
    get_settings.cache_clear()
    catalogue.default_catalogue.cache_clear()
