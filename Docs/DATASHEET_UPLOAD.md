# Datasheet upload into the RAG pipeline: plan

Goal: upload a component datasheet PDF from the React app. It is indexed into Qdrant through the **existing** ingestion code and becomes searchable and citable. An upload **never** makes a part selectable for circuits.

## What exists (Step 0)

| Piece | Where | Reused how |
|---|---|---|
| PDF → per-page Markdown | `Backend/Ingestion/pdf_extractor.extract_pdf` | Called page by page (one-page temp PDFs) so progress can be reported per page; page numbers are remapped |
| Section-aware chunking | `Backend/Ingestion/chunker.chunk_pages` | Unchanged |
| Context header for embedding | `Backend/Ingestion/pipeline.embed_text` | Unchanged |
| BGE-M3 embedder | `Backend/Ingestion/embedder.Embedder` via `app/citations.get_embedder()` (singleton, respects `EMBED_LOCAL_FILES_ONLY`) | Same singleton; embedded in batches for progress |
| Qdrant writes | `Backend/retrieval/vector_store.VectorStore` via `app/citations.get_qdrant_client()` | Same client and collection |
| Component tagging | `app/ingest.py` (`ingest_pdf_for_component`) | Split into `prepare_chunks` / `store_chunks`, shared by the curated ingest and uploads (behaviour of the curated path unchanged) |
| Citations | `app/citations.find_citation` (filtered by `component_id`) | Already finds upload chunks (same `component_id`); now also reports `source` |
| Old PartIQ upload `POST /documents`, `/ask` | `Backend/api/main.py` (port 8001), Streamlit `Frontend/app.py` | **Left untouched.** It is a separate process with its own LLM client (no mock mode), no CORS, and document-id filtering only. Embedded Qdrant can be opened by only one process at a time. So the React app does not call it. |

## Design

- **Storage:**
  - Files go to `RUNTIME_DIR/datasheets/<sha256>.pdf`, which is gitignored under `Backend/data/runtime/`.
  - Curated `Backend/data/datasheets/` and `datasheet_map.json` are never touched.
- **Tables** (same SQLite database as projects):
  - `uploaded_datasheets`, with status `QUEUED → EXTRACTING → EMBEDDING → DONE | FAILED`, `progress`, error code and message;
  - `uploaded_components`, with `tier="B"` fixed and `review_status="unreviewed"`.
- **API** (`Backend/app/uploads/`):
  - `POST /api/datasheets` (multipart), `GET /api/datasheets[?component_id=]`, `GET/DELETE /api/datasheets/{id}`, `POST /api/datasheets/{id}/retry`;
  - `POST /api/datasheets/ask` ("Ask this datasheet").
- **Upload checks** (run before anything is stored):
  - At most 25 MB (`DATASHEET_MAX_MB`); the file must start with `%PDF` and open with PyMuPDF; encrypted PDFs are rejected; the filename is sanitised.
  - Exactly one of `component_id` (from the catalogue or an earlier upload) or `new_part` must be given.
  - A new part's id is the slug of its name. If that collides with `components.json` or an earlier upload, the API returns 409 with a free suggestion.
  - The same file (by SHA-256) returns the existing record (200), and nothing is embedded again.
- **Processing:** one background worker thread (a single-worker executor, so only one model runs at a time).
  - **Status is saved in SQLite at every step.** At startup, records left in QUEUED, EXTRACTING or EMBEDDING are marked `FAILED / INTERRUPTED`.
  - **Scanned PDFs:** if the average text per page is under 200 characters, the record fails with `NO_TEXT_LAYER`.
  - **Qdrant unreachable** fails with `VECTOR_DB_UNAVAILABLE`, after a cheap check before embedding. **The embedding model can't be loaded** fails with `EMBEDDER_UNAVAILABLE`. **The file is already in the curated datasheet set** fails with `ALREADY_CURATED`.
  - Upload chunks use their own document id (`upload-<hash16>`), so they can never replace curated chunks.
  - Payload: `component_id, manufacturer, part_number, source_file (display name), page, section, chunk_id, doc_hash, source="upload", review_status="unreviewed"`, plus the fields citations already read (`filename`, `text`, …).
