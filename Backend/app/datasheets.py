"""
Datasheet map: component id → ordered list of PDFs in DATA_DIR/datasheets/.

The catalogue cites pages of one logical datasheet per component
(`datasheet_file`, e.g. "esp32_devkit_v1.pdf"). When that datasheet was
supplied as several PDFs, the list order is the order they were joined in,
so a cited page maps to (file, page-in-file) by counting pages through the list.
Example: ESP32 module (46 pages) + SoC → cited page 98 = SoC page 52.

A datasheet may be mapped before its component has workbook rows ("pending":
the expanded catalogue arrives PDF-first). `check_datasheet_map(..., allow_pending=True)`
accepts those ids and `pending_components` lists them. One PDF may serve several
components (e.g. one resistor-family datasheet for three values).

Check everything from the project root:
    python -m Backend.app.datasheets
"""

import json
import sys
from pathlib import Path

import pymupdf

from Backend.app.catalogue import Catalogue, load_catalogue
from Backend.app.config import get_settings


def load_datasheet_map(path: Path | None = None) -> dict[str, list[str]]:
    """Read datasheet_map.json (default: DATA_DIR/datasheet_map.json); single strings become 1-item lists."""
    path = Path(path) if path else get_settings().data_dir / "datasheet_map.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must be a JSON object of component_id -> [filenames]")
    mapping = {}
    for key, value in data.items():
        files = [value] if isinstance(value, str) else value
        if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
            raise ValueError(f"{path.name}: {key} must map to a filename or a non-empty list of filenames")
        mapping[key] = files
    return mapping


def page_count(pdf: Path) -> int:
    with pymupdf.open(pdf) as doc:
        return len(doc)


def resolve_page(files: list[str], page: int, datasheet_dir: Path) -> tuple[str, int]:
    """Map a page of the joined datasheet to (filename, 1-based page in that file)."""
    if page < 1:
        raise ValueError(f"page must be >= 1, got {page}")
    remaining = page
    for name in files:
        count = page_count(Path(datasheet_dir) / name)
        if remaining <= count:
            return name, remaining
        remaining -= count
    raise ValueError(f"page {page} is beyond the {page - remaining} pages of {files}")


def pending_components(mapping: dict[str, list[str]], catalogue: Catalogue) -> list[str]:
    """Mapped ids that have no catalogue row yet (datasheet supplied, workbook rows still to come)."""
    ids = {c.id for c in catalogue.all()}
    return sorted(cid for cid in mapping if cid not in ids)


def check_datasheet_map(mapping: dict[str, list[str]], datasheet_dir: Path, catalogue: Catalogue,
                        allow_pending: bool = False) -> list[str]:
    """Return every problem: unknown ids (unless `allow_pending`), missing PDFs, unmapped datasheets,
    cited pages out of range."""
    datasheet_dir = Path(datasheet_dir)
    problems = []
    ids = {c.id for c in catalogue.all()}
    for component_id, files in mapping.items():
        if component_id not in ids and not allow_pending:
            problems.append(f"{component_id}: not in components.json")
        missing = [f for f in files if not (datasheet_dir / f).is_file()]
        problems += [f"{component_id}: {f} not found in {datasheet_dir.name}/" for f in missing]
        if missing or component_id not in ids:
            continue
        component = catalogue.get(component_id)
        total = sum(page_count(datasheet_dir / f) for f in files)
        for field, spec in component.specs.items():
            cites_this = spec.source_file and component.datasheet_file and spec.source_file.startswith(component.datasheet_file)
            if cites_this and spec.source_page and spec.source_page > total:
                problems.append(f"{component_id}.{field}: cites page {spec.source_page} but mapped PDFs have {total} pages")
    for component in catalogue.all():
        if component.datasheet_file and component.id not in mapping:
            problems.append(f"{component.id}: has datasheet_file {component.datasheet_file} but no entry in the map")
    return problems


def main() -> int:
    settings = get_settings()
    mapping = load_datasheet_map()
    catalogue = load_catalogue()
    problems = check_datasheet_map(mapping, settings.data_dir / "datasheets", catalogue, allow_pending=True)
    pending = pending_components(mapping, catalogue)
    if pending:
        print(f"{len(pending)} mapped component(s) awaiting workbook rows: {', '.join(pending)}")
    if problems:
        print(f"{len(problems)} problem(s) in datasheet_map.json:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"datasheet_map.json OK: {len(mapping)} components, {sum(map(len, mapping.values()))} PDFs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
