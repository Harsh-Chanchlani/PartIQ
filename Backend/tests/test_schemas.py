"""Schema tests: every model, plus a sync check against scripts/sheet_to_catalogue.py."""

import importlib.util
import json
from pathlib import Path
from typing import get_args

import pytest
from pydantic import ValidationError

from Backend.app.schemas import (
    BomLine,
    CheckResult,
    Citation,
    Component,
    Connection,
    GenerateResponse,
    Pin,
    PinKind,
    Requirements,
    SelectedPart,
    Spec,
)

BACKEND = Path(__file__).resolve().parents[1]
WORKBOOK = BACKEND / "data" / "raw" / "component_specs.xlsx"


def _generator():
    spec = importlib.util.spec_from_file_location("sheet_to_catalogue", BACKEND / "scripts" / "sheet_to_catalogue.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _spec(**kw):
    return Spec(**{"value": 1, "source_field": "f", **kw})


# ── generator ↔ schema sync ──────────────────────────────────────────────────
def test_pin_kinds_match_generator():
    assert set(get_args(PinKind)) == _generator().PIN_KINDS


@pytest.mark.skipif(not WORKBOOK.exists(), reason="workbook not present")
def test_every_generated_entry_validates():
    gen = _generator()
    catalogue, errors = gen.build_catalogue(gen.read_xlsx_sheets(WORKBOOK))
    assert errors == []
    components = [Component.model_validate(c) for c in catalogue["components"]]
    assert len(components) == 20
    # categories are the generator's slugs
    assert {c.category for c in components} <= gen.CATEGORIES


def test_shipped_json_round_trips():
    data = json.loads((BACKEND / "data" / "components.json").read_text(encoding="utf-8"))
    for raw in data["components"]:
        component = Component.model_validate(raw)
        # dump → validate again gives the same model (no lossy coercion)
        assert Component.model_validate(component.model_dump()) == component
        for name, spec in component.specs.items():
            assert type(spec.value) is type(raw["specs"][name]["value"]), f"{component.id}.{name} changed type"


# ── Spec ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value", [True, False, 0, 3, 3.3, -40, "802.11 b/g/n", ["GPIO0", "GPIO2"], [], None])
def test_spec_value_type_preserved(value):
    s = _spec(value=value)
    assert s.value == value and type(s.value) is type(value)


def test_spec_rejects_bad_values():
    with pytest.raises(ValidationError):
        _spec(value={"nested": 1})
    with pytest.raises(ValidationError):
        _spec(value=[1, 2])  # pin lists are names, not numbers
    with pytest.raises(ValidationError):
        _spec(source_page=0)
    with pytest.raises(ValidationError):
        Spec(value=1)  # source_field required


def test_spec_optional_fields_default_to_none():
    s = _spec()
    assert (s.unit, s.condition, s.source_file, s.source_page, s.page_ref) == (None,) * 5
    assert s.verified is False


@pytest.mark.parametrize(
    "kw",
    [
        {"value": None, "source_file": "a.pdf", "source_page": 2},  # no value
        {"source_page": 2},  # no file
        {"source_file": "a.pdf"},  # no page at all
    ],
)
def test_verified_spec_needs_value_file_and_page(kw):
    with pytest.raises(ValidationError, match="verified"):
        _spec(verified=True, **kw)


def test_verified_spec_accepts_page_or_page_ref():
    assert _spec(verified=True, source_file="a.pdf", source_page=9, page_ref="9-10").source_page == 9
    assert _spec(verified=True, source_file="a.pdf", page_ref="Table 3").page_ref == "Table 3"


# ── Pin / Component ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", get_args(PinKind))
def test_all_pin_kinds_accepted(kind):
    assert Pin(name="P", kind=kind).kind == kind


def test_pin_fields():
    p = Pin(name="VIN", kind="power_in", voltage=5, description="Supply", voltage_note="5 V")
    assert p.voltage == 5.0 and p.description == "Supply" and p.voltage_note == "5 V"
    with pytest.raises(ValidationError):
        Pin(name="P", kind="analog")


BASE = {"id": "led_5mm_red", "name": "LED", "category": "led"}


def test_component_minimal_and_defaults():
    c = Component(**BASE)
    assert c.specs == {} and c.pins == [] and c.category_label is None and c.price_inr is None


@pytest.mark.parametrize("bad_id", ["LED", "led-5mm", "led 5mm", ""])
def test_component_id_pattern(bad_id):
    with pytest.raises(ValidationError):
        Component(**{**BASE, "id": bad_id})


def test_component_price_rules():
    assert Component(**BASE, price_inr=5, price_source="robu.in").price_inr == 5
    with pytest.raises(ValidationError, match="price_source"):
        Component(**BASE, price_inr=5)
    with pytest.raises(ValidationError):
        Component(**BASE, price_inr=-1, price_source="x")


def test_component_pins():
    c = Component(**BASE, pins=[{"name": "A", "kind": "terminal"}, {"name": "C", "kind": "gnd"}])
    assert c.pin("C").kind == "gnd"
    with pytest.raises(KeyError):
        c.pin("X")
    with pytest.raises(ValidationError, match="duplicate pin"):
        Component(**BASE, pins=[{"name": "A", "kind": "terminal"}, {"name": "A", "kind": "gnd"}])


# ── Requirements ─────────────────────────────────────────────────────────────
def test_requirements():
    r = Requirements(project_type="water_level_alarm", wifi=False)
    assert r.controller is None and r.power is None and r.notes == [] and r.missing_questions == []
    with pytest.raises(ValidationError):
        Requirements(project_type="drone", wifi=False)
    with pytest.raises(ValidationError):
        Requirements(project_type="irrigation", wifi=False, controller="raspberry_pi")
    with pytest.raises(ValidationError):
        Requirements(project_type="irrigation", wifi=False, budget_inr=-5)
    with pytest.raises(ValidationError):
        Requirements(project_type="irrigation")  # wifi required


# ── Pipeline output models ───────────────────────────────────────────────────
def test_citation():
    assert Citation(file="a.pdf", page=3, text_snippet="ok").text_snippet == "ok"
    long = Citation(file="a.pdf", page=3, text_snippet="x" * 301).text_snippet
    assert len(long) == 300 and long.endswith("…")
    with pytest.raises(ValidationError):
        Citation(file="a.pdf", page=0, text_snippet="x")


def test_check_result_statuses():
    for status in ("PASS", "WARN", "FAIL", "UNKNOWN"):
        assert CheckResult(rule_id="r", status=status, message="m").status == status
    with pytest.raises(ValidationError):
        CheckResult(rule_id="r", status="OK", message="m")


def test_selected_part_and_bom_quantities():
    assert SelectedPart(role="mcu", component_id="esp32_devkit_v1", reason="wifi").quantity == 1
    with pytest.raises(ValidationError):
        SelectedPart(role="mcu", component_id="x", reason="r", quantity=0)
    with pytest.raises(ValidationError):
        BomLine(component_id="x", name="X", quantity=0)


def test_generate_response_round_trip():
    resp = GenerateResponse(
        parts=[SelectedPart(role="mcu", component_id="esp32_devkit_v1", reason="wifi",
                            citations=[Citation(file="esp32.pdf", page=2, text_snippet="Wi-Fi")])],
        bom=[BomLine(component_id="esp32_devkit_v1", name="ESP32", quantity=1)],
        wiring=[Connection(from_ref="u1", from_pin="GND", to_ref="s1", to_pin="GND", net="GND")],
        checks=[CheckResult(rule_id="logic_level", status="UNKNOWN", components=["u1"], message="no data")],
        firmware={"main.ino": "void setup(){}"},
        wokwi_diagram={"version": 1, "parts": [], "connections": []},
    )
    assert resp.bom_total_inr is None and resp.explanation == "" and resp.questions == []
    assert GenerateResponse.model_validate_json(resp.model_dump_json()) == resp
