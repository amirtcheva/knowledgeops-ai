"""Explicit, non-destructive migration from one tenant SQLite file to PostgreSQL."""

import argparse
import json
import sqlite3
from pathlib import Path

import storage


TABLES_IN_INSERT_ORDER = (
    "documents",
    "workflow_runs",
    "evaluation_runs",
    "workflow_reviews",
    "audit_events",
)


def migrate_sqlite_to_postgres(sqlite_path, tenant_id="default", dry_run=False):
    """Copy one SQLite tenant database into an empty PostgreSQL tenant schema.

    The source is opened read-only. Existing target data is never overwritten:
    migration refuses to run if any destination table already contains rows.
    All table copies run in one PostgreSQL transaction.
    """
    source_path = Path(sqlite_path).expanduser()
    if not source_path.is_file():
        raise FileNotFoundError(f"SQLite database does not exist: {source_path}")
    if not storage._uses_postgres():
        raise RuntimeError(
            "Set KNOWLEDGEOPS_DATABASE_URL to a PostgreSQL connection URL before migrating."
        )

    tenant_token = storage.set_current_tenant(tenant_id)
    try:
        storage.initialize_database()
        source = sqlite3.connect(
            f"{source_path.resolve().as_uri()}?mode=ro",
            uri=True,
        )
        source.row_factory = sqlite3.Row
        try:
            source_tables = {
                row["name"]
                for row in source.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            counts = {}
            for table in TABLES_IN_INSERT_ORDER:
                if table in source_tables:
                    counts[table] = source.execute(
                        f'SELECT COUNT(*) FROM "{table}"'
                    ).fetchone()[0]
                else:
                    counts[table] = 0

            with storage._connect() as adapter:
                connection = adapter._connection
                from psycopg import sql

                target_counts = {}
                target_columns = {}
                for table in TABLES_IN_INSERT_ORDER:
                    cursor = connection.execute(
                        sql.SQL("SELECT * FROM {} LIMIT 0").format(
                            sql.Identifier(table)
                        )
                    )
                    target_columns[table] = [column.name for column in cursor.description]
                    target_counts[table] = connection.execute(
                        sql.SQL("SELECT COUNT(*) AS count FROM {}").format(
                            sql.Identifier(table)
                        )
                    ).fetchone()["count"]

                occupied = [name for name, count in target_counts.items() if count]
                if occupied:
                    raise RuntimeError(
                        "Destination tenant schema is not empty; refusing to merge or overwrite "
                        f"existing data in: {', '.join(occupied)}."
                    )

                if dry_run:
                    return {
                        "tenant_id": tenant_id,
                        "dry_run": True,
                        "source": str(source_path),
                        "rows": counts,
                    }

                for table in TABLES_IN_INSERT_ORDER:
                    if table not in source_tables or counts[table] == 0:
                        continue

                    source_columns = {
                        row["name"]
                        for row in source.execute(f'PRAGMA table_info("{table}")')
                    }
                    columns = [
                        name for name in target_columns[table]
                        if name in source_columns
                    ]
                    if not columns:
                        continue

                    rows = source.execute(
                        f'SELECT {", ".join(chr(34) + name + chr(34) for name in columns)} '
                        f'FROM "{table}"'
                    ).fetchall()
                    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table),
                        sql.SQL(", ").join(sql.Identifier(name) for name in columns),
                        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                    )
                    connection.cursor().executemany(
                        statement,
                        [tuple(row[name] for name in columns) for row in rows],
                    )

                # SQLite stores embeddings as JSON text; populate the native vector column
                # after copying them into PostgreSQL.
                connection.execute(
                    "UPDATE documents SET embedding_vector = embedding::vector(384) "
                    "WHERE embedding_vector IS NULL AND embedding IS NOT NULL"
                )

                # Explicitly copied document IDs must advance the BIGSERIAL sequence.
                connection.execute(
                    "SELECT setval(pg_get_serial_sequence('documents', 'id'), "
                    "COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM documents"
                )

            return {
                "tenant_id": tenant_id,
                "dry_run": False,
                "source": str(source_path),
                "rows": counts,
            }
        finally:
            source.close()
    finally:
        storage.reset_current_tenant(tenant_token)


def main():
    parser = argparse.ArgumentParser(
        description="Copy a tenant's SQLite data into an empty PostgreSQL tenant schema."
    )
    parser.add_argument(
        "--sqlite-path",
        required=True,
        help="Path to the source SQLite database file (for example knowledge_base.db).",
    )
    parser.add_argument(
        "--tenant-id",
        default="default",
        help="Tenant ID to use for the PostgreSQL destination schema (default: default).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate the source and destination and report row counts without copying data.",
    )
    args = parser.parse_args()

    result = migrate_sqlite_to_postgres(
        args.sqlite_path,
        tenant_id=args.tenant_id,
        dry_run=args.dry_run,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
