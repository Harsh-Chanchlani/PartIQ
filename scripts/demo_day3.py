"""
Day 3 demo: requirements fixture → part selection → pin assignment → circuit.

    python scripts/demo_day3.py                  # all three project fixtures, no citations
    python scripts/demo_day3.py --citations      # also query Qdrant (loads BGE-M3, slower)
    python scripts/demo_day3.py irrigation       # one fixture
    python scripts/demo_day3.py irrigation --firmware            # also write the sketch
    python scripts/demo_day3.py --firmware out/fw                # ... into another folder

--firmware writes <dir>/<project>/<project>.ino + README.md (default dir:
generated_firmware/). Open the .ino in the Arduino IDE; the folder name
matches the sketch name as the IDE requires.

Always uses the mock LLM fixtures, whatever LLM_MODE says in .env.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend.app.catalogue import load_catalogue  # noqa: E402
from Backend.app.circuit import build_circuit, pin_needs, unknown_pins  # noqa: E402
from Backend.app.config import Settings  # noqa: E402
from Backend.app.firmware import BOARDS, board_key, compile_check, render_firmware  # noqa: E402
from Backend.app.llm import LLMClient  # noqa: E402
from Backend.app.pins import assign_pins  # noqa: E402
from Backend.app.projects import load_template  # noqa: E402
from Backend.app.requirements import extract_requirements  # noqa: E402
from Backend.app.selector import budget_note, select_parts  # noqa: E402

FIXTURES = {
    "irrigation": "requirements_irrigation",
    "water_level_alarm": "requirements_water_level",
    "motion_light": "requirements_motion_light",
}


def table(headers: list[str], rows: list[list]) -> str:
    rows = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    line = lambda cells: "  ".join(c.ljust(w) for c, w in zip(cells, widths))  # noqa: E731
    return "\n".join([line(headers), line(["-" * w for w in widths]), *map(line, rows)])


def write_firmware(project_type: str, template, pin_map: dict, wifi: bool, controller_id: str, out_dir: Path) -> None:
    """Render the sketch for this project and save it as an Arduino IDE sketch folder."""
    files = render_firmware(template.firmware_template, pin_map, template.firmware_params, wifi, controller_id)
    folder = out_dir / project_type
    folder.mkdir(parents=True, exist_ok=True)
    sketch = folder / f"{project_type}.ino"
    sketch.write_text(files["sketch.ino"], encoding="utf-8")
    (folder / "README.md").write_text(files["README.md"], encoding="utf-8")
    check = compile_check({f"{project_type}.ino": files["sketch.ino"]}, BOARDS[board_key(controller_id)]["fqbn"])
    compiled = {True: "compiled OK", False: "COMPILE FAILED", None: "not compiled"}[check["compiled"]]
    print(f"\nFIRMWARE  {sketch}  ({compiled}: {check['log'].splitlines()[0] if check['log'] else ''})")


def run(project_type: str, cite: bool, firmware_dir: Path | None = None) -> None:
    catalogue = load_catalogue()
    llm = LLMClient(Settings(llm_mode="mock"))
    req = extract_requirements("demo", [], llm=llm, fixture=FIXTURES[project_type])
    template = load_template(req.project_type)
    print(f"\n{'=' * 78}\n{template.name}  |  controller={req.controller}  wifi={req.wifi}  "
          f"power={req.power}  budget={req.budget_inr}\n{'=' * 78}")

    parts = select_parts(req, template, catalogue, cite=cite)
    print("\nPARTS")
    print(table(["Ref", "Role", "Component", "Alternatives", "Cites", "Warnings"],
                [[p.ref, p.role, p.component_id, ", ".join(p.alternatives) or "-",
                  len(p.citations), "; ".join(w for w in p.warnings if w != "price not in catalogue") or "-"]
                 for p in parts]))
    for p in parts:
        print(f"  {p.ref}: {p.reason}")
        for c in p.citations[:1]:
            print(f"      ↳ {c.file} p.{c.page}: {c.text_snippet[:90]}")

    controller = catalogue.get(parts[0].component_id)
    pin_map = assign_pins(controller, pin_needs(template, parts, controller), req.wifi)
    print("\nPINS  " + ", ".join(f"{net} → {pin}" for net, pin in pin_map.items()))

    wiring = build_circuit(template, parts, pin_map, catalogue)
    print("\nWIRING")
    print(table(["From", "To", "Net"], [[f"{c.from_ref}.{c.from_pin}", f"{c.to_ref}.{c.to_pin}", c.net] for c in wiring]))

    problems = unknown_pins(wiring, parts, catalogue)
    note = budget_note(req, parts, catalogue)
    print(f"\nCATALOGUE GAPS ({len(problems)} pins not in components.json — see Docs/CATALOGUE_TODO.md)")
    for problem in problems:
        print(f"  - {problem}")
    if note:
        print(f"\nBUDGET: {note}")
    if firmware_dir is not None:
        write_firmware(project_type, template, pin_map, req.wifi, controller.id, firmware_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", nargs="*", help=f"any of {', '.join(FIXTURES)} (default: all)")
    parser.add_argument("--citations", action="store_true", help="query Qdrant for datasheet citations")
    parser.add_argument("--firmware", nargs="?", const="generated_firmware", metavar="DIR",
                        help="write each project's sketch to DIR/<project>/ (default: generated_firmware)")
    args = parser.parse_args()
    unknown = [p for p in args.project if p not in FIXTURES]
    if unknown:
        parser.error(f"unknown project type(s) {unknown}; choose from {list(FIXTURES)}")
    firmware_dir = Path(args.firmware) if args.firmware else None
    for project_type in args.project or FIXTURES:
        run(project_type, args.citations, firmware_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
