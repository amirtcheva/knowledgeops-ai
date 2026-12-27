import json
import os
import sqlite3
import uuid

import pytest

import storage
from migrate_sqlite_to_postgres import migrate_sqlite_to_postgres


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="Set TEST_POSTGRES_URL to run PostgreSQL integration tests.",
)
def test_sqlite_migration_copies_all_tenant_data_and_refuses_existing_target(
    monkeypatch, tmp_path
):
    import psycopg
    from psycopg import sql

    database_url = os.environ["TEST_POSTGRES_URL"]
    monkeypatch.setenv("KNOWLEDGEOPS_DATABASE_URL", database_url)
    tenant_id = f"migration_{uuid.uuid4().hex[:16]}"
    sqlite_path = tmp_path / "knowledge_base.db"

    with sqlite3.connect(sqlite_path) as source:
        source.executescript(
            """
            CREATE TABLE documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                content TEXT NOT NULL,
                embedding TEXT NOT NULL
            );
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
            );
            CREATE TABLE evaluation_runs (
                run_id TEXT PRIMARY KEY,
                evaluation_type TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                dataset_size INTEGER NOT NULL,
                top_k INTEGER NOT NULL,
                report_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE workflow_reviews (
                run_id TEXT PRIMARY KEY,
                decision TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL,
                FOREIGN KEY(run_id) REFERENCES workflow_runs(run_id)
            );
            CREATE TABLE audit_events (
                event_id TEXT PRIMARY KEY,
                request_id TEXT NOT NULL,
                subject TEXT NOT NULL,
                role TEXT NOT NULL,
                method TEXT NOT NULL,
                path TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                duration_ms REAL NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        source.execute(
            "INSERT INTO documents (id, source, content, embedding) VALUES (?, ?, ?, ?)",
            (7, "guide.txt", "Migration source document", json.dumps([0.1] * 384)),
        )
        source.execute(
            """
            INSERT INTO workflow_runs (
                run_id, workflow, question, status, started_at, completed_at,
                answer, sources_json, stages_json, quality_json, metrics_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "workflow-migrate", "research", "Question?", "needs_review",
                "start", "end", "Answer", "[]", "[]", "{}", "{}", 
            ),
        )
        source.execute(
            """
            INSERT INTO evaluation_runs (
                run_id, evaluation_type, status, started_at, completed_at,
                dataset_size, top_k, report_json, metrics_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "evaluation-migrate", "retrieval", "completed", "start", "end",
                1, 5, json.dumps({"metrics": {"pass_rate": 1.0}}), '{"pass_rate": 1.0}',
            ),
        )
        source.execute(
            "INSERT INTO workflow_reviews (run_id, decision, note, reviewed_at) "
            "VALUES (?, ?, ?, ?)",
            ("workflow-migrate", "approved", "Looks good", "reviewed"),
        )
        source.execute(
            """
            INSERT INTO audit_events (
                event_id, request_id, subject, role, method, path,
                status_code, duration_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("event-migrate", "request-1", "admin", "admin", "GET",
             "/documents", 200, 3.5, "created"),
        )

    try:
        preview = migrate_sqlite_to_postgres(
            sqlite_path, tenant_id=tenant_id, dry_run=True
        )
        assert preview["dry_run"] is True
        assert preview["rows"] == {
            "documents": 1,
            "workflow_runs": 1,
            "evaluation_runs": 1,
            "workflow_reviews": 1,
            "audit_events": 1,
        }

        migrated = migrate_sqlite_to_postgres(sqlite_path, tenant_id=tenant_id)
        assert migrated["dry_run"] is False

        token = storage.set_current_tenant(tenant_id)
        try:
            assert storage.load_documents()[1] == ["guide.txt"]
            assert storage.get_workflow_run("workflow-migrate")["plan"] == {}
            assert storage.get_workflow_review("workflow-migrate")["reviewer_id"] == "legacy"
            assert storage.get_evaluation_run("evaluation-migrate")["metrics"] == {
                "pass_rate": 1.0
            }
            assert storage.list_audit_events()[0]["event_id"] == "event-migrate"
            with storage._connect() as connection:
                connection.execute(
                    "INSERT INTO documents (source, content, embedding) VALUES (?, ?, ?)",
                    ("next.txt", "Next document", "[0.3, 0.4]"),
                )
                row = connection.execute(
                    "SELECT id FROM documents WHERE source = ?", ("next.txt",)
                ).fetchone()
                assert row["id"] > 7
        finally:
            storage.reset_current_tenant(token)

        with pytest.raises(RuntimeError, match="not empty"):
            migrate_sqlite_to_postgres(sqlite_path, tenant_id=tenant_id)
    finally:
        with psycopg.connect(database_url) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    sql.Identifier(storage._postgres_tenant_schema(tenant_id))
                )
            )
