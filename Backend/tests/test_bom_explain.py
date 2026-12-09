import csv
import io

from Backend.app.bom import build_bom, export_csv
from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.config import Settings
from Backend.app.explain import SYSTEM_PROMPT, build_facts, explain, fallback_explanation, invented_numbers
from Backend.app.llm import LLMClient, LLMError
from Backend.app.schemas import CheckResult, Component, Requirements, SelectedPart

CAT = load_catalogue()


def _priced(cid, category, price):
    return Component(id=cid, name=cid.title(), category=category, price_inr=price,
                     price_source="robu.in" if price is not None else None)


def _sp(cid, role="x", qty=1, ref="X1"):
    return SelectedPart(role=role, component_id=cid, ref=ref, quantity=qty, reason="r")


# ── BOM ──────────────────────────────────────────────────────────────────────
def test_bom_adds_extras_once_and_totals():
    cat = Catalogue([_priced("mcu", "microcontroller", 450), _priced("res", "resistor", 1.5),
                     _priced("bb", "breadboard", 90), _priced("wires", "jumper_set", 60)])
    lines, total, partial = build_bom([_sp("mcu"), _sp("res"), _sp("res", qty=2)], cat)
    by_id = {line.component_id: line for line in lines}
    assert by_id["res"].quantity == 3 and by_id["res"].line_total_inr == 4.5  # merged
    assert by_id["bb"].quantity == 1 and by_id["wires"].quantity == 1  # extras once
    assert total == 450 + 4.5 + 90 + 60 and partial is False
    assert all(line.price_source == "robu.in" for line in lines)


def test_bom_unknown_price_marks_partial():
    cat = Catalogue([_priced("mcu", "microcontroller", 450), _priced("pump", "pump", None),
                     _priced("bb", "breadboard", 90), _priced("wires", "jumper_set", None)])
    lines, total, partial = build_bom([_sp("mcu"), _sp("pump")], cat)
    assert partial is True and total == 540
    assert next(line for line in lines if line.component_id == "pump").line_total_inr is None


def test_bom_real_catalogue_uses_prices():
    lines, total, partial = build_bom([_sp("esp32_devkit_v1"), _sp("res_220")], CAT)
    ids = {line.component_id for line in lines}
    assert ids >= {"breadboard_830", "jumper_set"}
    assert partial is False and total == round(sum(CAT.get(i).price_inr for i in ids), 2)
    assert all(line.price_source for line in lines)


def test_export_csv():
    cat = Catalogue([_priced("mcu", "microcontroller", 450), _priced("pump", "pump", None)])
    lines, total, partial = build_bom([_sp("mcu"), _sp("pump")], cat)
    rows = list(csv.reader(io.StringIO(export_csv(lines, total, partial))))
    assert rows[0][:3] == ["component_id", "name", "quantity"]
    assert rows[1] == ["mcu", "Mcu", "1", "450", "450", "robu.in"]
    assert rows[2][3] == "" and rows[-1][0] == "TOTAL" and "partial" in rows[-1][1] and rows[-1][4] == "450"


# ── explanation ──────────────────────────────────────────────────────────────
REQ = Requirements(project_type="irrigation", wifi=True, controller="esp32")
PARTS = [SelectedPart(role="controller", component_id="esp32_devkit_v1", ref="U1",
                      reason="Chosen because it has built-in Wi-Fi, uses 3.3 V logic.")]
CHECKS = [
    CheckResult(rule_id="R05_flyback", status="WARN", components=["M1"], message="M1 has no flyback diode", fix="add a 1N4007"),
    CheckResult(rule_id="R01_supply_voltage", status="UNKNOWN", components=["S1"], message="missing spec: supply_min on S1"),
    CheckResult(rule_id="R08_forbidden_pins", status="PASS", components=["U1"], message="ok"),
]


class FakeLLM(LLMClient):
    def __init__(self, reply=None, error=None):
        super().__init__(Settings(_env_file=None))
        self.reply, self.error, self.calls = reply, error, []

    def chat_text(self, system, user, fixture):
        self.calls.append((system, user, fixture))
        if self.error:
            raise self.error
        return self.reply


def test_prompt_requirements():
    for needle in ("beginner", "power off; place parts; wire grounds", "wire signals; wire power; upload code; test",
                   "FAIL or WARN", "Do not add any specification"):
        assert needle in SYSTEM_PROMPT


def test_only_structured_facts_sent():
    llm = FakeLLM("A fine explanation.")
    assert explain(REQ, PARTS, CHECKS, llm=llm, catalogue=CAT) == "A fine explanation."
    system, user, fixture = llm.calls[0]
    assert fixture == "explain_irrigation"
    assert "ESP32 DevKit V1" in user and "built-in Wi-Fi" in user
    assert "M1 has no flyback diode" in user and "add a 1N4007" in user  # WARN is passed
    assert '"unconfirmed_checks": 1' in user and "R08" not in user  # PASS details are not
    facts = build_facts(REQ, PARTS, CHECKS, CAT)
    assert set(facts) == {"project_type", "wifi", "parts", "problems", "unconfirmed_checks"}


def test_mock_fixture_used():
    text = explain(REQ, PARTS, CHECKS, catalogue=CAT)
    assert "Build steps" in text and len(text.split()) < 250


def test_llm_failure_falls_back():
    text = explain(REQ, PARTS, CHECKS, llm=FakeLLM(error=LLMError("down")), catalogue=CAT)
    assert text.startswith("Project: irrigation") and "WARN: M1 has no flyback diode Fix: add a 1N4007." in text
    assert "1 check(s) could not be confirmed" in text


def test_invented_spec_rejected():
    assert invented_numbers("The pump draws 250 mA at 5 V.", '{"reason": "uses 3.3 V logic"}') == ["250 mA", "5 V"]
    assert invented_numbers("Uses 3.3 V logic.", '{"reason": "uses 3.3 V logic"}') == []
    text = explain(REQ, PARTS, CHECKS, llm=FakeLLM("The pump needs 12 V and 500 mA."), catalogue=CAT)
    assert text == fallback_explanation(build_facts(REQ, PARTS, CHECKS, CAT))


def test_empty_reply_falls_back():
    assert explain(REQ, PARTS, CHECKS, llm=FakeLLM("   "), catalogue=CAT).startswith("Project: irrigation")


def test_fallback_steps_in_order():
    text = fallback_explanation(build_facts(REQ, PARTS, [], CAT))
    order = ["Unplug all power", "Place the parts", "grounds", "signal", "power connections", "Upload", "Test"]
    positions = [text.index(s) for s in order]
    assert positions == sorted(positions)
