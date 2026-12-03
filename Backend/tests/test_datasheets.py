import json

import pymupdf
import pytest

from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.config import get_settings
from Backend.app.datasheets import check_datasheet_map, load_datasheet_map, resolve_page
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
def test_shipped_map_is_consistent():
    """Every mapped PDF exists, every key is in the catalogue, every cited page exists."""
    settings = get_settings()
    problems = check_datasheet_map(load_datasheet_map(), settings.data_dir / "datasheets", load_catalogue())
    assert problems == []


def test_esp32_combined_page_resolves_to_soc_datasheet():
    files = load_datasheet_map()["esp32_devkit_v1"]
    datasheets = get_settings().data_dir / "datasheets"
    assert resolve_page(files, 2, datasheets) == (files[0], 2)  # WROOM module
    assert resolve_page(files, 98, datasheets) == (files[1], 52)  # SoC DC characteristics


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
