import json

import numpy as np
from fastapi.testclient import TestClient

import api
import storage


def _save_for_tenant(tenant_id, source, content):
    token = storage.set_current_tenant(tenant_id)
    try:
        storage.save_documents([content], [source], np.array([[0.1, 0.2, 0.3]]))
    finally:
        storage.reset_current_tenant(token)


def test_api_key_authentication_and_document_tenant_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({
            "tenant-a": "a" * 40,
            "tenant-b": "b" * 40,
        }),
    )
    _save_for_tenant("tenant-a", "private.txt", "Tenant A confidential content.")

    with TestClient(api.app) as client:
        health = client.get("/health")
        missing_key = client.get("/documents")
        invalid_key = client.get("/documents", headers={"X-API-Key": "wrong"})
        tenant_a = client.get("/documents", headers={"X-API-Key": "a" * 40})
        tenant_b = client.get("/documents", headers={"X-API-Key": "b" * 40})

    assert health.status_code == 200
    assert missing_key.status_code == 401
    assert invalid_key.status_code == 401
    assert tenant_a.status_code == 200
    assert tenant_a.json()["documents"] == [{"filename": "private.txt", "chunk_count": 1}]
    assert tenant_b.status_code == 200
    assert tenant_b.json()["documents"] == []
    assert tenant_b.json()["total_chunks"] == 0


def test_authentication_rejects_production_without_configured_keys(monkeypatch):
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    monkeypatch.delenv("KNOWLEDGEOPS_API_KEYS", raising=False)

    try:
        api.validate_auth_configuration()
    except RuntimeError as exc:
        assert "Configure KNOWLEDGEOPS_API_KEYS" in str(exc)
    else:
        raise AssertionError("Production configuration must fail closed.")


def test_api_key_configuration_validates_tenant_ids_and_secret_length(monkeypatch):
    monkeypatch.setenv("KNOWLEDGEOPS_API_KEYS", json.dumps({"../tenant": "x" * 40}))
    try:
        api.configured_api_keys()
    except RuntimeError as exc:
        assert "tenant identifiers" in str(exc)
    else:
        raise AssertionError("Invalid tenant identifiers must be rejected.")

    monkeypatch.setenv("KNOWLEDGEOPS_API_KEYS", json.dumps({"tenant": "short"}))
    try:
        api.configured_api_keys()
    except RuntimeError as exc:
        assert "at least 32 characters" in str(exc)
    else:
        raise AssertionError("Weak API keys must be rejected.")



def test_api_key_configuration_rejects_shared_secrets(monkeypatch):
    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({"tenant-a": "x" * 40, "tenant-b": "x" * 40}),
    )
    try:
        api.configured_api_keys()
    except RuntimeError as exc:
        assert "unique API key" in str(exc)
    else:
        raise AssertionError("Tenant API keys must be unique.")
