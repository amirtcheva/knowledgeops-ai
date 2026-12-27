import sqlite3
import hashlib
import json
import os
import re
from contextvars import ContextVar
from pathlib import Path

import numpy as np
from datetime import datetime, timezone

DB_PATH = os.getenv("KNOWLEDGEOPS_DB_PATH", "knowledge_base.db")
_CURRENT_TENANT = ContextVar("knowledgeops_tenant_id", default="default")
_TENANT_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$")


def set_current_tenant(tenant_id):
    """Set the request-scoped tenant and return a token for resetting it."""
    if not isinstance(tenant_id, str) or not _TENANT_PATTERN.fullmatch(tenant_id):
        raise ValueError("Invalid tenant identifier.")
    return _CURRENT_TENANT.set(tenant_id)


def reset_current_tenant(token):
    """Restore the previous request-scoped tenant."""
    _CURRENT_TENANT.reset(token)


def _tenant_database_path():
    tenant_id = _CURRENT_TENANT.get()
    if tenant_id == "default":
        return DB_PATH
    path = Path(DB_PATH)
    suffix = path.suffix or ".db"
    return str(path.with_name(path.stem + "." + tenant_id + suffix))


def _database_url():
    return os.getenv("KNOWLEDGEOPS_DATABASE_URL", "").strip()


def _uses_postgres():
    return _database_url().startswith(("postgresql://", "postgres://"))


def _postgres_tenant_schema(tenant_id):
    """Map arbitrary valid tenant slugs to short, stable PostgreSQL schema names."""
    digest = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()[:32]
    return f"ko_{digest}"


