import numpy as np

import storage


def _run(run_id):
    return {
        "run_id": run_id,
        "workflow": "research_and_quality_review",
        "status": "needs_review",
        "started_at": "2026-12-27T00:00:00+00:00",
        "completed_at": "2026-12-27T00:00:01+00:00",
        "answer": "Evidence needs review.",
        "sources": [],
        "stages": [],
        "quality": {"passed": False},
        "metrics": {},
        "plan": {},
    }


def _evaluation(run_id):
    return {
        "run_id": run_id,
        "evaluation_type": "retrieval",
        "status": "completed",
        "started_at": "2026-12-27T00:00:00+00:00",
        "completed_at": "2026-12-27T00:00:01+00:00",
        "dataset_size": 1,
        "top_k": 3,
        "report": {"dataset_size": 1, "metrics": {"accuracy": 1.0}, "results": []},
    }


def _in_tenant(tenant_id, operation):
    token = storage.set_current_tenant(tenant_id)
    try:
        return operation()
    finally:
        storage.reset_current_tenant(token)


def test_documents_workflow_runs_evaluations_and_reviews_are_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))

    _in_tenant("tenant-a", lambda: storage.save_documents(
        ["Tenant A content"], ["shared-name.txt"], np.array([[0.1, 0.2]])
    ))
    _in_tenant("tenant-a", lambda: storage.save_workflow_run(
        _run("workflow-a"), "Tenant A question"
    ))
    _in_tenant("tenant-a", lambda: storage.save_workflow_review(
        "workflow-a", "approved", "Reviewed by tenant A"
    ))
    _in_tenant("tenant-a", lambda: storage.save_evaluation_run(_evaluation("evaluation-a")))

    assert _in_tenant("tenant-a", storage.load_documents)[0] == ["Tenant A content"]
    assert _in_tenant("tenant-a", lambda: storage.get_workflow_run("workflow-a"))["question"] == "Tenant A question"
    assert _in_tenant("tenant-a", lambda: storage.get_workflow_review("workflow-a"))["decision"] == "approved"
    assert _in_tenant("tenant-a", lambda: storage.get_evaluation_run("evaluation-a"))["run_id"] == "evaluation-a"

    assert _in_tenant("tenant-b", storage.load_documents)[0] == []
    assert _in_tenant("tenant-b", lambda: storage.get_workflow_run("workflow-a")) is None
    assert _in_tenant("tenant-b", lambda: storage.get_workflow_review("workflow-a")) is None
    assert _in_tenant("tenant-b", lambda: storage.get_evaluation_run("evaluation-a")) is None
