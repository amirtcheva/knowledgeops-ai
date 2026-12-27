import api
import storage


def sample_run(run_id="run-123"):
    return {
        "run_id": run_id,
        "workflow": "research_and_quality_review",
        "status": "completed",
        "started_at": "2026-12-27T10:00:00+00:00",
        "completed_at": "2026-12-27T10:00:01+00:00",
        "answer": "Use MFA. [Source: policy.pdf]",
        "sources": [{"source": "policy.pdf", "text": "Use MFA.", "score": 0.9}],
        "stages": [{"name": "research", "status": "completed", "duration_ms": 2}],
        "quality": {"passed": True, "citations_found": ["policy.pdf"]},
        "metrics": {"retrieved_chunks": 1, "elapsed_ms": 10},
        "plan": {"queries": ["MFA policy"], "used_fallback": False},
    }


def test_workflow_run_round_trips_through_sqlite(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "test.db"))
    run = sample_run()

    storage.save_workflow_run(run, "What does the policy require?")

    assert storage.get_workflow_run("run-123") == {
        **run,
        "question": "What does the policy require?",
    }
    listed = storage.list_workflow_runs()
    assert len(listed) == 1
    assert listed[0]["run_id"] == "run-123"
    assert listed[0]["question"] == "What does the policy require?"
    assert listed[0]["quality"] == run["quality"]
    assert listed[0]["metrics"] == run["metrics"]


def test_workflow_history_paginates_newest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "test.db"))
    storage.save_workflow_run(sample_run("first"), "First question")
    storage.save_workflow_run(sample_run("second"), "Second question")

    first_page = storage.list_workflow_runs(limit=1, offset=0)
    second_page = storage.list_workflow_runs(limit=1, offset=1)

    assert len(first_page) == 1
    assert len(second_page) == 1
    assert first_page[0]["run_id"] == "second"
    assert second_page[0]["run_id"] == "first"


def test_get_workflow_run_returns_none_for_unknown_id(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "test.db"))

    assert storage.get_workflow_run("missing") is None


def test_workflow_history_endpoint_returns_paginated_runs(monkeypatch):
    expected = [{"run_id": "run-123", "question": "What is the policy?"}]
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "list_workflow_runs", lambda limit, offset, **kwargs: expected)

    from fastapi.testclient import TestClient
    with TestClient(api.app) as client:
        response = client.get("/workflows/runs?limit=5&offset=10")

    assert response.status_code == 200
    assert response.json() == {"runs": expected, "limit": 5, "offset": 10}


def test_workflow_history_endpoint_validates_pagination(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)

    from fastapi.testclient import TestClient
    with TestClient(api.app) as client:
        response = client.get("/workflows/runs?limit=500")

    assert response.status_code == 422


def test_workflow_detail_endpoint_returns_saved_run(monkeypatch):
    expected = {**sample_run(), "question": "What does the policy require?"}
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "get_workflow_run", lambda run_id, **kwargs: expected if run_id == "run-123" else None)

    from fastapi.testclient import TestClient
    with TestClient(api.app) as client:
        response = client.get("/workflows/runs/run-123")

    assert response.status_code == 200
    assert response.json() == expected


def test_workflow_detail_endpoint_returns_404_for_unknown_run(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "get_workflow_run", lambda run_id, **kwargs: None)

    from fastapi.testclient import TestClient
    with TestClient(api.app) as client:
        response = client.get("/workflows/runs/missing")

    assert response.status_code == 404



def test_workflow_history_migrates_existing_database_for_research_plans(tmp_path, monkeypatch):
    import sqlite3

    database_path = tmp_path / "legacy.db"
    monkeypatch.setattr(storage, "DB_PATH", str(database_path))
    with sqlite3.connect(database_path) as connection:
        connection.execute("""
            CREATE TABLE workflow_runs (
                run_id TEXT PRIMARY KEY,
                workflow TEXT NOT NULL,
                question TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                answer TEXT NOT NULL,
                sources_json TEXT NOT NULL,
                stages_json TEXT NOT NULL,
                quality_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

    storage.initialize_database()
    storage.save_workflow_run(sample_run(), "What does the policy require?")

    assert storage.get_workflow_run("run-123")["plan"] == {
        "queries": ["MFA policy"],
        "used_fallback": False,
    }
