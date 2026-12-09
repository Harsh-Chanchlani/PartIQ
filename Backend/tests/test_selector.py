import pytest

from Backend.app import citations
from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.projects import load_template
from Backend.app.schemas import Citation, Component, Requirements, Spec
from Backend.app.selector import SelectionError, budget_note, select_parts

IRRIGATION = load_template("irrigation")


def _spec(value):
    return Spec(value=value, source_field="test")


def _mcu(cid, wifi=None, logic=3.3, price=None):
    specs = {"logic_voltage": _spec(logic)}
    if wifi is not None:
        specs["wifi"] = _spec(wifi)
    return Component(id=cid, name=cid, category="microcontroller", specs=specs,
                     price_inr=price, price_source="test" if price is not None else None)


def _part(cid, category, price=None, **specs):
    return Component(id=cid, name=cid, category=category, specs={k: _spec(v) for k, v in specs.items()},
                     price_inr=price, price_source="test" if price is not None else None)


def _catalogue(*extra):
    """The irrigation roles filled with test parts, plus `extra` controllers etc."""
    base = [
        _part("soil", "soil_sensor", 80, supply_min=3.3, supply_max=5.5),
        _part("pump", "pump", 120),
        _part("fet", "mosfet", 40, logic_level=True, vgs_th_max=2),
        _part("res_220", "resistor", 1), _part("res_10k", "resistor", 1),
        _part("diode", "diode", 2), _part("psu", "power_supply", 150),
    ]
    return Catalogue(list(extra) + base)


def _req(**kw):
    return Requirements(**{"project_type": "irrigation", "wifi": False, **kw})


@pytest.fixture(autouse=True)
def no_citations(monkeypatch):
    monkeypatch.setattr(citations, "find_citation", lambda cid, q, top_k=3: [])


# ── controller filters ───────────────────────────────────────────────────────
def test_wifi_forces_esp32_on_real_catalogue():
    parts = select_parts(_req(wifi=True), IRRIGATION, load_catalogue())
    assert parts[0].role == "controller" and parts[0].component_id == "esp32_devkit_v1"
    assert "arduino_uno_r3" not in parts[0].alternatives
    assert "Wi-Fi" in parts[0].reason


def test_wifi_excludes_cheaper_controller_without_wifi():
    cat = _catalogue(_mcu("uno_cheap", wifi=None, logic=5, price=300), _mcu("esp", wifi=True, price=450))
    assert select_parts(_req(wifi=True), IRRIGATION, cat)[0].component_id == "esp"
    assert select_parts(_req(wifi=False), IRRIGATION, cat)[0].component_id == "uno_cheap"


def test_controller_preference_is_a_hard_filter():
    parts = select_parts(_req(controller="arduino_uno"), IRRIGATION, load_catalogue())
    assert parts[0].component_id == "arduino_uno_r3"


def test_conflicting_controller_and_wifi_raises():
    with pytest.raises(SelectionError, match="Wi-Fi"):
        select_parts(_req(controller="arduino_uno", wifi=True), IRRIGATION, load_catalogue())


# ── scoring ──────────────────────────────────────────────────────────────────
def test_cheapest_valid_part_wins_and_alternatives_follow():
    cat = _catalogue(_mcu("mid", True, price=500), _mcu("cheap", True, price=300),
                     _mcu("dear", True, price=900), _mcu("cheap_no_wifi", False, price=100))
    controller = select_parts(_req(wifi=True), IRRIGATION, cat)[0]
    assert controller.component_id == "cheap"
    assert controller.alternatives == ["mid", "dear"]  # next 2 by score


def test_missing_price_ranks_last():
    cat = _catalogue(_mcu("unpriced", True, price=None), _mcu("priced_high", True, price=2000))
    controller = select_parts(_req(wifi=True), IRRIGATION, cat)[0]
    assert controller.component_id == "priced_high"
    assert controller.alternatives == ["unpriced"]


def test_ties_keep_catalogue_order():
    cat = _catalogue(_mcu("first", True), _mcu("second", True))
    assert select_parts(_req(wifi=True), IRRIGATION, cat)[0].component_id == "first"


# ── per-role behaviour ───────────────────────────────────────────────────────
def test_pinned_component_used_for_resistors():
    parts = {p.role: p for p in select_parts(_req(), IRRIGATION, _catalogue(_mcu("m", True, price=1)))}
    assert parts["gate_resistor"].component_id == "res_220"
    assert parts["gate_pulldown"].component_id == "res_10k"
    assert parts["gate_resistor"].ref == "R1" and parts["controller"].ref == "U1"


