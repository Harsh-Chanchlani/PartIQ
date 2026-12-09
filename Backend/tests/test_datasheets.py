import json

import pymupdf
import pytest

from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.config import get_settings
from Backend.app.datasheets import check_datasheet_map, load_datasheet_map, pending_components, resolve_page
from Backend.app.schemas import Component, Spec


def _pdf(path, pages):
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page()
    doc.save(path)
    doc.close()


def _component(cid, datasheet_file=None, cited_page=None):
    specs = {}
    if cited_page:
        specs["v"] = Spec(value=1, source_file=datasheet_file, source_page=cited_page, source_field="v")
    return Component(id=cid, name=cid, category="led", datasheet_file=datasheet_file, specs=specs)


# ── shipped data ─────────────────────────────────────────────────────────────
# Expanded-catalogue parts whose datasheets are in the map before their workbook rows.
PLANNED_EXPANSION = {
    "bme280_module", "bmp280_module", "sht31_module", "bh1750_module", "vl53l0x_module", "ds18b20_probe",
    "ttp223_touch", "ssd1306_oled", "lcd1602_i2c", "sg90_servo", "res_4k7", "res_330", "res_1k", "cap_100uf",
    "cap_100nf", "level_shifter_4ch", "ams1117_3v3", "lm2596_buck", "led_5mm_green", "buzzer_passive", "dht22",
    "ldr_module", "rain_water_sensor", "ws2812b_strip", "push_button_6mm", "nodemcu_esp8266", "arduino_nano",
}


def test_shipped_map_is_consistent():
    """Every mapped PDF exists, every cited page exists, and every key is in the catalogue
    or a planned expansion part still waiting for its workbook rows (catches typos)."""
    settings = get_settings()
    mapping, catalogue = load_datasheet_map(), load_catalogue()
    assert check_datasheet_map(mapping, settings.data_dir / "datasheets", catalogue, allow_pending=True) == []
    assert set(pending_components(mapping, catalogue)) <= PLANNED_EXPANSION


def test_unknown_id_is_still_a_problem_without_allow_pending(tmp_path):
    cat = Catalogue([_component("led_a")])
    (tmp_path / "x.pdf").write_bytes(b"")
    assert check_datasheet_map({"typo_id": ["x.pdf"]}, tmp_path, cat) == ["typo_id: not in components.json"]
    assert check_datasheet_map({"typo_id": ["x.pdf"]}, tmp_path, cat, allow_pending=True) == []
    assert pending_components({"typo_id": ["x.pdf"], "led_a": ["x.pdf"]}, cat) == ["typo_id"]


def test_two_pdf_part_combined_page_resolves_to_second_pdf():
    files = load_datasheet_map()["lcd1602_i2c"]  # PCF8574 backpack (39 pages), then HD44780 controller
    datasheets = get_settings().data_dir / "datasheets"
    assert resolve_page(files, 2, datasheets) == (files[0], 2)
    assert resolve_page(files, 39 + 52, datasheets) == (files[1], 52)


def test_shared_resistor_pdf_maps_to_every_resistor():
    mapping = load_datasheet_map()
    shared = "resistors__yageo__cfr-series__datasheet.pdf"
    assert {cid for cid, files in mapping.items() if shared in files} == {
        "res_220", "res_330", "res_1k", "res_4k7", "res_10k", "res_1k_2k"}


# ── loader ───────────────────────────────────────────────────────────────────
def test_load_accepts_string_or_list(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"a": "a.pdf", "b": ["b1.pdf", "b2.pdf"]}), encoding="utf-8")
    assert load_datasheet_map(path) == {"a": ["a.pdf"], "b": ["b1.pdf", "b2.pdf"]}


@pytest.mark.parametrize("bad", [["a.pdf"], {"a": []}, {"a": [1]}, {"a": None}])
def test_load_rejects_bad_shapes(tmp_path, bad):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError):
        load_datasheet_map(path)


# ── resolve_page ─────────────────────────────────────────────────────────────
def test_resolve_page_across_files(tmp_path):
    _pdf(tmp_path / "a.pdf", 3)
    _pdf(tmp_path / "b.pdf", 2)
    assert resolve_page(["a.pdf", "b.pdf"], 3, tmp_path) == ("a.pdf", 3)
    assert resolve_page(["a.pdf", "b.pdf"], 4, tmp_path) == ("b.pdf", 1)
    with pytest.raises(ValueError):
        resolve_page(["a.pdf", "b.pdf"], 6, tmp_path)
    with pytest.raises(ValueError):
        resolve_page(["a.pdf"], 0, tmp_path)


# ── check ────────────────────────────────────────────────────────────────────
def test_check_passes_when_consistent(tmp_path):
    _pdf(tmp_path / "a.pdf", 2)
    cat = Catalogue([_component("led_a", "led_a.pdf", cited_page=2)])
    assert check_datasheet_map({"led_a": ["a.pdf"]}, tmp_path, cat) == []


def test_check_reports_every_problem(tmp_path):
    _pdf(tmp_path / "a.pdf", 2)
    cat = Catalogue([
        _component("led_b"),
        _component("led_c", "led_c.pdf", cited_page=5),
        _component("led_d", "led_d.pdf"),
    ])
    problems = check_datasheet_map(
        {"ghost": ["a.pdf"], "led_b": ["missing.pdf"], "led_c": ["a.pdf"]}, tmp_path, cat
    )
    text = "\n".join(problems)
    assert "ghost: not in components.json" in text
    assert "led_b: missing.pdf not found" in text
    assert "led_c.v: cites page 5 but mapped PDFs have 2 pages" in text
    assert "led_d: has datasheet_file led_d.pdf but no entry in the map" in text
    assert len(problems) == 4
