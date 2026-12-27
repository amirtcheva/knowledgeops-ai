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
        missing_identity = client.get("/auth/me")
        invalid_key = client.get("/documents", headers={"X-API-Key": "wrong"})
        tenant_a = client.get("/documents", headers={"X-API-Key": "a" * 40})
        tenant_b = client.get("/documents", headers={"X-API-Key": "b" * 40})

    assert health.status_code == 200
    assert missing_key.status_code == 401
    assert missing_identity.status_code == 401
    assert invalid_key.status_code == 401
    assert tenant_a.status_code == 200
    assert tenant_a.json()["documents"] == [
        {"filename": "private.txt", "chunk_count": 1, "can_manage": True}
    ]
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
        assert "at least 32" in str(exc)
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



def _reviewable_run():
    return {
        "run_id": "reviewable-run",
        "workflow": "research_and_quality_review",
        "status": "needs_review",
        "started_at": "2026-12-27T00:00:00+00:00",
        "completed_at": "2026-12-27T00:00:01+00:00",
        "answer": "Needs review.",
        "sources": [],
        "stages": [],
        "quality": {"passed": False},
        "metrics": {},
        "plan": {},
    }


def test_principal_roles_restrict_operations_and_attribute_review_decisions(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    keys = {
        "tenant-a": [
            {"key": "v" * 40, "subject": "reader-1", "role": "viewer"},
            {"key": "r" * 40, "subject": "reviewer-1", "role": "reviewer"},
            {"key": "o" * 40, "subject": "operator-1", "role": "operator"},
        ]
    }
    monkeypatch.setenv("KNOWLEDGEOPS_API_KEYS", json.dumps(keys))
    token = storage.set_current_tenant("tenant-a")
    try:
        storage.save_workflow_run(_reviewable_run(), "Review this result")
    finally:
        storage.reset_current_tenant(token)

    with TestClient(api.app) as client:
        viewer_identity = client.get("/auth/me", headers={"X-API-Key": "v" * 40})
        viewer_read = client.get("/documents", headers={"X-API-Key": "v" * 40})
        viewer_upload = client.post(
            "/documents",
            headers={"X-API-Key": "v" * 40},
            files=[("files", ("new.txt", b"new content", "text/plain"))],
        )
        viewer_pending = client.get(
            "/workflows/reviews/pending",
            headers={"X-API-Key": "v" * 40},
        )
        viewer_review = client.post(
            "/workflows/runs/reviewable-run/review",
            headers={"X-API-Key": "v" * 40},
            json={"decision": "approved"},
        )
        operator_research = client.post(
            "/workflows/research",
            headers={"X-API-Key": "o" * 40},
            json={"question": "What does the policy say?"},
        )
        operator_review = client.post(
            "/workflows/runs/reviewable-run/review",
            headers={"X-API-Key": "o" * 40},
            json={"decision": "approved"},
        )
        reviewer_pending = client.get(
            "/workflows/reviews/pending",
            headers={"X-API-Key": "r" * 40},
        )
        reviewer_decision = client.post(
            "/workflows/runs/reviewable-run/review",
            headers={"X-API-Key": "r" * 40},
            json={"decision": "approved", "note": "Checked against the evidence."},
        )

    assert viewer_identity.status_code == 200
    assert viewer_identity.json() == {
        "tenant_id": "tenant-a",
        "subject": "reader-1",
        "role": "viewer",
        "auth_method": "api_key",
    }
    assert viewer_read.status_code == 200
    assert viewer_upload.status_code == 403
    assert viewer_pending.status_code == 403
    assert viewer_review.status_code == 403
    assert operator_research.status_code == 409
    assert operator_review.status_code == 403
    assert reviewer_pending.status_code == 200
    assert reviewer_pending.json()["runs"][0]["run_id"] == "reviewable-run"
    assert reviewer_decision.status_code == 200
    assert reviewer_decision.json()["review"]["reviewer_id"] == "reviewer-1"
    assert _get_review("tenant-a", "reviewable-run")["reviewer_id"] == "reviewer-1"


def _get_review(tenant_id, run_id):
    token = storage.set_current_tenant(tenant_id)
    try:
        return storage.get_workflow_review(run_id)
    finally:
        storage.reset_current_tenant(token)


def test_principal_configuration_rejects_unknown_roles_and_duplicate_subjects(monkeypatch):
    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({"tenant-a": [{"key": "x" * 40, "subject": "alice", "role": "owner"}]}),
    )
    try:
        api.configured_api_keys()
    except RuntimeError as exc:
        assert "roles must be" in str(exc)
    else:
        raise AssertionError("Unknown roles must be rejected.")

    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({
            "tenant-a": [
                {"key": "x" * 40, "subject": "alice", "role": "admin"},
                {"key": "y" * 40, "subject": "alice", "role": "viewer"},
            ]
        }),
    )
    try:
        api.configured_api_keys()
    except RuntimeError as exc:
        assert "subjects must be unique" in str(exc)
    else:
        raise AssertionError("Duplicate subjects must be rejected.")



