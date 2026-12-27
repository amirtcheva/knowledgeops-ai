import api
import storage


def sample_evaluation(run_id="eval-123"):
    report = {
        "dataset_size": 1,
        "top_k": 3,
        "metrics": {"overall_case_pass_rate": 1.0, "hit_rate_at_k": 1.0},
        "results": [{"id": "case-1", "question": "What is required?", "passed": True}],
        "evaluation_scope": "retrieval_only",
        "notes": [],
    }
    return {
        "run_id": run_id,
        "evaluation_type": "retrieval",
        "status": "completed",
        "started_at": "2026-12-27T10:00:00+00:00",
        "completed_at": "2026-12-27T10:00:01+00:00",
        "dataset_size": 1,
        "top_k": 3,
        "report": report,
    }


def test_evaluation_run_round_trips_through_sqlite(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "test.db"))
    run = sample_evaluation()

    storage.save_evaluation_run(run)

    assert storage.get_evaluation_run("eval-123") == {
        **{key: value for key, value in run.items() if key != "report"},
        "metrics": run["report"]["metrics"],
        "report": run["report"],
    }
    listed = storage.list_evaluation_runs()
    assert len(listed) == 1
    assert listed[0]["run_id"] == "eval-123"
    assert listed[0]["metrics"] == run["report"]["metrics"]


def test_evaluation_history_paginates_newest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "test.db"))
    storage.save_evaluation_run(sample_evaluation("first"))
    storage.save_evaluation_run(sample_evaluation("second"))

    assert storage.list_evaluation_runs(limit=1, offset=0)[0]["run_id"] == "second"
    assert storage.list_evaluation_runs(limit=1, offset=1)[0]["run_id"] == "first"


def test_get_evaluation_run_returns_none_for_unknown_id(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "test.db"))
    assert storage.get_evaluation_run("missing") is None


def test_evaluation_endpoint_persists_report(monkeypatch):
    expected = {
        "dataset_size": 1,
        "metrics": {"overall_case_pass_rate": 1.0},
        "results": [{"id": "case-1", "passed": True}],
        "evaluation_scope": "retrieval_only",
        "notes": [],
    }
    saved = {}
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "load_documents", lambda *args, **kwargs: (["chunk"], ["policy.pdf"], object()))
    monkeypatch.setattr(api, "evaluate_retrieval", lambda *args, **kwargs: expected)
    monkeypatch.setattr(api, "save_evaluation_run", lambda run, **kwargs: saved.update(run))

    from fastapi.testclient import TestClient
    with TestClient(api.app) as client:
        response = client.post("/evaluations/run", json={
            "evaluation_type": "retrieval",
            "top_k": 3,
            "cases": [{"question": "What is required?", "relevant_sources": ["policy.pdf"]}],
        })

    assert response.status_code == 200
    assert response.json()["run_id"]
    assert response.json()["evaluation_type"] == "retrieval"
    assert saved["report"] == expected
    assert saved["top_k"] == 3


def test_evaluation_history_endpoints(monkeypatch):
    summary = [{"run_id": "eval-123", "evaluation_type": "retrieval", "metrics": {}}]
    detail = {**sample_evaluation(), "metrics": sample_evaluation()["report"]["metrics"]}
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "list_evaluation_runs", lambda limit, offset, **kwargs: summary)
    monkeypatch.setattr(api, "get_evaluation_run", lambda run_id, **kwargs: detail if run_id == "eval-123" else None)

    from fastapi.testclient import TestClient
    with TestClient(api.app) as client:
        listing = client.get("/evaluations/runs?limit=5&offset=10")
        found = client.get("/evaluations/runs/eval-123")
        missing = client.get("/evaluations/runs/missing")

    assert listing.status_code == 200
    assert listing.json() == {"runs": summary, "limit": 5, "offset": 10}
    assert found.status_code == 200
    assert found.json()["report"]["dataset_size"] == 1
    assert missing.status_code == 404


def test_evaluation_history_validates_pagination(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    from fastapi.testclient import TestClient
    with TestClient(api.app) as client:
        response = client.get("/evaluations/runs?limit=500")
    assert response.status_code == 422
