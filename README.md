# ProtoPilot

Describe a small electronics project in plain English, for example "water my plant when the soil is dry".
ProtoPilot picks the parts and cites their datasheets, prices a BOM in INR and wires every pin.
It also runs rule-based checks, writes Arduino/ESP32 firmware and produces a Wokwi `diagram.json` to simulate it.

> Screenshots (to add): `Docs/screenshots/chat.png` · `parts.png` · `wiring.png` · `checks.png` · `code.png` · `inventory.png`

Built on the PartIQ datasheet ingestion pipeline. The original PartIQ RAG assistant is documented in [Docs/PARTIQ_RAG.md](Docs/PARTIQ_RAG.md).

## Architecture

```mermaid
flowchart LR
    UI["React frontend<br/>(Vite · Tailwind · React Flow)"] -->|REST| API["FastAPI<br/>Backend/app/main.py"]
    API --> P["Pipeline<br/>Backend/app/pipeline.py"]
    P -->|"1 requirements (JSON)<br/>6 explanation"| LLM["Qwen3-32B on vLLM<br/>(HPC, SSH tunnel)<br/>or mock fixtures"]
    P -->|datasheet citations| Q[("Qdrant<br/>bge-m3 embeddings")]
    P -->|specs, pins, prices| C[("components.json<br/>~20 curated parts")]
    P -->|roles + connections| T[("project YAML<br/>firmware .ino.j2<br/>wokwi_map.json")]
    ING["scripts/ingest_datasheets.py<br/>(PartIQ ingestion)"] --> Q
```

The LLM only reads the user's request and writes the final explanation. Specs, pin choices, compatibility and checks
come from the catalogue and Python code. See [Docs/ARCHITECTURE.md](Docs/ARCHITECTURE.md).

## Supported projects

| Project | Parts | Controller |
|---|---|---|
| **Automatic irrigation** | capacitive soil sensor, mini pump, IRLZ44N low-side switch, gate resistors, 1N4007 flyback, 5 V supply | ESP32 (Wi-Fi status page) or Uno |
| **Water level alarm** | HC-SR04 ultrasonic sensor, active buzzer, LED; 1 kΩ/2 kΩ divider on ECHO for 3.3 V boards | ESP32 or Uno |
| **Motion-activated light** | HC-SR501 PIR, LED + 220 Ω | ESP32 or Uno |

## Setup

Requirements: Python 3.11+, Node 20+, Docker (for Qdrant). Run everything from the project root.

```bash
# 1. Python
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. Frontend
cd Frontend && npm install && cd ..

# 3. Qdrant (datasheet citations)
docker run -d --name qdrant -p 6333:6333 -v "$(pwd)/qdrant_storage:/qdrant/storage" qdrant/qdrant

# 4. Configuration
cp Backend/.env.example Backend/.env          # then edit, see below
cp Frontend/.env.example Frontend/.env        # optional: VITE_API_URL (default http://localhost:8002)

# 5. Ingest the datasheets in Backend/data/datasheets/ (safe to re-run; unchanged files are skipped)
#    The first run downloads bge-m3 (~2.3 GB): set EMBED_LOCAL_FILES_ONLY=false for that run.
.venv/bin/python scripts/ingest_datasheets.py
```

Key settings in `Backend/.env` (all config is read from `.env`; nothing is hard-coded):

| Setting | Value |
|---|---|
| `LLM_MODE` | `mock` (fixtures, no HPC) or `live` |
| `LLM_BASE_URL` | `http://127.0.0.1:8000/v1` when using the SSH tunnel |
| `LLM_API_KEY`, `LLM_MODEL` | vLLM API key and served model name (`Qwen3-32B`) |
| `QDRANT_URL` | `http://localhost:6333` |

### Live LLM on the HPC

Start vLLM on a compute node (see `scripts/hpc/serve_vllm.slurm`), then open the tunnel from your laptop:

```bash
ssh -N -L 8000:<compute-node>:<vllm-port> <user>@<login-node>
```

Port 8000 is the tunnel. The ProtoPilot API runs on 8002 (8001 is the old PartIQ API).

### Run

