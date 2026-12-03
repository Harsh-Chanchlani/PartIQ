# ProtoPilot frontend

Vite + React + TypeScript + Tailwind + React Flow. (`app.py` / `protopilot_app.py` in this
folder are the older Streamlit dev UIs.)

```bash
# backend, from the project root (LLM_MODE=mock needs no HPC)
LLM_MODE=mock .venv/bin/uvicorn Backend.app.main:app --port 8002

# frontend
cd Frontend
npm install
cp .env.example .env      # optional: VITE_API_URL, default http://localhost:8002
npm run dev               # http://localhost:5173 (must match CORS_ORIGINS in Backend/.env)
npm run build             # type-check + production build into dist/
```

In mock mode the chat always returns the irrigation fixture; use "Use what I have" →
"Build this" to generate the water level alarm and motion light.
