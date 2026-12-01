from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APIConnectionError, APITimeoutError, AuthenticationError, BadRequestError

from Backend import services
from Backend.api.main import app
from Backend.generation.llm_provider import (
    HPC_UNREACHABLE_MSG,
    LLMAuthError,
    LLMConnectionError,
    LLMContextLengthError,
    LLMResponseError,
    LLMTimeoutError,
    VLLMProvider,
)
from Backend.generation.prompts import answer_messages, fit_passages_to_budget


def _dummy_req():
    return httpx.Request("POST", "http://127.0.0.1:8000/v1/chat/completions")


def _dummy_resp(status_code: int):
    return httpx.Response(status_code=status_code, request=_dummy_req())


def test_vllm_provider_disables_thinking_and_tracks_usage():
    provider = VLLMProvider(
        base_url="http://127.0.0.1:8000/v1",
        model="Qwen3-32B",
        api_key="super-secret-key",
        temperature=0.2,
        max_tokens=512,
        timeout=300.0,
        max_context_tokens=4096,
        disable_thinking=True,
    )
    mock_create = MagicMock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="<think>internal</think>{\"answer\": \"3.3 V [S1]\", \"status\": \"answered\", \"missing\": \"\"}"))],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=25, total_tokens=145),
        )
    )
    provider.client.chat.completions.create = mock_create

    result = provider.chat_json([{"role": "user", "content": "Voltage?"}])
    assert result == {"answer": "3.3 V [S1]", "status": "answered", "missing": ""}
    assert provider.last_usage == {"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145}
    assert provider.last_latency_ms is not None
    sent_kwargs = mock_create.call_args.kwargs
    assert sent_kwargs["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    assert sent_kwargs["max_tokens"] == 512
    assert sent_kwargs["temperature"] == 0.2


def test_vllm_health_check_states_and_never_exposes_api_key():
    provider = VLLMProvider(base_url="http://127.0.0.1:8000/v1", model="Qwen3-32B", api_key="secret-xyz-123")

    provider.client.models.list = MagicMock(return_value=SimpleNamespace(data=[SimpleNamespace(id="Qwen3-32B")]))
    ok = provider.health_check()
    assert ok["status"] == "connected"
    assert ok["model_loaded"] is True
    assert "secret-xyz-123" not in str(ok)

    provider.client.models.list = MagicMock(return_value=SimpleNamespace(data=[SimpleNamespace(id="Other-Model")]))
    missing = provider.health_check()
    assert missing["status"] == "model_unavailable"
    assert missing["model_loaded"] is False

    provider.client.models.list = MagicMock(side_effect=APIConnectionError(request=_dummy_req()))
    down = provider.health_check()
    assert down["status"] == "disconnected"
    assert HPC_UNREACHABLE_MSG in down["error"]
    assert "secret-xyz-123" not in str(down)

    provider.client.models.list = MagicMock(
        side_effect=AuthenticationError("bad key", response=_dummy_resp(401), body=None)
    )
    auth = provider.health_check()
    assert auth["status"] == "auth_error"
    assert "secret-xyz-123" not in str(auth)


def test_vllm_error_mapping_and_no_timeout_retry():
    provider = VLLMProvider(base_url="http://127.0.0.1:8000/v1", model="Qwen3-32B", api_key="secret-xyz-123")

    timeout_mock = MagicMock(side_effect=APITimeoutError(request=_dummy_req()))
    provider.client.chat.completions.create = timeout_mock
    with pytest.raises(LLMTimeoutError):
        provider.chat([{"role": "user", "content": "hi"}])
    assert timeout_mock.call_count == 1  # never retry expensive timed-out calls

    provider.client.chat.completions.create = MagicMock(side_effect=APIConnectionError(request=_dummy_req()))
    with pytest.raises(LLMConnectionError, match="SSH tunnel"):
        provider.chat([{"role": "user", "content": "hi"}])

    provider.client.chat.completions.create = MagicMock(
        side_effect=AuthenticationError("bad key", response=_dummy_resp(401), body=None)
    )
    with pytest.raises(LLMAuthError):
        provider.chat([{"role": "user", "content": "hi"}])

    provider.client.chat.completions.create = MagicMock(
        side_effect=BadRequestError("maximum context length exceeded", response=_dummy_resp(400), body=None)
    )
    with pytest.raises(LLMContextLengthError):
        provider.chat([{"role": "user", "content": "hi"}])

    provider.client.chat.completions.create = MagicMock(
        return_value=SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="   "))], usage=None)
    )
    with pytest.raises(LLMResponseError):
        provider.chat([{"role": "user", "content": "hi"}])


def test_fit_passages_to_budget_respects_4096_limit():
    big_passages = [
        {"filename": "esp32.pdf", "page": i + 1, "section": f"Sec {i + 1}", "text": "A" * 3000}
        for i in range(6)
    ]
    kept = fit_passages_to_budget("What is VIN?", big_passages, max_context_tokens=4096, max_output_tokens=512)
    assert 1 <= len(kept) < len(big_passages)
    assert kept[0]["page"] == 1  # highest-ranked passage is preserved first
    from Backend.generation.llm_provider import estimate_messages_tokens
    assert estimate_messages_tokens(answer_messages("What is VIN?", kept)) <= 4096 - 512


def test_api_llm_health_and_graceful_disconnect(app_env, sample_pdf):
    from Backend.Ingestion.pipeline import ingest_pdf

    ingest_pdf(sample_pdf)

    down_provider = VLLMProvider(base_url="http://127.0.0.1:59999/v1", model="Qwen3-32B", api_key="k", timeout=1.0)
    services.override(llm=down_provider)

    client = TestClient(app)
    health_resp = client.get("/api/llm/health")
    assert health_resp.status_code == 200
    body = health_resp.json()
    assert body["status"] == "disconnected"
    assert body["provider"] == "vllm"
    assert body["configured_model"] == "Qwen3-32B"
    assert "SSH tunnel" in body["error"]

    ask_resp = client.post("/ask", json={"question": "What is the input voltage range?"})
    assert ask_resp.status_code == 503
    assert "SSH tunnel" in ask_resp.json()["detail"]
