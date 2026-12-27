import pytest
from fastapi.testclient import TestClient

import api
import storage


def _run(run_id="run-1", status="needs_review"):
    return {
        "run_id": run_id,
        "workflow": "research_and_quality_review",
        "status": status,
        "started_at": "2026-12-27T00:00:00+00:00",
        "completed_at": "2026-12-27T00:00:01+00:00",
        "answer": "Evidence needs review.",
        "sources": [],
        "stages": [],
        "quality": {"passed": False},
        "metrics": {"retrieved_chunks": 0, "elapsed_ms": 1},
    }


def test_pending_reviews_only_returns_flagged_runs_without_decisions(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "reviews.db"))
    storage.save_workflow_run(_run("pending"), "Question needing review")
    storage.save_workflow_run(_run("approved"), "Already reviewed question")
    storage.save_workflow_review("approved", "approved", "Checked manually")

    pending = storage.list_pending_workflow_reviews()

    assert [item["run_id"] for item in pending] == ["pending"]
    assert pending[0]["question"] == "Question needing review"


def test_review_decision_is_persisted_and_cannot_be_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "reviews.db"))
    storage.save_workflow_run(_run(), "Question needing review")

    review = storage.save_workflow_review("run-1", "rejected", "Citation could not be verified.")

    assert review["run_id"] == "run-1"
    assert review["decision"] == "rejected"
    assert review["note"] == "Citation could not be verified."
    assert review["reviewed_at"]
    assert storage.get_workflow_review("run-1") == review
    with pytest.raises(ValueError, match="already has a review decision"):
        storage.save_workflow_review("run-1", "approved", "Second decision")


def test_completed_run_cannot_receive_human_review(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "reviews.db"))
    storage.save_workflow_run(_run(status="completed"), "Question")

    with pytest.raises(ValueError, match="needs_review"):
        storage.save_workflow_review("run-1", "approved")


def test_review_api_lists_pending_and_records_decision(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    run = _run()
    monkeypatch.setattr(api, "get_workflow_run", lambda run_id, **kwargs: run if run_id == "run-1" else None)
    monkeypatch.setattr(api, "list_pending_workflow_reviews", lambda limit, offset: [run])
    saved = {}
    monkeypatch.setattr(
        api, "save_workflow_review",
        lambda run_id, decision, note, reviewer_id: saved.update({
            "run_id": run_id, "decision": decision, "note": note, "reviewer_id": reviewer_id,
            "reviewed_at": "2026-12-27T00:00:02+00:00",
        }) or saved,
    )
    monkeypatch.setattr(api, "get_workflow_review", lambda run_id: saved or None)

    with TestClient(api.app) as client:
        pending = client.get("/workflows/reviews/pending")
        decision = client.post(
            "/workflows/runs/run-1/review",
            json={"decision": "approved", "note": "Evidence manually checked."},
        )
        detail = client.get("/workflows/runs/run-1")

    assert pending.status_code == 200
    assert pending.json()["runs"][0]["run_id"] == "run-1"
    assert decision.status_code == 200
    assert decision.json()["review"]["decision"] == "approved"
    assert detail.status_code == 200
    assert detail.json()["review"]["note"] == "Evidence manually checked."
    assert detail.json()["review"]["reviewer_id"] == "local-developer"


def test_review_api_rejects_missing_or_non_reviewable_runs(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "get_workflow_run", lambda run_id, **kwargs: None if run_id == "missing" else _run(status="completed"))

    with TestClient(api.app) as client:
        missing = client.post("/workflows/runs/missing/review", json={"decision": "approved"})
        completed = client.post("/workflows/runs/run-1/review", json={"decision": "approved"})

    assert missing.status_code == 404
    assert completed.status_code == 409



def test_existing_review_table_migrates_with_legacy_reviewer_identity(tmp_path, monkeypatch):
    import sqlite3

    database_path = tmp_path / "legacy-reviews.db"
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
        connection.execute("""
            CREATE TABLE workflow_reviews (
                run_id TEXT PRIMARY KEY,
                decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                note TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL,
                FOREIGN KEY(run_id) REFERENCES workflow_runs(run_id)
            )
        """)

    storage.initialize_database()
    storage.save_workflow_run(_run(), "Legacy review question")
    review = storage.save_workflow_review("run-1", "approved", "Migrated safely.")

    assert review["reviewer_id"] == "legacy"
