import io
import json
import os
import sqlite3
import time
from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest

from app import create_app
from backend.data_analyzer import UnsafeCodeError, execute_safe_pandas_code
from backend.embedding import EmbeddingService
from backend.rag_pipeline import RagPipeline
from database.db import Database


def _make_sample_excel_bytes() -> bytes:
    """Create a multi-sheet .xlsx workbook in memory for testing."""
    buf = io.BytesIO()
    employees = pd.DataFrame(
        [
            {"EmpID": 101, "Name": "Rahul", "Department": "IT", "Salary": 80000, "Marks": 88, "Notes": "Senior"},
            {"EmpID": 102, "Name": "Anita", "Department": "HR", "Salary": 60000, "Marks": 95, "Notes": None},
            {"EmpID": 103, "Name": "Vikram", "Department": "IT", "Salary": 90000, "Marks": 91, "Notes": "Lead"},
            {"EmpID": 104, "Name": "Meera", "Department": "Sales", "Salary": 70000, "Marks": 82, "Notes": None},
        ]
    )
    products = pd.DataFrame(
        [
            {"Product": "Widget A", "Region": "North", "Price": 25.0, "Sales": 500},
            {"Product": "Widget B", "Region": "South", "Price": 10.0, "Sales": 300},
            {"Product": "Widget C", "Region": "North", "Price": 40.0, "Sales": 700},
        ]
    )
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        employees.to_excel(writer, sheet_name="Employees", index=False)
        products.to_excel(writer, sheet_name="Products", index=False)
    buf.seek(0)
    return buf.read()


class _FakeOpenAIClient:
    """Deterministic fake OpenAI client for testing OpenAI Hybrid RAG + Embeddings."""

    class _Embeddings:
        def create(self, model, input):
            data = []
            for idx, text in enumerate(input):
                # Simple deterministic 16-dim embedding based on character sums
                vec = [0.0] * 16
                for ch in text.lower():
                    vec[ord(ch) % 16] += 1.0
                if sum(vec) == 0:
                    vec[0] = 1.0
                data.append(SimpleNamespace(index=idx, embedding=vec))
            return SimpleNamespace(data=data)

    class _ChatCompletions:
        def create(self, model, messages, **kwargs):
            if kwargs.get("response_format", {}).get("type") == "json_object":
                user_text = messages[-1]["content"]
                if "average salary" in user_text.lower():
                    content = json.dumps(
                        {
                            "use_pandas": True,
                            "code": "result = sheets['Employees']['Salary'].mean()",
                        }
                    )
                else:
                    content = json.dumps({"use_pandas": False, "code": ""})
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
                )

            user_prompt = messages[-1]["content"]
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=f"Grounded AI Answer based on context:\n{user_prompt}"
                        )
                    )
                ]
            )

    def __init__(self) -> None:
        self.embeddings = self._Embeddings()
        self.chat = SimpleNamespace(completions=self._ChatCompletions())


@pytest.fixture()
def app_client(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "VECTOR_DB_FOLDER": str(tmp_path / "vector_db"),
            "DATABASE_PATH": str(tmp_path / "db" / "test.db"),
            "OPENAI_API_KEY": "",
            "GROK_API_KEY": "",
            "EMBEDDING_PROVIDER": "local",
            "MAX_FILE_SIZE_MB": 2,
            "MAX_CONTENT_LENGTH": 2 * 1024 * 1024,
        }
    )
    return app.test_client()


@pytest.fixture()
def openai_app_client(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "VECTOR_DB_FOLDER": str(tmp_path / "vector_db"),
            "DATABASE_PATH": str(tmp_path / "db" / "test_openai.db"),
            "OPENAI_API_KEY": "sk-test-valid-placeholder-for-mock",
            "GROK_API_KEY": "",
            "EMBEDDING_PROVIDER": "openai",
            "TEST_OPENAI_CLIENT": _FakeOpenAIClient(),
        }
    )
    return app.test_client()


def _register_and_login(client, username="alice", email="alice@example.com", password="password123"):
    res = client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": password},
    )
    assert res.status_code == 201
    login_response = client.post(
        "/api/auth/login",
        json={"identifier": email, "password": password},
    )
    assert login_response.status_code == 200
    return login_response.get_json()["user"]


def test_registration_requires_separate_sign_in_before_workspace(app_client):
    response = app_client.post(
        "/api/auth/register",
        json={
            "username": "newuser",
            "email": "newuser@example.com",
            "password": "password123",
        },
    )
    assert response.status_code == 201
    assert "sign in" in response.get_json()["message"].lower()
    assert app_client.get("/api/auth/me").get_json()["user"] is None
    assert app_client.get("/api/files").status_code == 401
    login_response = app_client.post(
        "/api/auth/login",
        json={"identifier": "newuser@example.com", "password": "password123"},
    )
    assert login_response.status_code == 200


def test_registration_does_not_require_smtp(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "VECTOR_DB_FOLDER": str(tmp_path / "vector_db"),
            "DATABASE_PATH": str(tmp_path / "database.sqlite"),
            "EMBEDDING_PROVIDER": "local",
        }
    )
    client = app.test_client()
    registration = client.post(
        "/api/auth/register",
        json={
            "username": "smtpuser",
            "email": "smtpuser@example.com",
            "password": "password123",
        },
    )
    assert registration.status_code == 201
    assert client.get("/api/auth/me").get_json()["user"] is None
    assert app.extensions["db"].get_user_by_email("smtpuser@example.com") is not None
    assert client.post(
        "/api/auth/login",
        json={"identifier": "smtpuser@example.com", "password": "password123"},
    ).status_code == 200


