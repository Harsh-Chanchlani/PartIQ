"""
Run Mode B (dynamic generation) for the plant-monitor example and save the result.

    python scripts/generate_dynamic.py            # mock LLM (decompose + explain fixtures)
    python scripts/generate_dynamic.py --live     # real LLM for the explanation (LLM_* in .env)

Writes generated_projects/plant_monitor_dynamic/:
    README.md  design.json  result.json  wiring.md  checks.md  bom.csv  explanation.md

The shipped catalogue has no capability/interface data yet, so this uses the TEST
fixture catalogue (Backend/tests/modeb_catalogue.py). Its test parts are made up;
re-run after the workbook gains those columns to see real parts.
"""

import argparse
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from Backend.app.bom import export_csv  # noqa: E402
from Backend.app.config import Settings  # noqa: E402
from Backend.app.design.decompose import design_from_chat  # noqa: E402
from Backend.app.llm import LLMClient  # noqa: E402
from Backend.tests.modeb_catalogue import modeb_catalogue  # noqa: E402
from scripts.generate_projects import checks_markdown  # noqa: E402

REQUEST = ("I want to monitor my plant: soil moisture, air temperature and humidity, and light level, "
           "and see the readings over Wi-Fi.")
FOLDER = "plant_monitor_dynamic"


def wiring_markdown(result) -> str:
    lines = ["| From | To | Net | Status |", "|---|---|---|---|"]
    for w in result.wiring:
        status = f"UNRESOLVED: {w.reason}" if w.unresolved else "ok"
        lines.append(f"| {w.from_ref}.{w.from_pin} | {w.to_ref}.{w.to_pin} | {w.net} | {status} |")
    return "\n".join(lines) + "\n"


def readme(result) -> str:
    design = result.design
    parts = "\n".join(f"- {p.ref} `{p.component_id}`: {p.role.replace('_', ' ')}" for p in result.parts)
    unsupported = ", ".join(result.unsupported) or "none"
    return f"""# {design.project_name} (Mode B, dynamic)

> **Generated from the TEST fixture catalogue** (`Backend/tests/fixtures/modeb_overlay.json`).
> The real workbook has no capability or interface columns yet. Parts named "Test …" are made-up test data,
> and the I2C pin specs added to the ESP32 are unverified. Do not build from this.

Request: "{REQUEST}"

- Mode: `{result.mode}`. Design status: **{design.status.value}**
- Pins: {", ".join(f"{net} → {pin}" for net, pin in result.pin_map.items())}
- Unsupported requests: {unsupported}
- {result.firmware_note} {result.simulation_notes[0] if result.simulation_notes else ""}

## Parts

{parts}

Files: `design.json` (the design IR), `result.json` (the full API response), `wiring.md`, `checks.md`, `bom.csv`, `explanation.md`.
Regenerate: `python scripts/generate_dynamic.py`.
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="generated_projects")
    parser.add_argument("--live", action="store_true", help="use the real LLM for decomposition and explanation")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    llm = None if args.live else LLMClient(Settings(llm_mode="mock"))
    _, result = design_from_chat(REQUEST, llm=llm, catalogue=modeb_catalogue(), cite=False)
    folder = Path(args.out) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "README.md").write_text(readme(result), encoding="utf-8")
    (folder / "design.json").write_text(result.design.model_dump_json(indent=2) + "\n", encoding="utf-8")
    (folder / "result.json").write_text(json.dumps(result.model_dump(mode="json", exclude={"timings_ms"}), indent=2,
                                                   ensure_ascii=False) + "\n", encoding="utf-8")
    (folder / "wiring.md").write_text(wiring_markdown(result), encoding="utf-8")
    (folder / "checks.md").write_text(checks_markdown(result), encoding="utf-8")
    (folder / "bom.csv").write_text(export_csv(result.bom, result.bom_total_inr, result.bom_partial), encoding="utf-8")
    (folder / "explanation.md").write_text(result.explanation + "\n", encoding="utf-8")
    counts = {s: sum(c.status == s for c in result.checks) for s in ("PASS", "WARN", "FAIL", "UNKNOWN")}
    print(f"{FOLDER} → {folder}/  status={result.design.status.value}  pins={result.pin_map}  checks={counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
