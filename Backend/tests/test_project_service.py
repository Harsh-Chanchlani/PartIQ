"""Project service on a real SQLite file: persistence, versions, restore, failures and change impact."""

import pytest
from sqlalchemy import select

from Backend.app.project import service as service_module
from Backend.app.project.artifacts import ELECTRICAL, StoredRequirements
from Backend.app.project.db import Artifact, ImmutableVersionError, Message, Project, ProjectVersion
from Backend.app.project.service import Conflict, LLMUnavailable, NotFound
from Backend.tests.project_support import FixtureLLM, make_service


@pytest.fixture
def svc(tmp_path):
    return make_service(tmp_path)


def create(svc, decompose="decompose_plant_monitor", modify="modify_replace_controller"):
    outcome = svc.create("I want a design", FixtureLLM(decompose, modify))
    assert outcome.status == "UPDATED", outcome.error
    return outcome


def change(svc, project_id, modify, decompose="decompose_plant_monitor"):
    return svc.post_message(project_id, "please change it", FixtureLLM(decompose, modify))


# ── persistence ──────────────────────────────────────────────────────────────
def test_create_restart_reload(tmp_path):
    first = make_service(tmp_path)
    created = create(first)
    project_id, version_id = created.project.id, created.version.id
    first.sessions.kw["bind"].dispose()  # "restart": drop the engine

    second = make_service(tmp_path)  # new engine on the same DB file
    project, current, artifacts = second.get(project_id)
    assert project.name == "Plant monitor" and project.mode == "dynamic" and current.id == version_id
    assert sorted(a.artifact_type for a in artifacts) == sorted(
        ["requirements", "design", "parts", "pin_map", "circuit", "checks", "bom", "wokwi", "firmware",
         "block_diagram", "power_tree", "pin_view", "explanation"])
    result = second.result_of(current, artifacts)
    assert result.parts == created.result.parts and result.wiring == created.result.wiring
    assert result.explanation == created.result.explanation and result.design == created.result.design
    assert [m.role for m in second.messages(project_id)] == ["user", "assistant"]


def test_artifact_files_use_uuid_paths(svc, tmp_path):
    created = create(svc)
    _, _, artifacts = svc.get(created.project.id)
    for a in artifacts:
        assert a.storage_path == f"projects/{created.project.id}/{created.version.id}/{a.artifact_type}." + (
            "md" if a.artifact_type == "explanation" else "json")
        assert (tmp_path / "runtime" / a.storage_path).is_file()
    with pytest.raises(NotFound):
        svc._relative_path("../../etc", created.version.id, "bom")


# ── versions ─────────────────────────────────────────────────────────────────
def test_versions_are_immutable(svc):
    created = create(svc)
    with pytest.raises(ImmutableVersionError):
        with svc.sessions.begin() as session:
            session.get(ProjectVersion, created.version.id).change_summary = "rewritten"
    _, version, _ = svc.version(created.project.id, created.version.id)
    assert version.change_summary == "Initial design"


def test_restore_creates_a_new_version(svc):
    created = create(svc)
    pid = created.project.id
    renamed = change(svc, pid, "modify_rename")
    assert renamed.version.version_number == 2
    restored = svc.restore(pid, created.version.id)
    assert restored.version_number == 3 and restored.parent_version_id == renamed.version.id
    assert [v.version_number for v, _ in svc.versions(pid)] == [1, 2, 3]  # nothing deleted
    assert restored.requirements == created.version.requirements
    assert svc.get(pid)[1].id == restored.id
    v1_paths = {a.artifact_type: a.storage_path for a in svc.version(pid, created.version.id)[2]}
    for a in svc.version(pid, restored.id)[2]:
        assert a.reused and a.storage_path == v1_paths[a.artifact_type]


