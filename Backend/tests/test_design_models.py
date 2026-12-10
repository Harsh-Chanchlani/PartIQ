"""Design IR: JSON round trip, validation and status."""

import json

import pytest
from pydantic import ValidationError

from Backend.app.design.models import (
    SCHEMA_VERSION,
    ComponentRole,
    DesignStatus,
    FunctionalBlock,
    HardwareDesign,
    compute_status,
)
from Backend.app.schemas import CheckResult, Citation, Connection, GenerateResponse


def _role(role_id="controller", **kw):
    return ComponentRole(**{"role_id": role_id, "selection_status": "SELECTED",
                            "selected_component_id": "esp32_devkit_v1", **kw})


def _design(**kw):
    data = dict(
        project_name="Plant monitor", mode="dynamic",
        blocks=[FunctionalBlock(id="soil", label="Soil", capability="sense.soil_moisture", role_id="soil_moisture")],
        roles=[_role(), _role("soil_moisture", ref="S1", capability="sense.soil_moisture", interface="analog_sensor",
                              selected_component_id="soil_cap_v12",
                              evidence=[Citation(file="soil.pdf", page=2, text_snippet="3.3-5.5 V")])],
        connections=[Connection(from_ref="S1", from_pin="AOUT", to_ref="U1", to_pin="GPIO32", net="SOIL"),
                     Connection(from_ref="S1", from_pin="?", to_ref="U1", to_pin="?", net="X",
                                unresolved=True, reason="no recipe")],
        pin_map={"SOIL": "GPIO32"}, unsupported_requirements=["detect gas"], status=DesignStatus.NEEDS_HUMAN_REVIEW,
    )
    data.update(kw)
    return HardwareDesign(**data)


def test_json_round_trip():
    design = _design()
    text = design.model_dump_json()
    data = json.loads(text)
    assert data["schema_version"] == SCHEMA_VERSION == 1
    assert data["status"] == "NEEDS_HUMAN_REVIEW"
    assert data["connections"][1]["unresolved"] is True and data["connections"][1]["reason"] == "no recipe"
    assert HardwareDesign.model_validate_json(text) == design


def test_generate_response_carries_design_round_trip():
    response = GenerateResponse(parts=[], bom=[], wiring=[], checks=[], mode="dynamic", design=_design(),
                                firmware_note="none", unsupported=["detect gas"])
    again = GenerateResponse.model_validate_json(response.model_dump_json())
    assert again.design == response.design and again.mode == "dynamic"
    # old responses (no NextGen fields) still validate
    assert GenerateResponse.model_validate({"parts": [], "bom": [], "wiring": [], "checks": []}).mode == "template"


@pytest.mark.parametrize("change, message", [
    ({"mode": "template"}, "template_id"),
    ({"mode": "dynamic", "template_id": "irrigation"}, "template_id"),
    ({"roles": [_role(), _role()]}, "duplicate role"),
    ({"roles": [_role("soil_moisture", selected_component_id="soil_cap_v12")]}, "controller_role"),
    ({"blocks": [FunctionalBlock(id="a", label="A", capability="sense.light", role_id="ghost")]}, "unknown roles"),
    ({"status": "DONE"}, "status"),
    ({"schema_version": 2}, "schema_version"),
])
def test_design_validation(change, message):
    with pytest.raises(ValidationError, match=message):
        _design(**change)


def test_capabilities_must_be_in_the_controlled_list():
    with pytest.raises(ValidationError, match="unknown capability"):
        FunctionalBlock(id="rad", label="Radiation", capability="sense.radiation")
    with pytest.raises(ValidationError, match="unknown capability"):
        _role("x", capability="sense.radiation")
    with pytest.raises(ValidationError):
        FunctionalBlock(id="Bad Id", label="x", capability="sense.light")


def test_selected_needs_component_and_vice_versa():
    with pytest.raises(ValidationError, match="SELECTED"):
        ComponentRole(role_id="x", selection_status="SELECTED")
    with pytest.raises(ValidationError, match="SELECTED"):
        ComponentRole(role_id="x", selection_status="NO_TIER_A_MATCH", selected_component_id="soil_cap_v12")
    unmatched = ComponentRole(role_id="x", selection_status="NO_TIER_A_MATCH", suggestions=["test_partial"])
    assert unmatched.selected_component_id is None


def _check(status, rule="R01_supply_voltage"):
    return CheckResult(rule_id=rule, status=status, message="m")


WIRE = Connection(from_ref="A", from_pin="1", to_ref="B", to_pin="2", net="N")


@pytest.mark.parametrize("roles, wires, checks, firmware, expected", [
    ([_role()], [WIRE], [_check("PASS")], True, DesignStatus.COMPLETED),
    ([_role()], [WIRE], [_check("PASS")], False, DesignStatus.GENERATION_READY),
    ([_role()], [WIRE], [_check("PASS"), _check("UNKNOWN")], True, DesignStatus.VALIDATED_WITH_WARNINGS),
    ([_role()], [WIRE], [_check("WARN")], False, DesignStatus.VALIDATED_WITH_WARNINGS),
    ([_role()], [WIRE], [_check("FAIL"), _check("WARN")], False, DesignStatus.FAILED),
    ([_role(), ComponentRole(role_id="x", selection_status="NO_TIER_A_MATCH")], [WIRE], [_check("FAIL")], False,
     DesignStatus.NEEDS_HUMAN_REVIEW),
    ([_role()], [WIRE.model_copy(update={"unresolved": True})], [_check("PASS")], False, DesignStatus.NEEDS_HUMAN_REVIEW),
    ([_role()], [WIRE], [_check("WARN", "R13_unresolved_connections")], False, DesignStatus.NEEDS_HUMAN_REVIEW),
])
def test_compute_status(roles, wires, checks, firmware, expected):
    assert compute_status(roles, wires, checks, firmware) == expected
