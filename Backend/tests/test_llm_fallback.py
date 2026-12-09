"""HPC primary → backup (NVIDIA / Grok / Groq) fallback (Backend/app/llm.py, llm_providers.py). Mocked clients only: no network."""

import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from openai import APIConnectionError, BadRequestError, InternalServerError, NotFoundError, RateLimitError
from openai.types.chat import ChatCompletionMessage
from pydantic import BaseModel

from Backend.app.config import Settings
from Backend.app.llm import LLMClient, LLMError, served_by, served_scope
from Backend.app.llm_providers import inline_schema

REQ = httpx.Request("POST", "http://llm.test/v1/chat/completions")


def _settings(tmp_path, **overrides) -> Settings:
    values = dict(llm_mode="live", llm_base_url="http://llm.test/v1", llm_model="Qwen3-32B",
                  llm_api_key="secret-key-123", nvidia_api_key="n-secret-456", llm_fallback_model="nvidia-test-model",
                  runtime_dir=tmp_path, llm_primary_retry_after_s=60)
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _reply(content: str | None = None, **extra):
    msg = ChatCompletionMessage.model_validate({"role": "assistant", "content": content, **extra})
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _fake(*results):
    fake = MagicMock()
    fake.with_options.return_value = fake  # per-call timeouts keep the same fake
    fake.chat.completions.create.side_effect = list(results)
    return fake


def _status(cls, code):
    return cls(f"HTTP {code}", response=httpx.Response(code, request=REQ), body=None)


def _client(tmp_path, primary, backup, **overrides):
    sleeps = []
    llm = LLMClient(_settings(tmp_path, **overrides), client=primary, fallback_client=backup, sleep=sleeps.append)
    return llm, sleeps


# ── failover and the circuit breaker ─────────────────────────────────────────
def test_primary_down_uses_backup_then_primary_after_cooldown(tmp_path):
    primary = _fake(APIConnectionError(request=REQ), _reply("from qwen"))
    backup = _fake(_reply("from backup 1"), _reply("from backup 2"))
    llm, _ = _client(tmp_path, primary, backup)

    with served_scope():
        assert llm.chat_text("sys", "hi", fixture="unused") == "from backup 1"
        assert served_by()["provider"] == "nvidia" and served_by()["model"] == "nvidia-test-model"
    with served_scope():  # breaker open: the primary is skipped, not retried
        assert llm.chat_text("sys", "hi", fixture="unused") == "from backup 2"
        assert served_by()["provider"] == "nvidia"
    assert primary.chat.completions.create.call_count == 1

    llm._down_until = time.monotonic() - 1  # cool-down over: the primary is tried again
    with served_scope():
        assert llm.chat_text("sys", "hi", fixture="unused") == "from qwen"
        assert served_by() == {"provider": "primary", "model": "Qwen3-32B", "calls": {"primary": 1}}


@pytest.mark.parametrize("error", [_status(InternalServerError, 503), _status(NotFoundError, 404)])
def test_5xx_and_model_not_found_fail_over(tmp_path, error):
    llm, _ = _client(tmp_path, _fake(error), _fake(_reply("ok")))
    assert llm.chat_text("sys", "hi", fixture="unused") == "ok"


def test_our_own_400_does_not_fail_over(tmp_path):
    backup = _fake(_reply("never"))
    llm, _ = _client(tmp_path, _fake(_status(BadRequestError, 400)), backup)
    with pytest.raises(LLMError, match="BadRequestError"):
        llm.chat_text("sys", "hi", fixture="unused")
    backup.chat.completions.create.assert_not_called()


def test_fallback_disabled_reports_error(tmp_path):
    backup = _fake(_reply("never"))
    llm, _ = _client(tmp_path, _fake(APIConnectionError(request=REQ)), backup, llm_fallback_enabled=False)
    with pytest.raises(LLMError, match="APIConnectionError"):
        llm.chat_text("sys", "hi", fixture="unused")
    backup.chat.completions.create.assert_not_called()


# ── request translation ──────────────────────────────────────────────────────
class Inner(BaseModel):
    name: str


class Outer(BaseModel):
    items: list[Inner]
    note: str = ""


def test_backup_requests_have_no_vllm_params_and_right_reasoning_effort(tmp_path):
    backup = _fake(_reply("thought about it"), _reply('{"items": [{"name": "a"}]}'))
    llm, _ = _client(tmp_path, None, backup, llm_base_url=None,  # no primary configured: straight to the backup
                     llm_fallback_reasoning_effort_think="medium")  # overrides the preset's "low" for think calls

    llm.think("You plan.", "plan it", max_tokens=1536)
    llm.structured("You answer.", "answer", Outer, fixture="unused")
    think_req, structured_req = (c.kwargs for c in backup.chat.completions.create.call_args_list)
    for req in (think_req, structured_req):
        assert not {"extra_body", "top_k", "chat_template_kwargs"} & set(req)
        assert not any(k.startswith("guided_") for k in req)
        assert req["model"] == "nvidia-test-model"
        assert req["messages"][0]["content"].endswith("Return only the requested output; no preamble.")
        assert req["max_tokens"] >= 4096  # the backup's thinking tokens count against max_tokens
    assert think_req["reasoning_effort"] == "medium"
    assert structured_req["reasoning_effort"] == "low"