def test_grok_is_preferred_and_openai_is_used_as_fallback(monkeypatch):
    calls = []

    class Completions:
        def __init__(self, provider):
            self.provider = provider

        def create(self, **kwargs):
            calls.append((self.provider, kwargs["model"]))
            if self.provider == "grok":
                raise RuntimeError("Grok unavailable")
            return SimpleNamespace(choices=[])

    def fake_openai_client(api_key, **kwargs):
        provider = "grok" if kwargs.get("base_url") == "https://api.x.ai/v1" else "openai"
        assert api_key == ("xai-test-key-value" if provider == "grok" else "sk-openai-test-key")
        return SimpleNamespace(
            chat=SimpleNamespace(completions=Completions(provider))
        )

    monkeypatch.setattr("backend.rag_pipeline.OpenAI", fake_openai_client)
    pipeline = RagPipeline(
        embedding_service=EmbeddingService(provider="local"),
        openai_api_key="sk-openai-test-key",
        chat_model="gpt-test",
        grok_api_key="xai-test-key-value",
        grok_chat_model="grok-test",
    )
    response, model, provider = pipeline._create_chat_completion(messages=[])

    assert response.choices == []
    assert calls == [("grok", "grok-test"), ("openai", "gpt-test")]
    assert (model, provider) == ("gpt-test", "openai")


def test_chat_history_schema_migrates_structured_result_fields(tmp_path):
    database_path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(database_path) as conn:
        conn.execute(
            """
            CREATE TABLE users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                username VARCHAR(80) NOT NULL UNIQUE,
                email VARCHAR(255) NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT INTO users (username, email, password_hash)
            VALUES ('legacy', 'legacy@example.com', 'old-hash')
            """
        )
        conn.execute(
            """
            CREATE TABLE chat_history (
                chat_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                file_id INTEGER NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            INSERT INTO chat_history (user_id, file_id, question, answer)
            VALUES (1, 1, 'old question', 'old answer')
            """
        )

    database = Database(str(database_path))
    turns = database.get_chat_history(user_id=1, file_id=1)
    assert turns[0]["intent"] == "general"
    assert turns[0]["supporting_data"] is None
    legacy_user = database.get_user_by_email("legacy@example.com")
    assert legacy_user["username"] == "legacy"




def test_authenticated_session_has_idle_and_absolute_expiry(app_client):
    _register_and_login(app_client)

    with app_client.session_transaction() as browser_session:
        assert browser_session.permanent is True
        assert "auth_time" in browser_session

    assert app_client.application.config["SESSION_IDLE_TIMEOUT_MINUTES"] == 5
    assert (
        app_client.application.config["PERMANENT_SESSION_LIFETIME"].total_seconds()
        == 5 * 60
    )
    me_response = app_client.get("/api/auth/me")
    assert "Expires=" in me_response.headers["Set-Cookie"]

    with app_client.session_transaction() as browser_session:
        browser_session["auth_time"] = (
            time.time()
            - app_client.application.config["SESSION_ABSOLUTE_TIMEOUT_HOURS"] * 3600
            - 1
        )

    expired_response = app_client.get("/api/files")
    assert expired_response.status_code == 401
    assert "Session expired" in expired_response.get_json()["error"]
    assert app_client.get("/api/auth/me").get_json()["user"] is None


def test_authenticated_session_has_idle_expiry(app_client):
    _register_and_login(app_client)

    with app_client.session_transaction() as browser_session:
        browser_session["last_activity"] = (
            time.time()
            - app_client.application.config["SESSION_IDLE_TIMEOUT_MINUTES"] * 60
            - 1
        )

    expired_response = app_client.get("/api/files")
    assert expired_response.status_code == 401
    assert "Session expired" in expired_response.get_json()["error"]
    assert app_client.get("/api/auth/me").get_json()["user"] is None


def test_file_validation_errors(app_client):
    _register_and_login(app_client)

    # Unsupported extension
    res = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"hello"), "notes.txt")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 400
    assert "Unsupported file format" in res.get_json()["error"]

    # Empty file
    res = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b""), "empty.xlsx")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 400
    assert "empty" in res.get_json()["error"].lower()

    # Spoofed .xlsx content
    res = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(b"not-a-zip-excel-file"), "fake.xlsx")},
        content_type="multipart/form-data",
    )
    assert res.status_code == 400
    assert "Invalid .xlsx" in res.get_json()["error"]


