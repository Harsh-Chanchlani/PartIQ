"""
Qdrant wrapper.

Changes from the first version:
  * No connection at import time; the client is created when a store is built.
  * Works with a Qdrant server (QDRANT_URL) *or* embedded on-disk mode
    (QDRANT_PATH) so nobody on the team needs Docker just to run the app.
  * Uses `query_points` — `client.search` was removed in recent qdrant-client
    releases.
  * Can delete a document's chunks and filter searches to chosen documents.
"""

import warnings
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import QdrantClient, models


class VectorStore:
    def __init__(self, collection: str, url: str | None = None, path: str | None = None, client: QdrantClient | None = None):
        if client is not None:
            self.client = client
        elif url:
            self.client = QdrantClient(url=url, timeout=30)
            # Verify the server is actually reachable before any work starts.
            # get_collections() is a cheap, side-effect-free call.
            try:
                self.client.get_collections()
            except Exception as exc:
                raise RuntimeError(
                    f"\n\nCannot reach Qdrant at {url}.\n"
                    "Start it with: docker run -p 6333:6333 qdrant/qdrant\n"
                    f"Original error: {exc}"
                ) from exc
        else:
            self.client = QdrantClient(path=path)  # embedded, always available
        self.collection = collection

    # ── setup ────────────────────────────────────────────────────────────────
    def ensure_collection(self, vector_size: int) -> None:
        if self.client.collection_exists(self.collection):
            existing = self.client.get_collection(self.collection).config.params.vectors.size
            if existing != vector_size:
                raise ValueError(
                    f"Collection '{self.collection}' has {existing}-dim vectors but the embedder "
                    f"produces {vector_size}. Use a new QDRANT_COLLECTION name after changing models."
                )
            return
        self.client.create_collection(
            collection_name=self.collection,
            vectors_config=models.VectorParams(size=vector_size, distance=models.Distance.COSINE),
        )
        with warnings.catch_warnings():  # index is a no-op (and warns) in embedded mode
            warnings.simplefilter("ignore")
            self.client.create_payload_index(self.collection, "document_id", models.PayloadSchemaType.KEYWORD)

    # ── write ────────────────────────────────────────────────────────────────
    def upsert_chunks(self, document_id: str, chunks: list[dict], embeddings, batch_size: int = 128) -> int:
        points = [
            models.PointStruct(
                id=str(uuid5(NAMESPACE_URL, f"{document_id}:{index}")),
                vector=embeddings[index].tolist(),
                payload={**chunk, "document_id": document_id, "chunk_index": index},
            )
            for index, chunk in enumerate(chunks)
        ]
        for start in range(0, len(points), batch_size):
            self.client.upsert(self.collection, points=points[start:start + batch_size])
        return len(points)

    def delete_document(self, document_id: str) -> None:
        if not self.client.collection_exists(self.collection):
            return
        self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=_document_filter([document_id])),
        )

    # ── read ─────────────────────────────────────────────────────────────────
    def search(self, query_vector, limit: int, document_ids: list[str] | None = None) -> list[dict]:
        if not self.client.collection_exists(self.collection):
            return []
        response = self.client.query_points(
            collection_name=self.collection,
            query=list(map(float, query_vector)),
            limit=limit,
            query_filter=_document_filter(document_ids) if document_ids else None,
            with_payload=True,
        )
        return [{**point.payload, "score": float(point.score), "point_id": str(point.id)} for point in response.points]

    def count(self, document_id: str | None = None) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        flt = _document_filter([document_id]) if document_id else None
        return self.client.count(self.collection, count_filter=flt, exact=True).count

    # ── lifecycle ─────────────────────────────────────────────────────────────
    def close(self) -> None:
        """Explicitly close the Qdrant connection. Call this before process exit
        to avoid the 'sys.meta_path is None' ImportError during GC cleanup."""
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _document_filter(document_ids: list[str]) -> models.Filter:
    return models.Filter(must=[models.FieldCondition(key="document_id", match=models.MatchAny(any=document_ids))])
