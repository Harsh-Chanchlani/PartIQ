from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from Backend.app.config import Settings
from Backend.app.llm import LLMClient, LLMError, extract_json, strip_thinking
from Backend.app.schemas import Requirements


def _reply(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _live(**overrides) -> Settings:
    values = dict(llm_mode="live", llm_base_url="http://llm.test/v1", llm_model="Qwen3-32B",
                  llm_api_key="secret-key-123")
    values.update(overrides)
    return Settings(_env_file=None, **values)


# ── mock mode ────────────────────────────────────────────────────────────────
def test_mock_fixture_parses_into_schema():
    req = LLMClient().chat_json("sys", "water my plant", Requirements, fixture="requirements_irrigation")
    assert isinstance(req, Requirements)
    assert req.project_type == "irrigation" and req.controller == "esp32" and req.wifi is True


def test_mock_chat_text():
    text = LLMClient().chat_text("sys", "explain", fixture="explanation_irrigation")
    assert "soil moisture" in text


def test_mock_invalid_json_raises(tmp_path):
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    client = LLMClient(Settings(_env_file=None, fixtures_dir=tmp_path))
    with pytest.raises(LLMError):
        client.chat_json("s", "u", Requirements, fixture="broken")


def test_mock_schema_mismatch_raises(tmp_path):
    (tmp_path / "wrong.json").write_text('{"project_type": "rocket", "wifi": true}', encoding="utf-8")
    client = LLMClient(Settings(_env_file=None, fixtures_dir=tmp_path))
    with pytest.raises(LLMError, match="Requirements"):
        client.chat_json("s", "u", Requirements, fixture="wrong")


def test_mock_missing_or_unsafe_fixture_raises():
    with pytest.raises(LLMError):
        LLMClient().chat_json("s", "u", Requirements, fixture="does_not_exist")
    with pytest.raises(LLMError):
        LLMClient().chat_json("s", "u", Requirements, fixture="../config")


def test_mock_health():
    assert LLMClient().health() == {"mode": "mock", "ok": True, "model": "mock", "error": None,
                                    "primary": None, "fallback": None, "active": "none"}


# ── parsing helpers ──────────────────────────────────────────────────────────
def test_strip_thinking_and_fences():
    assert strip_thinking("<think>hmm</think> hi") == "hi"
    assert strip_thinking("dangling reasoning</think>{}") == "{}"
    assert extract_json('<think>x</think>\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"a": 2} hope that helps') == {"a": 2}


# ── live mode with a fake OpenAI client ──────────────────────────────────────
GOOD = '{"project_type": "motion_light", "controller": null, "wifi": false}'


def test_live_sends_qwen_options_and_parses():
    fake = MagicMock()
    fake.chat.completions.create.return_value = _reply(f"<think>plan</think>```json\n{GOOD}\n```")
    req = LLMClient(_live(), client=fake).chat_json("sys", "u", Requirements, fixture="unused")
    assert req.project_type == "motion_light"
    kwargs = fake.chat.completions.create.call_args.kwargs
    assert kwargs["temperature"] == 0.2
    assert kwargs["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert kwargs["model"] == "Qwen3-32B"


def test_live_retries_once_with_validation_error():
    fake = MagicMock()
    fake.chat.completions.create.side_effect = [_reply("not json at all"), _reply(GOOD)]
    req = LLMClient(_live(), client=fake).chat_json("sys", "u", Requirements, fixture="unused")
    assert req.project_type == "motion_light"
    assert fake.chat.completions.create.call_count == 2
    retry_messages = fake.chat.completions.create.call_args.kwargs["messages"]
    assert retry_messages[-2] == {"role": "assistant", "content": "not json at all"}
    assert "Error" in retry_messages[-1]["content"]


def test_live_invalid_twice_raises():
    fake = MagicMock()
    fake.chat.completions.create.return_value = _reply('{"project_type": "rocket"}')
    with pytest.raises(LLMError):
        LLMClient(_live(), client=fake).chat_json("sys", "u", Requirements, fixture="unused")
    assert fake.chat.completions.create.call_count == 2


def test_live_transport_error_is_generic():
    fake = MagicMock()
    fake.chat.completions.create.side_effect = RuntimeError("connect to http://llm.test/v1 failed")
    with pytest.raises(LLMError) as info:
        LLMClient(_live(), client=fake).chat_text("sys", "u", fixture="unused")
    assert "llm.test" not in str(info.value)


def test_live_health_states_never_leak_url_or_key(monkeypatch):
    responses = {
        "ok": httpx.Response(200, json={"data": [{"id": "Qwen3-32B"}]}),
        "wrong_model": httpx.Response(200, json={"data": [{"id": "Other"}]}),
        "auth": httpx.Response(401),
    }
    for name, response in responses.items():
        monkeypatch.setattr(httpx, "get", lambda *a, _r=response, **k: _r)
        result = LLMClient(_live()).health()
        assert result["mode"] == "live" and result["model"] == "Qwen3-32B"
        assert result["ok"] is (name == "ok")
        assert "llm.test" not in str(result) and "secret-key-123" not in str(result)

    def down(*a, **k):
        raise httpx.ConnectError("cannot connect to http://llm.test/v1")

    monkeypatch.setattr(httpx, "get", down)
    result = LLMClient(_live()).health()
    assert result["ok"] is False and "tunnel" in result["error"] and "llm.test" not in result["error"]


def test_live_health_uses_5s_timeout(monkeypatch):
    seen = {}

    def fake_get(url, headers, timeout):
        seen.update(url=url, headers=headers, timeout=timeout)
        return httpx.Response(200, json={"data": [{"id": "Qwen3-32B"}]})

    monkeypatch.setattr(httpx, "get", fake_get)
    LLMClient(_live()).health()
    assert seen["timeout"] == 5.0 and seen["url"] == "http://llm.test/v1/models"
    assert seen["headers"] == {"Authorization": "Bearer secret-key-123"}


def test_live_without_base_url_reports_config_error():
    settings = _live(llm_base_url=None)
    assert LLMClient(settings).health()["ok"] is False
    with pytest.raises(LLMError, match="LLM_BASE_URL"):
        LLMClient(settings).chat_text("s", "u", fixture="unused")
