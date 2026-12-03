"""
Ingest every PDF in Backend/data/datasheets/ into Qdrant, tagged with its component_id.

    python scripts/ingest_datasheets.py

Uses QDRANT_URL / QDRANT_PATH, QDRANT_COLLECTION and EMBED_* from .env.
Already-ingested files (same SHA-256) are skipped, so re-running is safe.
With embedded Qdrant (QDRANT_PATH), stop any API that has the database open first.
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend.app.catalogue import load_catalogue  # noqa: E402
from Backend.app.citations import get_embedder, get_qdrant_client  # noqa: E402
from Backend.app.config import get_settings  # noqa: E402
from Backend.app.datasheets import load_datasheet_map  # noqa: E402
from Backend.app.ingest import ingest_datasheets  # noqa: E402


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    report = ingest_datasheets(
        settings.data_dir / "datasheets",
        load_datasheet_map(),
        load_catalogue(),
        get_qdrant_client(),
        get_embedder(),
        settings.qdrant_collection,
    )
    for row in report:
        print(f"{row['status']:<32} {row['chunks']:>4} chunks  {row['component_id'] or '-':<16} {row['file']}")
    get_qdrant_client().close()
    return 1 if any(r["status"].startswith("error") for r in report) else 0


if __name__ == "__main__":
    sys.exit(main())