def test_failed_regeneration_keeps_the_previous_version(svc, monkeypatch, tmp_path):
    created = create(svc, "decompose_temperature_alarm")
    pid, v1 = created.project.id, created.version.id
    before = {a.storage_path: (tmp_path / "runtime" / a.storage_path).read_bytes() for a in svc.get(pid)[2]}

    def broken(*a, **k):
        raise service_module.RegenerationError("pin_map", "pin_assignment_failed", "pins: No free adc pin", 422)

    monkeypatch.setattr(service_module, "regenerate", broken)
    outcome = change(svc, pid, "modify_add_light_sensor")
    assert outcome.status == "FAILED" and outcome.error["artifact_type"] == "pin_map"
    project, current, artifacts = svc.get(pid)
    assert current.id == v1  # previous version still current
    assert {a.storage_path: (tmp_path / "runtime" / a.storage_path).read_bytes() for a in artifacts} == before
    (failed, failed_artifacts) = svc.versions(pid)[-1]
    assert failed.version_number == 2 and failed.design is None and failed.change_summary.startswith("FAILED")
    assert [(a.artifact_type, a.status, a.storage_path) for a in failed_artifacts] == [("pin_map", "FAILED", None)]
    with pytest.raises(Conflict):
        svc.restore(pid, failed.id)


def test_real_pipeline_failure_is_recorded(svc):
    created = create(svc, "decompose_plant_monitor")
    outcome = None
    for _ in range(6):  # each message adds one more analog soil sensor; ESP32 + Wi-Fi has 6 ADC1 pins
        outcome = svc.post_message(created.project.id, "add another soil sensor",
                                   FixtureLLM(modify="modify_add_soil_sensor"))
        if outcome.status == "FAILED":
            break
    assert outcome.status == "FAILED" and "No free adc pin" in outcome.error["message"]
    assert svc.get(created.project.id)[1].id != outcome.version.id


# ── LLM unavailable / clarification ──────────────────────────────────────────
def test_llm_down_stores_nothing(svc):
    with pytest.raises(LLMUnavailable):
        svc.create("x", FixtureLLM(down=True))
    assert svc.list_projects() == []
    created = create(svc)
    with pytest.raises(LLMUnavailable):
        svc.post_message(created.project.id, "use an uno", FixtureLLM(down=True))
    assert len(svc.versions(created.project.id)) == 1 and len(svc.messages(created.project.id)) == 2


def test_unclear_change_asks_and_creates_no_version(svc):
    created = create(svc)
    outcome = change(svc, created.project.id, "modify_unclear")
    assert outcome.status == "NEEDS_CLARIFICATION" and outcome.version is None
    assert outcome.question.startswith("Do you want a bigger pump")
    assert len(svc.versions(created.project.id)) == 1
    assert svc.messages(created.project.id)[-1].structured_data["status"] == "NEEDS_CLARIFICATION"


def test_uno_with_wifi_is_a_question_not_a_failure(svc):
    created = create(svc, "decompose_irrigation")
    outcome = change(svc, created.project.id, "modify_replace_controller")
    assert outcome.status == "NEEDS_CLARIFICATION" and "Wi-Fi" in outcome.question
    assert len(svc.versions(created.project.id)) == 1


def test_questions_first_then_v1(svc):
    outcome = svc.create("room monitor", FixtureLLM("decompose_needs_questions"))
    assert outcome.status == "NEEDS_CLARIFICATION" and outcome.version is None
    assert svc.get(outcome.project.id)[1] is None
    answered = svc.post_message(outcome.project.id, "no Wi-Fi, you decide the rest",
                                FixtureLLM("decompose_temperature_alarm"))
    assert answered.status == "UPDATED" and answered.version.version_number == 1


# ── change impact ────────────────────────────────────────────────────────────
def test_impact_controller_swap_mode_a_stays_template(svc):
    created = create(svc, "decompose_motion_light")
    outcome = change(svc, created.project.id, "modify_replace_controller", "decompose_motion_light")
    impact = outcome.impact
    assert outcome.result.mode == "template" and svc.get(created.project.id)[0].mode == "template"
    assert impact.changed_requirements == ["decomposition.controller_preference"]
    assert [(c.role, c.old, c.new) for c in impact.changed_components] == [
        ("controller", "esp32_devkit_v1", "arduino_uno_r3")]
    assert {"pin_map", "circuit", "checks", "firmware", "wokwi", "bom"} <= set(impact.rebuilt_artifacts)
    assert "#define" in outcome.result.firmware["sketch.ino"] and outcome.result.pin_map["MOTION"].startswith("D")


