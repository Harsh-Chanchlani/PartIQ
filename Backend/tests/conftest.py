"""Force mock mode so the suite never touches the HPC, whatever `.env` says.

Every test also gets its own temporary projects database and runtime folder, so
tests never write to the developer's Backend/data/runtime/.
"""

import pytest

from Backend.app import catalogue
from Backend.app.config import get_settings
from Backend.app.project import api as project_api
from Backend.app.uploads import api as uploads_api


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch, tmp_path_factory):
    runtime = tmp_path_factory.mktemp("runtime")
    monkeypatch.setenv("LLM_MODE", "mock")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{runtime / 'protopilot.db'}")
    monkeypatch.setenv("RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(project_api, "_service", None)
    monkeypatch.setattr(uploads_api, "_service", None)
    get_settings.cache_clear()
    catalogue.default_catalogue.cache_clear()
    yield
    get_settings.cache_clear()
    catalogue.default_catalogue.cache_clear()
