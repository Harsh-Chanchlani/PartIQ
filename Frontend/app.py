"""
PartIQ — Streamlit chat UI.

Run (with the API already running):  streamlit run Frontend/app.py
"""

import os

import requests
import streamlit as st

API = os.getenv("PARTIQ_API_URL", "http://localhost:8001").rstrip("/")
# Base URL the *browser* uses to open cited PDFs (differs from API when proxied)
PUBLIC_API = os.getenv("PARTIQ_PUBLIC_API_URL", API).rstrip("/")

LLM_STATUS_BADGE = {
    "connected": ("🟢", "Connected"),
    "disconnected": ("🔴", "Disconnected"),
    "connecting": ("🟡", "Connecting"),
    "model_unavailable": ("🟠", "Model unavailable"),
    "auth_error": ("🔴", "Authentication error"),
    "error": ("🔴", "Error"),
}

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
        st.error(f"Cannot reach the PartIQ API at {API}. Start it with `uvicorn Backend.api.main:app --port 8001`.")
        st.stop()
    if not response.ok:
        detail = response.json().get("detail") if response.headers.get("content-type", "").startswith("application/json") else response.text
        raise RuntimeError(detail)
    return response.json()


# ── Sidebar: knowledge base ─────────────────────────────────────────────────
with st.sidebar:
    st.title("🔌 PartIQ")
    st.caption("Datasheet intelligence — MVP")

    status_placeholder = st.empty()
    status_placeholder.caption("🟡 Connecting to LLM health endpoint…")
    health = api("GET", "/health", timeout=15)
    llm_health = api("GET", "/api/llm/health", timeout=15)
    llm_status = llm_health.get("status", "disconnected")
    llm_icon, llm_label = LLM_STATUS_BADGE.get(llm_status, ("🔴", llm_status))
    status_placeholder.caption(
        f"{llm_icon} {llm_label} · `{llm_health.get('configured_model', health['llm_model'])}` · "
        f"{health['documents']} docs · {health['chunks_indexed']} chunks"
    )
    if llm_status != "connected" and llm_health.get("error"):
        st.warning(llm_health["error"])

    with st.expander("LLM Configuration & Status", expanded=(llm_status != "connected")):
        provider_label = "vLLM / HPC" if llm_health.get("provider") == "vllm" else str(llm_health.get("provider", "unknown"))
        st.markdown(f"- **Provider:** `{provider_label}`")
        st.markdown(f"- **Model:** `{llm_health.get('configured_model', health['llm_model'])}`")
        st.markdown(f"- **Connection status:** {llm_icon} {llm_label}")
        st.markdown(f"- **Endpoint:** `{llm_health.get('endpoint', 'N/A')}`")
        avail = llm_health.get("available_models") or []
        st.markdown(f"- **Loaded models:** {', '.join(f'`{m}`' for m in avail) if avail else '_none_'}")
        if llm_health.get("latency_ms") is not None:
            st.markdown(f"- **Health latency:** `{llm_health['latency_ms']} ms`")
        last_llm = st.session_state.get("last_llm_metrics")
        if last_llm:
            if last_llm.get("latency_ms") is not None:
                st.markdown(f"- **Last inference latency:** `{last_llm['latency_ms']} ms`")
            usage = last_llm.get("usage")
            if usage:
                st.markdown(
                    f"- **Last token usage:** `{usage.get('prompt_tokens', 0)}` prompt + "
                    f"`{usage.get('completion_tokens', 0)}` completion = `{usage.get('total_tokens', 0)}` total"
                )
        if st.button("🔄 Refresh LLM Status", use_container_width=True):
            st.rerun()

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
        if result.get("llm"):
            st.session_state.last_llm_metrics = result["llm"]
        st.markdown(result["answer"])
        icon, text = STATUS_BADGE.get(result["status"], ("", ""))
        st.caption(f"{icon} {text}")
        render_sources(result)
    st.session_state.messages.append({"role": "assistant", "content": result["answer"], "result": result})
