"""
Show the rule engine catching unsafe wiring (demo step 3).

    python scripts/demo_fail.py

ProtoPilot's templates always add a MOSFET driver, so the app never generates these
circuits. Here they are wired by hand and run through the same rules.run_checks().
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend.app.catalogue import load_catalogue  # noqa: E402
from Backend.app.rules import run_checks  # noqa: E402
from Backend.app.schemas import Connection  # noqa: E402


def wire(a: str, b: str, net: str) -> Connection:
    (fr, fp), (tr, tp) = a.split(".", 1), b.split(".", 1)
    return Connection(from_ref=fr, from_pin=fp, to_ref=tr, to_pin=tp, net=net)


CASES = {
    "Arduino Uno drives the pump directly from D7": (
        [wire("M1.+", "U1.D7", "PUMP"), wire("M1.-", "U1.GND", "GND")],
        {"U1": "arduino_uno_r3", "M1": "pump_mini_5v"}, False),
    "ESP32 with Wi-Fi reads the soil sensor on GPIO4 (ADC2)": (
        [wire("S1.AOUT", "U1.GPIO4", "MOISTURE"), wire("S1.VCC", "U1.3V3", "VCC"), wire("S1.GND", "U1.GND", "GND")],
        {"U1": "esp32_devkit_v1", "S1": "soil_cap_v12"}, True),
}


def main() -> int:
    catalogue = load_catalogue()
    for title, (circuit, refs, wifi) in CASES.items():
        print(f"\n== {title} (wifi={wifi})")
        parts = {ref: catalogue.get(cid) for ref, cid in refs.items()}
        for check in run_checks(circuit, parts, {"wifi": wifi}):
            if check.status in ("FAIL", "WARN"):
                print(f"  {check.status:<4} {check.rule_id}: {check.message}" + (f"  → fix: {check.fix}" if check.fix else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
