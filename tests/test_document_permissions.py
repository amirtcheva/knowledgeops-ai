import json

import numpy as np
from fastapi.testclient import TestClient

import api
import storage


def _seed_document(tenant_id, source, content, owner):
    token = storage.set_current_tenant(tenant_id)
    try:
        storage.save_documents(
            [content], [source], np.array([[0.1, 0.2, 0.3]]),
            owner_subject=owner,
        )
    finally:
        storage.reset_current_tenant(token)


def test_document_grants_filter_retrieval_and_support_revoke(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({
            "tenant-a": [
                {"key": "a" * 40, "subject": "alice", "role": "operator"},
                {"key": "b" * 40, "subject": "bob", "role": "viewer"},
                {"key": "c" * 40, "subject": "carol", "role": "operator"},
                {"key": "d" * 40, "subject": "admin", "role": "admin"},
            ]
        }),
    )
    _seed_document("tenant-a", "private.txt", "Alice's confidential notes.", "alice")

    with TestClient(api.app) as client:
        bob_before = client.get("/documents", headers={"X-API-Key": "b" * 40})
        alice_before = client.get("/documents", headers={"X-API-Key": "a" * 40})
        stranger_share = client.post(
            "/documents/private.txt/permissions",
            headers={"X-API-Key": "c" * 40},
            json={"subject": "bob", "permission": "read"},
        )
        unknown_subject_share = client.post(
            "/documents/private.txt/permissions",
            headers={"X-API-Key": "a" * 40},
            json={"subject": "unconfigured-user", "permission": "read"},
        )
        owner_share = client.post(
            "/documents/private.txt/permissions",
            headers={"X-API-Key": "a" * 40},
            json={"subject": "bob", "permission": "read"},
        )
        bob_after = client.get("/documents", headers={"X-API-Key": "b" * 40})
        bob_delete = client.delete(
            "/documents/private.txt", headers={"X-API-Key": "b" * 40}
        )
        owner_permissions = client.get(
            "/documents/private.txt/permissions", headers={"X-API-Key": "a" * 40}
        )
        revoke = client.delete(
            "/documents/private.txt/permissions/bob",
            headers={"X-API-Key": "a" * 40},
        )
        bob_after_revoke = client.get("/documents", headers={"X-API-Key": "b" * 40})
        admin_delete = client.delete(
            "/documents/private.txt", headers={"X-API-Key": "d" * 40}
        )

    assert bob_before.status_code == 200
    assert bob_before.json()["documents"] == []
    assert alice_before.json()["documents"] == [
        {"filename": "private.txt", "chunk_count": 1, "can_manage": True}
    ]
    assert stranger_share.status_code == 403
    assert unknown_subject_share.status_code == 422
    assert owner_share.status_code == 200
    assert {item["subject"] for item in owner_share.json()["permissions"]} == {"alice", "bob"}
    assert bob_after.json()["documents"] == [
        {"filename": "private.txt", "chunk_count": 1, "can_manage": False}
    ]
    assert bob_delete.status_code == 403
    assert owner_permissions.status_code == 200
    assert revoke.status_code == 200
    assert bob_after_revoke.json()["documents"] == []
    assert admin_delete.status_code == 200


def test_legacy_documents_remain_tenant_shared(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))
    token = storage.set_current_tenant("tenant-legacy")
    try:
        storage.save_documents(
            ["Legacy shared content."], ["legacy.txt"], np.array([[0.1, 0.2, 0.3]])
        )
        assert storage.load_documents(subject="viewer", role="viewer")[1] == ["legacy.txt"]
        assert storage.get_document_permissions("legacy.txt") == []
    finally:
        storage.reset_current_tenant(token)


def test_workflow_and_evaluation_history_are_principal_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))
    token = storage.set_current_tenant("tenant-history")
    workflow = {
        "run_id": "alice-run",
        "workflow": "research",
        "status": "completed",
        "started_at": "2026-12-27T00:00:00+00:00",
        "completed_at": "2026-12-27T00:00:01+00:00",
        "answer": "Private answer",
        "sources": [],
        "stages": [],
        "quality": {},
        "metrics": {},
        "plan": {},
    }
    evaluation = {
        "run_id": "alice-eval",
        "evaluation_type": "retrieval",
        "status": "completed",
        "started_at": "2026-12-27T00:00:00+00:00",
        "completed_at": "2026-12-27T00:00:01+00:00",
        "dataset_size": 1,
        "top_k": 5,
        "report": {"dataset_size": 1, "metrics": {"pass_rate": 1.0}},
    }
    try:
        storage.save_workflow_run(workflow, "Alice's question", owner_subject="alice")
        flagged = {**workflow, "run_id": "flagged-run", "status": "needs_review"}
        storage.save_workflow_run(flagged, "Review this answer", owner_subject="alice")
        storage.save_evaluation_run(evaluation, owner_subject="alice")
        assert storage.get_workflow_run(
            "flagged-run", subject="reviewer", role="reviewer"
        )["status"] == "needs_review"
        assert storage.list_workflow_runs(subject="bob", role="viewer") == []
        assert storage.get_workflow_run("alice-run", subject="bob", role="viewer") is None
        assert {run["run_id"] for run in storage.list_workflow_runs(subject="alice", role="operator")} == {
            "alice-run", "flagged-run"
        }
        assert storage.get_workflow_run("alice-run", subject="alice", role="operator")["answer"] == "Private answer"
        assert storage.list_evaluation_runs(subject="bob", role="viewer") == []
        assert storage.get_evaluation_run("alice-eval", subject="bob", role="viewer") is None
        assert storage.list_evaluation_runs(subject="alice", role="operator")[0]["run_id"] == "alice-eval"
    finally:
        storage.reset_current_tenant(token)