def test_upload_preview_and_all_question_types(app_client):
    _register_and_login(app_client)
    excel_bytes = _make_sample_excel_bytes()

    upload_res = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(excel_bytes), "company_data.xlsx")},
        content_type="multipart/form-data",
    )
    assert upload_res.status_code == 201
    payload = upload_res.get_json()
    file_id = payload["file"]["file_id"]
    assert payload["preview"]["sheet_count"] == 2
    assert payload["preview"]["total_rows"] == 7

    # Preview endpoint
    prev_res = app_client.get(f"/api/files/{file_id}/preview")
    assert prev_res.status_code == 200
    assert prev_res.get_json()["preview"]["sheets"][0]["sheet_name"] == "Employees"

    queries_and_expected = [
        ("Explain this Excel file.", "Employees"),
        ("How many records are available?", "7 record(s)"),
        ("Find Rahul's details.", "Rahul"),
        ("Show all employees from IT.", "Found 2 matching record(s)"),
        ("What is the average salary?", "75,000"),
        ("Who has the highest marks?", "Anita"),
        ("Which product has the lowest price?", "Widget B"),
        ("Compare sales between regions.", "North"),
        ("Summarize this Excel sheet.", "Workbook Overview"),
        ("Which columns contain empty values?", "Notes: 2 empty"),
    ]

    responses_by_q = {}
    for question, expected_substring in queries_and_expected:
        chat_res = app_client.post(
            "/api/chat",
            json={"file_id": file_id, "question": question},
        )
        assert chat_res.status_code == 200, f"Failed for {question}: {chat_res.get_json()}"
        body = chat_res.get_json()
        responses_by_q[question] = body
        assert expected_substring in body["answer"], f"Missing '{expected_substring}' in: {body['answer']}"

    # Verify concise, query-only outputs (no noisy unrelated rows)
    rahul_res = responses_by_q["Find Rahul's details."]
    assert len(rahul_res["sources"]) == 1
    assert rahul_res["sources"][0]["row_number"] == 2
    assert "Anita" not in rahul_res["answer"]

    it_res = responses_by_q["Show all employees from IT."]
    assert it_res["intent"] == "search_filter"
    assert len(it_res["supporting_data"]["rows"]) == 2
    assert {r["Name"] for r in it_res["supporting_data"]["rows"]} == {"Rahul", "Vikram"}

    avg_res = responses_by_q["What is the average salary?"]
    assert avg_res["intent"] == "mean"
    assert len(avg_res["sources"]) == 1
    assert avg_res["sources"][0]["row_number"] is None
    assert avg_res["supporting_data"] is None
    assert responses_by_q["Compare sales between regions."]["intent"] == "comparison"
    assert responses_by_q["Which columns contain empty values?"]["intent"] == "missing_data"

    # Unsupported / unrelated question (FR-19)
    unsupported_res = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "What is the capital of Mars in 2099?"},
    )
    assert unsupported_res.status_code == 200
    assert "could not find" in unsupported_res.get_json()["answer"].lower()

    # Empty question validation (FR-18)
    bad_chat = app_client.post("/api/chat", json={"file_id": file_id, "question": "   "})
    assert bad_chat.status_code == 400

    # Chat history check (FR-16)
    hist_res = app_client.get(f"/api/chat/history/{file_id}")
    assert hist_res.status_code == 200
    assert len(hist_res.get_json()["history"]) == len(queries_and_expected) + 1


def test_user_data_isolation_and_delete(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "VECTOR_DB_FOLDER": str(tmp_path / "vector_db"),
            "DATABASE_PATH": str(tmp_path / "db" / "isolation.db"),
            "EMBEDDING_PROVIDER": "local",
        }
    )
    client_a = app.test_client()
    client_b = app.test_client()

    _register_and_login(client_a, username="usera", email="a@example.com")
    _register_and_login(client_b, username="userb", email="b@example.com")

    excel_bytes = _make_sample_excel_bytes()
    upload_res = client_a.post(
        "/api/upload",
        data={"file": (io.BytesIO(excel_bytes), "secret_a.xlsx")},
        content_type="multipart/form-data",
    )
    assert upload_res.status_code == 201
    file_id_a = upload_res.get_json()["file"]["file_id"]

    # User B cannot list, preview, chat with, view history of, or delete User A's file
    assert client_b.get("/api/files").get_json()["files"] == []
    assert client_b.get(f"/api/files/{file_id_a}/preview").status_code == 404
    assert client_b.post("/api/chat", json={"file_id": file_id_a, "question": "Hi"}).status_code == 404
    assert client_b.get(f"/api/chat/history/{file_id_a}").status_code == 404
    assert client_b.delete(f"/api/files/{file_id_a}").status_code == 404

    # User A can delete their own file cleanly
    del_res = client_a.delete(f"/api/files/{file_id_a}")
    assert del_res.status_code == 200
    assert client_a.get("/api/files").get_json()["files"] == []


def test_pandas_sandbox_security():
    df = pd.DataFrame({"a": [1, 2, 3], "b": [10, 20, 30]})
    sheets = {"Sheet1": df}

    assert execute_safe_pandas_code("result = df['b'].mean()", sheets) == 20.0

    for unsafe in [
        "import os\nresult = os.listdir('.')",
        "result = open('/etc/passwd').read()",
        "result = df.__class__.__bases__",
        "result = eval('1+1')",
    ]:
        with pytest.raises(UnsafeCodeError):
            execute_safe_pandas_code(unsafe, sheets)