def test_schema_with_defs_is_inlined_before_sending(tmp_path):
    backup = _fake(_reply('{"items": [{"name": "a"}]}'))
    llm, _ = _client(tmp_path, None, backup, llm_base_url=None)
    assert "$defs" in Outer.model_json_schema()
    llm.structured("sys", "u", Outer, fixture="unused")
    fmt = backup.chat.completions.create.call_args.kwargs["response_format"]
    assert fmt["type"] == "json_schema"
    sent = str(fmt["json_schema"]["schema"])
    assert "$defs" not in sent and "$ref" not in sent and "'name'" in sent


def test_recursive_schema_is_cut():
    schema = {"$defs": {"Node": {"type": "object", "properties": {"child": {"$ref": "#/$defs/Node"}}}},
              "$ref": "#/$defs/Node"}
    out = inline_schema(schema)
    assert out["properties"]["child"] == {"type": "object"} and "$defs" not in out


def test_rejected_schema_falls_back_to_json_object(tmp_path):
    backup = _fake(_status(BadRequestError, 400), _status(BadRequestError, 400), _reply('{"items": []}'))
    llm, _ = _client(tmp_path, None, backup, llm_base_url=None)
    assert llm.structured("sys", "u", Outer, fixture="unused").items == []
    formats = [c.kwargs["response_format"] for c in backup.chat.completions.create.call_args_list]
    assert [f["type"] for f in formats] == ["json_schema", "json_schema", "json_object"]
    assert "title" not in str(formats[1]["json_schema"]["schema"])  # risky keywords dropped on the 2nd try


# ── limits ───────────────────────────────────────────────────────────────────
def test_backup_429_backs_off_then_errors(tmp_path):
    backup = _fake(*[_status(RateLimitError, 429)] * 4)
    llm, sleeps = _client(tmp_path, None, backup, llm_base_url=None)
    with pytest.raises(LLMError, match="rate-limited"):
        llm.chat_text("sys", "hi", fixture="unused")
    assert sleeps == [1.0, 2.0, 4.0] and backup.chat.completions.create.call_count == 4


def test_backup_503_high_demand_backs_off_then_succeeds(tmp_path):
    busy = InternalServerError("high demand", response=httpx.Response(503, request=REQ),
                               body={"error": {"code": 503, "status": "UNAVAILABLE"}})
    backup = _fake(busy, busy, _reply("ok"))
    llm, sleeps = _client(tmp_path, None, backup, llm_base_url=None)
    assert llm.chat_text("sys", "hi", fixture="unused") == "ok"
    assert sleeps == [1.0, 2.0]


def test_backup_daily_limit_is_persisted_and_enforced(tmp_path):
    llm, _ = _client(tmp_path, None, _fake(_reply("1"), _reply("2")), llm_base_url=None,
                     llm_fallback_daily_request_limit=2)
    llm.chat_text("s", "u", fixture="unused")
    llm.chat_text("s", "u", fixture="unused")
    again, _ = _client(tmp_path, None, _fake(_reply("3")), llm_base_url=None, llm_fallback_daily_request_limit=2)
    with pytest.raises(LLMError, match="daily request limit"):  # a new client reads the same SQLite counter
        again.chat_text("s", "u", fixture="unused")
    assert again.fallback.requests_today() == 2


# ── tool loop: the backup's assistant message goes back exactly as returned ─────
def test_tool_loop_appends_backup_message_unchanged(tmp_path):
    from Backend.app.catalogue import default_catalogue
    from Backend.app.design.agent import Budget
    from Backend.app.design.catalogue_pack import agent_catalogue
    from Backend.app.design.tools import ToolBox, think_with_tools

    signature = {"google": {"thought_signature": "sig-abc"}}
    call = {"id": "call_1", "type": "function", "extra_content": signature,
            "function": {"name": "search_parts", "arguments": '{"query": "buzzer"}'}}
    backup = _fake(_reply(None, tool_calls=[call], extra_content=signature), _reply("Use the buzzer."))
    llm, _ = _client(tmp_path, None, backup, llm_base_url=None)
    box = ToolBox(agent_catalogue(default_catalogue()), datasheets=False)

    text = think_with_tools(llm, "sys", "user", box, "plan", Budget(120), "unused")
    assert text == "Use the buzzer."
    sent = backup.chat.completions.create.call_args_list[1].kwargs["messages"]
    assistant = sent[2]
    assert assistant["extra_content"] == signature and assistant["tool_calls"][0]["extra_content"] == signature
    assert sent[3]["role"] == "tool" and sent[3]["tool_call_id"] == "call_1"
    assert backup.chat.completions.create.call_args_list[0].kwargs["tools"]  # native tools on the backup



