# ProtoPilot NextGen: audit (2026-12-04)

Baseline: branch `nextgen` created from `main` at `c1a5235`. Uncommitted at the start: `Frontend/app.py` (old Streamlit UI, port change) and `smoke_log.txt`. Neither is part of this work.
Tests: `LLM_MODE=mock pytest` from the repo root gives **293 passed** (282 in `Backend/tests`, 11 in `Testing/`).

## Module responsibilities (`Backend/app/`)

| Module | Responsibility |
|---|---|
| `schemas.py` | Pydantic models shared by the pipeline and the API: Requirements, Component, Spec, Pin, SelectedPart, Connection, CheckResult, BomLine, GenerateResponse and the inventory models. |
| `catalogue.py` | Loads and validates `data/components.json`. Provides `get` and `by_category`, and caches the default catalogue. |
| `projects.py` | Loads and validates the YAML templates (`data/projects/*.yaml`): roles, `role.PIN` connections, `@ADC/@DIN/@DOUT/@VLOGIC/@5V/@GND` tokens and `when`/`optional_if` conditions. |
| `requirements.py` | LLM call 1: chat → `Requirements`, with project_type limited to the 3 template ids. |
| `selector.py` | Fills each role with a part: category filter, controller filters, then the cheapest part. Reasons, warnings and citations are built from catalogue data. |
| `pins.py` | Controller pin assignment: ADC1/ADC2, strapping, forbidden and input-only pins. |
| `circuit.py` | Turns template connections into concrete `Connection`s. `unknown_pins` reports gaps and never guesses. |
| `rules.py` | 10 deterministic rules in a registry (`@rule`). Missing data gives UNKNOWN. |
| `firmware.py`, `wokwi.py`, `bom.py` | Jinja sketch, Wokwi diagram.json, and the INR BOM with CSV export. |
| `explain.py` | LLM call 2: the explanation, with a deterministic fallback. |
| `citations.py`, `datasheets.py`, `ingest.py` | Datasheet page citations. These wrap PartIQ's `Ingestion/` and `retrieval/`, which are unchanged. |
| `inventory.py` | "Use what I have": checks each template's roles against the parts the user owns. |
| `llm.py` | ProtoPilot's LLM client: httpx with an OpenAI-compatible API, live or mock (fixtures in `tests/fixtures`), and `health()`. |
| `pipeline.py` | The fixed step sequence, with step timings and error mapping. |
| `main.py` | FastAPI routes: `/api/health`, `/api/ai/health`, `/api/chat`, `/api/generate`, `/api/generate/from-chat`, `/api/components`, `/api/suggest-from-inventory`, `/api/export/*`. |

**There are two LLM clients.** `app/llm.py` is used by ProtoPilot. `generation/llm_provider.py` (with `llm_client.py`) uses the `openai` SDK and is used by the old PartIQ RAG API (`Backend/api/main.py`, `services.py`) and `Testing/test_vllm_provider.py`. They overlap: each has its own `LLMError`, `<think>` stripping and config. **We are not merging them this iteration.** New code uses `app/llm.py` only.

## Current pipeline (Mode A)

```
chat → requirements (LLM, enum-limited) → get_template(project_type)
     → select_parts → assign_pins → build_circuit → run_checks (R01–R10)
     → render_firmware → build_wokwi_diagram → build_bom → explain (LLM, with fallback)
```

The LLM never picks parts, pins or specs. Unknown specs are absent from the JSON and give UNKNOWN. The catalogue has 20 parts. It is generated from `data/raw/component_specs.xlsx` by `scripts/sheet_to_catalogue.py` (stdlib-only xlsx reader, which writes nothing if there are any errors).

## Where NextGen plugs in

**Catalogue (this prompt).**
- *Converter:* optional parts-tab columns (tier, capabilities, interface, i2c_address, signal_voltage and others), checked against the new `data/capabilities.yaml`.
- *Schema:* `Component` gains these fields as optionals, with tier defaulting to `A`. Old JSON stays valid.
- *`catalogue.py`:* gains `by_capability`, `search` and `tree`.
- *`selector._candidates`:* only Tier A parts can be auto-selected.

**Rules (this prompt).** R11 (I2C address conflict), R12 (module signal level) and R13 (unresolved connections) join the same registry. `Connection` gains `unresolved: bool = False`, and `rules.design_status(checks)` returns `NEEDS_HUMAN_REVIEW` when R13 warns. Mode A circuits never set `unresolved`, so R11–R13 report PASS for them.

**Mode B (next prompts).** The new code goes in a new `app/dynamic.py` plus `data/recipes/*.yaml` (interface → pin pattern). It reuses the existing modules:
1. `requirements.py`: an extra, enum-limited extraction (capability ids from `capabilities.yaml`, or a template id). If a template matches, Mode A runs unchanged.
2. `catalogue.by_capability(cap, tier="A")` → `selector` (reuse `_controller_ok` and `_rank`, the cheapest-first ranking).
3. Recipes give `role.PIN` connections in the template format. `pins.assign_pins` assigns the signal pins, and `circuit.py` resolves them. Any endpoint that the catalogue's pin or interface data cannot resolve becomes `Connection(unresolved=True)` and is never guessed.
4. `run_checks` (R01–R13), `bom.build_bom`, `explain`. There is no firmware or Wokwi in Mode B.
5. `pipeline.generate` gets a branch: a template exists → the Mode A path, byte-for-byte unchanged; otherwise → `generate_dynamic`. `GenerateResponse` gains `mode` and `design_status`.

**Persistence (later prompt).** A new `app/db.py` (SQLAlchemy 2.x, SQLite, `DATABASE_URL` from `.env`) with `Project` and `Version` tables, and one default user. It plugs in at the API layer only: `/api/projects*` routes call `pipeline.generate` and store the requirements, the result and the per-step input hashes. The pipeline itself stays pure, which keeps today's tests valid.

**Change-by-chat.**
- *What the LLM does:* turns a change request into a new `Requirements` (enum-limited).
- *How regeneration is selective:* each pipeline step hashes its inputs (requirements → select; parts → pins/circuit; circuit → checks; ...). A step whose hash matches the previous version reuses that version's output.

## Risks noted

- `test_catalogue.py` and `test_schemas.py` assert exactly 20 components. They will need updating when the teammate grows the workbook to about 47 parts.
- `ProjectType` is a closed Literal used across schemas, the inventory and the frontend. Mode B results set `project_type=None`, which is already allowed by `GenerateResponse`.
