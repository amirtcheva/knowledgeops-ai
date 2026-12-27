import os
import uuid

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
                np.array([[0.1, 0.2, 0.3]]),
            ),
        )
        in_tenant(
            tenant_a,
            lambda: storage.save_workflow_run(
                {
                    "run_id": "workflow-a",
                    "workflow": "research",
                    "status": "completed",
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
            tenant_a, lambda: storage.get_workflow_run("workflow-a")
        )["question"] == "Tenant A question"

        assert in_tenant(tenant_b, storage.load_documents)[0] == []
        assert in_tenant(
            tenant_b, lambda: storage.get_workflow_run("workflow-a")
        ) is None
    finally:
        with psycopg.connect(database_url) as connection:
            for tenant_id in (tenant_a, tenant_b):
                connection.execute(
                    sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                        sql.Identifier(f"knowledgeops_{tenant_id}")
                    )
                )
