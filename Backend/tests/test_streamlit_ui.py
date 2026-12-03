"""Drive Frontend/protopilot_app.py with Streamlit's AppTest, routing HTTP calls to the real FastAPI app."""

from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from Backend.app.llm import LLMClient, get_llm
from Backend.app.main import app

APP = str(Path(__file__).resolve().parents[2] / "Frontend" / "protopilot_app.py")
api = TestClient(app)


class _Resp:
    """Adapt a TestClient response to the bits of requests.Response the UI uses."""

    def __init__(self, r):
        self._r, self.status_code, self.text, self.ok = r, r.status_code, r.text, r.is_success

    def json(self):
        return self._r.json()

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError(self.status_code)


@pytest.fixture
def backend(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda url, **k: _Resp(api.get(url.split("8002")[-1])))
    monkeypatch.setattr(requests, "post", lambda url, json, **k: _Resp(api.post(url.split("8002")[-1], json=json)))
    yield
    app.dependency_overrides.clear()


def _chat(at, text):
    at.chat_input[0].set_value(text).run()
    return at


def test_complete_request_shows_requirements(backend):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "LLM mode: mock" in at.sidebar.success[0].value
    _chat(at, "water my plants automatically")
    reply = at.chat_message[-1].markdown[0].value
    assert "Automatic irrigation" in reply and "esp32" in reply and "ready to generate" in reply
    assert at.session_state.messages[-1]["requirements"]["project_type"] == "irrigation"


def test_questions_are_shown_and_history_sent(backend, monkeypatch):
    class Questions(LLMClient):
        def chat_json(self, system, user, schema, fixture):
            sent.append(user)
            return super().chat_json(system, user, schema, "requirements_needs_questions")

    sent = []
    app.dependency_overrides[get_llm] = lambda: Questions()
    at = AppTest.from_file(APP, default_timeout=30).run()
    _chat(at, "water my plants")
    assert "a few questions" in at.chat_message[-1].markdown[0].value
    _chat(at, "USB power, no wifi")
    assert "USER: water my plants" in sent[-1] and "ASSISTANT: Before I design this" in sent[-1]


def test_backend_down_shows_error(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(requests, "get", down)
    monkeypatch.setattr(requests, "post", down)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert "Backend not reachable" in at.sidebar.error[0].value
    _chat(at, "water my plants")
    assert "Cannot reach the ProtoPilot API" in at.error[0].value
