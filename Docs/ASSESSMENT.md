# PartIQ codebase assessment (Day 1, before the ProtoPilot work)

State on 2026-12-02: branch `mvp-rag` at `46b3990`, clean apart from an untracked `smoke_log.txt`. The existing suite (`pytest Testing`) passes: 11 tests in about 4 s.

## Modules

| Module | What it does | In → Out |
|---|---|---|
| `Backend/config.py` | Frozen dataclass of settings, read from the root `.env` **when the module is imported** | env → `settings` |
| `Backend/services.py` | Builds the embedder, reranker, store, LLM and registry lazily. `override()` swaps in fakes for tests. | name → instance |
| `Backend/registry.py` | JSON file of the ingested documents, with atomic writes | record dict ↔ `data/documents.json` |
| `Ingestion/pdf_extractor.py` | Turns a PDF into Markdown, one entry per page (tables kept). Falls back to plain text. | path → `[{page, text}]` |
| `Ingestion/chunker.py` | Splits each page into chunks by section and keeps tables together. A chunk never crosses a page. | pages → `[{page, section, text, is_table}]` |
| `Ingestion/embedder.py` | Wraps BGE-M3 (sentence-transformers) and picks the device | texts → normalised `np.ndarray` |
| `Ingestion/metadata.py` | Asks the LLM to read the first 3 pages and return document metadata | llm, pages → dict |
| `Ingestion/pipeline.py` | Runs extract → chunk → metadata → embed → upsert. The document id is the SHA-256 of the file. | PDF → registry record |
| `retrieval/vector_store.py` | Qdrant client (server or embedded): upsert, delete, search, count | vectors ↔ payload dicts |
| `retrieval/reranker.py` | Reranks passages with the bge-reranker cross-encoder | query, passages → top-k with `rerank_score` |
| `generation/*` | vLLM/OpenAI provider with error mapping, prompts, token-budget trimming, and the RAG `answer()` | question → answer + `[S#]` citations |
| `api/main.py`, `Frontend/app.py` | FastAPI routes `/documents`, `/ask`, `/health`, `/api/llm/health`, plus the Streamlit chat UI | HTTP |

## Bugs and missing error handling (not fixed; we wrap these modules instead)

1. **Config is fixed at import time.** `Settings` field defaults call `os.getenv` in the class body, so changing an env var after import does nothing. The tests work around this with `object.__setattr__`.
2. **The LLM health check can hang for up to 300 s.** `health_check()` calls `models.list()` with the full request timeout, not a short one.
3. **`/api/llm/health` returns `endpoint`** (the base URL) to the client. ProtoPilot must not do this.
4. **An empty chunk list crashes ingestion.** If a PDF has text but no chunkable blocks, `embedder.embed([])` runs and `vectors.shape[1]` raises an uncaught `IndexError`.
5. **A corrupt or encrypted PDF returns HTTP 500.** `pymupdf.open` errors are not caught, and `/documents` only maps `ValueError`.
6. **Registry reads are unprotected.** A corrupt `documents.json` raises `JSONDecodeError`, and reads are unlocked.
7. **`rag.answer` marks fallback answers as answered.** When the JSON reply fails to parse, it re-asks for plain text and labels the result `status="answered"`, which overstates confidence.
8. **Hosts and ports are inconsistent.** `scripts/check_qdrant.py` hard-codes `localhost:6333`. The default `PARTIQ_API_URL` (8000) clashes with the SSH tunnel; the README says 8001. The Slurm script's comments still use port 8001 and `LLM_*` variables, while `.env` uses `VLLM_*` on 8000.
9. **The `/ask` catch-all leaks detail.** It returns the raw exception text in the 503 response.
10. **Text near the top of a page can be lost.** `pdf_extractor` runs `pymupdf4llm` with `header=False`, so text in the top band of a page is dropped as a "header". It falls back to plain-text extraction only when there is an exception, not when the result is empty. Found on Day 2: a one-line test PDF came back empty.

## How ProtoPilot reuses it

* **New code lives in `Backend/app/`.** It has its own `pydantic-settings` config and its own `LLMClient` with mock mode, Pydantic validation and one repair retry. The old `generation/` package stays untouched and keeps serving the PartIQ `/ask` UI.
* **Citations (Day 2+).** A small adapter builds `Embedder` (with `local_files_only=EMBED_LOCAL_FILES_ONLY`) and `VectorStore(QDRANT_COLLECTION, url|path)` from the new settings. It then calls `search()`, optionally `Reranker.rerank()`, and maps `{filename, page, text}` to `Citation`. Retrieval only supports citations; specs always come from `components.json`.
* **Ingestion.** We keep using `Ingestion/pipeline.ingest_pdf` (or the existing `/documents` API) to load the ~20 curated datasheets into the shared collection, `component_documents`.
* **Shared variables.** Both configs read `QDRANT_URL`, `QDRANT_PATH` and `QDRANT_COLLECTION`, so they point at the same store. Embedded Qdrant allows one process at a time, so do not run both APIs against `QDRANT_PATH` together.