def _configure_oidc(monkeypatch):
    issuer = "https://identity.example.com"
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    monkeypatch.delenv("KNOWLEDGEOPS_API_KEYS", raising=False)
    monkeypatch.setenv("KNOWLEDGEOPS_OIDC_DISCOVERY_URL", issuer + "/.well-known/openid-configuration")
    monkeypatch.setenv("KNOWLEDGEOPS_OIDC_CLIENT_ID", "knowledgeops-client")
    monkeypatch.setenv("KNOWLEDGEOPS_OIDC_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("KNOWLEDGEOPS_OIDC_REDIRECT_URI", "https://api.example.com/auth/callback")
    monkeypatch.setenv("KNOWLEDGEOPS_SESSION_SECRET", "s" * 48)
    monkeypatch.setenv("KNOWLEDGEOPS_WEB_ORIGIN", "https://app.example.com")
    monkeypatch.setattr(api, "origins", ["https://app.example.com"])
    monkeypatch.setenv(
        "KNOWLEDGEOPS_OIDC_PRINCIPALS",
        json.dumps({
            issuer + "|subject-123": {
                "tenant_id": "tenant-sso",
                "subject": "alice",
                "role": "operator",
            }
        }),
    )
    return issuer


def test_oidc_configuration_can_replace_api_keys_in_production(monkeypatch):
    _configure_oidc(monkeypatch)
    assert api.validate_auth_configuration() == {}
    assert api.configured_oidc_principals()["https://identity.example.com|subject-123"] == {
        "tenant_id": "tenant-sso", "subject": "alice", "role": "operator"
    }


def test_oidc_requires_session_secret_and_identity_mapping(monkeypatch):
    _configure_oidc(monkeypatch)
    monkeypatch.delenv("KNOWLEDGEOPS_SESSION_SECRET")
    try:
        api.validate_auth_configuration()
    except RuntimeError as exc:
        assert "KNOWLEDGEOPS_SESSION_SECRET" in str(exc)
    else:
        raise AssertionError("OIDC must require a signing secret.")

    monkeypatch.setenv("KNOWLEDGEOPS_SESSION_SECRET", "s" * 48)
    monkeypatch.delenv("KNOWLEDGEOPS_OIDC_PRINCIPALS")
    try:
        api.validate_auth_configuration()
    except RuntimeError as exc:
        assert "KNOWLEDGEOPS_OIDC_PRINCIPALS" in str(exc)
    else:
        raise AssertionError("OIDC must require an explicit principal mapping.")


def test_oidc_callback_maps_verified_identity_to_tenant_session(monkeypatch):
    issuer = _configure_oidc(monkeypatch)

    class FakeOIDCClient:
        async def authorize_access_token(self, request):
            return {"userinfo": {"sub": "subject-123"}}

        async def load_server_metadata(self):
            return {"issuer": issuer}

    monkeypatch.setattr(api, "get_oidc_client", lambda: FakeOIDCClient())
    with TestClient(api.app) as client:
        callback = client.get("/auth/callback", follow_redirects=False)
        identity = client.get("/auth/me")
        logout = client.post("/auth/logout", headers={"Origin": "https://app.example.com"})
        signed_out_identity = client.get("/auth/me")

    assert callback.status_code == 303
    assert callback.headers["location"] == "https://app.example.com"
    assert identity.status_code == 200
    assert identity.json() == {
        "tenant_id": "tenant-sso",
        "subject": "alice",
        "role": "operator",
        "auth_method": "oidc",
    }
    assert logout.status_code == 200
    assert signed_out_identity.status_code == 401


def test_oidc_callback_maps_verified_email_to_tenant_session(monkeypatch):
    issuer = _configure_oidc(monkeypatch)
    monkeypatch.delenv("KNOWLEDGEOPS_OIDC_PRINCIPALS")
    monkeypatch.setenv(
        "KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS",
        json.dumps({
            "Owner@Example.com": {
                "tenant_id": "tenant-sso",
                "subject": "portfolio-admin",
                "role": "admin",
            }
        }),
    )

    class FakeOIDCClient:
        async def authorize_access_token(self, request):
            return {
                "userinfo": {
                    "sub": "google-subject-456",
                    "email": "owner@example.com",
                    "email_verified": True,
                }
            }

        async def load_server_metadata(self):
            return {"issuer": issuer}

    monkeypatch.setattr(api, "get_oidc_client", lambda: FakeOIDCClient())
    with TestClient(api.app) as client:
        callback = client.get("/auth/callback", follow_redirects=False)
        identity = client.get("/auth/me")

    assert callback.status_code == 303
    assert identity.status_code == 200
    assert identity.json() == {
        "tenant_id": "tenant-sso",
        "subject": "portfolio-admin",
        "role": "admin",
        "auth_method": "oidc",
    }


def test_oidc_email_mapping_rejects_unverified_email(monkeypatch):
    issuer = _configure_oidc(monkeypatch)
    monkeypatch.delenv("KNOWLEDGEOPS_OIDC_PRINCIPALS")
    monkeypatch.setenv(
        "KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS",
        json.dumps({
            "owner@example.com": {
                "tenant_id": "tenant-sso",
                "subject": "portfolio-admin",
                "role": "admin",
            }
        }),
    )

    class FakeOIDCClient:
        async def authorize_access_token(self, request):
            return {
                "userinfo": {
                    "sub": "google-subject-456",
                    "email": "owner@example.com",
                    "email_verified": False,
                }
            }

        async def load_server_metadata(self):
            return {"issuer": issuer}

    monkeypatch.setattr(api, "get_oidc_client", lambda: FakeOIDCClient())
    with TestClient(api.app) as client:
        callback = client.get("/auth/callback")

    assert callback.status_code == 403


def test_oidc_rejects_unmapped_identity(monkeypatch):
    issuer = _configure_oidc(monkeypatch)

    class FakeOIDCClient:
        async def authorize_access_token(self, request):
            return {"userinfo": {"sub": "unknown-subject"}}

        async def load_server_metadata(self):
            return {"issuer": issuer}

    monkeypatch.setattr(api, "get_oidc_client", lambda: FakeOIDCClient())
    with TestClient(api.app) as client:
        callback = client.get("/auth/callback")

    assert callback.status_code == 403


def test_oidc_login_is_not_exposed_when_provider_is_unconfigured(monkeypatch):
    monkeypatch.delenv("KNOWLEDGEOPS_OIDC_DISCOVERY_URL", raising=False)
    monkeypatch.delenv("KNOWLEDGEOPS_OIDC_CLIENT_ID", raising=False)
    monkeypatch.delenv("KNOWLEDGEOPS_OIDC_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("KNOWLEDGEOPS_OIDC_REDIRECT_URI", raising=False)
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "development")
    with TestClient(api.app) as client:
        response = client.get("/auth/login")
    assert response.status_code == 404



def test_oidc_mutating_requests_require_an_allowed_origin(monkeypatch):
    issuer = _configure_oidc(monkeypatch)

    class FakeOIDCClient:
        async def authorize_access_token(self, request):
            return {"userinfo": {"sub": "subject-123"}}

        async def load_server_metadata(self):
            return {"issuer": issuer}

    monkeypatch.setattr(api, "get_oidc_client", lambda: FakeOIDCClient())
    with TestClient(api.app) as client:
        callback = client.get("/auth/callback", follow_redirects=False)
        missing_origin = client.post("/documents")
        untrusted_origin = client.post(
            "/documents", headers={"Origin": "https://attacker.example"}
        )
        trusted_origin = client.post(
            "/documents", headers={"Origin": "https://app.example.com"}
        )

    assert callback.status_code == 303
    assert missing_origin.status_code == 403
    assert untrusted_origin.status_code == 403
    # The trusted request passes the CSRF check and reaches FastAPI body validation.
    assert trusted_origin.status_code == 422
