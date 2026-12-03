# PartIQ — Intelligent Parts Selection and Qualification Platform

PartIQ helps electronics engineers select, evaluate and qualify components.
**This repository currently contains the MVP: a grounded datasheet assistant (RAG).**
Upload datasheets / manuals / papers, ask technical questions, get answers that
cite the exact PDF and page — and that say so when the documents don't contain
the answer.

```
PDF ─► pymupdf4llm (tables→Markdown) ─► section-aware chunks ─► BGE-M3 ─► Qdrant (local MacBook)
                      │
                      └─► HPC Qwen3-32B (vLLM) reads first pages ─► component / manufacturer / part numbers / revision

Question ─► (LLM rewrites follow-ups) ─► BGE-M3 ─► Qdrant top-20 ─► bge-reranker top-6
         ─► 4096-token budget trim ─► HPC Qwen3-32B via SSH tunnel (vLLM :8000)
         ─► JSON: answer + [S#] citations + status (answered|partial|insufficient)
```

## Layout

| Path | What it does |
|---|---|
| `Backend/config.py` | All settings, overridable via `.env` |
| `Backend/Ingestion/` | `pdf_extractor` (Markdown + tables), `chunker` (section/table aware), `embedder` (BGE-M3), `metadata` (LLM-extracted doc metadata), `pipeline` (end-to-end ingest) |
| `Backend/retrieval/` | `vector_store` (Qdrant server or embedded), `reranker` (cross-encoder) |
| `Backend/generation/` | `llm_provider` (centralized vLLM/OpenAI-compatible provider + health & error handling), `llm_client` (compat wrapper), `prompts` (with 4096-token budget trimmer), `rag` (retrieve → rerank → answer → cite) |
| `Backend/api/main.py` | FastAPI: `/documents` upload/list/delete/pdf, `/ask`, `/health`, `/api/llm/health` |
| `Frontend/app.py` | Streamlit chat UI with live HPC LLM status, settings/metrics panel, document filter, and clickable page citations |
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

## Using the University HPC for Qwen3-32B (vLLM)

PartIQ runs the frontend, FastAPI backend, BGE-M3 embeddings, reranker, and Qdrant **locally on your MacBook**, while offloading LLM inference to **Qwen3-32B** served by **vLLM** on the university HPC GPU node (`gpunode2`, NVIDIA H200 NVL 141 GB).

### 1. Required environment variables (`.env`)

Copy `.env.example` to `.env` and set your secret `VLLM_API_KEY` (never commit `.env`):

```env
LLM_PROVIDER=vllm
VLLM_BASE_URL=http://127.0.0.1:8000/v1
VLLM_API_KEY=your_secret_api_key
VLLM_MODEL=Qwen3-32B
VLLM_TEMPERATURE=0.2
VLLM_MAX_TOKENS=512
VLLM_TIMEOUT_MS=300000
VLLM_MAX_CONTEXT_TOKENS=4096
VLLM_DISABLE_THINKING=true

# Port 8000 is used by the vLLM SSH tunnel, so run PartIQ FastAPI on 8001
PARTIQ_API_URL=http://localhost:8001
```

### 2. Start the HPC inference server

On the HPC cluster, submit or run the vLLM server on `gpunode2` (see `scripts/hpc/serve_vllm.slurm` for a Slurm template):

```bash
sbatch scripts/hpc/serve_vllm.slurm
squeue -u $USER   # confirm node (e.g. gpunode2) and RUNNING state
```

### 3. Open the SSH port-forwarding tunnel (MacBook)

Forward local port `8000` to `gpunode2:8000`:

```bash
ssh -N -L 8000:gpunode2:8000 <your-user>@<hpc-login-host>
```

Keep this terminal open while using PartIQ. Your local backend now reaches the HPC vLLM server at `http://127.0.0.1:8000/v1`.

### 4. Start the local PartIQ application

Because local port `8000` is bound by the SSH tunnel, run FastAPI on port `8001`:

```bash
source .venv/bin/activate

# Terminal 1 — FastAPI backend
uvicorn Backend.api.main:app --port 8001

# Terminal 2 — Streamlit frontend
streamlit run Frontend/app.py
```

### 5. Check HPC model availability

```bash
# Direct check against the tunnel (replace $VLLM_API_KEY)
curl -H "Authorization: Bearer $VLLM_API_KEY" http://127.0.0.1:8000/v1/models

# Application-level health endpoint
curl http://localhost:8001/api/llm/health
```

The Streamlit sidebar also shows live connection status (`Connected`, `Disconnected`, `Model unavailable`), loaded models, response latency, and token usage.

### 6. Troubleshooting connection failures

* **"Unable to reach the HPC inference server..."**: Confirm the Slurm job is `RUNNING` (`squeue -u $USER`) and the `ssh -N -L 8000:gpunode2:8000 ...` tunnel is active.
* **Authentication error (HTTP 401)**: Verify `VLLM_API_KEY` in `.env` matches the key configured on the HPC vLLM server.
* **Model unavailable**: Check `GET /api/llm/health` `available_models` and ensure `VLLM_MODEL` in `.env` matches the exact model ID served by vLLM (`Qwen3-32B`).
* **Port 8000 already in use**: Ensure FastAPI is started on `--port 8001` (not `8000`) when the SSH tunnel uses `127.0.0.1:8000`.
* **Context length / 4096-token limit**: `VLLM_MAX_CONTEXT_TOKENS=4096` and `VLLM_MAX_TOKENS=512` automatically trim lower-ranked retrieved chunks so prompts stay within the 4096-token window.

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
