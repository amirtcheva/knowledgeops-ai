"""HTTP API for the KnowledgeOps AI knowledge engine.

Tenant-scoped principals, document-level grants, and request-scoped storage
isolation provide application authorization; production still requires hardened
deployment, identity lifecycle management, and operational security controls.
"""
from __future__ import annotations

import io
import os
import logging
import json
import uuid
import re
import secrets
import time
from datetime import datetime, timezone
from collections import Counter
from typing import Any, Literal

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from starlette.middleware.sessions import SessionMiddleware
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from document_processor import chunk_text, extract_text
from agent_workflows import run_research_workflow
from evaluation import evaluate_retrieval
from answer_evaluation import evaluate_answers
from grounding_evaluation import evaluate_grounding
from rag import generate_answer, generate_answer_stream
import storage
from storage import (
    delete_document, get_workflow_run, initialize_database,
    list_workflow_runs, load_documents, save_documents, save_workflow_run,
    get_evaluation_run, list_evaluation_runs, save_evaluation_run,
    get_workflow_review, list_pending_workflow_reviews, save_workflow_review,
    can_manage_document, document_exists, get_document_permissions,
    grant_document_permission, revoke_document_permission,
)
from vector_store import create_embeddings, search_documents
from rate_limit import create_rate_limiter, rate_limit_settings
from observability import annotate_request_span, configure_tracing, shutdown_tracing
from mcp_server import create_mcp_server

logger = logging.getLogger(__name__)
rate_limiter = create_rate_limiter()
MAX_UPLOAD_SIZE = 10 * 1024 * 1024
MAX_TOTAL_UPLOAD_SIZE = 25 * 1024 * 1024
MAX_FILES_PER_REQUEST = 10
TENANT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$")
PUBLIC_PATHS = {"/health", "/ready", "/docs", "/openapi.json", "/redoc", "/auth/login", "/auth/callback"}


ALLOWED_ROLES = {"admin", "operator", "reviewer", "viewer"}
ROLE_PERMISSIONS = {
    "viewer": {"read"},
    "operator": {"read", "operate"},
    "reviewer": {"read", "review"},
    "admin": {"read", "operate", "review", "audit"},
}


def configured_api_keys() -> dict[str, list[dict[str, str]]]:
    """Load tenant-scoped principals; legacy tenant keys remain admin service keys."""
    raw = os.getenv("KNOWLEDGEOPS_API_KEYS", "").strip()
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("KNOWLEDGEOPS_API_KEYS must contain a valid JSON object.") from exc
    if not isinstance(values, dict) or not values:
        raise RuntimeError("KNOWLEDGEOPS_API_KEYS must be a non-empty JSON object.")

    normalized: dict[str, list[dict[str, str]]] = {}
    seen_keys = set()
    for tenant_id, configured in values.items():
        if not isinstance(tenant_id, str) or not TENANT_ID_PATTERN.fullmatch(tenant_id):
            raise RuntimeError("API key tenant identifiers must be valid slugs.")
        if isinstance(configured, str):
            entries = [{"key": configured, "subject": tenant_id + "-service", "role": "admin"}]
        elif isinstance(configured, dict):
            entries = [configured]
        elif isinstance(configured, list) and configured:
            entries = configured
        else:
            raise RuntimeError("Each tenant must map to a key or a non-empty list of principals.")

        normalized[tenant_id] = []
        seen_subjects = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise RuntimeError("Each principal must be an object with key, subject, and role.")
            api_key = entry.get("key")
            subject = entry.get("subject")
            role = entry.get("role")
            if (
                not isinstance(api_key, str)
                or len(api_key) < 32
                or not api_key.strip()
                or api_key != api_key.strip()
            ):
                raise RuntimeError("Each API key must contain at least 32 non-padded characters.")
            if not isinstance(subject, str) or not subject.strip() or len(subject) > 128:
                raise RuntimeError("Each principal needs a non-empty subject of at most 128 characters.")
            subject = subject.strip()
            if not isinstance(role, str) or role not in ALLOWED_ROLES:
                raise RuntimeError("Principal roles must be admin, operator, reviewer, or viewer.")
            if api_key in seen_keys:
                raise RuntimeError("Each principal must use a unique API key.")
            if subject in seen_subjects:
                raise RuntimeError("Principal subjects must be unique within each tenant.")
            seen_keys.add(api_key)
            seen_subjects.add(subject)
            normalized[tenant_id].append({
                "key": api_key,
                "subject": subject,
                "role": role,
            })
    return normalized


def required_permission(request: Request) -> str:
    """Resolve the minimum permission required by an API operation."""
    path = request.url.path
    method = request.method.upper()
    if path == "/audit/events":
        return "audit"
    if path == "/workflows/reviews/pending":
        return "review"
    if method == "POST" and re.fullmatch(r"/workflows/runs/[^/]+/review", path):
        return "review"
    if (
        (method == "POST" and (
            path in {"/documents", "/workflows/research", "/evaluations/run"}
            or re.fullmatch(r"/documents/[^/]+/permissions", path)
        ))
        or (method == "DELETE" and path.startswith("/documents/"))
    ):
        return "operate"
    return "read"