def test_openai_hybrid_mode_with_mock_client(openai_app_client):
    _register_and_login(openai_app_client, username="openaiuser", email="oai@example.com")
    excel_bytes = _make_sample_excel_bytes()

    up = openai_app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(excel_bytes), "oai_test.xlsx")},
        content_type="multipart/form-data",
    )
    assert up.status_code == 201
    assert up.get_json()["embedding_provider"] == "openai"
    file_id = up.get_json()["file"]["file_id"]

    chat_res = openai_app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "What is the average salary?"},
    )
    assert chat_res.status_code == 200
    body = chat_res.get_json()
    assert body["mode"] == "pandas_exact"
    assert body["pandas_used"] is True
    assert len(body["sources"]) > 0

    rag_res = openai_app_client.post(
        "/api/chat",
        json={
            "file_id": file_id,
            "question": "What does the workbook say about Rahul?",
        },
    )
    assert rag_res.status_code == 200
    rag_body = rag_res.get_json()
    assert rag_body["intent"] == "retrieval"
    assert rag_body["mode"] == "openai_hybrid"
    assert any(source["match_type"] == "faiss_rag" for source in rag_body["sources"])
    assert "Sheet: Employees | Row: 2" in rag_body["answer"]
    usage = openai_app_client.get("/api/usage").get_json()
    assert usage["total_tokens"] > 0
    assert usage["total_calls"] >= 2
    assert any(
        row["model"] == "gpt-4o-mini" for row in usage["breakdown"]
    )

    unrelated = openai_app_client.post(
        "/api/chat",
        json={
            "file_id": file_id,
            "question": "What is the company's stock exchange?",
        },
    ).get_json()
    assert unrelated["intent"] == "no_match"
    assert unrelated["sources"] == []
    assert unrelated["supporting_data"] is None
    assert unrelated["chart"] is None
    assert unrelated["query_suggestions"]
    assert unrelated["chart_suggestions"]

    unrelated_match = openai_app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "What is Moon sales?"},
    ).get_json()
    assert unrelated_match["intent"] == "no_match"
    assert unrelated_match["sources"] == []
    assert "could not find matching data" in unrelated_match["answer"].lower()


def test_entity_count_and_month_field_projection(app_client):
    _register_and_login(app_client, username="finance", email="fin@example.com")

    buf = io.BytesIO()
    clients_df = pd.DataFrame(
        [
            {"Client Name": "Conscendo Inc", "Sales": 6343500.0546, "Bench Cost": 2526311.57},
            {"Client Name": "Focal CXM Pvt Ltd", "Sales": 1450537.0, "Bench Cost": 577679.25},
            {"Client Name": "Conscendo Inc", "Sales": 100000.0, "Bench Cost": 50000.0},
            {"Client Name": "Total", "Sales": 7894037.05, "Bench Cost": 3153990.82},
        ]
    )
    emp_summary_df = pd.DataFrame(
        [
            {"Emp ID": "P0246", "Department": "Delivery", "Role": "Consultant", "Sales": 999999},
        ]
    )
    monthly_df = pd.DataFrame(
        [
            {"Emp ID": "P0246", "Month": "Mar-25", "Client": "Conscendo Inc", "Cost": 40000, "Sales": 70000, "Bench Cost": 1234},
            {"Emp ID": "P0246", "Month": "Apr-25", "Client": "Conscendo Inc", "Cost": 52000, "Sales": 95000, "Bench Cost": 1500},
            {"Emp ID": "P0246", "Month": "May-25", "Client": "Focal CXM Pvt Ltd", "Cost": 48000, "Sales": 88000, "Bench Cost": 1100},
            {"Emp ID": "P0300", "Month": "Apr-25", "Client": "Conscendo Inc", "Cost": 30000, "Sales": 60000, "Bench Cost": 900},
        ]
    )
    cost_only_df = pd.DataFrame(
        [
            {"Emp ID": "P0246", "Month": "Apr-25", "Cost": 37723},
            {"Emp ID": "P0246", "Month": "May-25", "Cost": 42000},
        ]
    )
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        clients_df.to_excel(writer, sheet_name="Clients Breakdown", index=False)
        emp_summary_df.to_excel(writer, sheet_name="Del, Del+Pre & Con", index=False)
        monthly_df.to_excel(writer, sheet_name="Support, Sales, Presales & Mgmt", index=False)
        cost_only_df.to_excel(writer, sheet_name="Delivery Bench & Marketing", index=False)
    buf.seek(0)

    up = app_client.post(
        "/api/upload",
        data={"file": (buf, "financials.xlsx")},
        content_type="multipart/form-data",
    )
    assert up.status_code == 201
    file_id = up.get_json()["file"]["file_id"]

    # 1. Distinct entity counting ("how many clients are there?")
    q1 = app_client.post("/api/chat", json={"file_id": file_id, "question": "how many clients are there?"})
    assert q1.status_code == 200
    ans1 = q1.get_json()["answer"]
    assert "2 unique Client Name" in ans1
    assert "Conscendo Inc" in ans1
    assert "Focal CXM Pvt Ltd" in ans1
    assert "Total" not in ans1
    assert "Bench Cost" not in ans1
    assert q1.get_json()["supporting_data"] is None

    # 2. Entity + Month + Specific Columns ("P0246 give me thsi employee april month cost AND SALES")
    q2 = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "P0246   give me thsi employee april month cost AND SALES"},
    )
    assert q2.status_code == 200
    b2 = q2.get_json()
    assert "52,000" in b2["answer"]
    assert "95,000" in b2["answer"]
    assert "Cost: 52,000" in b2["answer"]
    assert "Sales: 95,000" in b2["answer"]
    assert "89,723" not in b2["answer"]
    assert "Bench Cost" not in b2["answer"]
    assert "Mar-25" not in b2["answer"]
    assert "May-25" not in b2["answer"]
    assert "999,999" not in b2["answer"]
    assert len(b2["sources"]) == 1
    assert b2["sources"][0]["row_number"] == 3
    assert b2["sources"][0]["sheet_name"] == "Support, Sales, Presales & Mgmt"

    # Wrong month, misspelled field, and unmatched identifier must never return
    # a plausible row from a different month or a semantically similar column.
    missing_month = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "P0246 November cost and sales"},
    ).get_json()
    assert "could not find matching data" in missing_month["answer"].lower()
    assert missing_month["sources"] == []
    assert missing_month["supporting_data"] is None
    assert missing_month["query_suggestions"]

    misspelled_field = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "P0246 April saless and cost"},
    ).get_json()
    assert "could not find matching data" in misspelled_field["answer"].lower()
    assert "did you mean" in misspelled_field["answer"].lower()
    assert misspelled_field["supporting_data"] is None

    unknown_id = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "P0247 April cost and sales"},
    ).get_json()
    assert "could not find matching data" in unknown_id["answer"].lower()
    assert "close id/code match" in unknown_id["answer"].lower()
    assert unknown_id["query_suggestions"] == [
        "P0246 April cost and sales"
    ]


