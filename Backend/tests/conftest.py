"""Force mock mode so the suite never touches the HPC, whatever `.env` says."""

import pytest

from Backend.app import catalogue
from Backend.app.config import get_settings


@pytest.fixture(autouse=True)
def mock_mode(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "mock")
    get_settings.cache_clear()
    catalogue.default_catalogue.cache_clear()
    yield
    get_settings.cache_clear()
    catalogue.default_catalogue.cache_clear()
