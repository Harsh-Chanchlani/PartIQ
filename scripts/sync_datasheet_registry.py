"""
Sync the datasheet registry (SQLite table `datasheets`) with data/datasheet_map.json and the uploads.

    python scripts/sync_datasheet_registry.py

Registers every curated PDF (one file may serve several components), mirrors the uploads, removes curated rows
no longer in the map, and refreshes chunk counts from Qdrant (counted by file hash; skipped if Qdrant is down).
The API does the same in the background at start-up.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from Backend.app.uploads.registry import get_registry

    registry = get_registry()
    summary = registry.sync_curated()
    rows, total = registry.list(page_size=500)
    for r in rows:
        print(f"{r.source:<9} {r.status:<12} {str(r.page_count or '-'):>4} p  {str(r.chunk_count if r.chunk_count is not None else '-'):>5} chunks  "
              f"{', '.join(r.component_ids):<40} {r.file_name}")
    print(f"\n{total} datasheets: {summary['registered']} curated registered, {summary['missing']} mapped but "
          f"missing on disk, {summary['uploads']} uploads.")
    return 1 if summary["missing"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