def oidc_settings() -> dict[str, str] | None:
    """Return complete OIDC client settings or reject a partial configuration."""
    names = {
        "discovery_url": "KNOWLEDGEOPS_OIDC_DISCOVERY_URL",
        "client_id": "KNOWLEDGEOPS_OIDC_CLIENT_ID",
        "client_secret": "KNOWLEDGEOPS_OIDC_CLIENT_SECRET",
        "redirect_uri": "KNOWLEDGEOPS_OIDC_REDIRECT_URI",
    }
    values = {key: os.getenv(env_name, "").strip() for key, env_name in names.items()}
    if not any(values.values()):
        return None
    if not all(values.values()):
        missing = [names[key] for key, value in values.items() if not value]
        raise RuntimeError("Incomplete OIDC configuration; missing " + ", ".join(missing))
    if not values["discovery_url"].startswith("https://"):
        raise RuntimeError("The OIDC discovery URL must use HTTPS.")
    if not values["redirect_uri"].startswith("https://") and os.getenv(
        "KNOWLEDGEOPS_ENVIRONMENT", "development"
    ).lower() != "development":
        raise RuntimeError("The OIDC redirect URI must use HTTPS outside development.")
    return values


def configured_oidc_principals() -> dict[str, dict[str, str]]:
    """Map verified issuer/subject pairs to local tenant roles."""
    raw = os.getenv("KNOWLEDGEOPS_OIDC_PRINCIPALS", "").strip()
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("KNOWLEDGEOPS_OIDC_PRINCIPALS must be valid JSON.") from exc
    if not isinstance(values, dict) or not values:
        raise RuntimeError("KNOWLEDGEOPS_OIDC_PRINCIPALS must be a non-empty JSON object.")
    normalized: dict[str, dict[str, str]] = {}
    for identity, entry in values.items():
        if not isinstance(identity, str) or "|" not in identity:
            raise RuntimeError("OIDC principal keys must use the issuer|subject format.")
        issuer, subject_id = identity.split("|", 1)
        issuer = issuer.rstrip("/")
        if not issuer.startswith("https://") or not subject_id.strip():
            raise RuntimeError("OIDC principal keys need an HTTPS issuer and subject.")
        if not isinstance(entry, dict):
            raise RuntimeError("Each OIDC principal must define tenant_id, subject, and role.")
        tenant_id, subject, role = (
            entry.get("tenant_id"), entry.get("subject"), entry.get("role")
        )
        if not isinstance(tenant_id, str) or not TENANT_ID_PATTERN.fullmatch(tenant_id):
            raise RuntimeError("OIDC principal tenant_id must be a valid tenant slug.")
        if not isinstance(subject, str) or not subject.strip() or len(subject) > 128:
            raise RuntimeError("OIDC principal subject must contain 1 to 128 characters.")
        if role not in ALLOWED_ROLES:
            raise RuntimeError("OIDC principal role must be admin, operator, reviewer, or viewer.")
        normalized[issuer + "|" + subject_id] = {
            "tenant_id": tenant_id, "subject": subject.strip(), "role": role
        }
    return normalized


def configured_oidc_email_principals() -> dict[str, dict[str, str]]:
    """Map verified OIDC email addresses to tenant-scoped application principals."""
    raw = os.getenv("KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS", "").strip()
    if not raw:
        return {}
    try:
        values = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS must be valid JSON.") from exc
    if not isinstance(values, dict) or not values:
        raise RuntimeError("KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS must be a non-empty JSON object.")

    normalized: dict[str, dict[str, str]] = {}
    for email, entry in values.items():
        if not isinstance(email, str):
            raise RuntimeError("OIDC email principal keys must be email addresses.")
        email_key = email.strip().lower()
        if "@" not in email_key or any(character.isspace() for character in email_key):
            raise RuntimeError("OIDC email principal keys must be valid email addresses.")
        if not isinstance(entry, dict):
            raise RuntimeError("Each OIDC email principal must define tenant_id, subject, and role.")
        tenant_id, subject, role = (
            entry.get("tenant_id"), entry.get("subject"), entry.get("role")
        )
        if not isinstance(tenant_id, str) or not TENANT_ID_PATTERN.fullmatch(tenant_id):
            raise RuntimeError("OIDC email principal tenant_id must be a valid tenant slug.")
        if not isinstance(subject, str) or not subject.strip() or len(subject) > 128:
            raise RuntimeError("OIDC email principal subject must contain 1 to 128 characters.")
        if role not in ALLOWED_ROLES:
            raise RuntimeError("OIDC email principal role must be admin, operator, reviewer, or viewer.")
        if email_key in normalized:
            raise RuntimeError("OIDC email principal addresses must be unique.")
        normalized[email_key] = {
            "tenant_id": tenant_id, "subject": subject.strip(), "role": role
        }
    return normalized


