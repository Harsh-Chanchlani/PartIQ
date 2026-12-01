"""
Central configuration. Every value can be overridden with an environment
variable or a `.env` file in the project root (see `.env.example`).

Keeping all knobs here means switching from a laptop setup (Ollama on the Mac)
to the HPC setup (vLLM on a GPU node) is a `.env` change, not a code change.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _resolve_llm_provider() -> str:
    return os.getenv("LLM_PROVIDER", "vllm").strip().lower() or "vllm"


def _resolve_llm_base_url() -> str:
    if _resolve_llm_provider() == "vllm":
        return os.getenv("VLLM_BASE_URL") or os.getenv("LLM_BASE_URL") or "http://127.0.0.1:8000/v1"
    return os.getenv("LLM_BASE_URL", "http://localhost:11434/v1")


def _resolve_llm_model() -> str:
    if _resolve_llm_provider() == "vllm":
        return os.getenv("VLLM_MODEL") or os.getenv("LLM_MODEL") or "Qwen3-32B"
    return os.getenv("LLM_MODEL", "qwen3:8b")


def _resolve_llm_api_key() -> str:
    if _resolve_llm_provider() == "vllm":
        return os.getenv("VLLM_API_KEY") or os.getenv("LLM_API_KEY") or ""
    return os.getenv("LLM_API_KEY", "not-needed")


def _resolve_llm_temperature() -> float:
    if _resolve_llm_provider() == "vllm":
        return float(os.getenv("VLLM_TEMPERATURE") or os.getenv("LLM_TEMPERATURE") or "0.2")
    return float(os.getenv("LLM_TEMPERATURE", "0.0"))


def _resolve_llm_max_tokens() -> int:
    if _resolve_llm_provider() == "vllm":
        return int(os.getenv("VLLM_MAX_TOKENS") or os.getenv("LLM_MAX_TOKENS") or "512")
    return int(os.getenv("LLM_MAX_TOKENS", "1200"))


def _resolve_llm_timeout() -> float:
    if _resolve_llm_provider() == "vllm":
        if os.getenv("VLLM_TIMEOUT_MS"):
            return float(os.getenv("VLLM_TIMEOUT_MS")) / 1000.0
        return float(os.getenv("LLM_TIMEOUT", "300"))
    return float(os.getenv("LLM_TIMEOUT", "180"))


def _resolve_llm_max_context_tokens() -> int:
    if _resolve_llm_provider() == "vllm":
        return int(os.getenv("VLLM_MAX_CONTEXT_TOKENS") or os.getenv("LLM_MAX_CONTEXT_TOKENS") or "4096")
    return int(os.getenv("LLM_MAX_CONTEXT_TOKENS", "8192"))


def _resolve_llm_disable_thinking() -> bool:
    if _resolve_llm_provider() == "vllm":
        return _bool("VLLM_DISABLE_THINKING", True)
    return _bool("LLM_DISABLE_THINKING", False)


@dataclass(frozen=True)
class Settings:
    # ── Storage ──────────────────────────────────────────────────────────────
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("PARTIQ_DATA_DIR", PROJECT_ROOT / "data")))

    # Qdrant: set QDRANT_URL to use a server (Docker), otherwise an embedded
    # on-disk database is used at QDRANT_PATH (no Docker needed).
    qdrant_url: str | None = os.getenv("QDRANT_URL") or None
    qdrant_path: str = os.getenv("QDRANT_PATH", str(PROJECT_ROOT / "data" / "qdrant"))
    collection: str = os.getenv("QDRANT_COLLECTION", "component_documents")

    # ── Embeddings ───────────────────────────────────────────────────────────
    embed_model: str = os.getenv("EMBED_MODEL", "BAAI/bge-m3")
    embed_device: str = os.getenv("EMBED_DEVICE", "auto")  # auto | cpu | cuda | mps
    embed_batch_size: int = int(os.getenv("EMBED_BATCH_SIZE", "8"))
    hf_offline: bool = _bool("HF_LOCAL_FILES_ONLY", False)

    # ── Reranker (optional but strongly recommended) ────────────────────────
    use_reranker: bool = _bool("USE_RERANKER", True)
    rerank_model: str = os.getenv("RERANK_MODEL", "BAAI/bge-reranker-v2-m3")

    # ── Retrieval ────────────────────────────────────────────────────────────
    top_k_retrieve: int = int(os.getenv("TOP_K_RETRIEVE", "20"))  # candidates from Qdrant
    top_k_context: int = int(os.getenv("TOP_K_CONTEXT", "6"))  # passages given to the LLM

    # ── Chunking ─────────────────────────────────────────────────────────────
    chunk_max_chars: int = int(os.getenv("CHUNK_MAX_CHARS", "1500"))
    chunk_overlap_chars: int = int(os.getenv("CHUNK_OVERLAP_CHARS", "200"))
    use_ocr: bool = _bool("PDF_USE_OCR", False)

    # ── LLM (centralized provider: vllm on HPC via SSH tunnel, or ollama) ───
    llm_provider: str = field(default_factory=_resolve_llm_provider)
    llm_base_url: str = field(default_factory=_resolve_llm_base_url)
    llm_model: str = field(default_factory=_resolve_llm_model)
    llm_api_key: str = field(default_factory=_resolve_llm_api_key)
    llm_temperature: float = field(default_factory=_resolve_llm_temperature)
    llm_max_tokens: int = field(default_factory=_resolve_llm_max_tokens)
    llm_timeout: float = field(default_factory=_resolve_llm_timeout)
    llm_max_context_tokens: int = field(default_factory=_resolve_llm_max_context_tokens)
    llm_disable_thinking: bool = field(default_factory=_resolve_llm_disable_thinking)

    # Let the LLM read the first pages of each upload and fill in component,
    # manufacturer, part numbers, document type and revision automatically.
    llm_metadata_extraction: bool = _bool("LLM_METADATA_EXTRACTION", True)

    # ── API (used by the Streamlit frontend) ─────────────────────────────────
    api_url: str = os.getenv("PARTIQ_API_URL", "http://localhost:8000")

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def registry_path(self) -> Path:
        return self.data_dir / "documents.json"


settings = Settings()
