from fastapi.testclient import TestClient

from Backend.app.config import Settings
from Backend.app.llm import LLMClient, get_llm
from Backend.app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "llm_mode": "mock"}


def test_ai_health_mock():
    response = client.get("/api/ai/health")
    assert response.status_code == 200
    assert response.json() == {"mode": "mock", "ok": True, "model": "mock", "error": None,
                                   "primary": None, "fallback": None, "active": "none"}


def test_ai_health_live_unreachable_hides_url():
    settings = Settings(_env_file=None, llm_mode="live", llm_base_url="http://127.0.0.1:59999/v1",
                        llm_model="Qwen3-32B", llm_api_key="secret-key-123")
    app.dependency_overrides[get_llm] = lambda: LLMClient(settings)
    try:
        body = client.get("/api/ai/health").json()
    finally:
        app.dependency_overrides.clear()
    assert set(body) == {"mode", "ok", "model", "error", "primary", "fallback", "active"}
    assert body["active"] == "none"
    assert body["ok"] is False and body["mode"] == "live"
    assert "59999" not in str(body) and "secret-key-123" not in str(body)


def test_cors_allows_vite_dev_server():
    response = client.options(
        "/api/health",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"
