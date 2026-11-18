"""
PartIQ — Streamlit chat UI.

Run (with the API already running):  streamlit run Frontend/app.py
"""

import os

import requests
import streamlit as st

API = os.getenv("PARTIQ_API_URL", "http://localhost:8000").rstrip("/")
# Base URL the *browser* uses to open cited PDFs (differs from API when proxied)
PUBLIC_API = os.getenv("PARTIQ_PUBLIC_API_URL", API).rstrip("/")

STATUS_BADGE = {
    "answered": ("✅", "Answered from the documents"),
    "partial": ("⚠️", "Partially answered — some information is missing"),
    "insufficient": ("❌", "Not enough evidence in the uploaded documents"),
}

st.set_page_config(page_title="PartIQ", page_icon="🔌", layout="wide")


def api(method: str, path: str, **kwargs):
    try:
        response = requests.request(method, f"{API}{path}", timeout=kwargs.pop("timeout", 600), **kwargs)
    except requests.ConnectionError:
        st.error(f"Cannot reach the PartIQ API at {API}. Start it with `uvicorn Backend.api.main:app --port 8000`.")
        st.stop()
    if not response.ok:
        detail = response.json().get("detail") if response.headers.get("content-type", "").startswith("application/json") else response.text
        raise RuntimeError(detail)
    return response.json()


# ── Sidebar: knowledge base ─────────────────────────────────────────────────
with st.sidebar:
    st.title("🔌 PartIQ")
    st.caption("Datasheet intelligence — MVP")

    health = api("GET", "/health", timeout=15)
    llm_icon = "🟢" if health["llm_reachable"] else "🔴"
    st.caption(f"{llm_icon} LLM `{health['llm_model']}` · {health['documents']} docs · {health['chunks_indexed']} chunks")

    st.subheader("Upload")
    with st.form("upload", clear_on_submit=True):
        files = st.file_uploader("PDF datasheets / manuals / papers", type=["pdf"], accept_multiple_files=True)
        with st.expander("Optional: override detected metadata"):
            component = st.text_input("Component / family", placeholder="auto-detected")
            manufacturer = st.text_input("Manufacturer", placeholder="auto-detected")
        submitted = st.form_submit_button("Ingest", use_container_width=True)
    if submitted and files:
        for f in files:
            with st.spinner(f"Ingesting {f.name} …"):
                try:
                    rec = api(
                        "POST",
                        "/documents",
                        files={"file": (f.name, f.getvalue(), "application/pdf")},
                        data={"component": component or "", "manufacturer": manufacturer or ""},
                    )
                    st.success(f"{f.name}: {rec['pages']} pages → {rec['chunks']} chunks ({rec['tables']} tables)")
                except RuntimeError as exc:
                    st.error(f"{f.name}: {exc}")
        st.rerun()

    st.subheader("Documents")
    documents = api("GET", "/documents")
    selected: list[str] = []
    if not documents:
        st.info("No documents yet.")
    for doc in documents:
        label = doc.get("component") or doc.get("title") or doc["filename"]
        col1, col2 = st.columns([5, 1])
        if col1.checkbox(label, value=True, key=f"sel-{doc['document_id']}", help=doc["filename"]):
            selected.append(doc["document_id"])
        if col2.button("🗑", key=f"del-{doc['document_id']}", help="Delete"):
            api("DELETE", f"/documents/{doc['document_id']}")
            st.rerun()
        col1.caption(
            " · ".join(
                str(x)
                for x in (doc.get("manufacturer"), doc.get("document_type"), doc.get("revision"), f"{doc['pages']} p")
                if x
            )
        )
    if st.button("Clear chat", use_container_width=True):
        st.session_state.messages = []
        st.rerun()


# ── Main: chat ───────────────────────────────────────────────────────────────
def render_sources(result: dict):
    cited = [s for s in result["sources"] if s["cited"]]
    others = [s for s in result["sources"] if not s["cited"]]
    if result.get("missing"):
        st.caption(f"Missing: {result['missing']}")
    with st.expander(f"Sources — {len(cited)} cited, {len(others)} retrieved but not used"):
        for s in cited + others:
            link = f"{PUBLIC_API}/documents/{s['document_id']}/pdf#page={s['page']}"
            tag = "**cited**" if s["cited"] else "not cited"
            score = f"rerank {s['rerank_score']:.2f}" if s.get("rerank_score") is not None else f"sim {s['vector_score']:.2f}"
            st.markdown(f"**[{s['id']}]** [{s['filename']} — p. {s['page']}]({link}) · {s.get('section') or ''} · {tag} · {score}")
            st.markdown(s["text"][:1500])
            st.divider()
        if result.get("search_query"):
            st.caption(f"Search query used: {result['search_query']}")


st.header("Ask about your components")
if "messages" not in st.session_state:
    st.session_state.messages = []

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message.get("result"):
            icon, text = STATUS_BADGE.get(message["result"]["status"], ("", ""))
            st.caption(f"{icon} {text}")
            render_sources(message["result"])

if question := st.chat_input("e.g. What is the recommended supply voltage range of the ESP32-S3?"):
    history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages][-6:]
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with st.spinner("Searching documents and generating answer …"):
            try:
                result = api("POST", "/ask", json={"question": question, "document_ids": selected or None, "history": history or None})
            except RuntimeError as exc:
                st.error(str(exc))
                st.stop()
        st.markdown(result["answer"])
        icon, text = STATUS_BADGE.get(result["status"], ("", ""))
        st.caption(f"{icon} {text}")
        render_sources(result)
    st.session_state.messages.append({"role": "assistant", "content": result["answer"], "result": result})
