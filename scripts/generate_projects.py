"""
Run the full pipeline for the three requirement fixtures and save each project.

    python scripts/generate_projects.py                  # mock LLM, no citations
    python scripts/generate_projects.py --citations      # also query Qdrant (loads BGE-M3)
    python scripts/generate_projects.py --live           # explanation from the real LLM (LLM_* in .env)

Writes generated_projects/<type>/:
    <type>.ino  README.md  diagram.json  bom.csv  checks.md  explanation.md  result.json

For Wokwi: open https://wokwi.com, start a new ESP32 (or Uno) project, paste
diagram.json into the diagram.json tab and <type>.ino into the sketch tab.
"""

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend.app.bom import export_csv  # noqa: E402
from Backend.app.config import Settings  # noqa: E402
from Backend.app.llm import LLMClient  # noqa: E402
from Backend.app.pipeline import generate  # noqa: E402
from Backend.app.requirements import extract_requirements  # noqa: E402

FIXTURES = {
    "irrigation": "requirements_irrigation",
    "water_level_alarm": "requirements_water_level",
    "motion_light": "requirements_motion_light",
}
ICON = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌", "UNKNOWN": "❔"}


def checks_markdown(result) -> str:
    lines = ["| Status | Rule | Parts | Message | Fix |", "|---|---|---|---|---|"]
    for c in result.checks:
        lines.append(f"| {ICON[c.status]} {c.status} | {c.rule_id} | {', '.join(c.components)} | "
                     f"{c.message.replace('|', '/')} | {c.fix or ''} |")
    return "\n".join(lines) + "\n"


def save(project_type: str, out_dir: Path, mock_llm: LLMClient, live: bool, cite: bool) -> None:
    req = extract_requirements("demo", [], llm=mock_llm, fixture=FIXTURES[project_type])
    result = generate(req, llm=None if live else mock_llm, cite=cite)
    folder = out_dir / project_type
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{project_type}.ino").write_text(result.firmware["sketch.ino"], encoding="utf-8")
    (folder / "README.md").write_text(result.firmware["README.md"], encoding="utf-8")
    (folder / "diagram.json").write_text(json.dumps(result.wokwi_diagram, indent=2) + "\n", encoding="utf-8")
    (folder / "bom.csv").write_text(export_csv(result.bom, result.bom_total_inr, result.bom_partial), encoding="utf-8")
    (folder / "checks.md").write_text(checks_markdown(result), encoding="utf-8")
    notes = "\n".join(f"- {n}" for n in result.simulation_notes)
    (folder / "explanation.md").write_text(f"{result.explanation}\n\n## Simulation notes\n\n{notes}\n", encoding="utf-8")
    (folder / "result.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")

    counts = {s: sum(c.status == s for c in result.checks) for s in ICON}
    print(f"{project_type:<18} → {folder}/  pins={result.pin_map}  checks={counts}  "
          f"bom={'partial' if result.bom_partial else result.bom_total_inr}  {result.timings_ms['total']:.0f} ms")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="generated_projects", help="output folder (default: generated_projects)")
    parser.add_argument("--citations", action="store_true", help="query Qdrant for datasheet citations")
    parser.add_argument("--live", action="store_true", help="use the real LLM for the explanation")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    mock = LLMClient(Settings(llm_mode="mock"))
    for project_type in FIXTURES:
        save(project_type, Path(args.out), mock, args.live, args.citations)
    return 0


if __name__ == "__main__":
    sys.exit(main())