def test_preview_rows_are_available_in_chunks(app_client):
    _register_and_login(app_client, username="previewuser", email="preview@example.com")
    app_client.application.config["MAX_PREVIEW_ROWS"] = 2
    upload_res = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(_make_sample_excel_bytes()), "preview.xlsx")},
        content_type="multipart/form-data",
    )
    assert upload_res.status_code == 201
    file_id = upload_res.get_json()["file"]["file_id"]

    first_page = app_client.get(f"/api/files/{file_id}/preview")
    first_sheet = first_page.get_json()["preview"]["sheets"][0]
    assert [row["_excel_row"] for row in first_sheet["preview_rows"]] == [2, 3]
    assert first_sheet["has_more"] is True

    second_page = app_client.get(
        f"/api/files/{file_id}/preview/sheets/0/rows?offset=2&limit=2"
    )
    chunk = second_page.get_json()["chunk"]
    assert [row["_excel_row"] for row in chunk["rows"]] == [4, 5]
    assert chunk["has_more"] is False
    assert chunk["total_rows"] == 4

    previous_page = app_client.get(
        f"/api/files/{file_id}/preview/sheets/0/rows?offset=0&limit=2"
    )
    assert previous_page.get_json()["chunk"]["rows"] == first_sheet["preview_rows"]

    assert app_client.get(
        f"/api/files/{file_id}/preview/sheets/0/rows?offset=-1&limit=2"
    ).status_code == 400
    assert app_client.get(
        f"/api/files/{file_id}/preview/sheets/99/rows"
    ).status_code == 404


def test_month_specific_metric_columns_return_only_the_requested_month(app_client):
    _register_and_login(app_client, username="monthly", email="monthly@example.com")
    buf = io.BytesIO()
    pd.DataFrame(
        [
            {
                "Employee Code": "P0246",
                "April Sales": 3647263,
                "April Cost": 37723,
                "May Sales": 100000,
                "May Cost": 50000,
            },
            {
                "Employee Code": "P0300",
                "April Sales": 200000,
                "April Cost": 20000,
                "May Sales": 300000,
                "May Cost": 30000,
            },
        ]
    ).to_excel(buf, sheet_name="Monthly", index=False, engine="openpyxl")
    buf.seek(0)

    upload = app_client.post(
        "/api/upload",
        data={"file": (buf, "monthly.xlsx")},
        content_type="multipart/form-data",
    )
    assert upload.status_code == 201
    file_id = upload.get_json()["file"]["file_id"]

    result = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "P0246 April sales and cost"},
    ).get_json()
    assert "Sales: 3,647,263" in result["answer"]
    assert "Cost: 37,723" in result["answer"]
    assert "May" not in result["answer"]
    assert result["intent"] == "filtered_fields"
    assert result["supporting_data"]["rows"] == [
        {
            "Sheet": "Monthly",
            "Row": 2,
            "April Sales": 3647263,
            "April Cost": 37723,
        }
    ]
    history = app_client.get(f"/api/chat/history/{file_id}").get_json()["history"]
    assert history[0]["intent"] == "filtered_fields"
    assert history[0]["supporting_data"] == result["supporting_data"]

    not_found = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "P0246 June sales and cost"},
    ).get_json()
    assert "could not find matching data" in not_found["answer"].lower()


