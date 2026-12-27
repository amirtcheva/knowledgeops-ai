import numpy as np

import seed_demo
import storage


def test_demo_seed_is_idempotent_and_assigns_document_owner(tmp_path, monkeypatch):
    docs_dir = tmp_path / "demo_docs"
    docs_dir.mkdir()
    (docs_dir / "security_policy.txt").write_text(
        "Employees must report a lost device to the Security Team.",
        encoding="utf-8",
    )
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))
    monkeypatch.setattr(seed_demo, "chunk_text", lambda text: [text])
    monkeypatch.setattr(
        seed_demo,
        "create_embeddings",
        lambda chunks: np.ones((len(chunks), 3), dtype=float),
    )

    first = seed_demo.seed_demo_corpus(
        tenant_id="demo-tenant",
        owner_subject="alice",
        docs_dir=docs_dir,
    )
    second = seed_demo.seed_demo_corpus(
        tenant_id="demo-tenant",
        owner_subject="bob",
        docs_dir=docs_dir,
    )

    token = storage.set_current_tenant("demo-tenant")
    try:
        alice_docs = storage.load_documents(subject="alice", role="operator")
        bob_docs = storage.load_documents(subject="bob", role="viewer")
        assert alice_docs[1] == ["security_policy.txt"]
        assert bob_docs[0] == []
    finally:
        storage.reset_current_tenant(token)

    replaced = seed_demo.seed_demo_corpus(
        tenant_id="demo-tenant",
        owner_subject="bob",
        replace=True,
        docs_dir=docs_dir,
    )
    token = storage.set_current_tenant("demo-tenant")
    try:
        assert storage.load_documents(subject="alice", role="operator")[0] == []
        assert storage.load_documents(subject="bob", role="operator")[1] == ["security_policy.txt"]
    finally:
        storage.reset_current_tenant(token)

    assert first["indexed"] == ["security_policy.txt"]
    assert second["skipped"] == ["security_policy.txt"]
    assert replaced["indexed"] == ["security_policy.txt"]
