from Backend import services
from Backend.generation.rag import answer, retrieve
from Backend.Ingestion.chunker import chunk_pages
from Backend.Ingestion.pdf_extractor import extract_pdf
from Backend.Ingestion.pipeline import delete_document, ingest_pdf


def test_extraction_keeps_pages_and_tables(sample_pdf):
    pages = extract_pdf(sample_pdf)
    assert [p["page"] for p in pages] == [1, 2, 3]
    table_rows = [line for line in pages[1]["text"].splitlines() if line.startswith("|")]
    assert any("Input voltage VIN" in row and "4.75" in row and "15" in row for row in table_rows)


def test_chunker_tracks_sections_and_keeps_tables_whole(sample_pdf):
    chunks = chunk_pages(extract_pdf(sample_pdf))
    tables = [c for c in chunks if c["is_table"]]
    assert len(tables) == 1
    table = tables[0]
    assert table["page"] == 2
    assert table["section"] == "5 Recommended Operating Conditions"
    assert "Junction temperature" in table["text"] and "Parameter" in table["text"]
    thermal = [c for c in chunks if "61.6" in c["text"]][0]
    assert thermal["page"] == 3 and thermal["section"] == "7 Thermal Information"


def test_large_table_split_repeats_header():
    header = "|Pin|Name|Function|\n|---|---|---|"
    rows = "\n".join(f"|{i}|GPIO{i}|General purpose I/O number {i}|" for i in range(200))
    chunks = chunk_pages([{"page": 7, "text": f"## Pin Description\n\n{header}\n{rows}"}], max_chars=800)
    assert len(chunks) > 3
    assert all(c["text"].startswith(header) and c["is_table"] and c["page"] == 7 for c in chunks)
    assert sum(c["text"].count("|GPIO") for c in chunks) == 200  # no row lost or duplicated


def test_ingest_retrieve_answer_delete(app_env, sample_pdf):
    record = ingest_pdf(sample_pdf)
    assert record["component"] == "ACME-REG1117"  # filled by the LLM, not hard-coded
    assert record["manufacturer"] == "Acme Semiconductor"
    assert record["pages"] == 3 and record["chunks"] >= 3 and record["tables"] == 1

    # re-ingesting the same file must not duplicate chunks
    again = ingest_pdf(sample_pdf)
    assert again["document_id"] == record["document_id"]
    assert services.get("store").count() == record["chunks"]

    hits = retrieve("input voltage VIN min max recommended operating conditions")
    assert hits[0]["page"] == 2 and hits[0]["is_table"]

    result = answer("What is the input voltage range?")
    assert result["status"] == "answered"
    assert result["cited"] == ["S1"]
    assert result["sources"][0]["cited"] and result["sources"][0]["page"] == 2
    prompt = app_env["llm"].calls[-1][1]["content"]
    assert "[S1] ACME-REG1117.pdf, page 2" in prompt

    assert delete_document(record["document_id"])
    assert services.get("store").count() == 0
    assert answer("anything")["status"] == "insufficient"


def test_followup_question_is_rewritten(app_env, sample_pdf):
    ingest_pdf(sample_pdf)
    result = answer("and its max?", history=[{"role": "user", "content": "input voltage of ACME-REG1117?"},
                                             {"role": "assistant", "content": "4.75 V to 15 V"}])
    assert result["search_query"] == "rewritten standalone query"


def test_api_end_to_end(app_env, sample_pdf):
    from fastapi.testclient import TestClient

    from Backend.api.main import app

    client = TestClient(app)
    with open(sample_pdf, "rb") as fh:
        doc = client.post("/documents", files={"file": ("ACME-REG1117.pdf", fh, "application/pdf")}).json()
    assert client.get("/documents").json()[0]["document_id"] == doc["document_id"]
    assert client.get(f"/documents/{doc['document_id']}/pdf").status_code == 200

    response = client.post("/ask", json={"question": "Input voltage range?", "document_ids": [doc["document_id"]]})
    assert response.status_code == 200 and response.json()["cited"] == ["S1"]

    assert client.post("/documents", files={"file": ("x.txt", b"hi", "text/plain")}).status_code == 400
    assert client.delete(f"/documents/{doc['document_id']}").status_code == 200
    assert client.get("/health").json()["documents"] == 0