class _PostgresConnection:
    """Small compatibility adapter for the existing qmark-based storage queries."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, query, parameters=()):
        return self._connection.execute(query.replace("?", "%s"), parameters)

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._connection.__exit__(exc_type, exc_value, traceback)


def _connect():
    if _uses_postgres():
        import psycopg
        from psycopg.rows import dict_row
        from psycopg import sql

        tenant_id = _CURRENT_TENANT.get()
        schema = _postgres_tenant_schema(tenant_id)
        connection = psycopg.connect(_database_url(), row_factory=dict_row)
        try:
            connection.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))
            )
            connection.execute(
                sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema))
            )
        except Exception:
            connection.close()
            raise
        return _PostgresConnection(connection)

    connection = sqlite3.connect(_tenant_database_path(), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def check_database_connection():
    """Verify that the active tenant database accepts a simple query."""
    with _connect() as connection:
        row = connection.execute("SELECT 1").fetchone()
    if row is None:
        raise RuntimeError("Database readiness check returned no result.")
    return True


def initialize_database():
    created_at_default = 'CURRENT_TIMESTAMP::text' if _uses_postgres() else 'CURRENT_TIMESTAMP'
    document_id_type = "BIGSERIAL PRIMARY KEY" if _uses_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with _connect() as connection:
        if _uses_postgres():
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        connection.execute(f"""
            CREATE TABLE IF NOT EXISTS documents (
                id {document_id_type},
                source TEXT NOT NULL,
                content TEXT NOT NULL,
                embedding TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS document_permissions (
                source TEXT NOT NULL,
                subject TEXT NOT NULL,
                permission TEXT NOT NULL CHECK(permission IN ('owner', 'read', 'write')),
                granted_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(source, subject)
            )
        """)
        if _uses_postgres():
            vector_column_exists = connection.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'documents' "
                "AND column_name = 'embedding_vector'"
            ).fetchone()
            if vector_column_exists is None:
                connection.execute(
                    "ALTER TABLE documents ADD COLUMN embedding_vector vector(384)"
                )
                connection.execute(
                    "UPDATE documents SET embedding_vector = embedding::vector(384) "
                    "WHERE embedding_vector IS NULL AND embedding IS NOT NULL"
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_documents_embedding_vector "
                "ON documents USING hnsw (embedding_vector vector_cosine_ops)"
            )
        connection.execute("""
            CREATE TABLE IF NOT EXISTS workflow_runs (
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
                plan_json TEXT NOT NULL DEFAULT '{}',
                owner_subject TEXT NOT NULL DEFAULT 'legacy',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """.replace("DEFAULT CURRENT_TIMESTAMP", f"DEFAULT {created_at_default}"))
        if _uses_postgres():
            workflow_columns = {
                row["column_name"] for row in connection.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = ?",
                    ("workflow_runs",),
                )
            }
        else:
            workflow_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(workflow_runs)")
            }
        if "plan_json" not in workflow_columns:
            connection.execute(
                "ALTER TABLE workflow_runs ADD COLUMN plan_json TEXT NOT NULL DEFAULT '{}'"
            )
        if "owner_subject" not in workflow_columns:
            connection.execute(
                "ALTER TABLE workflow_runs ADD COLUMN owner_subject TEXT NOT NULL DEFAULT 'legacy'"
            )
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_runs_created_at
            ON workflow_runs(created_at DESC)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS evaluation_runs (
                run_id TEXT PRIMARY KEY,
                evaluation_type TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL,
                dataset_size INTEGER NOT NULL,
                top_k INTEGER NOT NULL,
                report_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                owner_subject TEXT NOT NULL DEFAULT 'legacy',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """.replace("DEFAULT CURRENT_TIMESTAMP", f"DEFAULT {created_at_default}"))
        if _uses_postgres():
            evaluation_columns = {
                row["column_name"] for row in connection.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = ?",
                    ("evaluation_runs",),
                )
            }
        else:
            evaluation_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(evaluation_runs)")
            }
        if "owner_subject" not in evaluation_columns:
            connection.execute(
                "ALTER TABLE evaluation_runs ADD COLUMN owner_subject TEXT NOT NULL DEFAULT 'legacy'"
            )
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_evaluation_runs_created_at
            ON evaluation_runs(created_at DESC)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS workflow_reviews (
                run_id TEXT PRIMARY KEY,
                decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                note TEXT NOT NULL DEFAULT '',
                reviewed_at TEXT NOT NULL,
                reviewer_id TEXT NOT NULL DEFAULT 'legacy',
                FOREIGN KEY(run_id) REFERENCES workflow_runs(run_id)
            )
        """)
        if _uses_postgres():
            review_columns = {
                row["column_name"] for row in connection.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = ?",
                    ("workflow_reviews",),
                )
            }
        else:
            review_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(workflow_reviews)")
            }
        if "reviewer_id" not in review_columns:
            connection.execute(
                "ALTER TABLE workflow_reviews ADD COLUMN reviewer_id TEXT NOT NULL DEFAULT 'legacy'"
            )
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_workflow_reviews_reviewed_at
            ON workflow_reviews(reviewed_at DESC)
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS audit_events (
                event_id TEXT PRIMARY KEY,
                request_id TEXT NOT NULL,
                subject TEXT NOT NULL,
                role TEXT NOT NULL,
                method TEXT NOT NULL,
                path TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                duration_ms REAL NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_events_created_at
            ON audit_events(created_at DESC)
        """)
        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_audit_events_subject
            ON audit_events(subject, created_at DESC)
        """)


def save_documents(documents, sources, embeddings, owner_subject=None):
    """Save document chunks and optionally assign a private owner."""
    initialize_database()

    with _connect() as connection:
        unique_sources = list(dict.fromkeys(sources))
        for source in unique_sources:
            connection.execute("DELETE FROM documents WHERE source = ?", (source,))
            connection.execute("DELETE FROM document_permissions WHERE source = ?", (source,))

        for document, source, embedding in zip(documents, sources, embeddings):
            serialized_embedding = json.dumps(embedding.tolist())
            if _uses_postgres():
                connection.execute(
                    """
                    INSERT INTO documents (source, content, embedding, embedding_vector)
                    SELECT ?, ?, ?, ?::vector
                    WHERE NOT EXISTS (
                        SELECT 1 FROM documents
                        WHERE source = ? AND content = ?
                    )
                    """,
                    (
                        source, document, serialized_embedding, serialized_embedding,
                        source, document,
                    ),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO documents (source, content, embedding)
                    SELECT ?, ?, ?
                    WHERE NOT EXISTS (
                        SELECT 1 FROM documents
                        WHERE source = ? AND content = ?
                    )
                    """,
                    (source, document, serialized_embedding, source, document),
                )

        if owner_subject:
            created_at = datetime.now(timezone.utc).isoformat()
            for source in unique_sources:
                connection.execute(
                    """
                    INSERT INTO document_permissions
                    (source, subject, permission, granted_by, created_at)
                    VALUES (?, ?, 'owner', ?, ?)
                    """,
                    (source, owner_subject, owner_subject, created_at),
                )