def _conscendo_workbook_bytes() -> bytes:
    """Load the Conscendo regression workbook if present, else build a matching multi-sheet fixture."""
    path = os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "uploads",
        "user_1",
        "1_Conscendo_2026-2027_FY_Web_app_Apr-Oct_2026_5.xlsx",
    )
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read()

    buf = io.BytesIO()
    monthly_df = pd.DataFrame(
        [
            {"Sl. No.": 1, "Month": "April", "Delivery Sales": 8578451.28, "Total sales ": 9400762.90, "Profit": -10973921.69},
            {"Sl. No.": 2, "Month": "May", "Delivery Sales": 16091821.81, "Total sales ": 17747740.37, "Profit": -6883604.39},
            {"Sl. No.": 3, "Month": "June", "Delivery Sales": 33085382.08, "Total sales ": 37889537.79, "Profit": 14012923.91},
            {"Sl. No.": 4, "Month": "July", "Delivery Sales": 23159305.66, "Total sales ": 26001824.30, "Profit": 3337271.47},
            {"Sl. No.": 5, "Month": "August", "Delivery Sales": 30650678.64, "Total sales ": 32449435.39, "Profit": 9610617.12},
            {"Sl. No.": 6, "Month": "September", "Delivery Sales": 14613140.38, "Total sales ": 16713980.32, "Profit": -4963934.68},
            {"Sl. No.": 7, "Month": "October", "Delivery Sales": 28443330.53, "Total sales ": 31478405.81, "Profit": 9958803.80},
        ]
    )
    clients_df = pd.DataFrame(
        [
            {"Client Name": "Diensten Tech Limited", "Sales": 44645855.95, "Gross Margin": 5000000.0},
            {"Client Name": "CloUD23 PTY LTD", "Sales": 43556330.63, "Gross Margin": 7512471.0},
            {"Client Name": "Cloud23 Pty Ltd Consultant", "Sales": 1200000.0, "Gross Margin": 200000.0},
            {"Client Name": "HEADWAY TECH SOLUTIONS PRIVATE LIMITED", "Sales": 12573711.50, "Gross Margin": 1500000.0},
            {"Client Name": "Quality Matrix Inc", "Sales": 11148303.05, "Gross Margin": 2137177.0},
            {"Client Name": "Ascendion Engineering Private Limited", "Sales": 9099690.00, "Gross Margin": 1100000.0},
        ]
    )
    mgmt_df = pd.DataFrame(
        [
            {"Sl. No.": 1, "Particulars": "Gross Revenue (A)", "Amount": 171681686.88, "Percentage": 1.0},
            {"Sl. No.": 10, "Particulars": "Net Business Margin (J=E-F-G-H-I)", "Amount": -55092585.94, "Percentage": -0.3209},
        ]
    )
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        monthly_df.to_excel(writer, sheet_name="Monthly Breakdown", index=False)
        clients_df.to_excel(writer, sheet_name="Clients Breakdown", index=False)
        mgmt_df.to_excel(writer, sheet_name="Management Profitability", index=False)
    buf.seek(0)
    return buf.read()


