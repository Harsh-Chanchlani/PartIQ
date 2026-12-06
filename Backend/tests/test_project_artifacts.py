"""Artifact chain: input hashes, reuse decisions and failures (no database)."""

import json

import pytest

from Backend.app.catalogue import Catalogue
from Backend.app.config import Settings
from Backend.app.design.models import Decomposition
from Backend.app.pipeline import PipelineError
from Backend.app.project.artifacts import (
    CHAIN,
    ELECTRICAL,
    PreviousArtifact,
    RegenerationError,
    StoredRequirements,
    canonical_json,
    content_hash,
    input_hash,
    regenerate,
    walk_chain,
)
from Backend.tests.project_support import CATALOGUE, FixtureLLM

FIXTURES = Settings().fixtures_dir


def stored(fixture: str, **changes) -> StoredRequirements:
    dec = Decomposition.model_validate(json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8")))
    return StoredRequirements(decomposition=dec.model_copy(update=changes))


def previous_of(regen, explanation=True) -> dict[str, PreviousArtifact]:
    return {a.artifact_type: PreviousArtifact(a.input_hash, a.content_hash, f"x/{a.artifact_type}",
                                              a.content if (explanation and a.artifact_type == "explanation") else None)
            for a in regen.artifacts}


def run(req, previous=None, llm=None, catalogue=CATALOGUE, **kw):
    return regenerate(req, previous, llm or FixtureLLM(), catalogue, cite=False, **kw)


# ── hashing ──────────────────────────────────────────────────────────────────
def test_canonical_json_and_hashes_are_order_independent():
    assert canonical_json({"b": 1, "a": [1, 2]}) == canonical_json({"a": [1, 2], "b": 1}) == '{"a":[1,2],"b":1}'
    assert content_hash({"b": 1, "a": 2}) == content_hash({"a": 2, "b": 1})
    assert input_hash("bom", {"parts": []}) != input_hash("wokwi", {"parts": []})  # type and generator version count


def test_generator_version_changes_the_hash(monkeypatch):
    before = input_hash("bom", {"parts": []})
    monkeypatch.setitem(__import__("Backend.app.project.artifacts", fromlist=["x"]).GENERATOR_VERSIONS, "bom", "2")
    assert input_hash("bom", {"parts": []}) != before


def test_walk_chain_never_reuses_when_content_differs():
    contents = {t: {"v": 1} for t in CHAIN}
    inputs = {t: {"i": 1} for t in CHAIN}
    first = walk_chain(contents, inputs, {})
    assert not any(a.reused for a in first)
    prev = {a.artifact_type: PreviousArtifact(a.input_hash, a.content_hash, "p") for a in first}
    assert all(a.reused for a in walk_chain(contents, inputs, prev))
    changed = walk_chain({**contents, "bom": {"v": 2}}, inputs, prev)  # same inputs, different output
    assert [a.artifact_type for a in changed if not a.reused] == ["bom"]


# ── regeneration ─────────────────────────────────────────────────────────────
def test_same_requirements_reuse_everything_and_skip_the_llm():
    req = stored("decompose_plant_monitor")
    first = run(req)
    llm = FixtureLLM()
    second = run(req, previous_of(first), llm)
    assert second.rebuilt == [] and second.reused == list(CHAIN)
    assert llm.explanations == 0  # explanation reused: no LLM call
    assert second.result.explanation == first.result.explanation


def test_controller_change_rebuilds_the_electrical_chain():
    first = run(stored("decompose_motion_light"))
    second = run(stored("decompose_motion_light", controller_preference="arduino_uno"), previous_of(first))
    assert {"pin_map", "circuit", "checks", "firmware", "wokwi", "bom"} <= set(second.rebuilt)
    assert second.result.mode == "template"  # the template supports the Uno: stays Mode A


def test_rename_rebuilds_nothing_electrical():
    for fixture in ("decompose_motion_light", "decompose_plant_monitor"):  # Mode A and Mode B
        first = run(stored(fixture))
        second = run(stored(fixture, project_name="Renamed"), previous_of(first))
        assert set(second.reused) >= set(ELECTRICAL), fixture
        assert "requirements" in second.rebuilt


def test_mode_a_rename_also_reuses_the_explanation():
    first = run(stored("decompose_motion_light"))
    llm = FixtureLLM()
    second = run(stored("decompose_motion_light", project_name="Renamed"), previous_of(first), llm)
    assert "explanation" in second.reused and llm.explanations == 0


def test_wifi_removal_keeps_bom_but_rebuilds_firmware():
    req = stored("decompose_irrigation")
    first = run(req)
    blocks = [b for b in req.decomposition.blocks if b.capability != "comm.wifi"]
    second = run(stored("decompose_irrigation", wifi=False, blocks=blocks), previous_of(first))
    assert {"firmware", "pin_map"} <= set(second.rebuilt)
    assert "bom" in second.reused  # same parts in the same roles
    assert "WiFi" not in second.result.firmware["sketch.ino"]


def test_catalogue_change_rebuilds_electrical_artifacts():
    first = run(stored("decompose_motion_light"))
    parts = [c.model_copy(update={"price_inr": 99.0, "price_source": "test"}) if c.id == "led_5mm_red" else c
             for c in CATALOGUE.all()]
    second = run(stored("decompose_motion_light"), previous_of(first), catalogue=Catalogue(parts))
    assert {"parts", "bom"} <= set(second.rebuilt)
    assert second.result.bom_total_inr == 99.0


def test_failed_step_names_its_artifact():
    def broken(*a, **k):
        raise PipelineError("pin_assignment_failed", "pins: No free adc pin for net S7", 422)

    with pytest.raises(RegenerationError) as err:
        run(stored("decompose_plant_monitor"), generator=broken)
    assert err.value.artifact_type == "pin_map" and err.value.error_code == "pin_assignment_failed"


def test_real_pipeline_failure_is_a_regeneration_error():
    blocks = [{"label": f"soil {i}", "capability": "sense.soil_moisture"} for i in range(7)]
    req = StoredRequirements(decomposition=Decomposition.model_validate(
        {"blocks": blocks, "wifi": True, "controller_preference": "esp32"}))
    with pytest.raises(RegenerationError) as err:
        run(req)
    assert err.value.artifact_type == "pin_map" and "No free adc pin" in err.value.message
