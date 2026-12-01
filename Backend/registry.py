"""
Small JSON registry of ingested documents (id, filename, extracted metadata,
page / chunk counts). Qdrant holds the chunks; this file answers "what's in the
knowledge base?" cheaply. It will move to PostgreSQL with the component catalogue.
"""

import json
import threading
from pathlib import Path


class DocumentRegistry:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def all(self) -> list[dict]:
        return sorted(self._load().values(), key=lambda d: d.get("ingested_at", ""))

    def get(self, document_id: str) -> dict | None:
        return self._load().get(document_id)

    def put(self, record: dict) -> None:
        with self._lock:
            data = self._load()
            data[record["document_id"]] = record
            self._save(data)

    def remove(self, document_id: str) -> dict | None:
        with self._lock:
            data = self._load()
            record = data.pop(document_id, None)
            self._save(data)
            return record