def tenant_has_subject(tenant_id: str, subject: str) -> bool:
    """Return whether a principal subject is explicitly configured in this tenant."""
    api_key_match = any(
        entry["subject"] == subject
        for entry in configured_api_keys().get(tenant_id, [])
    )
    oidc_match = any(
        entry["tenant_id"] == tenant_id and entry["subject"] == subject
        for entry in configured_oidc_principals().values()
    )
    if api_key_match or oidc_match:
        return True
    return (
        os.getenv("KNOWLEDGEOPS_ENVIRONMENT", "development").lower() == "development"
        and tenant_id == "default"
        and subject == "local-developer"
    )


def get_oidc_client():
    """Create an Authlib OIDC client; provider metadata and keys are fetched over HTTPS."""
    settings = oidc_settings()
    if settings is None:
        raise RuntimeError("OIDC sign-in is not configured.")
    from authlib.integrations.starlette_client import OAuth

    oauth = OAuth()
    oauth.register(
        name="knowledgeops",
        client_id=settings["client_id"],
        client_secret=settings["client_secret"],
        server_metadata_url=settings["discovery_url"],
        client_kwargs={"scope": "openid email profile"},
    )
    return oauth.knowledgeops


def validate_auth_configuration() -> dict[str, list[dict[str, str]]]:
    keys = configured_api_keys()
    oidc = oidc_settings()
    environment = os.getenv("KNOWLEDGEOPS_ENVIRONMENT", "development").lower()
    if environment != "development" and not keys and oidc is None:
        raise RuntimeError(
            "Configure KNOWLEDGEOPS_API_KEYS or OIDC sign-in before running outside development."
        )
    if oidc is not None:
        secret = os.getenv("KNOWLEDGEOPS_SESSION_SECRET", "")
        if len(secret) < 32:
            raise RuntimeError(
                "KNOWLEDGEOPS_SESSION_SECRET must contain at least 32 characters when OIDC is enabled."
            )
        if not configured_oidc_principals() and not configured_oidc_email_principals():
            raise RuntimeError(
                "Configure KNOWLEDGEOPS_OIDC_PRINCIPALS or "
                "KNOWLEDGEOPS_OIDC_EMAIL_PRINCIPALS to map verified identities to tenant roles."
            )
    return keys


app = FastAPI(
    title="KnowledgeOps AI API",
    description="Document ingestion, semantic retrieval, and grounded Q&A.",
    version="0.1.0",
)


origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS", "http://localhost:3000,http://localhost:5173"
    ).split(",")
    if origin.strip()
]



