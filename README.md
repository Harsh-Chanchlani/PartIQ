# PartIQ — Intelligent Parts Selection and Qualification Platform

PartIQ helps electronics engineers select, evaluate and qualify components.
**This repository currently contains the MVP: a grounded datasheet assistant (RAG).**
Upload datasheets / manuals / papers, ask technical questions, get answers that
cite the exact PDF and page — and that say so when the documents don't contain
the answer.

```
PDF ─► pymupdf4llm (tables→Markdown) ─► section-aware chunks ─► BGE-M3 ─► Qdrant
                      │
                      └─► LLM reads first pages ─► component / manufacturer / part numbers / revision

Question ─► (LLM rewrites follow-ups) ─► BGE-M3 ─► Qdrant top-20 ─► bge-reranker top-6
         ─► LLM (JSON: answer + [S#] citations + status answered|partial|insufficient)
```

## Layout

| Path | What it does |
|---|---|
| `Backend/config.py` | All settings, overridable via `.env` |
| `Backend/Ingestion/` | `pdf_extractor` (Markdown + tables), `chunker` (section/table aware), `embedder` (BGE-M3), `metadata` (LLM-extracted doc metadata), `pipeline` (end-to-end ingest) |
| `Backend/retrieval/` | `vector_store` (Qdrant server or embedded), `reranker` (cross-encoder) |
| `Backend/generation/` | `llm_client` (any OpenAI-compatible server), `prompts`, `rag` (retrieve → rerank → answer → cite) |
| `Backend/api/main.py` | FastAPI: `/documents` upload/list/delete/pdf, `/ask`, `/health` |
| `Frontend/app.py` | Streamlit chat UI with document filter and clickable page citations |
| `Testing/` | `pytest` suite (fake models, runs in seconds) + `eval/` retrieval & grounding evaluation |
| `scripts/` | bulk ingest, real-model smoke test, HPC vLLM Slurm job |

## Quick start (laptop)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env

# 1. LLM — install Ollama (https://ollama.com), then:
ollama pull qwen3:8b            # ~5 GB; fine on a 16 GB MacBook Air

# 2. API (first run downloads BGE-M3 ≈2.3 GB and the reranker ≈2.3 GB)
uvicorn Backend.api.main:app --port 8000

# 3. UI (second terminal)
streamlit run Frontend/app.py
```

No Docker needed: Qdrant runs embedded under `data/qdrant`. To use a Qdrant
server instead, `docker run -p 6333:6333 qdrant/qdrant` and set `QDRANT_URL=http://localhost:6333`.
Only one process can open embedded Qdrant — stop the API before running the
smoke test or eval script, or use the server.

Bulk-load a folder of PDFs (API must be running): `python scripts/ingest_folder.py data/pdfs`

## Using the DAU HPC for the LLM

Keep the app on the laptop; run only the model on a GPU node.

1. Confirm with HPC admins that an interactive/long-running inference job is permitted.
2. Edit the partition/account lines in `scripts/hpc/serve_vllm.slurm`, then `sbatch` it.
3. Tunnel: `ssh -N -L 8001:<node>:8001 <user>@<login-host>`
4. `.env`: `LLM_BASE_URL=http://localhost:8001/v1`, `LLM_MODEL=<model in the job>`

Nothing else changes — the RAG code only sees an OpenAI-compatible endpoint.

## Tests and evaluation

```bash
pytest Testing -q                                                  # plumbing, no models needed
python scripts/smoke_test_real_models.py some.pdf "question"       # real models end to end
python Testing/eval/run_eval.py Testing/eval/questions.json        # metrics on your question set
```

Fill `Testing/eval/questions.json` with 25–40 questions over your PDFs (with the
page that holds each answer) plus ~10 that the documents **cannot** answer.
The script reports retrieval hit@1/hit@k with and without reranking, citation
correctness and abstention accuracy — the numbers to put in the report/viva.

## Design choices (and why)

* **Model-driven, not rule-driven.** Document metadata comes from the LLM rather
  than per-vendor parsing; relevance comes from a cross-encoder reranker rather
  than hand-tuned score thresholds; "not enough evidence" is reported by the
  model as a structured `status` and then *measured* by the eval script.
  The only hand-written logic is structural (page boundaries, Markdown tables).
* **Tables survive extraction.** Datasheet specs live in tables; plain text
  extraction loses column headers. Large tables are split by rows with the
  header repeated.
* **Swappable parts.** Embedder, reranker, vector store and LLM are each behind a
  small interface (`Backend/services.py`), configured from `.env`.

## Known limitations / next steps

* Exact part-number matching (hybrid dense + sparse/BM25 search).
* Scanned PDFs need `PDF_USE_OCR=true` (slow, less accurate).
* Numeric specs are answered from text; typed spec tables (PostgreSQL) come with
  the component catalogue — needed for filtering/comparison and compatibility checks.
* Table-of-contents pages are indexed; the reranker usually pushes them down.

## References

1. T. Syrus, M. G. Pecht, D. Humphrey, "Part Assessment Guidelines and Criteria for Parts Selection and Management," *IEEE Trans. Electron. Packag. Manuf.*, 24(4), 2001.
2. T. Syrus, M. G. Pecht, R. Uppalapati, "Manufacturer Assessment Procedure and Criteria for Parts Selection and Management," *IEEE Trans. Electron. Packag. Manuf.*, 24(4), 2001.