# ── other backup providers: Grok (xAI) and Groq ──────────────────────────────
@pytest.mark.parametrize("provider, key_field, base, model", [
    ("grok", "xai_api_key", "https://api.x.ai/v1", "grok-4-1-fast-reasoning"),
    ("groq", "groq_api_key", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
    ("nvidia", "nvidia_api_key", "https://integrate.api.nvidia.com/v1", "moonshotai/kimi-k3.1-pro"),
])
def test_provider_presets(tmp_path, provider, key_field, base, model):
    s = _settings(tmp_path, llm_fallback_provider=provider, llm_fallback_model=None,
                  **{"nvidia_api_key": None, key_field: "k-secret"})
    assert s.fallback_configured and s.fallback_base_url == base and s.fallback_model == model
    assert s.fallback_api_key == "k-secret"
    # another provider's key does not configure this one
    other = "groq_api_key" if provider != "groq" else "xai_api_key"
    assert not _settings(tmp_path, llm_fallback_provider=provider, **{"nvidia_api_key": None, other: "x"}).fallback_configured


def test_grok_backup_serves_without_reasoning_effort(tmp_path):
    grok = _fake(_reply("from grok"), _reply("from grok 2"))
    llm, _ = _client(tmp_path, _fake(APIConnectionError(request=REQ)), grok, llm_fallback_provider="grok",
                     nvidia_api_key=None, llm_fallback_model=None, xai_api_key="x-secret")
    with served_scope():
        assert llm.chat_text("sys", "hi", fixture="unused") == "from grok"
        assert served_by()["provider"] == "grok" and served_by()["model"] == "grok-4-1-fast-reasoning"
    llm.think("You plan.", "plan it")
    for call in grok.chat.completions.create.call_args_list:
        req = call.kwargs
        assert "reasoning_effort" not in req and "extra_body" not in req  # grok-4 rejects reasoning_effort
        assert req["model"] == "grok-4-1-fast-reasoning"
    assert llm.fallback.requests_today() == 2  # counted under "grok"


def test_groq_effort_and_override(tmp_path):
    groq = _fake(_reply("t"), _reply("s"))
    llm, _ = _client(tmp_path, None, groq, llm_base_url=None, llm_fallback_provider="groq", nvidia_api_key=None,
                     llm_fallback_model="qwen/qwen3.8-27b", groq_api_key="q-secret",
                     llm_fallback_reasoning_effort_structured="off")
    llm.think("You plan.", "plan it")
    llm.chat_text("sys", "hi", fixture="unused")
    think_req, text_req = (c.kwargs for c in groq.chat.completions.create.call_args_list)
    assert think_req["model"] == "qwen/qwen3.8-27b" and think_req["reasoning_effort"] == "medium"
    assert "reasoning_effort" not in text_req


def test_tool_loop_keeps_grok_message(tmp_path):
    from Backend.app.catalogue import default_catalogue
    from Backend.app.design.agent import Budget
    from Backend.app.design.catalogue_pack import agent_catalogue
    from Backend.app.design.tools import ToolBox, think_with_tools

    call = {"id": "call_1", "type": "function", "function": {"name": "search_parts", "arguments": '{"query": "x"}'}}
    grok = _fake(_reply(None, tool_calls=[call]), _reply("Done."))
    llm, _ = _client(tmp_path, None, grok, llm_base_url=None, llm_fallback_provider="grok", nvidia_api_key=None,
                     llm_fallback_model=None, xai_api_key="x-secret")
    box = ToolBox(agent_catalogue(default_catalogue()), datasheets=False)
    assert think_with_tools(llm, "sys", "user", box, "plan", Budget(120), "unused") == "Done."
    sent = grok.chat.completions.create.call_args_list[1].kwargs["messages"]
    assert sent[2]["tool_calls"][0]["id"] == "call_1" and sent[3]["tool_call_id"] == "call_1"


# ── health ───────────────────────────────────────────────────────────────────
def test_health_shows_fallback_active_without_secrets(tmp_path, monkeypatch):
    def fake_get(url, headers, timeout):
        if "llm.test" in url:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"data": [{"id": "nvidia-test-model"}]})

    monkeypatch.setattr(httpx, "get", fake_get)
    llm, _ = _client(tmp_path, _fake(), _fake())
    h = llm.health()
    assert h["active"] == "fallback" and h["ok"] is True and h["model"] == "nvidia-test-model"
    assert h["primary"]["ok"] is False and "tunnel" in h["primary"]["last_error"]
    assert h["fallback"] == {"provider": "nvidia", "enabled": True, "ok": True, "model": "nvidia-test-model",
                             "requests_today": 0, "limit": 500, "error": None}
    for secret in ("secret-key-123", "n-secret-456", "llm.test", "integrate.api.nvidia"):
        assert secret not in str(h)
