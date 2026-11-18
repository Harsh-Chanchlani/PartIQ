"""
Bulk-ingest every PDF in a folder through the running API.

    python scripts/ingest_folder.py data/pdfs

Goes through the API (rather than importing the pipeline) so models are loaded
once and the embedded Qdrant database isn't opened by two processes at once.
"""

import os
import sys
from pathlib import Path

import requests

API = os.getenv("PARTIQ_API_URL", "http://localhost:8000").rstrip("/")


def main(folder: str) -> None:
    pdfs = sorted(Path(folder).glob("**/*.pdf"))
    if not pdfs:
        sys.exit(f"No PDFs found under {folder}")
    for pdf in pdfs:
        print(f"→ {pdf.name} … ", end="", flush=True)
        with open(pdf, "rb") as fh:
            response = requests.post(f"{API}/documents", files={"file": (pdf.name, fh, "application/pdf")}, timeout=1800)
        if response.ok:
            r = response.json()
            print(f"{r['pages']} pages, {r['chunks']} chunks | {r.get('component')} / {r.get('manufacturer')} / {r.get('document_type')}")
        else:
            print(f"FAILED ({response.status_code}): {response.text[:200]}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/pdfs")
