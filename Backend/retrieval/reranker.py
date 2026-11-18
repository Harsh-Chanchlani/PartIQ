"""
Cross-encoder reranker (default: BAAI/bge-reranker-v2-m3).

Vector search compares a question and a chunk *independently*; a cross-encoder
reads them *together*, which is much better at telling "Input voltage: 4.75 V
to 15 V" apart from a paragraph that merely mentions voltage. We pull ~20
candidates from Qdrant and let the reranker choose the best ~6 for the LLM,
rather than hand-tuning similarity thresholds.
"""


class Reranker:
    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3", device: str = "auto", local_files_only: bool = False):
        from sentence_transformers import CrossEncoder

        from Backend.Ingestion.embedder import pick_device

        self.model = CrossEncoder(model_name, device=pick_device(device), max_length=1024, local_files_only=local_files_only)

    def rerank(self, query: str, passages: list[dict], top_k: int, text_key: str = "embed_text") -> list[dict]:
        if not passages:
            return []
        scores = self.model.predict([(query, p.get(text_key) or p["text"]) for p in passages], show_progress_bar=False)
        ranked = sorted(zip(passages, scores), key=lambda pair: float(pair[1]), reverse=True)
        return [{**p, "rerank_score": float(s)} for p, s in ranked[:top_k]]
