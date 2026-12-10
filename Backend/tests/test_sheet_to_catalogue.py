"""Workbook converter: backward compatibility and the optional NextGen columns."""

import importlib.util
import json
from pathlib import Path
from typing import get_args

import pytest
import yaml

from Backend.app.schemas import Component, FormFactor, Interface, Tier

BACKEND = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "catalogue_v3"


def _generator():
    spec = importlib.util.spec_from_file_location("sheet_to_catalogue", BACKEND / "scripts" / "sheet_to_catalogue.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


GEN = _generator()
CAPS = GEN.load_capability_ids()

BASE_PART = {"component_id": "test_part", "name": "Test part", "type": "led", "category": "Indicator"}


def _sheets(**extra_columns):
    """A one-part workbook (as read_xlsx_sheets returns it) with extra parts-tab columns."""
    return {"parts": [{**BASE_PART, **extra_columns}], "specs": [], "pins": []}


def _convert(**extra_columns):
    catalogue, errors = GEN.build_catalogue(_sheets(**extra_columns), CAPS)
    return (catalogue["components"][0] if catalogue else None), errors


# ── backward compatibility ───────────────────────────────────────────────────
def test_old_workbook_converts_exactly_as_before():
    """The pre-NextGen workbook (frozen in fixtures) gives byte-identical JSON."""
    catalogue, errors = GEN.build_catalogue(GEN.read_xlsx_sheets(FIXTURES / "component_specs.xlsx"))
    assert errors == []
    output = json.dumps(catalogue, indent=2, ensure_ascii=False) + "\n"
    assert output == (FIXTURES / "components.json").read_text(encoding="utf-8")


def test_old_rows_get_no_new_keys_and_default_to_tier_a():
    component, errors = _convert()
    assert errors == []
    assert not set(GEN.OPTIONAL_PART_COLUMNS) & set(component)
    assert Component.model_validate(component).tier == "A"


# ── new columns ──────────────────────────────────────────────────────────────
def test_new_columns_convert():
    component, errors = _convert(
        subcategory="environment", family_id="bme", form_factor="module", tier="b",
        capabilities="sense.temperature, sense.humidity, sense.temperature", interface="i2c_module",
        datasheet_url="https://example.com/ds.pdf", i2c_address="0X76", signal_voltage="3.3 V",
    )
    assert errors == []
    assert component["tier"] == "B"
    assert component["capabilities"] == ["sense.temperature", "sense.humidity"]  # de-duplicated, ordered
    assert component["i2c_address"] == "0x76"
    assert component["signal_voltage"] == 3.3
    parsed = Component.model_validate(component)
    assert parsed.interface == "i2c_module" and parsed.form_factor == "module"


def test_blank_new_columns_give_defaults():
    component, errors = _convert(tier=None, capabilities=None, interface=None, i2c_address=None, signal_voltage=None)
    assert errors == []
    assert component["tier"] == "A" and component["capabilities"] == []
    assert component["interface"] is None and component["i2c_address"] is None and component["signal_voltage"] is None


@pytest.mark.parametrize("column, value, message", [
    ("tier", "D", "tier"),
    ("form_factor", "breakout", "form_factor"),
    ("interface", "spi_module", "interface"),
    ("capabilities", "sense.temperature, sense.smell", "sense.smell"),
    ("datasheet_url", "ftp://example.com/x.pdf", "datasheet_url"),
    ("i2c_address", "0x80", "i2c_address"),   # not 7-bit
    ("i2c_address", 76, "i2c_address"),       # a number is ambiguous: must be hex text
    ("i2c_address", "76", "i2c_address"),
    ("signal_voltage", "high", "signal_voltage"),
    ("signal_voltage", 0, "signal_voltage"),
])
def test_invalid_new_columns_are_errors(column, value, message):
    _, errors = _convert(**{column: value})
    assert len(errors) == 1 and message in errors[0] and "test_part" in errors[0]


def test_capabilities_file_is_loaded_by_default():
    catalogue, errors = GEN.build_catalogue(_sheets(capabilities="comm.wifi"))
    assert errors == [] and catalogue["components"][0]["capabilities"] == ["comm.wifi"]


def test_nothing_is_written_when_any_row_is_invalid(tmp_path, monkeypatch, capsys):
    output = tmp_path / "components.json"
    workbook = tmp_path / "in.xlsx"
    workbook.write_bytes(b"")  # main() only checks it exists; reading is replaced below
    monkeypatch.setattr(GEN, "read_xlsx_sheets", lambda path: _sheets(tier="Z"))
    monkeypatch.setattr("sys.argv", ["sheet_to_catalogue.py", "--input", str(workbook), "--output", str(output)])
    assert GEN.main() == 1
    assert not output.exists()
    assert "NOT written" in capsys.readouterr().err


# ── lists stay in sync ───────────────────────────────────────────────────────
def test_enums_match_schema():
    assert GEN.TIERS == set(get_args(Tier))
    assert GEN.FORM_FACTORS == set(get_args(FormFactor))
    assert GEN.INTERFACES == set(get_args(Interface))
    optional = set(GEN.OPTIONAL_PART_COLUMNS)
    assert optional <= set(Component.model_fields)


def test_capabilities_yaml_has_required_ids_with_labels():
    entries = yaml.safe_load((BACKEND / "data" / "capabilities.yaml").read_text(encoding="utf-8"))
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids))
    assert all(e.get("label") and e.get("description") for e in entries)
    assert set(ids) == {
        "sense.temperature", "sense.humidity", "sense.pressure", "sense.soil_moisture", "sense.light",
        "sense.distance", "sense.motion", "sense.water_level", "sense.touch", "sense.button",
        "act.pump_water", "act.rotate_servo", "act.sound_alert", "act.light", "act.display_text",
        "comm.wifi", "comm.bluetooth",
        # catalogue expansion
        "sense.door_open", "act.cool", "act.play_sound", "act.switch_load", "power.battery", "power.adapter",
        "power.charge", "power.solar", "power.regulate", "util.level_shift",
        # Dec 2026 batch
        "comm.gps", "sense.gas", "sense.air_quality", "sense.orientation", "sense.weight", "sense.current",
        "sense.voltage", "sense.heart_rate", "act.drive_motor", "act.display_number",
    }
