"""
Test fixtures. Unit tests use light fakes for the embedder and the LLM so they
run in seconds without downloading BGE-M3 or starting a model server. The real
models are exercised by `scripts/smoke_test_real_models.py` and the eval script.
"""

import hashlib
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class FakeEmbedder:
    """Deterministic hashed bag-of-words vectors — enough to test plumbing."""

    dimension = 256

    def embed(self, texts):
        out = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in re.findall(r"[a-z0-9]+", text.lower()):
                out[row, int(hashlib.md5(token.encode()).hexdigest(), 16) % self.dimension] += 1
        norms = np.linalg.norm(out, axis=1, keepdims=True)
        return out / np.where(norms == 0, 1, norms)


class FakeLLM:
    """Answers with a citation of S1 and records every prompt it receives."""

    def __init__(self):
        self.calls = []

    def chat(self, messages, json_mode=False, max_tokens=None):
        self.calls.append(messages)
        return "rewritten standalone query"

    def chat_json(self, messages, max_tokens=None):
        self.calls.append(messages)
        system = messages[0]["content"]
        if "catalogue metadata" in system:
            return {"title": "ACME-REG1117", "document_type": "datasheet", "manufacturer": "Acme Semiconductor",
                    "component": "ACME-REG1117", "part_numbers": ["ACME-REG1117-3.3"], "revision": "2.1"}
        return {"answer": "The input voltage range is 4.75 V to 15 V [S1].", "status": "answered", "missing": ""}

    def ping(self):
        return True


def make_sample_pdf(path: Path) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table

    s = getSampleStyleSheet()
    rows = [["Parameter", "Min", "Typ", "Max", "Unit"], ["Input voltage VIN", "4.75", "", "15", "V"],
            ["Output current IOUT", "0", "", "1", "A"], ["Junction temperature TJ", "-40", "", "125", "°C"]]
    story = [
        Paragraph("ACME-REG1117 Low Dropout Voltage Regulator", s["Title"]),
        Paragraph("Manufacturer: Acme Semiconductor Inc. Datasheet Rev 2.1", s["Normal"]),
        Paragraph("The ACME-REG1117 is a 1 A low-dropout linear regulator with a fixed 3.3 V output.", s["Normal"]),
        PageBreak(),
        Paragraph("5 Recommended Operating Conditions", s["Heading2"]),
        Table(rows),
        Spacer(1, 20),
        Paragraph("6 Absolute Maximum Ratings", s["Heading2"]),
        Paragraph("Input voltage must not exceed 20 V. Storage temperature range is -65 °C to 150 °C.", s["Normal"]),
        PageBreak(),
        Paragraph("7 Thermal Information", s["Heading2"]),
        Paragraph("Thermal resistance junction-to-ambient for the SOT-223 package is 61.6 °C/W.", s["Normal"]),
    ]
    SimpleDocTemplate(str(path), pagesize=A4).build(story)
    return path


@pytest.fixture
def sample_pdf(tmp_path):
    return make_sample_pdf(tmp_path / "ACME-REG1117.pdf")


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    """Isolated data dir + in-memory Qdrant + fake models."""
    from qdrant_client import QdrantClient

    from Backend import services
    from Backend.config import settings
    from Backend.registry import DocumentRegistry
    from Backend.retrieval.vector_store import VectorStore

    original_data_dir = settings.data_dir
    object.__setattr__(settings, "data_dir", tmp_path / "data")
    llm = FakeLLM()
    services.override(
        embedder=FakeEmbedder(),
        reranker=None,
        llm=llm,
        store=VectorStore("test_chunks", client=QdrantClient(":memory:")),
        registry=DocumentRegistry(tmp_path / "data" / "documents.json"),
    )
    yield {"llm": llm, "settings": settings}
    services.reset_overrides()
    object.__setattr__(settings, "data_dir", original_data_dir)
