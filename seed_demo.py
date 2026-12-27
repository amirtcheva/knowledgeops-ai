"""Seed the fictional Northstar Labs demo corpus into the active tenant database.

By default the script is idempotent: existing demo filenames are skipped. Use
--replace only when you intentionally want to replace their content and reset
their document owner/grants.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from document_processor import chunk_text
from vector_store import create_embeddings
import storage

DEMO_DOCS_DIR = Path(__file__).parent / "demo_docs"


def seed_demo_corpus(
    tenant_id: str = "default",
    owner_subject: str = "local-developer",
    replace: bool = False,
    docs_dir: Path = DEMO_DOCS_DIR,
) -> dict[str, Any]:
    if not tenant_id.strip():
        raise ValueError("tenant_id must not be empty.")
    if not owner_subject.strip():
        raise ValueError("owner_subject must not be empty.")
    if not docs_dir.is_dir():
        raise FileNotFoundError(f"Demo document directory not found: {docs_dir}")

    indexed: list[str] = []
    skipped: list[str] = []
    token = storage.set_current_tenant(tenant_id)
    try:
        for path in sorted(docs_dir.glob("*.txt")):
            if storage.document_exists(path.name) and not replace:
                skipped.append(path.name)
                continue
            text = path.read_text(encoding="utf-8").strip()
            chunks = chunk_text(text)
            if not chunks:
                skipped.append(path.name)
                continue
            embeddings = create_embeddings(chunks)
            storage.save_documents(
                chunks,
                [path.name] * len(chunks),
                embeddings,
                owner_subject=owner_subject,
            )
            indexed.append(path.name)
    finally:
        storage.reset_current_tenant(token)

    return {
        "tenant_id": tenant_id,
        "owner_subject": owner_subject,
        "indexed": indexed,
        "skipped": skipped,
        "replace": replace,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Index the fictional KnowledgeOps demo corpus.")
    parser.add_argument("--tenant-id", default="default", help="Tenant slug to seed.")
    parser.add_argument(
        "--owner-subject",
        default="local-developer",
        help="Configured API/OIDC principal subject that owns the demo documents.",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Replace existing demo documents and reset their grants to the selected owner.",
    )
    args = parser.parse_args()
    result = seed_demo_corpus(
        tenant_id=args.tenant_id,
        owner_subject=args.owner_subject,
        replace=args.replace,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