def test_sensor_supply_checked_against_logic_voltage():
    parts = {p.role: p for p in select_parts(_req(), IRRIGATION, _catalogue(_mcu("m", True, price=1)))}
    assert "works at 3.3 V" in parts["moisture_sensor"].reason
    assert parts["moisture_sensor"].warnings == []


def test_sensor_out_of_range_or_unknown_is_flagged_not_dropped():
    out_of_range = _catalogue(_mcu("m", True, price=1))
    out_of_range._by_id["soil"] = _part("soil", "soil_sensor", 80, supply_min=4.5, supply_max=5.5)
    sensor = select_parts(_req(), IRRIGATION, out_of_range)[1]
    assert sensor.component_id == "soil" and any("needs 4.5–5.5 V" in w for w in sensor.warnings)

    real = {p.role: p for p in select_parts(_req(wifi=True), IRRIGATION, load_catalogue(), cite=False)}
    assert any("supply range not in catalogue" in w for w in real["moisture_sensor"].warnings)


def test_reason_is_built_from_specs():
    parts = {p.role: p for p in select_parts(_req(), IRRIGATION, _catalogue(_mcu("m", True, price=1)))}
    assert parts["driver"].reason.startswith("Chosen because it")
    assert "logic-level MOSFET (V_GS(th) ≤ 2 V)" in parts["driver"].reason
    assert "switches the pump" in parts["driver"].reason


def test_flyback_skipped_only_when_driver_has_one():
    cat = _catalogue(_mcu("m", True, price=1))
    assert "flyback" in {p.role for p in select_parts(_req(), IRRIGATION, cat)}  # unknown → keep
    cat._by_id["fet"] = _part("fet", "mosfet", 40, has_flyback=True)
    assert "flyback" not in {p.role for p in select_parts(_req(), IRRIGATION, cat)}


def test_conditional_role_follows_logic_voltage():
    tpl = load_template("water_level_alarm")
    esp = {p.role for p in select_parts(_req(project_type="water_level_alarm", controller="esp32"), tpl, load_catalogue(), cite=False)}
    uno = {p.role for p in select_parts(_req(project_type="water_level_alarm", controller="arduino_uno"), tpl, load_catalogue(), cite=False)}
    assert "echo_divider" in esp and "echo_divider" not in uno


def test_missing_category_raises():
    with pytest.raises(SelectionError, match="soil_sensor"):
        select_parts(_req(), IRRIGATION, Catalogue([_mcu("m", True)]))


def test_citations_use_category_query(monkeypatch):
    asked = []

    def fake(cid, query, top_k=3):
        asked.append((cid, query))
        return [Citation(file=f"{cid}.pdf", page=1, text_snippet=query)]

    monkeypatch.setattr(citations, "find_citation", fake)
    parts = {p.role: p for p in select_parts(_req(wifi=True), IRRIGATION, load_catalogue())}
    assert ("soil_cap_v12", "operating voltage output") in asked
    assert ("esp32_devkit_v1", "supply voltage GPIO current") in asked
    assert ("pump_mini_5v", "rated voltage current") in asked
    assert parts["pump"].citations[0].file == "pump_mini_5v.pdf"


# ── budget ───────────────────────────────────────────────────────────────────
def test_budget_note():
    cat = _catalogue(_mcu("m", True, price=500))
    parts = select_parts(_req(budget_inr=2000), IRRIGATION, cat)  # total 500+80+120+40+1+1+2+150 = 894
    assert budget_note(_req(budget_inr=2000), parts, cat) is None
    over = budget_note(_req(budget_inr=600), parts, cat)
    assert "exceeds your budget of ₹600" in over and len(parts) == 8  # nothing dropped
    assert budget_note(_req(), parts, cat) is None


def test_budget_note_with_unknown_prices():
    unpriced = Catalogue([c.model_copy(update={"price_inr": None, "price_source": None})
                          for c in load_catalogue().all()])
    parts = select_parts(_req(budget_inr=1500), IRRIGATION, unpriced, cite=False)
    assert "no price yet" in budget_note(_req(budget_inr=1500), parts, unpriced)


def test_budget_note_with_shipped_prices():
    parts = select_parts(_req(budget_inr=100_000), IRRIGATION, load_catalogue(), cite=False)
    assert budget_note(_req(budget_inr=100_000), parts) is None
    assert "exceeds your budget of ₹100" in budget_note(_req(budget_inr=100), parts)
