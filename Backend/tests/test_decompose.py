"""Decomposition (enum-restricted LLM call), routing and the /api/design/from-chat endpoint."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from Backend.app import citations
from Backend.app.catalogue import Catalogue
from Backend.app.config import Settings
from Backend.app.design import decompose as decompose_module
from Backend.app.design.decompose import (
    decompose,
    design_from_chat,
    offered_capabilities,
    reply_schema,
    route,
)
from Backend.app.design.models import DecomposedBlock, Decomposition
from Backend.app.llm import LLMClient, LLMError, get_llm
from Backend.app.main import app
from Backend.tests.modeb_catalogue import modeb_catalogue

CAT = modeb_catalogue()


def _reply(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _live() -> Settings:
    return Settings(_env_file=None, llm_mode="live", llm_base_url="http://llm.test/v1", llm_model="Qwen3-32B")


def _fixture(name: str) -> str:
    return (Settings().fixtures_dir / f"{name}.json").read_text(encoding="utf-8")


# ── capability enum ──────────────────────────────────────────────────────────
def test_enum_is_capabilities_offered_by_tier_a_parts():
    offered = offered_capabilities(CAT)
    assert "sense.soil_moisture" in offered and "comm.wifi" in offered
    assert "sense.pressure" not in offered  # only a Tier B part offers it
    shipped = offered_capabilities()  # shipped catalogue: capabilities of the Tier A parts only
    assert {"sense.soil_moisture", "sense.motion", "act.pump_water", "comm.wifi"} <= set(shipped)
    assert "sense.temperature" in shipped  # the temperature sensors are Tier A since the manual review


def test_reply_schema_rejects_capabilities_outside_the_enum():
    schema = reply_schema(["sense.light", "comm.wifi"])
    ok = schema.model_validate({"blocks": [{"label": "light", "capability": "sense.light"}]})
    assert ok.blocks[0].capability == "sense.light"
    with pytest.raises(ValidationError):
        schema.model_validate({"blocks": [{"label": "gas", "capability": "sense.gas"}]})
    enum = schema.model_json_schema()["$defs"]["Block"]["properties"]["capability"]["enum"]
    assert enum == ["sense.light", "comm.wifi"]


def test_empty_enum_allows_no_blocks():
    schema = reply_schema([])
    assert schema.model_validate({"unsupported": ["a lamp"]}).blocks == []
    with pytest.raises(ValidationError):
        schema.model_validate({"blocks": [{"label": "light", "capability": "sense.light"}]})


def test_mock_decompose_plant_monitor():
    dec = decompose("monitor my plant", catalogue=CAT)
    assert [b.capability for b in dec.blocks] == ["sense.soil_moisture", "sense.temperature", "sense.humidity",
                                                   "sense.light", "comm.wifi"]
    assert dec.wifi and dec.controller_preference == "esp32"  # Wi-Fi defaults the controller, as in Mode A


def test_mock_fixture_outside_the_enum_fails_validation():
    """A catalogue that offers none of the plant-monitor capabilities makes the mock answer invalid."""
    soil_only = Catalogue([c for c in CAT.all() if not set(c.capabilities) & {
        "sense.temperature", "sense.humidity", "sense.light"}])
    with pytest.raises(LLMError, match="does not match"):
        decompose("monitor my plant", catalogue=soil_only)
    assert decompose("monitor my plant").blocks  # the shipped catalogue now offers all of them


# ── live mode: structured output and one retry ───────────────────────────────
def test_live_sends_json_schema_with_runtime_enum_and_retries_once():
    fake = MagicMock()
    bad = '{"blocks": [{"label": "gas", "capability": "sense.gas"}]}'
    fake.chat.completions.create.side_effect = [_reply(bad), _reply(_fixture("decompose_gas_alarm"))]
    dec = decompose("gas alarm", llm=LLMClient(_live(), client=fake), catalogue=CAT)
    assert dec.unsupported == ["detect gas"] and fake.chat.completions.create.call_count == 2
    response_format = fake.chat.completions.create.call_args_list[0].kwargs["response_format"]
    assert response_format["type"] == "json_schema"
    schema = response_format["json_schema"]["schema"]
    assert schema["$defs"]["Block"]["properties"]["capability"]["enum"] == offered_capabilities(CAT)
    assert "Error" in fake.chat.completions.create.call_args.kwargs["messages"][-1]["content"]


def test_live_invalid_twice_raises():
    fake = MagicMock()
    fake.chat.completions.create.return_value = _reply("not json")
    with pytest.raises(LLMError, match="twice"):
        decompose("x", llm=LLMClient(_live(), client=fake), catalogue=CAT)


def test_other_llm_calls_still_use_json_object():
    from Backend.app.schemas import Requirements

    fake = MagicMock()
    fake.chat.completions.create.return_value = _reply('{"project_type": "irrigation", "wifi": false}')
    LLMClient(_live(), client=fake).chat_json("s", "u", Requirements, fixture="x")
    assert fake.chat.completions.create.call_args.kwargs["response_format"] == {"type": "json_object"}


# ── routing ──────────────────────────────────────────────────────────────────
def _dec(template, *caps):
    return Decomposition(matches_template=template, blocks=[DecomposedBlock(label=c, capability=c) for c in caps])


@pytest.mark.parametrize("dec, expected", [
    (_dec("irrigation", "sense.soil_moisture", "act.pump_water", "comm.wifi"), "irrigation"),
    (_dec("motion_light", "sense.motion"), "motion_light"),
    (_dec("irrigation", "sense.soil_moisture", "sense.light"), None),  # asks for more than the template
    (_dec(None, "sense.soil_moisture"), None),
])
def test_route(dec, expected):
    assert route(dec) == expected


def test_template_route_runs_mode_a_unchanged():
    from Backend.app.pipeline import generate
    from Backend.app.schemas import Requirements

    dec, result = design_from_chat("water my plant", catalogue=CAT, fixture="decompose_irrigation", cite=False)
    assert result.mode == "template" and result.design.template_id == "irrigation"
    direct = generate(Requirements(project_type="irrigation", controller="esp32", wifi=True, power="usb",
                                   budget_inr=1500), catalogue=CAT, cite=False)
    for key in ("parts", "bom", "pin_map", "wiring", "checks", "firmware", "wokwi_diagram", "explanation"):
        assert getattr(result, key) == getattr(direct, key), key


def test_template_route_keeps_unsupported():
    class GasToo(LLMClient):
        def chat_json(self, system, user, schema, fixture, structured=False):
            data = json.loads(_fixture("decompose_irrigation"))
            data["unsupported"] = ["detect gas"]
            return schema.model_validate(data)

    _, result = design_from_chat("x", llm=GasToo(), catalogue=CAT, cite=False)
    assert result.mode == "template" and result.unsupported == ["detect gas"]
    assert result.design.unsupported_requirements == ["detect gas"]
    assert any("detect gas" in n for n in result.notes)


def test_questions_stop_before_generation():
    dec, result = design_from_chat("room monitor", catalogue=CAT, fixture="decompose_needs_questions")
    assert result is None and dec.questions


# ── API ──────────────────────────────────────────────────────────────────────
@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(decompose_module, "default_catalogue", lambda: CAT)
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])  # no Qdrant in tests
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_api_design_from_chat_dynamic(client):
    body = client.post("/api/design/from-chat", json={"message": "monitor my plant"}).json()
    assert body["mode"] == "dynamic" and body["firmware"] == {} and body["wokwi_diagram"] == {}
    assert body["firmware_note"].startswith("Firmware is only generated")
    assert body["design"]["status"] == "VALIDATED_WITH_WARNINGS" and body["design"]["schema_version"] == 1


def test_api_design_from_chat_questions(client):
    class Questions(LLMClient):
        def chat_json(self, system, user, schema, fixture, structured=False):
            return super().chat_json(system, user, schema, "decompose_needs_questions", structured)

    app.dependency_overrides[get_llm] = lambda: Questions()
    body = client.post("/api/design/from-chat", json={"message": "room monitor"}).json()
    assert body["status"] == "NEEDS_CLARIFICATION" and body["questions"] and "parts" not in body


def test_api_design_from_chat_llm_down(client):
    class Down(LLMClient):
        def chat_json(self, *a, **k):
            raise LLMError("connect to http://127.0.0.1:8000/v1 failed")

    app.dependency_overrides[get_llm] = lambda: Down()
    response = client.post("/api/design/from-chat", json={"message": "x"})
    assert response.status_code == 502 and response.json()["error_code"] == "llm_unavailable"
    assert "127.0.0.1" not in response.text