def load_documents(subject=None, role=None):
    """Load only documents visible to the authenticated principal when supplied."""
    initialize_database()

    query = """
        SELECT d.source, d.content, d.embedding
        FROM documents AS d
    """
    parameters = ()
    if subject is not None and role != "admin":
        query += """
            WHERE NOT EXISTS (
                SELECT 1 FROM document_permissions AS p WHERE p.source = d.source
            )
            OR EXISTS (
                SELECT 1 FROM document_permissions AS p
                WHERE p.source = d.source
                  AND p.subject = ?
                  AND p.permission IN ('owner', 'read', 'write')
            )
        """
        parameters = (subject,)
    query += " ORDER BY d.id"

    with _connect() as connection:
        rows = connection.execute(query, parameters).fetchall()

    sources = [row["source"] for row in rows]
    documents = [row["content"] for row in rows]

    if rows:
        embeddings = np.array([
            json.loads(row["embedding"]) for row in rows
        ])
    else:
        embeddings = np.empty((0, 0))

    return documents, sources, embeddings


def search_similar_documents(query_embedding, top_k=3, threshold=0.25):
    """Search PostgreSQL using native pgvector cosine distance."""
    if not _uses_postgres():
        raise RuntimeError("Native vector search requires the PostgreSQL backend.")
    initialize_database()
    vector_value = json.dumps(np.asarray(query_embedding, dtype=float).tolist())
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT id, source, content,
                   1 - (embedding_vector <=> ?::vector) AS score
            FROM documents
            WHERE embedding_vector IS NOT NULL
              AND 1 - (embedding_vector <=> ?::vector) >= ?
            ORDER BY embedding_vector <=> ?::vector
            LIMIT ?
            """,
            (vector_value, vector_value, threshold, vector_value, top_k),
        ).fetchall()
    return [
        {
            "text": row["content"],
            "source": row["source"],
            "score": float(row["score"]),
            "index": int(row["id"]),
        }
        for row in rows
    ]


def document_exists(source):
    initialize_database()
    with _connect() as connection:
        row = connection.execute(
            "SELECT 1 FROM documents WHERE source = ? LIMIT 1", (source,)
        ).fetchone()
    return row is not None


def get_document_permissions(source):
    """Return explicit principal grants for a document."""
    initialize_database()
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT subject, permission, granted_by, created_at
            FROM document_permissions
            WHERE source = ?
            ORDER BY subject
            """,
            (source,),
        ).fetchall()
    return [dict(row) for row in rows]


def can_manage_document(source, subject, role=None):
    """Owners, writers, and tenant admins may manage document access."""
    if role == "admin":
        return document_exists(source)
    permissions = get_document_permissions(source)
    return any(
        item["subject"] == subject and item["permission"] in {"owner", "write"}
        for item in permissions
    )


