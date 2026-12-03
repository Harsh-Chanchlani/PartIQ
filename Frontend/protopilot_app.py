"""
ProtoPilot — Streamlit dev UI for the new backend (Backend/app).

Start the backend first, then (from the project root):
    uvicorn Backend.app.main:app --port 8002 --reload
    streamlit run Frontend/protopilot_app.py --server.port 8502

The React frontend will replace this; it exists to try /api/chat by hand.
Set PROTOPILOT_API_URL if the backend is not on http://localhost:8002.
"""

import os

import requests
import streamlit as st

API = os.getenv("PROTOPILOT_API_URL", "http://localhost:8002").rstrip("/")

PROJECT_LABELS = {
    "irrigation": "🌱 Automatic irrigation",
    "water_level_alarm": "🚰 Water level alarm",
    "motion_light": "💡 Motion-activated light",
}


def api_get(path: str) -> dict | None:
    try:
        response = requests.get(f"{API}{path}", timeout=10)
        response.raise_for_status()
        return response.json()
    except requests.RequestException:
        return None


def api_chat(message: str, history: list[dict]) -> dict:
    """POST /api/chat; raises RuntimeError with a readable message on failure."""
    try:
        response = requests.post(f"{API}/api/chat", json={"message": message, "history": history}, timeout=180)
    except requests.RequestException as exc:
        raise RuntimeError(f"Cannot reach the ProtoPilot API at {API}. Is uvicorn running?") from exc
    if not response.ok:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise RuntimeError(f"API error {response.status_code}: {detail}")
    return response.json()


def summarise(result: dict) -> str:
    """Assistant reply text: the questions if any, else the extracted requirements."""
    if result["questions"]:
        lines = "\n".join(f"{i}. {q}" for i, q in enumerate(result["questions"], start=1))
        return f"Before I design this, a few questions:\n\n{lines}"
    r = result["requirements"]
    rows = [
        f"**Project:** {PROJECT_LABELS.get(r['project_type'], r['project_type'])}",
        f"**Controller:** {r['controller'] or 'not decided'}",
        f"**Wi-Fi:** {'yes' if r['wifi'] else 'no'}",
        f"**Power:** {r['power'] or 'not decided'}",
        f"**Budget:** {'₹' + str(r['budget_inr']) if r['budget_inr'] is not None else 'not given'}",
    ]
    if r["notes"]:
        rows.append("**Notes:** " + "; ".join(r["notes"]))
    return "  \n".join(rows) + "\n\n✅ Requirements complete — ready to generate."


st.set_page_config(page_title="ProtoPilot", page_icon="🛠️")

with st.sidebar:
    st.title("🛠️ ProtoPilot")
    st.caption(f"Backend: `{API}`")
    health = api_get("/api/health")
    ai = api_get("/api/ai/health")
    if health is None:
        st.error("Backend not reachable. Start it with:\n\n`uvicorn Backend.app.main:app --port 8002 --reload`")
    else:
        st.success(f"API ok · LLM mode: {health['llm_mode']}")
        if ai and not ai["ok"]:
            st.warning(f"LLM not ready: {ai['error']}")
    if st.button("New conversation", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

st.header("Describe your project")
st.caption("Supported: automatic irrigation, water level alarm, motion-activated light.")

if "messages" not in st.session_state:
    st.session_state.messages = []

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message.get("requirements"):
            with st.expander("Raw requirements JSON"):
                st.json(message["requirements"])

if prompt := st.chat_input("e.g. Water my balcony plants automatically and alert my phone"):
    history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Understanding your request…"):
            try:
                result = api_chat(prompt, history)
            except RuntimeError as exc:
                st.error(str(exc))
                st.stop()
        reply = summarise(result)
        st.markdown(reply)
        with st.expander("Raw requirements JSON"):
            st.json(result["requirements"])
    st.session_state.messages.append({"role": "assistant", "content": reply, "requirements": result["requirements"]})