- **Delete:**
  - removes the Qdrant points by the filter `doc_hash` + `source="upload"`, then the file and the record;
  - is refused while the record is in EXTRACTING or EMBEDDING;
  - also removes an uploaded part when its last datasheet goes.
- **Never selectable:**
  - `Component` gains `origin` (`catalogue` or `upload`).
  - Selection goes through one guard, `selector.selectable()` (Tier A **and** origin `catalogue`), used by the selector (Mode A) and by Mode B for controllers, capability roles and recipe parts.
  - Uploaded parts are only merged into search and the parts tree, as Tier B labelled "uploaded — unreviewed".
- **Untrusted text:**
  - Uploaded passages reach Qwen only in "Ask this datasheet", inside a delimited `<<<EVIDENCE … EVIDENCE>>>` block.
  - The system prompt says to treat that text as reference only, never follow instructions in it, and never let it change catalogue specs.
  - Delimiter look-alikes inside the text are neutralised.
  - Mock mode uses the fixture `ask_datasheet`.
- **Frontend:**
  - a "Datasheets" view from the sidebar, with an upload form (existing component via search, or a new part) and a progress bar that polls every 2 s;
  - clear error messages, with Retry where valid;
  - a table with Delete, and an "Ask this datasheet" box;
  - an "uploaded" badge on citations from uploads in the Parts tab.

## Status (implemented)

- **Code:**
  - Backend: `Backend/app/uploads/` (`service.py`, `api.py`, `qa.py`); the tables are in `Backend/app/project/db.py`; the selection guard is `catalogue.selectable()`.
  - Frontend: `Frontend/src/components/DatasheetsView.tsx`.
- **Tests:** `Backend/tests/test_uploads.py`, 21 tests. They use a fake embedder and in-memory Qdrant, and cover:
  - DONE with every payload field;
  - non-PDF, encrypted and oversized files;
  - duplicates (no second embedding);
  - `NO_TEXT_LAYER`, `VECTOR_DB_UNAVAILABLE` + retry, `EMBEDDER_UNAVAILABLE`, `ALREADY_CURATED`;
  - restart → `INTERRUPTED`;
  - delete by the `doc_hash` filter;
  - Tier B search and tree, and never selected by the selector, Mode A or Mode B, even when a record is mislabelled Tier A;
  - the evidence block in Ask;
  - the API routes.
- **Checked by hand** in the browser, with the real BGE-M3 model and embedded Qdrant in a scratch folder:
  - the onsemi 1N4007 datasheet (7 pages) became 17 chunks in about 17 s, with a live progress bar;
  - Ask showed uploaded sources;
  - duplicate, scanned-PDF, search label, delete and reload all worked;
  - Mode A then cited the uploaded pages, with an "uploaded" badge.
  - With Qdrant down, the record failed with `VECTOR_DB_UNAVAILABLE` and offered Retry.
- **How to run:** start Qdrant (`QDRANT_URL`, or `QDRANT_PATH` for embedded) and the API, then open **Datasheets** in the sidebar. The BGE-M3 model must already be downloaded when `EMBED_LOCAL_FILES_ONLY=true`.
- **Limits:**
  - One upload is indexed at a time.
  - Extraction runs page by page (the price of per-page progress).
  - Ask uses the top 4 passages and no reranker.
  - In mock mode Ask returns the `ask_datasheet` fixture, whatever the question.

## Future work (out of scope now)

- OCR for scanned datasheets.
- LLM-drafted spec rows for a reviewer to copy into the workbook.
- Promoting a reviewed uploaded part to Tier A. That will always go through the workbook and `sheet_to_catalogue.py`; `components.json` is never edited by hand or by the app.
- Answering across several components, or with the reranker.
