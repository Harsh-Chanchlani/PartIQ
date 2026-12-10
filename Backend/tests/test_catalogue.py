import json

import pytest
from pydantic import ValidationError

from Backend.app import catalogue
from Backend.app.catalogue import CatalogueError, load_catalogue
from Backend.app.schemas import Citation, Pin, Spec


def _write(tmp_path, entries):
    path = tmp_path / "components.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


LED = {"id": "led", "name": "LED", "category": "indicator", "pins": [{"name": "A", "kind": "power_in"}]}


def test_shipped_catalogue_is_valid():
    cat = load_catalogue()
    assert len(cat) == 68  # 52 verified parts (Tier A) + 16 from the Dec 2026 batch (Tier B)
    esp = cat.get("esp32_devkit_v1")
    assert esp.category == "microcontroller" and esp.category_label
    supply = esp.specs["chip_supply_max"]
    assert supply.value == 3.6 and supply.unit == "V" and supply.source_page and supply.source_field == "chip_supply_max"
    # data package provenance: the exact datasheet sentence and how it was extracted
    assert supply.source_quote and supply.extraction_method == "pdf_text"
    assert supply.source_file == "esp32_devkit_v1__espressif__esp32-series__datasheet.pdf"
    # every row was checked by hand (Datasheet Extraction Workflow); rule rows have no PDF page to cite
    assert all(s.verified for c in cat.all() for s in c.specs.values())
    rules = [s for c in cat.all() for s in c.specs.values() if s.extraction_method == "project_rule"]
    assert rules and any(not s.source_file for s in rules)  # verified without a datasheet page: allowed for rules
    assert esp.price_inr == 495 and esp.price_source
    # spec values keep their native types
    assert esp.specs["wifi"].value is True
    assert "GPIO34" in esp.specs["input_only_pins"].value
    assert esp.specs["adc1_pins"].source_page == 46
    assert esp.pin("GPIO6").kind == "reserved"


def test_module_level_get_and_by_category():
    assert catalogue.get("led_5mm_red").category == "led"
    assert {c.id for c in catalogue.by_category("microcontroller")} == {
        "esp32_devkit_v1", "arduino_uno_r3", "arduino_nano", "nodemcu_esp8266", "arduino_mega_2560", "rpi_pico"}
    assert catalogue.by_category("nonexistent") == []
    with pytest.raises(KeyError):
        catalogue.get("flux_capacitor")


def test_accepts_bare_list_and_wrapped_object(tmp_path):
    assert len(load_catalogue(_write(tmp_path, [LED]))) == 1
    assert len(load_catalogue(_write(tmp_path, {"schema_version": 3, "components": [LED]}))) == 1


def test_pin_fields_from_generator():
    pin = Pin(name="VIN", kind="power_in", voltage=None, description="Supply", voltage_note="5–20 VDC")
    assert pin.voltage is None and pin.voltage_note == "5–20 VDC"
    for kind in ("power_out", "terminal", "reserved"):
        assert Pin(name="x", kind=kind).kind == kind
    with pytest.raises(ValidationError):
        Pin(name="x", kind="banana")


def test_invalid_entries_are_all_reported(tmp_path):
    bad = [
        LED,
        {**LED, "id": "Bad ID"},  # id pattern
        {**LED, "id": "pricey", "price_inr": 50},  # price without source
        {**LED, "id": "pins", "pins": [{"name": "A", "kind": "banana"}]},
    ]
    with pytest.raises(CatalogueError) as info:
        load_catalogue(_write(tmp_path, bad))
    message = str(info.value)
    assert "3 invalid" in message and "pricey" in message and "pins" in message


def test_duplicate_ids_rejected(tmp_path):
    with pytest.raises(CatalogueError, match="duplicate id"):
        load_catalogue(_write(tmp_path, [LED, LED]))


def test_missing_or_malformed_file(tmp_path):
    with pytest.raises(CatalogueError, match="not found"):
        load_catalogue(tmp_path / "nope.json")
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(CatalogueError, match="not valid JSON"):
        load_catalogue(tmp_path / "bad.json")
    with pytest.raises(CatalogueError, match="list"):
        load_catalogue(_write(tmp_path, {"id": "x"}))


def test_verified_spec_requires_source():
    with pytest.raises(ValidationError):
        Spec(value=3.3, unit="V", verified=True, source_field="f")
    with pytest.raises(ValidationError):  # source_field is required
        Spec(value=3.3)
    assert Spec(value=None, source_field="f").value is None
    ok = Spec(value=1, source_file="a.pdf", page_ref="Table 3", verified=True, source_field="f")
    assert ok.source_page is None


def test_spec_value_types_preserved():
    assert Spec(value=True, source_field="f").value is True
    assert Spec(value=2, source_field="f").value == 2 and isinstance(Spec(value=2, source_field="f").value, int)
    assert Spec(value=3.3, source_field="f").value == 3.3
    assert Spec(value=["GPIO0", "GPIO2"], source_field="f").value == ["GPIO0", "GPIO2"]
    assert Spec(value="802.11 b/g/n", source_field="f").value == "802.11 b/g/n"


def test_citation_snippet_truncated():
    c = Citation(file="x.pdf", page=1, text_snippet="a" * 1000)
    assert len(c.text_snippet) == 300
