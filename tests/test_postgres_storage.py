import os
import uuid

from storage import _postgres_tenant_schema

import numpy as np
import pytest

import storage


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="Set TEST_POSTGRES_URL to run PostgreSQL integration tests.",
)
def test_postgres_storage_persists_records_and_isolates_tenant_schemas(monkeypatch):
    import psycopg
    from psycopg import sql

    database_url = os.environ["TEST_POSTGRES_URL"]
    monkeypatch.setenv("KNOWLEDGEOPS_DATABASE_URL", database_url)
    tenant_a = f"pgtest_{uuid.uuid4().hex[:16]}"
    tenant_b = f"pgtest_{uuid.uuid4().hex[:16]}"

    def in_tenant(tenant_id, callback):
        token = storage.set_current_tenant(tenant_id)
        try:
            return callback()
        finally:
            storage.reset_current_tenant(token)

    try:
        in_tenant(
            tenant_a,
            lambda: storage.save_documents(
                ["PostgreSQL tenant A document"],
                ["policy.txt"],
                np.ones((1, 384), dtype=float),
            ),
        )
        in_tenant(
            tenant_a,
            lambda: storage.save_workflow_run(
                {
                    "run_id": "workflow-a",
                    "workflow": "research",
                    "status": "needs_review",
                    "started_at": "2026-12-27T00:00:00+00:00",
                    "completed_at": "2026-12-27T00:00:01+00:00",
                    "answer": "Tenant A answer",
                    "sources": [],
                    "stages": [],
                    "quality": {},
                    "metrics": {},
                    "plan": {},
                },
                "Tenant A question",
            ),
        )

        assert in_tenant(tenant_a, storage.load_documents)[0] == [
            "PostgreSQL tenant A document"
        ]
        assert in_tenant(
            tenant_a,
            lambda: storage.search_similar_documents(np.ones(384), top_k=1, threshold=0.99),
        )[0]["source"] == "policy.txt"
        import vector_store
        monkeypatch.setattr(
            vector_store, "create_embeddings", lambda texts: np.ones((1, 384))
        )
        documents, sources, embeddings = in_tenant(tenant_a, storage.load_documents)
        assert in_tenant(
            tenant_a,
            lambda: vector_store.search_documents(
                "matching query", documents, embeddings, sources, top_k=1, threshold=0.99
            ),
        )[0]["source"] == "policy.txt"
        assert in_tenant(
            tenant_a, lambda: storage.get_workflow_run("workflow-a")
        )["question"] == "Tenant A question"

        in_tenant(
            tenant_a,
            lambda: storage.save_workflow_review(
                "workflow-a", "approved", "Reviewed", reviewer_id="reviewer-a"
            ),
        )
        assert in_tenant(
            tenant_a, lambda: storage.get_workflow_review("workflow-a")
        )["reviewer_id"] == "reviewer-a"

        in_tenant(
            tenant_a,
            lambda: storage.save_evaluation_run({
                "run_id": "evaluation-a",
                "evaluation_type": "retrieval",
                "status": "completed",
                "started_at": "2026-12-27T00:00:00+00:00",
                "completed_at": "2026-12-27T00:00:01+00:00",
                "dataset_size": 1,
                "top_k": 3,
                "report": {"metrics": {"pass_rate": 1.0}, "results": []},
            }),
        )
        assert in_tenant(
            tenant_a, lambda: storage.get_evaluation_run("evaluation-a")
        )["metrics"] == {"pass_rate": 1.0}

        in_tenant(
            tenant_a,
            lambda: storage.save_audit_event({
                "event_id": "event-a",
                "request_id": "request-a",
                "subject": "admin-a",
                "role": "admin",
                "method": "GET",
                "path": "/documents",
                "status_code": 200,
                "duration_ms": 2.5,
                "created_at": "2026-12-27T00:00:01+00:00",
            }),
        )
        assert in_tenant(
            tenant_a, lambda: storage.list_audit_events()
        )[0]["event_id"] == "event-a"

        assert in_tenant(tenant_b, storage.load_documents)[0] == []
        assert in_tenant(
            tenant_b, lambda: storage.get_workflow_run("workflow-a")
        ) is None
    finally:
        with psycopg.connect(database_url) as connection:
            for tenant_id in (tenant_a, tenant_b):
                connection.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                        sql.Identifier(_postgres_tenant_schema(tenant_id))
                    )
                )


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="Set TEST_POSTGRES_URL to run PostgreSQL integration tests.",
)
def test_postgres_document_permissions_and_run_ownership(monkeypatch):
    import psycopg
    from psycopg import sql

    database_url = os.environ["TEST_POSTGRES_URL"]
    monkeypatch.setenv("KNOWLEDGEOPS_DATABASE_URL", database_url)
    tenant_id = f"pgacl_{uuid.uuid4().hex[:16]}"
    token = storage.set_current_tenant(tenant_id)
    try:
        storage.save_documents(
            ["Private PostgreSQL document"],
            ["private.txt"],
            np.ones((1, 384), dtype=float),
            owner_subject="alice",
        )
        assert storage.load_documents(subject="bob", role="viewer")[0] == []
        assert storage.load_documents(subject="alice", role="operator")[1] == ["private.txt"]
        grants = storage.grant_document_permission(
            "private.txt", "bob", "read", "alice"
        )
        assert {item["subject"] for item in grants} == {"alice", "bob"}
        assert storage.load_documents(subject="bob", role="viewer")[1] == ["private.txt"]
        assert storage.can_manage_document("private.txt", "alice", "operator")
        assert not storage.can_manage_document("private.txt", "bob", "viewer")

        workflow = {
            "run_id": "owned-workflow",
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
        storage.save_workflow_run(workflow, "Private question", owner_subject="alice")
        assert storage.get_workflow_run(
            "owned-workflow", subject="bob", role="viewer"
        ) is None
        assert storage.get_workflow_run(
            "owned-workflow", subject="alice", role="operator"
        )["answer"] == "Private answer"
    finally:
        storage.reset_current_tenant(token)
        with psycopg.connect(database_url) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(_postgres_tenant_schema(tenant_id))
                )
            )
