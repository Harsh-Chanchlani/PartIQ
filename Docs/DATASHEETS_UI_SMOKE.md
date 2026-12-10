# Datasheets UI + theme: smoke test

Run on 2026-12-10, `main` working tree, with a headless Chromium (Playwright) driving the real frontend (Vite dev
server) against a real backend. 17 of 17 checks passed and the browser console showed no errors.

## Setup

| | |
|---|---|
| Backend | `uvicorn Backend.app.main:app` on a **copy** of the projects database and upload store (your projects were not touched); real Qdrant (`component_documents`), BGE-M3 + bge-reranker on CPU |
| LLM | live mode, HPC tunnel **down** → the "HPC offline" paths were exercised (the answered path is covered by the backend tests) |
| Registry | 26 datasheets at start (25 curated + 1 upload); 27 during the test |
| Test file | a generated 2-page text PDF ("SMK-100": supply voltage range 3.0 V to 5.5 V, pin table, absolute maximum 6.0 V), uploaded to the existing component `soil_cap_v12` |
| Cleanup | the test upload was deleted through the API; the collection is back to 1,728 points |

## Results

| # | Check | Result |
|---|---|---|
| 1 | Header shows **Upload datasheet** (copper accent) and **Ask datasheets** on every page | ✓ |
| 2 | Sidebar has **Datasheets** under New project with a count badge | ✓ "Datasheets 26" |
| 3 | Upload a text PDF to an existing component and watch progress | ✓ Processing 0% → 45% → 50% → **Indexed** in 18 s |
| 4 | Open it in the viewer | ✓ `?view=datasheets&ds=<id>&page=1` |
| 5 | Page navigation | ✓ Next page → `page=2` |
| 6 | Ask **"What is the supply voltage range?"** scoped to *This datasheet* | ✓ HPC offline → "HPC offline — showing passages only" with the passages; the top passages contain "3.0 V to 5.5 V" (p.1, p.2) |
| 7 | Hover a citation chip, then click it | ✓ the rendered page image appears on hover; clicking "soil cap v12 p.2" opened the viewer at page 2 |
| 8 | Ask across **All datasheets** ("What is the supply voltage range of the DHT22 sensor?") | ✓ citations: dht22 p.2, bh1750 p.2, dht22 p.4, dht22 p.3 |
| 9 | Library: list, search | ✓ 27 rows; search "servo" → 1 row |
| 10–15 | Theme on every project tab: Parts & BOM, Wiring (React Flow, 8 nodes), Checks, Code, Architecture (React Flow, 21 nodes), Versions | ✓ all render with content |
| 16 | Browser console | ✓ 0 errors |
| 17 | Cleanup | ✓ test upload deleted |

## Found and fixed during the smoke test

* The "ProtoPilot" title and the "PROJECTS" heading were invisible on the dark header/sidebar: a base `h1–h4 {text-ink}`
  rule sat outside a CSS layer and beat the utility classes. Moved into `@layer base`.
* The wiring table's status column showed "ok" in a copper tone: now PASS / WARN status badges with icons.
* Passage snippets showed raw Markdown table syntax (`|Parameter|…|`): snippets are cleaned for display on the server
  (the evidence sent to the model is unchanged).
* Three leftover uses of the AI-proposed blue outside provenance (Code tab note, architecture blocks, a design state)
  were moved to neutral / brand / warning styles.

## Not covered here

* **The embedded PDF** in the viewer is blank in headless Chromium (it has no built-in PDF viewer). In a normal
  Chrome, Edge, Firefox or Safari the browser's PDF viewer shows the file at the requested page; page images
  (`/pages/N.png`) and the Download button work everywhere.
* **An answer from the HPC model** (the tunnel was down). The answered path, citation mapping and history are covered by
  `Backend/tests/test_datasheet_registry.py` with a mocked LLM.
* **Keyboard-only and screen-reader passes**: focus rings, labels and roles are in place, but not tested with a screen
  reader.

## Screenshots

`Docs/screenshots/datasheets-ui/`: upload dialog and progress, Ask this datasheet (HPC offline), citation hover
preview, Ask all datasheets, library, Wiring, Checks, Architecture.
