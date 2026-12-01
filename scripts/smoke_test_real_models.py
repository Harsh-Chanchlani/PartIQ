"""
Smoke test with the REAL models (BGE-M3, reranker, your LLM server).

    python scripts/smoke_test_real_models.py path/to/datasheet.pdf "What is the supply voltage range?"

Run it after changing models / prompts, or on the HPC node, to confirm the whole
chain works outside the unit tests (which use fakes). Stop the API first if you
use embedded Qdrant (only one process can open it).
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from Backend import services  # noqa: E402
from Backend.generation.rag import answer  # noqa: E402
from Backend.Ingestion.pipeline import ingest_pdf  # noqa: E402

pdf = sys.argv[1] if len(sys.argv) > 1 else "data/pdfs/ESP32_Datasheet.pdf"
question = sys.argv[2] if len(sys.argv) > 2 else "What is the recommended operating supply voltage range?"

print(f"LLM reachable: {services.get('llm').ping()}")

t = time.time()
record = ingest_pdf(pdf)
print(f"\n[ingest] {time.time() - t:.1f}s\n{json.dumps(record, indent=2)}")

t = time.time()
result = answer(question, document_ids=[record["document_id"]])
print(f"\n[answer] {time.time() - t:.1f}s  status={result['status']}  cited={result['cited']}\n")
print(result["answer"])
print("\nSources:")
for s in result["sources"]:
    mark = "*" if s["cited"] else " "
    print(f" {mark} [{s['id']}] p.{s['page']:<4} {str(s.get('section'))[:50]:<50} rerank={s.get('rerank_score')}")