def test_impact_controller_swap_mode_b(svc):
    created = create(svc, "decompose_temperature_alarm")
    impact = change(svc, created.project.id, "modify_replace_controller").impact
    assert ("controller", "esp32_devkit_v1", "arduino_uno_r3") in [(c.role, c.old, c.new) for c in impact.changed_components]
    assert {"pin_map", "circuit", "checks"} <= set(impact.rebuilt_artifacts)


def test_impact_wifi_removal(svc):
    created = create(svc, "decompose_irrigation")
    outcome = change(svc, created.project.id, "modify_set_wifi_off", "decompose_irrigation")
    impact = outcome.impact
    assert impact.changed_requirements == ["decomposition.blocks", "decomposition.wifi"]
    assert impact.changed_components == []
    assert {"firmware", "pin_map"} <= set(impact.rebuilt_artifacts) and "bom" in impact.reused_artifacts
    stored = StoredRequirements.model_validate(outcome.version.requirements)
    assert stored.wifi is False and outcome.result.mode == "template"


def test_impact_rename(svc):
    created = create(svc, "decompose_plant_monitor")
    outcome = change(svc, created.project.id, "modify_rename")
    impact = outcome.impact
    assert impact.changed_requirements == ["decomposition.project_name"]
    assert set(impact.reused_artifacts) >= set(ELECTRICAL)
    assert not set(impact.rebuilt_artifacts) & set(ELECTRICAL)
    assert svc.get(created.project.id)[0].name == "Balcony garden monitor"
    v2_paths = {a.artifact_type: a.storage_path for a in svc.version(created.project.id, outcome.version.id)[2]}
    assert v2_paths["parts"].startswith(f"projects/{created.project.id}/{created.version.id}/")  # file shared


def test_impact_add_sensor_switches_to_mode_b(svc):
    created = create(svc, "decompose_irrigation")
    outcome = change(svc, created.project.id, "modify_add_light_sensor", "decompose_irrigation")
    impact = outcome.impact
    assert created.result.mode == "template" and outcome.result.mode == "dynamic"
    assert impact.changed_requirements == ["decomposition.blocks"]
    assert ("light", None, "test_light_i2c") in [(c.role, c.old, c.new) for c in impact.changed_components]
    assert outcome.result.firmware == {} and outcome.result.firmware_note
    assert impact.new_failures == []


def test_set_parameter_rebuilds_only_firmware(svc):
    created = create(svc, "decompose_motion_light")
    outcome = change(svc, created.project.id, "modify_set_parameter", "decompose_motion_light")
    assert set(outcome.impact.rebuilt_artifacts) == {"requirements", "design", "firmware"}
    assert "60" in outcome.result.firmware["sketch.ino"]


# ── soft delete / not found ──────────────────────────────────────────────────
def test_soft_delete_hides_the_project(svc):
    created = create(svc)
    artifact = svc.get(created.project.id)[2][0]
    svc.delete(created.project.id)
    assert svc.list_projects() == []
    for call in (lambda: svc.get(created.project.id), lambda: svc.messages(created.project.id),
                 lambda: svc.artifact_file(artifact.id), lambda: svc.rename(created.project.id, "x")):
        with pytest.raises(NotFound):
            call()
    with svc.sessions() as session:  # nothing erased
        assert session.get(Project, created.project.id).deleted_at is not None
        assert session.scalars(select(Message)).all() and session.scalars(select(Artifact)).all()


@pytest.mark.parametrize("bad", ["00000000-0000-0000-0000-000000000000", "not-a-uuid", "../../etc/passwd"])
def test_unknown_ids_are_not_found(svc, bad):
    created = create(svc)
    for call in (lambda: svc.get(bad), lambda: svc.version(created.project.id, bad), lambda: svc.artifact_file(bad),
                 lambda: svc.restore(created.project.id, bad), lambda: svc.post_message(bad, "x", FixtureLLM())):
        with pytest.raises(NotFound):
            call()


def test_version_of_another_project_is_not_found(svc):
    a, b = create(svc), create(svc, "decompose_motion_light")
    with pytest.raises(NotFound):
        svc.version(a.project.id, b.version.id)
