"""scripts/demo_fail.py must keep showing a real FAIL for each demo case."""

import importlib.util
from pathlib import Path

from Backend.app.catalogue import load_catalogue
from Backend.app.rules import run_checks

spec = importlib.util.spec_from_file_location("demo_fail", Path(__file__).resolve().parents[2] / "scripts" / "demo_fail.py")
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


def test_each_demo_case_fails():
    catalogue = load_catalogue()
    expected = iter(["R03_gpio_current", "R07_adc_pin"])
    for circuit, refs, wifi in demo.CASES.values():
        parts = {ref: catalogue.get(cid) for ref, cid in refs.items()}
        fails = {c.rule_id for c in run_checks(circuit, parts, {"wifi": wifi}) if c.status == "FAIL"}
        assert next(expected) in fails


def test_main_prints(capsys):
    assert demo.main() == 0
    out = capsys.readouterr().out
    assert out.count("FAIL") >= 2 and "add a MOSFET" in out