```bash
.venv/bin/uvicorn Backend.app.main:app --port 8002        # API (LLM_MODE=mock ... to force mock mode)
cd Frontend && npm run dev                                 # http://localhost:5173
curl -s localhost:8002/api/ai/health                       # {"mode": "live", "ok": true, ...}
```

The dot in the header shows the AI status: green = live, grey = mock, red = down.
To regenerate the sample outputs in `generated_projects/<type>/`, run `.venv/bin/python scripts/generate_projects.py` (add `--citations` or `--live`).

## Tests

```bash
.venv/bin/python -m pytest -q            # backend: mock LLM, no HPC needed
cd Frontend && npm run build              # frontend: TypeScript type check + production build
```

Every LLM call has a mock fixture (`Backend/tests/fixtures/`), so the suite never needs the HPC.
Tests that need Qdrant replace it with a stub.

## API

| Route | Purpose |
|---|---|
| `GET /api/health`, `GET /api/ai/health` | API liveness; LLM reachability (never returns the URL or key) |
| `POST /api/chat` | message + history → requirements and follow-up questions |
| `POST /api/generate` | confirmed requirements → full project |
| `POST /api/generate/from-chat` | chat → questions, or the full project when nothing is missing |
| `POST /api/suggest-from-inventory` | owned component ids → buildable projects, missing parts, extra cost |
| `GET /api/components` | the catalogue |
| `POST /api/export/bom.csv`, `POST /api/export/firmware.zip` | downloads |
| `POST /api/design/from-chat` | NextGen: chat → capabilities → a verified template (Mode A) or a dynamic design (Mode B) |
| `GET /api/components/tree`, `GET /api/components/search?q=` | catalogue tree; search (Tier B parts flagged "partial data") |
| `GET /api/catalogue/status` | catalogue size, parts with capabilities, whether the demo overlay is active |
| `POST /api/datasheets` (multipart), `GET /api/datasheets[?component_id=]`, `GET/DELETE /api/datasheets/{id}`, `POST …/{id}/retry` | upload a datasheet PDF: indexed into Qdrant for search and citations; uploaded parts are Tier B and never used in circuits (see `Docs/DATASHEET_UPLOAD.md`) |
| `POST /api/datasheets/ask` | answer a question from one component's indexed datasheets, with page citations |
| `POST /api/projects`, `GET /api/projects`, `GET/PATCH/DELETE /api/projects/{id}` | saved projects (SQLite); PATCH renames, DELETE is a soft delete |
| `POST /api/projects/{id}/messages`, `GET /api/projects/{id}/messages` | change the design by chat (returns the change impact and the new version) |
| `GET /api/projects/{id}/versions[/{vid}]`, `POST …/versions/{vid}/restore` | immutable version history; a restore creates a new version |
| `GET /api/artifacts/{aid}/download` | one stored artifact (parts, circuit, checks, BOM, firmware, explanation …) |

Errors are always `{"error_code", "message"}`, with no stack traces.

## Known limitations

- **Low-voltage DC only** (3.3 V / 5 V logic, 5 V loads). No mains, motors above a mini pump, or batteries beyond 4×AA.
- **3 project types** and **~20 catalogue parts**. Anything else returns an error rather than a guess.
- **Catalogue gaps:** no prices yet, so BOM totals are marked *partial*. Many specs are missing, so many checks return
  **UNKNOWN** (never PASS). The PIR datasheet is a scan and the relay datasheet is in Chinese, so neither gives citations.
- **Wokwi uses substitutes:** a potentiometer for the soil sensor, an LED for the pump, a plain wire instead of the
  echo divider, and Wokwi's tone buzzer for the active buzzer. The MOSFET, flyback diode and supply are omitted.
  The simulation covers the firmware logic, not the real hardware.
- **Checks are not a safety guarantee.** The 13 rules catch common mistakes only. Verify wiring and power ratings before powering on.
- **Firmware compile-checking** runs only if `arduino-cli` is installed. Otherwise the result says "not tested".
- **The LLM can misread a request**, for example picking the wrong project type. It never chooses parts, pins or specs, so a misread gives a valid project of the wrong kind, not an unsafe circuit.
- **Not physically tested:** no generated circuit has been built on real hardware yet.
