"""Mode A regression: the 3 template projects match the saved generated_projects/ output.

Every artefact (sketch, README, diagram.json, bom.csv, checks.md, explanation.md) must be
byte-identical. In result.json every saved field must be identical too; only NextGen's
additive fields (mode, design, firmware_note, unsupported) may be new, and timings vary.
Regenerate the snapshot on purpose with: python scripts/generate_projects.py
"""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOTS = ROOT / "generated_projects"
NEW_FIELDS = {"mode", "design", "firmware_note", "unsupported"}


def _script():
    spec = importlib.util.spec_from_file_location("generate_projects", ROOT / "scripts" / "generate_projects.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def regenerated(tmp_path_factory):
    out = tmp_path_factory.mktemp("generated")
    script = _script()
    from Backend.app.config import Settings
    from Backend.app.llm import LLMClient

    mock = LLMClient(Settings(llm_mode="mock"))
    for project_type in script.FIXTURES:
        script.save(project_type, out, mock, live=False, cite=False)
    return out


@pytest.mark.parametrize("project_type", ["irrigation", "water_level_alarm", "motion_light"])
def test_artefacts_byte_identical(regenerated, project_type):
    saved = sorted(p.name for p in (SNAPSHOTS / project_type).iterdir())
    assert sorted(p.name for p in (regenerated / project_type).iterdir()) == saved
    for name in saved:
        if name == "result.json":
            continue
        assert (regenerated / project_type / name).read_bytes() == (SNAPSHOTS / project_type / name).read_bytes(), name


@pytest.mark.parametrize("project_type", ["irrigation", "water_level_alarm", "motion_light"])
def test_result_json_old_fields_identical(regenerated, project_type):
    saved = json.loads((SNAPSHOTS / project_type / "result.json").read_text(encoding="utf-8"))
    new = json.loads((regenerated / project_type / "result.json").read_text(encoding="utf-8"))
    for key in set(saved) - {"timings_ms"} - NEW_FIELDS:
        assert new[key] == saved[key], key
    assert set(new) - set(saved) <= NEW_FIELDS
    assert new["mode"] == "template" and new["design"]["template_id"] == project_type
    assert new["firmware_note"] is None and new["unsupported"] == []