def test_conscendo_aggregations_ranking_and_charts(app_client):
    _register_and_login(app_client, username="conscendo", email="conscendo@example.com")
    wb_bytes = _conscendo_workbook_bytes()

    up = app_client.post(
        "/api/upload",
        data={"file": (io.BytesIO(wb_bytes), "Conscendo_2026-2027_FY_Web_app_Apr-Oct_2026_5.xlsx")},
        content_type="multipart/form-data",
    )
    assert up.status_code == 201
    file_id = up.get_json()["file"]["file_id"]

    # 1.1 Monthly sales aggregation
    r1 = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "Calculate the total sales for each month using the Monthly Breakdown sheet."},
    ).get_json()
    assert r1["intent"] == "groupby"
    assert len(r1["supporting_data"]["rows"]) == 7
    assert "9,400,762.9" in r1["answer"]
    assert "37,889,537.79" in r1["answer"]
    assert "31,478,405.81" in r1["answer"]

    # 1.2 Highest revenue month
    r2 = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "Which month has the maximum Total sales?"},
    ).get_json()
    assert r2["intent"] == "max"
    assert "June" in r2["answer"]
    assert "37,889,537.79" in r2["answer"]
    assert "Monthly Breakdown" in r2["answer"]

    # 2.1 Client sales breakdown
    r3 = app_client.post(
        "/api/chat",
        json={"file_id": file_id, "question": "Show the total sales for each client from the Clients Breakdown sheet."},
    ).get_json()
    assert r3["intent"] == "groupby"
    assert len(r3["supporting_data"]["rows"]) >= 6
    assert "Diensten Tech Limited" in r3["answer"]

    # 2.2 Top 5 clients + variations (preserving distinct Cloud23 entities)
    for rank_q in [
        "List the top 5 clients ranked by total sales.",
        "Highest-revenue clients.",
        "Show the best-performing clients.",
    ]:
        r4 = app_client.post("/api/chat", json={"file_id": file_id, "question": rank_q}).get_json()
        assert r4["intent"] == "top_n", f"Wrong intent for {rank_q}: {r4}"
        assert len(r4["supporting_data"]["rows"]) == 5
        assert "Diensten Tech Limited" in r4["answer"]
        assert "CloUD23 PTY LTD" in r4["answer"]

    # 7. Existing regression checks
    gross = app_client.post("/api/chat", json={"file_id": file_id, "question": "What is the total gross revenue?"}).get_json()
    assert "171,681,686.88" in gross["answer"]

    net = app_client.post("/api/chat", json={"file_id": file_id, "question": "What is the net business margin?"}).get_json()
    assert "-55,092,585.94" in net["answer"]

    # 3. Charts dashboard API (suggest per sheet + all 5 chart types)
    sug_all = app_client.get(f"/api/files/{file_id}/charts/suggest")
    assert sug_all.status_code == 200
    assert len(sug_all.get_json()["suggestions"]) >= 1

    sug_monthly = app_client.get(f"/api/files/{file_id}/charts/suggest?sheet=Monthly+Breakdown")
    assert sug_monthly.status_code == 200
    assert all(s["sheet"] == "Monthly Breakdown" for s in sug_monthly.get_json()["suggestions"])

    for chart_req in [
        {"chart_type": "bar", "sheet": "Monthly Breakdown", "x_col": "Month", "y_cols": ["Total sales"], "agg": "sum"},
        {"chart_type": "line", "sheet": "Monthly Breakdown", "x_col": "Month", "y_cols": ["Profit"], "agg": "sum"},
        {"chart_type": "pie", "sheet": "Monthly Breakdown", "x_col": "Month", "y_cols": ["Total sales"], "agg": "sum"},
        {"chart_type": "scatter", "sheet": "Clients Breakdown", "x_col": "Sales", "y_cols": ["Gross Margin"]},
        {"chart_type": "histogram", "sheet": "Clients Breakdown", "x_col": "Sales", "y_cols": []},
    ]:
        built = app_client.post(f"/api/files/{file_id}/charts/build", json=chart_req)
        assert built.status_code == 200, f"Chart failed {chart_req}: {built.get_json()}"
        assert "chartjs" in built.get_json()

    # Invalid same-axis bar chart returns clean 400 instead of 500
    bad_chart = app_client.post(
        f"/api/files/{file_id}/charts/build",
        json={"chart_type": "bar", "sheet": "Monthly Breakdown", "x_col": "Month", "y_cols": ["Month"], "agg": "sum"},
    )
    assert bad_chart.status_code == 400
    bad_pie = app_client.post(
        f"/api/files/{file_id}/charts/build",
        json={"chart_type": "pie", "sheet": "Monthly Breakdown", "x_col": "Month", "y_cols": ["Profit"], "agg": "sum"},
    )
    assert bad_pie.status_code == 400

    # 4. AI Chatbot chart generation prompts
    for prompt, expected_type, expected_y in [
        ("Create a bar chart of Total sales by Month.", "bar", ["Total sales"]),
        ("Create a line chart of Profit by Month.", "line", ["Profit"]),
        ("Create a line chart with both Total sales and Profit by Month.", "line", ["Total sales", "Profit"]),
        ("Show monthly revenue and profit trends.", "line", ["Total sales", "Profit"]),
    ]:
        ch_res = app_client.post("/api/chat", json={"file_id": file_id, "question": prompt})
        assert ch_res.status_code == 200
        body = ch_res.get_json()
        assert body["intent"] == "chart"
        assert body["chart"] is not None, f"No chart generated for: {prompt}"
        assert body["chart"]["chart_type"] == expected_type
        assert body["chart"]["sheet"] == "Monthly Breakdown"
        assert body["chart"]["x_col"] == "Month"
        assert body["chart"]["y_cols"] == expected_y
        assert len(body["chart"]["chartjs"]["data"]["labels"]) == 7
        assert len(body["chart"]["chartjs"]["data"]["datasets"]) == len(expected_y)


