# Database migration

## SQLite to PostgreSQL

The migration command copies one tenant's existing SQLite database into that tenant's PostgreSQL schema. It preserves document IDs and embeddings, workflow traces, evaluation reports, human review decisions, and audit events. The SQLite source is opened read-only and is never modified.

### Before you start

1. Stop the API and any other process writing to the SQLite database. Take a separate filesystem backup.
2. Provision PostgreSQL and configure a database role that can create schemas, tables, indexes, and sequences.
3. Install the project dependencies with `pip install -r requirements.txt`.
4. Set `KNOWLEDGEOPS_DATABASE_URL` to the destination PostgreSQL URL. Do not point it at a production database until you have reviewed the destination and backup.

### Preview and migrate the default tenant

For the default tenant, the SQLite file is normally `knowledge_base.db`:

```bash
export KNOWLEDGEOPS_DATABASE_URL='postgresql://knowledgeops:password@localhost:5432/knowledgeops'
python migrate_sqlite_to_postgres.py --sqlite-path knowledge_base.db --tenant-id default --dry-run
python migrate_sqlite_to_postgres.py --sqlite-path knowledge_base.db --tenant-id default
```

For a non-default tenant, use its actual SQLite tenant file and the exact same tenant ID configured in `KNOWLEDGEOPS_API_KEYS`. The storage layer names these files by appending the tenant ID to the configured database filename (for example, `knowledge_base.team-a.db`):

```bash
python migrate_sqlite_to_postgres.py --sqlite-path knowledge_base.team-a.db --tenant-id team-a --dry-run
python migrate_sqlite_to_postgres.py --sqlite-path knowledge_base.team-a.db --tenant-id team-a
```

The dry run initializes the destination schema if needed, checks that all destination tables are empty, and prints source row counts without copying data. Run the migration without `--dry-run` only after reviewing the counts.

### Safety and verification

- The destination tenant schema must be empty across all five tables. If any destination table contains rows, the utility stops rather than merging, replacing, or duplicating records.
- The table copy is performed in one PostgreSQL transaction. A failed copy rolls back the copied rows.
- Existing source SQLite files remain unchanged. Keep them and the independent backup until application-level verification is complete.
- Older SQLite schemas are supported for the additive `plan_json` and `reviewer_id` columns; PostgreSQL defaults populate these as `{}` and `legacy` when they were absent in the source.
- The migration copies stored embeddings as-is; it does not re-embed documents. PostgreSQL backfills the native `vector(384)` column and creates an HNSW cosine index. Embeddings must match the current 384-dimensional model; if your source contains vectors of another dimension, re-embed with the configured model before migrating.
- Migrate each tenant separately. Do not reuse a tenant ID for another tenant's source file.
- After migration, point the API at PostgreSQL and verify document counts, representative searches, workflow/evaluation history, and review/audit records before resuming writes.

This is a one-way copy utility, not continuous replication or an automatic rollback mechanism. Switching the API back to SQLite does not copy PostgreSQL changes back into the source file.