def grant_document_permission(source, subject, permission, granted_by):
    """Grant read/write access without allowing an owner grant to be downgraded."""
    if permission not in {"read", "write"}:
        raise ValueError("Document permission must be read or write.")
    initialize_database()
    with _connect() as connection:
        exists = connection.execute(
            "SELECT 1 FROM documents WHERE source = ? LIMIT 1", (source,)
        ).fetchone()
        if exists is None:
            raise LookupError("Document not found.")
        connection.execute(
            """
            INSERT INTO document_permissions
                (source, subject, permission, granted_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source, subject) DO UPDATE SET
                permission = CASE
                    WHEN document_permissions.permission = 'owner' THEN 'owner'
                    ELSE excluded.permission
                END,
                granted_by = excluded.granted_by,
                created_at = excluded.created_at
            """,
            (
                source, subject, permission, granted_by,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    return get_document_permissions(source)


def revoke_document_permission(source, subject):
    """Revoke a shared grant; document ownership cannot be revoked."""
    initialize_database()
    with _connect() as connection:
        connection.execute(
            """
            DELETE FROM document_permissions
            WHERE source = ? AND subject = ? AND permission != 'owner'
            """,
            (source, subject),
        )
    return get_document_permissions(source)


def delete_document(source):
    """Delete document chunks and their access grants."""
    initialize_database()
    with _connect() as connection:
        connection.execute("DELETE FROM documents WHERE source = ?", (source,))
        connection.execute("DELETE FROM document_permissions WHERE source = ?", (source,))


def save_workflow_run(run, question, owner_subject="legacy"):
    """Persist a complete workflow execution and its owning principal."""
    initialize_database()
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO workflow_runs (
                run_id, workflow, question, status, started_at, completed_at,
                answer, sources_json, stages_json, quality_json, metrics_json,
                plan_json, owner_subject
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                workflow = excluded.workflow,
                question = excluded.question,
                status = excluded.status,
                started_at = excluded.started_at,
                completed_at = excluded.completed_at,
                answer = excluded.answer,
                sources_json = excluded.sources_json,
                stages_json = excluded.stages_json,
                quality_json = excluded.quality_json,
                metrics_json = excluded.metrics_json,
                plan_json = excluded.plan_json,
                owner_subject = excluded.owner_subject
            """,
            (
                run["run_id"], run["workflow"], question, run["status"],
                run["started_at"], run["completed_at"], run["answer"],
                json.dumps(run.get("sources", [])),
                json.dumps(run.get("stages", [])),
                json.dumps(run.get("quality", {})),
                json.dumps(run.get("metrics", {})),
                json.dumps(run.get("plan", {})), owner_subject,
            )
        )


def _workflow_run_from_row(row):
    return {
        "run_id": row["run_id"],
        "workflow": row["workflow"],
        "question": row["question"],
        "status": row["status"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "answer": row["answer"],
        "sources": json.loads(row["sources_json"]),
        "stages": json.loads(row["stages_json"]),
        "quality": json.loads(row["quality_json"]),
        "metrics": json.loads(row["metrics_json"]),
        "plan": json.loads(row["plan_json"]),
    }


def list_workflow_runs(limit=20, offset=0, subject=None, role=None):
    """Return workflow runs visible to the requesting principal."""
    initialize_database()
    query = """
        SELECT run_id, workflow, question, status, started_at, completed_at,
               quality_json, metrics_json
        FROM workflow_runs
    """
    parameters = []
    if subject is not None and role != "admin":
        query += " WHERE owner_subject IN ('legacy', ?)"
        parameters.append(subject)
    query += " ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?"
    parameters.extend([limit, offset])
    with _connect() as connection:
        rows = connection.execute(query, tuple(parameters)).fetchall()

    return [
        {
            "run_id": row["run_id"],
            "workflow": row["workflow"],
            "question": row["question"],
            "status": row["status"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "quality": json.loads(row["quality_json"]),
            "metrics": json.loads(row["metrics_json"]),
        }
        for row in rows
    ]


def get_workflow_run(run_id, subject=None, role=None):
    """Return one workflow run only when visible to the requesting principal."""
    initialize_database()
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
    if row is None:
        return None
    if (
        subject is not None
        and role != "admin"
        and row["owner_subject"] not in {"legacy", subject}
        and not (role == "reviewer" and row["status"] == "needs_review")
    ):
        return None
    return _workflow_run_from_row(row)



def save_evaluation_run(run, owner_subject="legacy"):
    """Persist a completed evaluation and its owning principal."""
    initialize_database()
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO evaluation_runs (
                run_id, evaluation_type, status, started_at, completed_at,
                dataset_size, top_k, report_json, metrics_json, owner_subject
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run["run_id"], run["evaluation_type"], run.get("status", "completed"),
                run["started_at"], run["completed_at"], run["dataset_size"],
                run["top_k"], json.dumps(run["report"]),
                json.dumps(run["report"].get("metrics", {})), owner_subject,
            )
        )


def list_evaluation_runs(limit=20, offset=0, subject=None, role=None):
    """Return evaluation summaries visible to the requesting principal."""
    initialize_database()
    query = """
        SELECT run_id, evaluation_type, status, started_at, completed_at,
               dataset_size, top_k, metrics_json
        FROM evaluation_runs
    """
    parameters = []
    if subject is not None and role != "admin":
        query += " WHERE owner_subject IN ('legacy', ?)"
        parameters.append(subject)
    query += " ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?"
    parameters.extend([limit, offset])
    with _connect() as connection:
        rows = connection.execute(query, tuple(parameters)).fetchall()

    return [
        {
            "run_id": row["run_id"],
            "evaluation_type": row["evaluation_type"],
            "status": row["status"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "dataset_size": row["dataset_size"],
            "top_k": row["top_k"],
            "metrics": json.loads(row["metrics_json"]),
        }
        for row in rows
    ]


def get_evaluation_run(run_id, subject=None, role=None):
    """Return a saved evaluation only when visible to the requesting principal."""
    initialize_database()
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM evaluation_runs WHERE run_id = ?", (run_id,)
        ).fetchone()

    if row is None:
        return None
    if subject is not None and role != "admin" and row["owner_subject"] not in {"legacy", subject}:
        return None
    return {
        "run_id": row["run_id"],
        "evaluation_type": row["evaluation_type"],
        "status": row["status"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "dataset_size": row["dataset_size"],
        "top_k": row["top_k"],
        "metrics": json.loads(row["metrics_json"]),
        "report": json.loads(row["report_json"]),
    }



def list_pending_workflow_reviews(limit=20, offset=0):
    """Return workflow runs blocked by quality review and not yet decided."""
    initialize_database()
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT r.run_id, r.workflow, r.question, r.status, r.started_at,
                   r.completed_at, r.quality_json, r.metrics_json
            FROM workflow_runs AS r
            LEFT JOIN workflow_reviews AS v ON v.run_id = r.run_id
            WHERE r.status = 'needs_review' AND v.run_id IS NULL
            ORDER BY r.created_at DESC, r.run_id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset)
        ).fetchall()
    return [
        {
            "run_id": row["run_id"],
            "workflow": row["workflow"],
            "question": row["question"],
            "status": row["status"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "quality": json.loads(row["quality_json"]),
            "metrics": json.loads(row["metrics_json"]),
        }
        for row in rows
    ]


def get_workflow_review(run_id):
    """Return the final human review decision for a run, if one exists."""
    initialize_database()
    with _connect() as connection:
        row = connection.execute(
            "SELECT run_id, decision, note, reviewed_at, reviewer_id FROM workflow_reviews WHERE run_id = ?",
            (run_id,)
        ).fetchone()
    return dict(row) if row else None


def save_workflow_review(run_id, decision, note="", reviewed_at=None, reviewer_id="legacy"):
    """Record one final human decision for a run awaiting quality review."""
    initialize_database()
    with _connect() as connection:
        run = connection.execute(
            "SELECT status FROM workflow_runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run is None:
            raise LookupError("Workflow run not found.")
        if run["status"] != "needs_review":
            raise ValueError("Only workflow runs marked needs_review can be decided.")
        try:
            connection.execute(
                """
                INSERT INTO workflow_reviews (run_id, decision, note, reviewed_at, reviewer_id)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    decision,
                    note,
                    reviewed_at or datetime.now(timezone.utc).isoformat(),
                    reviewer_id,
                )
            )
        except Exception as exc:
            is_duplicate = isinstance(exc, sqlite3.IntegrityError)
            if _uses_postgres():
                import psycopg
                is_duplicate = is_duplicate or isinstance(exc, psycopg.errors.UniqueViolation)
            if not is_duplicate:
                raise
            raise ValueError("This workflow run already has a review decision.") from exc
    return get_workflow_review(run_id)



def save_audit_event(event):
    """Persist request metadata without storing request bodies, secrets, or document content."""
    initialize_database()
    with _connect() as connection:
        connection.execute(
            """
            INSERT INTO audit_events (
                event_id, request_id, subject, role, method, path,
                status_code, duration_ms, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_id"],
                event["request_id"],
                event["subject"],
                event["role"],
                event["method"],
                event["path"],
                event["status_code"],
                event["duration_ms"],
                event["created_at"],
            ),
        )


def list_audit_events(limit=50, offset=0, subject=None):
    """Return tenant-local request audit events, newest first."""
    initialize_database()
    query = """
        SELECT event_id, request_id, subject, role, method, path,
               status_code, duration_ms, created_at
        FROM audit_events
    """
    parameters = []
    if subject:
        query += " WHERE subject = ?"
        parameters.append(subject)
    query += " ORDER BY created_at DESC, event_id DESC LIMIT ? OFFSET ?"
    parameters.extend([limit, offset])

    with _connect() as connection:
        rows = connection.execute(query, parameters).fetchall()
    return [dict(row) for row in rows]