def test_analyzer_unit_handlers_and_precedence():
    from backend.chart_builder import build_chart, suggest_charts
    from backend.data_analyzer import DataAnalyzer

    da = DataAnalyzer()
    monthly_df = pd.DataFrame(
        [
            {"Month": "April", "Total sales": 9400762.90, "Profit": -10973921.69},
            {"Month": "May", "Total sales": 17747740.37, "Profit": -6883604.39},
            {"Month": "June", "Total sales": 37889537.79, "Profit": 14012923.91},
        ]
    )
    clients_df = pd.DataFrame(
        [
            {"Client Name": "Alpha Corp", "Sales": 500000},
            {"Client Name": "Beta LLC", "Sales": 1200000},
            {"Client Name": "Gamma Inc", "Sales": 250000},
        ]
    )
    tx_df = pd.DataFrame(
        [
            {"Month": "April", "Client Name": "Beta LLC", "Employee Code": "E001", "Sales": 9999999, "Cost": 1000},
            {"Month": "May", "Client Name": "Alpha Corp", "Employee Code": "E002", "Sales": 500000, "Cost": 2000},
        ]
    )
    sheets = {
        "Del, Del+Pre & Con": tx_df,
        "Monthly Breakdown": monthly_df,
        "Clients Breakdown": clients_df,
    }

    # Unit tests: _normalize_question_for_matching, _detect_groupby_dimension, _detect_top_n, _score_sheet_for_question
    assert "clients" in da._normalize_question_for_matching("Best 5 customers").lower()
    assert "sales" in da._normalize_question_for_matching("Month-wise revenue").lower()

    assert da._detect_groupby_dimension("Sales for each month.", monthly_df) == "Month"
    assert da._detect_groupby_dimension("Revenue every month.", monthly_df) == "Month"
    assert da._detect_groupby_dimension("Month-wise revenue.", monthly_df) == "Month"
    assert da._detect_groupby_dimension("Sales per month.", monthly_df) == "Month"
    assert da._detect_groupby_dimension("Client-wise sales.", clients_df) == "Client Name"
    assert da._detect_groupby_dimension("Revenue by client.", clients_df) == "Client Name"

    assert da._detect_top_n("Top 5 clients by sales.") == 5
    assert da._detect_top_n("Top 10 clients by sales.") == 10
    assert da._detect_top_n("Five highest-revenue clients.") == 5
    assert da._detect_top_n("Best 5 customers.") == 5
    assert da._detect_top_n("Top clients by total sales.") == 5

    assert da._score_sheet_for_question("Sales for each month", "Monthly Breakdown", monthly_df, ["Total sales"]) > (
        da._score_sheet_for_question("Sales for each month", "Del, Del+Pre & Con", tx_df, ["Sales"])
    )

    # Handler precedence: explicit sheet name containing "Breakdown" must not hijack max query
    res_max_explicit = da.analyze_question(
        "Which month generated the highest Total sales in the Monthly Breakdown sheet?",
        sheets,
    )
    assert res_max_explicit["intent"] == "max"
    assert "June" in res_max_explicit["summary"]
    assert "37,889,537.79" in res_max_explicit["summary"]

    # Implicit monthly queries select Monthly Breakdown
    for q in [
        "Total sales for each month.", "Sales for each month.", "Monthly sales breakdown.",
        "Month-wise revenue.", "Sales per month.", "Revenue each month.", "Revenue every month.",
    ]:
        r = da.analyze_question(q, sheets)
        assert r["intent"] == "groupby", f"Expected groupby for {q}, got {r}"
        assert r["sheets_used"] == ["Monthly Breakdown"]
        assert len(r["supporting_table"]["rows"]) == 3

    customer_count = da.analyze_question("How many customers are there?", sheets)
    assert customer_count["intent"] == "entity_count"
    assert "3 unique Client Name" in customer_count["summary"]

    most_revenue = da.analyze_question("Which month had the most revenue?", sheets)
    assert most_revenue["intent"] == "max"
    assert "June" in most_revenue["summary"]

    res_max_implicit = da.analyze_question("Highest sales month.", sheets)
    assert res_max_implicit["intent"] == "max"
    assert res_max_implicit["sheets_used"] == ["Monthly Breakdown"]
    assert "June" in res_max_implicit["summary"]

    # Client-level groupby & ranking
    for q in ["Sales for each client.", "Client-wise sales.", "Revenue by client."]:
        r = da.analyze_question(q, sheets)
        assert r["intent"] == "groupby"
        assert r["sheets_used"] == ["Clients Breakdown"]

    for q in ["Top 5 clients by sales.", "Five highest-revenue clients.", "Best 5 customers.", "Top clients by total sales."]:
        r = da.analyze_question(q, sheets)
        assert r["intent"] == "top_n"
        assert r["sheets_used"] == ["Clients Breakdown"]
        assert "Beta LLC" in r["summary"]

    # Highest and lowest client sales
    min_max = da.analyze_question("Highest and lowest client sales.", sheets)
    assert min_max["intent"] == "min_max"
    assert min_max["sheets_used"] == ["Clients Breakdown"]
    assert "Beta LLC" in min_max["summary"]
    assert "Gamma Inc" in min_max["summary"]
    assert len(min_max["supporting_table"]["rows"]) == 2

    # Fallback on unknown dimension returns controlled no_match
    unknown = da.analyze_question("Sales for each nonexistent_dimension.", sheets)
    assert unknown["intent"] == "no_match"
    assert "could not find" in unknown["summary"].lower()

    unsorted_periods = {
        "Monthly": pd.DataFrame(
            {"Month": ["March", "January", "February"], "Sales": [3, 1, 2]}
        )
    }
    line = build_chart(
        unsorted_periods, "line", "Monthly", "Month", ["Sales"]
    )
    assert line["chartjs"]["data"]["labels"] == ["January", "February", "March"]
    assert line["chartjs"]["data"]["datasets"][0]["data"] == [1, 2, 3]

    many_categories = {
        "Clients": pd.DataFrame(
            {"Client": [f"Client {i}" for i in range(13)], "Sales": [i + 1 for i in range(13)]}
        )
    }
    pie = build_chart(many_categories, "pie", "Clients", "Client", ["Sales"])
    pie_labels = pie["chartjs"]["data"]["labels"]
    assert len(pie_labels) == 12
    assert pie_labels[-1] == "Other (remaining)"
    assert pie["chartjs"]["data"]["datasets"][0]["data"][-1] == 3

    negative_pie = {
        "Clients": pd.DataFrame({"Client": ["Alpha", "Beta"], "Profit": [100, -20]})
    }
    with pytest.raises(ValueError, match="cannot represent negative values"):
        build_chart(negative_pie, "pie", "Clients", "Client", ["Profit"])
    assert not any(
        suggestion["type"] == "pie"
        for suggestion in suggest_charts(negative_pie)
    )

    with pytest.raises(ValueError, match="Aggregation must be"):
        build_chart(unsorted_periods, "line", "Monthly", "Month", ["Sales"], agg="median")
