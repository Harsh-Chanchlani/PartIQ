"""
Embedding model wrapper (default: BAAI/bge-m3, 1024-dim, multilingual, 8k context).

BGE-M3 needs no query/passage instruction prefix, so the same `embed` call is
used for document chunks and for user questions.
"""

import numpy as np


def pick_device(requested: str = "auto") -> str:
    if requested != "auto":
        return requested
    import torch

    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"  # Apple Silicon (MacBook Air)
    return "cpu"


class Embedder:
    def __init__(
        self,
        model_name: str = "BAAI/bge-m3",
        device: str = "auto",
        batch_size: int = 8,
        local_files_only: bool = False,
        max_seq_length: int = 1024,
    ):
        from sentence_transformers import SentenceTransformer

        self.device = pick_device(device)
        self.batch_size = batch_size
        self.model = SentenceTransformer(model_name, device=self.device, local_files_only=local_files_only)
        # Chunks are ~1500 chars (≈400–500 tokens); capping the length keeps
        # memory use low on CPU / MPS without truncating real chunks.
        self.model.max_seq_length = max_seq_length
        self.dimension = self.model.get_sentence_embedding_dimension()

    def embed(self, texts: list[str]) -> np.ndarray:
        return self.model.encode(
            texts,
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=len(texts) > 32,
        )

    # name used by the original code
    generate_embeddings = embed
