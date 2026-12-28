"""Every supported file type, through the real API, from upload to answer."""

import io

import pytest

from insightforge.accounts import Accounts
from insightforge.store import Store

SALES = "Order Date;Item;Net Sales\n03/01/2025;Desk;$1,200.50\n14/02/2025;Chair;$300.00\n20/02/2025;Desk;$99.50\n"


def upload(client, name, content):
    return client.post("/api/files", files={"file": (name, content)})


def ask(client, question):
    response = client.post("/api/ask", json={"question": question})
    assert response.status_code == 200
    return response.json()


def _xlsx():
    import pandas as pd

    buffer = io.BytesIO()
    pd.DataFrame({"Date": ["2025-01-05", "2025-02-05"], "Product": ["Desk", "Chair"], "Sales": [100, 250]}).to_excel(
        buffer, index=False
    )
    return buffer.getvalue()


def _docx():
    import docx

    buffer, document = io.BytesIO(), docx.Document()
    document.add_paragraph("Refunds are accepted within 45 days of delivery.")
    document.save(buffer)
    return buffer.getvalue()


def _pdf():
    text = b"BT /F1 18 Tf 50 700 Td (Refunds are accepted within 45 days of delivery.) Tj ET"
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(text), text),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    body, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj%s endobj\n" % (number, content)
    table = b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return body + table + b"trailer<</Root 1 0 R/Size 6>>\nstartxref\n%d\n%%%%EOF" % len(body)


@pytest.mark.parametrize(
    ("name", "content", "question", "expected"),
    [
        ("sales.csv", SALES.encode(), "What was total sales?", "1,600"),
        ("sales.xlsx", _xlsx(), "What was total sales?", "350"),
        ("policy.docx", _docx(), "What is the refund policy?", "45 days"),
        ("policy.pdf", _pdf(), "What is the refund policy?", "45 days"),
        ("policy.txt", b"Refunds are accepted within 45 days.", "What is the refund policy?", "45 days"),
    ],
)
def test_file_type_from_upload_to_answer(client, name, content, question, expected):
    assert upload(client, name, content).status_code == 201
    result = ask(client, question)
    assert expected in result["answer"]
    assert result["ungrounded"] == []


def test_image_from_upload_to_answer(client):
    pytest.importorskip("rapidocr_onnxruntime")
    assert client.post("/api/samples").status_code == 201
    assert "640" in ask(client, "How many units does the warehouse notice put on hold?")["answer"]


def test_why_question_links_sales_to_reviews(client):
    client.post("/api/samples")
    result = ask(client, "Why did sales drop in March?")
    assert [s["tool"] for s in result["steps"]] == ["compare_periods", "review_themes"]
    assert "Aurora Kettle" in result["answer"] and "West" in result["answer"] and "defects" in result["answer"]
    assert result["steps"][0]["chart"]["type"] == "diverging"


def test_forecast_question(client):
    client.post("/api/samples")
    result = ask(client, "Forecast revenue for the next 4 weeks")
    step = result["steps"][0]
    assert step["tool"] == "forecast" and len(step["data"]["forecast"]) == 4
    assert step["chart"]["points"][-1]["low"] <= step["chart"]["points"][-1]["value"]
    assert result["ungrounded"] == []


def test_overview_and_history(client):
    client.post("/api/samples")
    overview = client.get("/api/overview").json()
    assert [t["label"] for t in overview["tiles"]] == ["revenue", "units", "cost", "profit"]
    assert overview["tiles"][0]["period"] == "2025-06"
    ask(client, "What was total revenue?")
    assert client.get("/api/runs").json()[0]["question"] == "What was total revenue?"


def test_samples_are_not_loaded_twice(client):
    assert client.post("/api/samples").json() == client.post("/api/samples").json()


def test_upload_problems_are_explained(client):
    assert upload(client, "virus.exe", b"x").status_code == 422
    assert "damaged" in upload(client, "broken.pdf", b"not a pdf").json()["detail"]
    assert upload(client, "empty.csv", b"").status_code == 422
    assert client.get("/api/files").json() == []


def test_oversized_upload_is_rejected(tmp_path):
    from fastapi.testclient import TestClient

    from insightforge.api import create_app
    from insightforge.config import Settings

    small = TestClient(create_app(Settings(mode="rules", data_dir=tmp_path, max_upload_mb=1)))
    small.post("/api/guest")
    assert upload(small, "a.csv", b"a" * 3_000_000).status_code == 413


def test_path_in_file_name_cannot_escape(client, tmp_path):
    assert upload(client, "../../evil.csv", SALES.encode()).json()["name"] == "evil.csv"
    stored = [p for p in tmp_path.rglob("*.csv")]
    assert len(stored) == 1 and stored[0].parent == tmp_path / "files"


def test_delete(client):
    file_id = upload(client, "sales.csv", SALES.encode()).json()["id"]
    assert client.delete(f"/api/files/{file_id}").status_code == 204
    assert client.delete(f"/api/files/{file_id}").status_code == 404
    assert client.delete("/api/files/..%2F..%2Fx").status_code in (404, 405)


def test_files_survive_a_restart_and_one_missing_file(tmp_path):
    store = Store(tmp_path)
    user = Accounts(store.db).guest().id
    lost = store.add(user, "lost.csv", SALES.encode())
    store.add(user, "kept.csv", SALES.encode())
    lost.path.unlink()
    assert [s.name for s in Store(tmp_path).all(user)] == ["kept.csv"]


def test_question_without_files(client):
    assert "Upload a file" in ask(client, "What was revenue?")["answer"]


def test_web_page_is_served(client):
    assert "InsightForge" in client.get("/").text