def record_request_audit(
    request_id: str,
    principal: dict[str, str],
    method: str,
    path: str,
    status_code: int,
    started_at: float,
) -> None:
    """Persist request metadata only; never include credentials, bodies, or document text."""
    try:
        storage.save_audit_event({
            "event_id": uuid.uuid4().hex,
            "request_id": request_id,
            "subject": principal["subject"],
            "role": principal["role"],
            "method": method,
            "path": path,
            "status_code": status_code,
            "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
    except Exception:
        logger.exception("Could not persist request audit event %s", request_id)


@app.middleware("http")
async def authenticate_tenant(request: Request, call_next):
    """Authenticate tenant keys, enforce roles, and audit authenticated API requests."""
    if request.method == "OPTIONS" or request.url.path in PUBLIC_PATHS:
        return await call_next(request)

    request_id = uuid.uuid4().hex
    started_at = time.perf_counter()
    request_headers = {"X-Request-ID": request_id}

    try:
        keys = validate_auth_configuration()
    except RuntimeError:
        logger.exception("API authentication is misconfigured request_id=%s", request_id)
        return JSONResponse(
            status_code=503,
            content={"detail": "API authentication is not configured correctly."},
            headers=request_headers,
        )

    tenant_id = "default"
    principal = {"subject": "local-developer", "role": "admin"}
    auth_method = "development"
    session_principal = request.session.get("principal") if hasattr(request, "session") else None
    if session_principal is not None:
        try:
            tenant_id = session_principal["tenant_id"]
            principal = {
                "subject": session_principal["subject"],
                "role": session_principal["role"],
            }
            if (
                not TENANT_ID_PATTERN.fullmatch(tenant_id)
                or principal["role"] not in ALLOWED_ROLES
                or not principal["subject"]
            ):
                raise ValueError("Invalid session principal.")
            auth_method = "oidc"
        except (KeyError, TypeError, ValueError):
            request.session.clear()
            session_principal = None

    if session_principal is None and keys:
        presented_key = request.headers.get("X-API-Key", "")
        matched = next(
            (
                (candidate, entry)
                for candidate, entries in keys.items()
                for entry in entries
                if presented_key and secrets.compare_digest(
                    presented_key.encode("utf-8"), entry["key"].encode("utf-8")
                )
            ),
            None,
        )
        if matched is None:
            logger.warning(
                "API authentication failed request_id=%s method=%s path=%s",
                request_id, request.method, request.url.path,
            )
            return JSONResponse(
                status_code=401,
                content={"detail": "Sign in with SSO or provide a valid service API key."},
                headers={**request_headers, "WWW-Authenticate": "ApiKey"},
            )
        tenant_id, entry = matched
        principal = {"subject": entry["subject"], "role": entry["role"]}
        auth_method = "api_key"
    elif session_principal is None and oidc_settings() is not None:
        return JSONResponse(
            status_code=401,
            content={"detail": "Sign-in required.", "login_url": "/auth/login"},
            headers={**request_headers, "WWW-Authenticate": "Session"},
        )

    request.state.tenant_id = tenant_id
    request.state.principal = principal
    request.state.auth_method = auth_method
    annotate_request_span(request_id, tenant_id, principal["role"])
    token = storage.set_current_tenant(tenant_id)
    try:
        if auth_method == "oidc" and request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin not in origins:
                logger.warning(
                    "OIDC request rejected by origin check request_id=%s method=%s path=%s",
                    request_id, request.method, request.url.path,
                )
                record_request_audit(
                    request_id, principal, request.method, request.url.path, 403, started_at
                )
                return JSONResponse(
                    status_code=403,
                    content={"detail": "The request origin is not allowed for this session."},
                    headers=request_headers,
                )
        permission = required_permission(request)
        if permission not in ROLE_PERMISSIONS[principal["role"]]:
            response = JSONResponse(
                status_code=403,
                content={"detail": "Your API principal does not have permission for this operation."},
                headers=request_headers,
            )
            record_request_audit(
                request_id, principal, request.method, request.url.path, 403, started_at
            )
            return response

        settings = rate_limit_settings()
        expensive_paths = {
            "/ask", "/ask/stream", "/workflows/research", "/evaluations/run",
        }
        is_expensive = (
            request.method == "POST" and (
                request.url.path in expensive_paths or request.url.path == "/documents"
            )
        )
        bucket = "expensive" if is_expensive else "general"
        limit = settings["expensive_limit"] if bucket == "expensive" else settings["general_limit"]
        try:
            decision = await rate_limiter.async_check(
                f"{tenant_id}:{principal['subject']}:{bucket}",
                limit=limit,
                window_seconds=settings["window_seconds"],
            )
        except Exception:
            logger.exception(
                "Shared rate limiter unavailable request_id=%s", request_id
            )
            record_request_audit(
                request_id, principal, request.method, request.url.path, 503, started_at
            )
            return JSONResponse(
                status_code=503,
                content={"detail": "Rate limiting service is temporarily unavailable."},
                headers={**request_headers, "Retry-After": "1"},
            )
        rate_headers = {
            "X-RateLimit-Limit": str(limit),
            "X-RateLimit-Remaining": str(decision["remaining"]),
            "X-RateLimit-Reset": str(decision["reset_after"]),
        }
        if not decision["allowed"]:
            rate_headers["Retry-After"] = str(decision["retry_after"])
            response = JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Retry after the indicated delay."},
                headers={**request_headers, **rate_headers},
            )
            record_request_audit(
                request_id, principal, request.method, request.url.path, 429, started_at
            )
            return response

        try:
            response = await call_next(request)
        except Exception:
            record_request_audit(
                request_id, principal, request.method, request.url.path, 500, started_at
            )
            raise

        record_request_audit(
            request_id, principal, request.method, request.url.path,
            response.status_code, started_at,
        )
        response.headers["X-Request-ID"] = request_id
        for header, value in rate_headers.items():
            response.headers[header] = value
        return response
    finally:
        storage.reset_current_tenant(token)

# Register sessions after the authentication middleware so the signed session
# is present on request.scope before authenticate_tenant reads request.session.
SESSION_SECRET = os.getenv("KNOWLEDGEOPS_SESSION_SECRET") or secrets.token_urlsafe(48)
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="knowledgeops_session",
    max_age=8 * 60 * 60,
    same_site=os.getenv("KNOWLEDGEOPS_SESSION_SAME_SITE", "lax").lower(),
    https_only=os.getenv("KNOWLEDGEOPS_ENVIRONMENT", "development").lower() != "development",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Request-ID", "X-RateLimit-Limit", "X-RateLimit-Remaining",
        "X-RateLimit-Reset", "Retry-After",
    ],
)

class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=4, ge=1, le=10)


class DocumentPermissionRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=128)
    permission: Literal["read", "write"]


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    conversation_history: list[ConversationMessage] = Field(
        default_factory=list, max_length=12
    )


class ResearchWorkflowRequest(AskRequest):
    top_k: int = Field(default=4, ge=1, le=10)


class EvaluationRequest(BaseModel):
    evaluation_type: Literal["retrieval", "answer", "grounding"]
    cases: list[dict[str, Any]] = Field(min_length=1, max_length=100)
    top_k: int = Field(default=5, ge=1, le=10)


class WorkflowReviewRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str = Field(default="", max_length=2000)


_mcp_session_context = None
mcp_server = None
mcp_mount = None


@app.on_event("startup")
async def startup() -> None:
    global _mcp_session_context, mcp_server
    validate_auth_configuration()
    rate_limit_settings()
    if not configured_api_keys() and oidc_settings() is None:
        logger.warning(
            "API authentication is disabled in development; bind the API to localhost only."
        )
    initialize_database()
    # A fresh manager is required for every host-app lifespan (including repeated
    # TestClient lifespans). Mounted MCP apps do not run their own lifespan.
    mcp_server = create_mcp_server()
    mcp_mount.app = mcp_server.streamable_http_app()
    _mcp_session_context = mcp_server.session_manager.run()
    await _mcp_session_context.__aenter__()


@app.on_event("shutdown")
async def shutdown() -> None:
    """Flush MCP sessions, telemetry, and shared infrastructure clients cleanly."""
    global _mcp_session_context
    if _mcp_session_context is not None:
        await _mcp_session_context.__aexit__(None, None, None)
        _mcp_session_context = None
    await rate_limiter.close()
    shutdown_tracing()


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe: the API process can answer HTTP requests."""
    return {"status": "ok", "service": "knowledgeops-ai-api"}


@app.get("/ready")
async def readiness():
    """Readiness probe: verify the active tenant database and rate limiter."""
    checks: dict[str, str] = {}
    try:
        storage.check_database_connection()
        checks["database"] = "ok"
    except Exception:
        logger.exception("Database readiness check failed")
        checks["database"] = "unavailable"

    try:
        limiter_ready = await rate_limiter.async_healthcheck()
        checks["rate_limiter"] = "ok" if limiter_ready else "unavailable"
    except Exception:
        logger.exception("Rate-limiter readiness check failed")
        checks["rate_limiter"] = "unavailable"

    ready = all(value == "ok" for value in checks.values())
    return JSONResponse(
        status_code=200 if ready else 503,
        content={"status": "ready" if ready else "not_ready", "checks": checks},
    )


@app.get("/auth/login")
async def oidc_login(request: Request):
    """Start an OpenID Connect authorization-code flow with state and nonce validation."""
    if oidc_settings() is None:
        raise HTTPException(status_code=404, detail="OIDC sign-in is not configured.")
    client = get_oidc_client()
    return await client.authorize_redirect(
        request, redirect_uri=oidc_settings()["redirect_uri"]
    )


@app.get("/auth/callback")
async def oidc_callback(request: Request):
    """Validate the OIDC response and map the verified issuer/subject to a tenant role."""
    if oidc_settings() is None:
        raise HTTPException(status_code=404, detail="OIDC sign-in is not configured.")
    try:
        client = get_oidc_client()
        token = await client.authorize_access_token(request)
        # Authlib validates the OIDC ID token signature, issuer, audience, expiry,
        # and nonce, and exposes its verified claims as token["userinfo"].
        userinfo = token.get("userinfo")
        if not isinstance(userinfo, dict):
            raise ValueError("The provider did not return verified OpenID Connect ID-token claims.")
        metadata = await client.load_server_metadata()
        issuer = metadata.get("issuer", "")
        subject_id = userinfo.get("sub", "")
        if not issuer or not subject_id:
            raise ValueError("The identity provider did not return a verified issuer and subject.")
        identity_key = issuer.rstrip("/") + "|" + subject_id
        principal = configured_oidc_principals().get(identity_key)
        if principal is None:
            email = userinfo.get("email")
            email_verified = userinfo.get("email_verified") is True
            if email_verified and isinstance(email, str):
                principal = configured_oidc_email_principals().get(email.strip().lower())
        if principal is None:
            logger.warning("OIDC sign-in rejected for an unmapped issuer/subject.")
            raise HTTPException(status_code=403, detail="Your SSO identity is not authorized.")
        request.session.clear()
        request.session["principal"] = principal
        frontend_origin = os.getenv("KNOWLEDGEOPS_WEB_ORIGIN", "http://localhost:3000").rstrip("/")
        if not frontend_origin.startswith(("https://", "http://localhost", "http://127.0.0.1")):
            raise RuntimeError("KNOWLEDGEOPS_WEB_ORIGIN must be an HTTPS origin outside development.")
        return RedirectResponse(frontend_origin, status_code=303)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("OIDC callback failed")
        raise HTTPException(status_code=401, detail="SSO sign-in could not be completed.") from exc


@app.post("/auth/logout")
async def oidc_logout(request: Request):
    """Clear the local application session after the authenticated origin check."""
    request.session.clear()
    return {"message": "Signed out."}


@app.get("/auth/me")
def current_principal(request: Request) -> dict[str, str]:
    """Return the authenticated tenant and principal identity for the current request."""
    return {
        "tenant_id": request.state.tenant_id,
        "subject": request.state.principal["subject"],
        "role": request.state.principal["role"],
        "auth_method": request.state.auth_method,
    }


@app.get("/audit/events")
def audit_events(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    subject: str | None = Query(default=None, min_length=1, max_length=128),
) -> dict[str, Any]:
    """List tenant-local API request audit events; admin access is required."""
    try:
        events = storage.list_audit_events(limit=limit, offset=offset, subject=subject)
        return {"events": events, "limit": limit, "offset": offset, "subject": subject}
    except Exception as exc:
        logger.exception("Audit event lookup failed")
        raise HTTPException(status_code=503, detail="Audit history is unavailable.") from exc


@app.get("/documents")
def list_documents(http_request: Request) -> dict[str, Any]:
    principal = http_request.state.principal
    _, sources, _ = load_documents(subject=principal["subject"], role=principal["role"])
    counts = Counter(sources)
    return {
        "documents": [
            {
                "filename": filename,
                "chunk_count": count,
                "can_manage": can_manage_document(
                    filename, principal["subject"], principal["role"]
                ),
            }
            for filename, count in sorted(counts.items())
        ],
        "total_documents": len(counts),
        "total_chunks": len(sources),
    }


@app.post("/documents")
async def upload_documents(
    http_request: Request,
    files: list[UploadFile] = File(...),
) -> dict[str, Any]:
    if len(files) > MAX_FILES_PER_REQUEST:
        raise HTTPException(
            status_code=413,
            detail=f"Upload at most {MAX_FILES_PER_REQUEST} files per request.",
        )

    chunks: list[str] = []
    sources: list[str] = []
    accepted_files: list[str] = []
    total_upload_bytes = 0

    for upload in files:
        filename = (upload.filename or "").strip()
        if not filename or filename in {".", ".."} or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=400, detail="Invalid filename.")
        if not filename.lower().endswith((".pdf", ".txt")):
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported file type: {filename}. Upload PDF or TXT files.",
            )
        raw = await upload.read(MAX_UPLOAD_SIZE + 1)
        if len(raw) > MAX_UPLOAD_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"{filename} exceeds the 10 MB upload limit.",
            )
        total_upload_bytes += len(raw)
        if total_upload_bytes > MAX_TOTAL_UPLOAD_SIZE:
            raise HTTPException(
                status_code=413,
                detail="Combined upload size exceeds the 25 MB request limit.",
            )
        if not raw:
            continue
        file_like = io.BytesIO(raw)
        file_like.name = filename
        try:
            extracted = extract_text(file_like)
        except Exception as exc:
            logger.exception("Document extraction failed for %s", filename)
            raise HTTPException(
                status_code=422, detail=f"Could not process {filename}."
            ) from exc
        file_chunks = chunk_text(extracted)
        if file_chunks:
            chunks.extend(file_chunks)
            sources.extend([filename] * len(file_chunks))
            accepted_files.append(filename)

    if not chunks:
        raise HTTPException(status_code=422, detail="No readable text found in uploads.")

    try:
        embeddings = create_embeddings(chunks)
        save_documents(
            chunks, sources, embeddings,
            owner_subject=http_request.state.principal["subject"],
        )
    except Exception as exc:
        logger.exception("Document indexing failed")
        raise HTTPException(status_code=503, detail="Document indexing failed.") from exc

    return {
        "message": "Documents indexed successfully.",
        "files": accepted_files,
        "chunks_created": len(chunks),
    }


@app.get("/documents/{filename}/permissions")
def document_permissions(filename: str, http_request: Request) -> dict[str, Any]:
    principal = http_request.state.principal
    if not can_manage_document(filename, principal["subject"], principal["role"]):
        raise HTTPException(status_code=403, detail="You cannot manage access to this document.")
    if not document_exists(filename):
        raise HTTPException(status_code=404, detail="Document not found.")
    return {"filename": filename, "permissions": get_document_permissions(filename)}


@app.post("/documents/{filename}/permissions")
def share_document(
    filename: str,
    permission_request: DocumentPermissionRequest,
    http_request: Request,
) -> dict[str, Any]:
    principal = http_request.state.principal
    if not can_manage_document(filename, principal["subject"], principal["role"]):
        raise HTTPException(status_code=403, detail="Only a document owner, writer, or tenant admin can share it.")
    target_subject = permission_request.subject.strip()
    if not target_subject or len(target_subject) > 128:
        raise HTTPException(status_code=422, detail="A valid target principal subject is required.")
    if not tenant_has_subject(http_request.state.tenant_id, target_subject):
        raise HTTPException(status_code=422, detail="The target subject is not configured in this tenant.")
    try:
        permissions = grant_document_permission(
            filename,
            target_subject,
            permission_request.permission,
            principal["subject"],
        )
        return {"filename": filename, "permissions": permissions}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Document not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.delete("/documents/{filename}/permissions/{subject}")
def unshare_document(filename: str, subject: str, http_request: Request) -> dict[str, Any]:
    principal = http_request.state.principal
    if not can_manage_document(filename, principal["subject"], principal["role"]):
        raise HTTPException(status_code=403, detail="Only a document owner, writer, or tenant admin can change access.")
    if not document_exists(filename):
        raise HTTPException(status_code=404, detail="Document not found.")
    return {
        "filename": filename,
        "permissions": revoke_document_permission(filename, subject),
    }


@app.delete("/documents/{filename}")
def remove_document(filename: str, http_request: Request) -> dict[str, str]:
    principal = http_request.state.principal
    if not document_exists(filename):
        raise HTTPException(status_code=404, detail="Document not found.")
    if not can_manage_document(filename, principal["subject"], principal["role"]):
        raise HTTPException(status_code=403, detail="Only a document owner, writer, or tenant admin can delete it.")
    delete_document(filename)
    return {"message": f"Deleted document: {filename}"}


@app.post("/search")
def search(request: SearchRequest, http_request: Request) -> dict[str, Any]:
    principal = http_request.state.principal
    documents, sources, embeddings = load_documents(
        subject=principal["subject"], role=principal["role"]
    )
    if not documents:
        return {"results": []}
    try:
        results = search_documents(
            request.query,
            documents,
            embeddings,
            sources=sources,
            top_k=request.top_k,
        )
    except Exception as exc:
        logger.exception("Semantic search failed")
        raise HTTPException(status_code=503, detail="Search failed.") from exc
    return {"results": results}


@app.post("/ask")
def ask(request: AskRequest, http_request: Request) -> dict[str, Any]:
    principal = http_request.state.principal
    documents, sources, embeddings = load_documents(
        subject=principal["subject"], role=principal["role"]
    )
    if not documents:
        raise HTTPException(status_code=409, detail="Upload documents before asking questions.")
    try:
        results = search_documents(
            request.question, documents, embeddings, sources=sources, top_k=4
        )
        if not results:
            answer = "I cannot find sufficient evidence in the uploaded documents."
        else:
            answer = generate_answer(
                request.question,
                results,
                [message.model_dump() if hasattr(message, "model_dump") else message.dict()
                 for message in request.conversation_history],
            )
    except Exception as exc:
        logger.exception("Answer generation failed")
        raise HTTPException(status_code=503, detail="Answer generation failed.") from exc
    return {"answer": answer, "sources": results}


@app.post("/ask/stream")
def ask_stream(request: AskRequest, http_request: Request) -> StreamingResponse:
    """Stream a grounded answer using only documents visible to this principal."""
    principal = http_request.state.principal
    documents, sources, embeddings = load_documents(
        subject=principal["subject"], role=principal["role"]
    )
    if not documents:
        raise HTTPException(status_code=409, detail="Upload documents before asking questions.")

    history = [
        message.model_dump() if hasattr(message, "model_dump") else message.dict()
        for message in request.conversation_history
    ]
    try:
        results = search_documents(
            request.question, documents, embeddings, sources=sources, top_k=4
        )
    except Exception as exc:
        logger.exception("Streaming answer retrieval failed")
        raise HTTPException(status_code=503, detail="Search failed.") from exc

    def events():
        try:
            if results:
                for token in generate_answer_stream(request.question, results, history):
                    yield f"data: {json.dumps({'event': 'token', 'token': token})}\n\n"
            else:
                token = "I cannot find sufficient evidence in the uploaded documents."
                yield f"data: {json.dumps({'event': 'token', 'token': token})}\n\n"
            yield f"data: {json.dumps({'event': 'done', 'sources': results})}\n\n"
        except Exception:
            logger.exception("Streaming answer generation failed")
            yield f"data: {json.dumps({'event': 'error', 'message': 'Answer generation failed.'})}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/evaluations/run")
def run_evaluation(request: EvaluationRequest, http_request: Request) -> dict[str, Any]:
    """Run and persist an evaluation over only this principal's visible documents."""
    principal = http_request.state.principal
    started_at = datetime.now(timezone.utc).isoformat()
    try:
        if request.evaluation_type == "grounding":
            report = evaluate_grounding(request.cases)
        else:
            documents, sources, embeddings = load_documents(
                subject=principal["subject"], role=principal["role"]
            )
            if not documents:
                raise HTTPException(status_code=409, detail="Upload documents before running an evaluation.")
            if request.evaluation_type == "retrieval":
                report = evaluate_retrieval(
                    request.cases, documents, sources, embeddings, top_k=request.top_k
                )
            else:
                report = evaluate_answers(
                    request.cases, documents, sources, embeddings, top_k=request.top_k
                )
        completed_at = datetime.now(timezone.utc).isoformat()
        run_id = str(uuid.uuid4())
        save_evaluation_run({
            "run_id": run_id,
            "evaluation_type": request.evaluation_type,
            "status": "completed",
            "started_at": started_at,
            "completed_at": completed_at,
            "dataset_size": report["dataset_size"],
            "top_k": request.top_k,
            "report": report,
        }, owner_subject=principal["subject"])
        return {
            "run_id": run_id,
            "started_at": started_at,
            "completed_at": completed_at,
            "evaluation_type": request.evaluation_type,
            **report,
        }
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Evaluation run failed")
        raise HTTPException(status_code=503, detail="Evaluation could not be completed.") from exc


