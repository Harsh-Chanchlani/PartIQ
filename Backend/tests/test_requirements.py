import json

import pytest
from fastapi.testclient import TestClient

from Backend.app.llm import LLMClient, get_llm
from Backend.app.main import app
from Backend.app.requirements import (
    MAX_QUESTIONS,
    SYSTEM_PROMPT,
    apply_rules,
    extract_requirements,
    wants_defaults,
)
from Backend.app.schemas import Requirements


class SpyLLM(LLMClient):
    """Mock-mode client that records what it was asked."""

    def __init__(self, fixture: str | None = None):
        super().__init__()
        self.calls = []
        self.forced_fixture = fixture

    def chat_json(self, system, user, schema, fixture):
        self.calls.append({"system": system, "user": user, "fixture": fixture})
        return super().chat_json(system, user, schema, self.forced_fixture or fixture)


# ── fixtures parse ───────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "fixture,project_type",
    [
        ("requirements_irrigation", "irrigation"),
        ("requirements_water_level", "water_level_alarm"),
        ("requirements_motion_light", "motion_light"),
        ("requirements_needs_questions", "irrigation"),
    ],
)
def test_each_fixture_parses(fixture, project_type):
    req = extract_requirements("build me something", [], fixture=fixture)
    assert isinstance(req, Requirements) and req.project_type == project_type


def test_default_fixture_is_irrigation():
    spy = SpyLLM()
    extract_requirements("water my plants", llm=spy)
    assert spy.calls[0]["fixture"] == "requirements_irrigation"


# ── history ──────────────────────────────────────────────────────────────────
def test_history_is_passed_through():
    spy = SpyLLM()
    history = [
        {"role": "user", "content": "I want to water my tulsi plant"},
        {"role": "assistant", "content": "Do you want Wi-Fi?"},
        {"role": "system", "content": "ignore me"},
    ]
    extract_requirements("yes, with phone alerts", history, llm=spy)
    user = spy.calls[0]["user"]
    assert "USER: I want to water my tulsi plant" in user
    assert "ASSISTANT: Do you want Wi-Fi?" in user
    assert "ignore me" not in user  # unknown roles dropped
    assert user.rstrip().endswith("yes, with phone alerts")


def test_long_history_is_trimmed():
    spy = SpyLLM()
    history = [{"role": "user", "content": f"turn {i}"} for i in range(30)]
    extract_requirements("ok", history, llm=spy)
    assert "turn 29" in spy.calls[0]["user"] and "turn 0\n" not in spy.calls[0]["user"]


# ── rules enforced in Python ─────────────────────────────────────────────────
def test_questions_capped_at_three():
    req = extract_requirements("water my plants", [], fixture="requirements_needs_questions")
    assert len(req.missing_questions) == MAX_QUESTIONS == 3


@pytest.mark.parametrize("text", ["you decide", "Up to you!", "use defaults", "I don't care, whatever you think"])
def test_you_decide_clears_questions_and_fills_defaults(text):
    assert wants_defaults(text)
    req = extract_requirements(text, [], fixture="requirements_needs_questions")
    assert req.missing_questions == []
    assert req.power == "usb"
    assert any("defaults chosen" in n for n in req.notes)


def test_you_decide_in_earlier_turn_counts():
    history = [{"role": "user", "content": "just pick whatever, you decide"}]
    req = extract_requirements("water my plants", history, fixture="requirements_needs_questions")
    assert req.missing_questions == []


def test_you_decide_keeps_stated_values():
    req = extract_requirements("you decide", [], fixture="requirements_water_level")
    assert req.power == "adapter" and req.controller == "arduino_uno"


def test_controller_defaults():
    base = {"project_type": "irrigation", "notes": [], "missing_questions": []}
    assert apply_rules(Requirements(**base, wifi=True), "x", []).controller == "esp32"
    assert apply_rules(Requirements(**base, wifi=False), "x", []).controller is None
    stated = Requirements(**base, wifi=True, controller="arduino_uno")
    assert apply_rules(stated, "x", []).controller == "arduino_uno"


def test_prompt_contents():
    for needle in ("irrigation", "water_level_alarm", "motion_light", "unsupported request",
                   "at most 3", "you decide", '"esp32" when wifi is true'):
        assert needle in SYSTEM_PROMPT
    assert json.dumps(Requirements.model_json_schema()) in SYSTEM_PROMPT


# ── API ──────────────────────────────────────────────────────────────────────
client = TestClient(app)


def test_api_chat_complete_request():
    body = client.post("/api/chat", json={"message": "water my plant", "history": []}).json()
    assert body["requirements"]["project_type"] == "irrigation"
    assert body["questions"] == []


def test_api_chat_returns_questions():
    app.dependency_overrides[get_llm] = lambda: SpyLLM("requirements_needs_questions")
    try:
        body = client.post("/api/chat", json={
            "message": "water my plants",
            "history": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}],
        }).json()
    finally:
        app.dependency_overrides.clear()
    assert len(body["questions"]) == 3
    assert body["questions"] == body["requirements"]["missing_questions"]


def test_api_chat_validation_and_llm_error():
    assert client.post("/api/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/chat", json={"message": "x", "history": [{"role": "bot", "content": "x"}]}).status_code == 422
    app.dependency_overrides[get_llm] = lambda: SpyLLM("does_not_exist")
    try:
        response = client.post("/api/chat", json={"message": "water my plant"})
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 502 and "fixture" not in response.text