@app.get("/evaluations/runs")
def evaluation_runs(
    http_request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List recent evaluation summaries, newest first."""
    try:
        principal = http_request.state.principal
        runs = list_evaluation_runs(
            limit=limit, offset=offset,
            subject=principal["subject"], role=principal["role"],
        )
        return {"runs": runs, "limit": limit, "offset": offset}
    except Exception as exc:
        logger.exception("Evaluation history lookup failed")
        raise HTTPException(status_code=503, detail="Evaluation history is unavailable.") from exc


@app.get("/evaluations/runs/{run_id}")
def evaluation_run_detail(run_id: str, http_request: Request) -> dict[str, Any]:
    """Return the complete saved evaluation report when owned by this principal."""
    try:
        principal = http_request.state.principal
        run = get_evaluation_run(
            run_id, subject=principal["subject"], role=principal["role"]
        )
    except Exception as exc:
        logger.exception("Evaluation run lookup failed")
        raise HTTPException(status_code=503, detail="Evaluation run is unavailable.") from exc
    if run is None:
        raise HTTPException(status_code=404, detail="Evaluation run not found.")
    return run


@app.post("/workflows/research")
def research_workflow(
    request: ResearchWorkflowRequest, http_request: Request
) -> dict[str, Any]:
    """Run research over documents visible to the authenticated principal."""
    principal = http_request.state.principal
    documents, sources, embeddings = load_documents(
        subject=principal["subject"], role=principal["role"]
    )
    if not documents:
        raise HTTPException(status_code=409, detail="Upload documents before starting a workflow.")

    history = [
        message.model_dump() if hasattr(message, "model_dump") else message.dict()
        for message in request.conversation_history
    ]
    try:
        result = run_research_workflow(
            request.question,
            documents,
            sources,
            embeddings,
            top_k=request.top_k,
            conversation_history=history,
        )
        save_workflow_run(result, request.question, owner_subject=principal["subject"])
        return result
    except Exception as exc:
        logger.exception("Research workflow failed")
        raise HTTPException(status_code=503, detail="Research workflow failed.") from exc


@app.get("/workflows/runs")
def workflow_runs(
    http_request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List recent workflow runs, newest first."""
    try:
        principal = http_request.state.principal
        runs = list_workflow_runs(
            limit=limit, offset=offset,
            subject=principal["subject"], role=principal["role"],
        )
        return {"runs": runs, "limit": limit, "offset": offset}
    except Exception as exc:
        logger.exception("Workflow history lookup failed")
        raise HTTPException(status_code=503, detail="Workflow history is unavailable.") from exc


@app.get("/workflows/runs/{run_id}")
def workflow_run_detail(run_id: str, http_request: Request) -> dict[str, Any]:
    """Return the complete execution trace only to its owner or a tenant admin."""
    try:
        principal = http_request.state.principal
        run = get_workflow_run(
            run_id, subject=principal["subject"], role=principal["role"]
        )
    except Exception as exc:
        logger.exception("Workflow run lookup failed")
        raise HTTPException(status_code=503, detail="Workflow run is unavailable.") from exc
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found.")
    run["review"] = get_workflow_review(run_id)
    return run


@app.get("/workflows/reviews/pending")
def pending_workflow_reviews(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List quality-flagged workflow runs that still need a human decision."""
    try:
        runs = list_pending_workflow_reviews(limit=limit, offset=offset)
        return {"runs": runs, "limit": limit, "offset": offset}
    except Exception as exc:
        logger.exception("Pending workflow review lookup failed")
        raise HTTPException(status_code=503, detail="Pending reviews are unavailable.") from exc


@app.post("/workflows/runs/{run_id}/review")
def decide_workflow_review(
    run_id: str,
    review_request: WorkflowReviewRequest,
    http_request: Request,
) -> dict[str, Any]:
    """Record a final human decision attributed to the authenticated principal."""
    run = get_workflow_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Workflow run not found.")
    if run["status"] != "needs_review":
        raise HTTPException(status_code=409, detail="This workflow run does not require a review decision.")
    try:
        review = save_workflow_review(
            run_id,
            review_request.decision,
            review_request.note,
            reviewer_id=http_request.state.principal["subject"],
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Workflow review decision could not be saved")
        raise HTTPException(status_code=503, detail="Review decision could not be saved.") from exc
    return {"run_id": run_id, "review": review}


# Instrument the completed FastAPI application only when an OTLP endpoint is configured.
configure_tracing(app)

# Keep the MCP endpoint inside the authenticated FastAPI middleware stack.
# The mount's app is refreshed on each host lifespan because the SDK's session
# manager is intentionally single-use.
mcp_server = create_mcp_server()
app.mount("/", mcp_server.streamable_http_app())
mcp_mount = app.router.routes[-1]
