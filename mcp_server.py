"""Authenticated Model Context Protocol tools for KnowledgeOps AI.

The MCP endpoint is mounted inside the FastAPI application so it shares the
existing OIDC/API-key authentication, tenant context, authorization middleware,
rate limits, and request audit trail.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context

import storage
from agent_workflows import run_research_workflow
from rag import generate_answer
from vector_store import search_documents

MCP_INSTRUCTIONS = (
    "Search and ask questions about the authenticated user's organizational "
    "knowledge. Answers must be grounded in returned source excerpts. "
    "Research workflows require an operator or admin principal. Never infer "
    "access to documents outside the authenticated tenant or document grants."
)


def _principal_from_context(ctx: Context) -> dict[str, str]:
    """Read identity established by the parent FastAPI authentication middleware."""
    request = ctx.request_context.request
    state = getattr(request, "state", None)
    principal = getattr(state, "principal", None)
    tenant_id = getattr(state, "tenant_id", None)
    if not isinstance(principal, dict) or not tenant_id:
        raise PermissionError(
            "Authentication is required. Connect with an authorized OIDC session "
            "or a tenant-scoped X-API-Key."
        )
    subject = principal.get("subject")
    role = principal.get("role")
    if not isinstance(subject, str) or not subject or role not in {
        "admin", "operator", "reviewer", "viewer"
    }:
        raise PermissionError("The authenticated principal is invalid.")
    return {"tenant_id": tenant_id, "subject": subject, "role": role}


def _visible_documents(principal: dict[str, str]):
    """Load only documents visible to the authenticated tenant principal."""
    return storage.load_documents(
        subject=principal["subject"],
        role=principal["role"],
    )


def list_knowledge_documents(ctx: Context) -> dict[str, Any]:
    """List document names and indexed chunk counts visible to the current principal."""
    principal = _principal_from_context(ctx)
    _, sources, _ = _visible_documents(principal)
    counts = Counter(sources)
    return {
        "documents": [
            {"filename": filename, "chunk_count": count}
            for filename, count in sorted(counts.items())
        ],
        "total_documents": len(counts),
        "total_chunks": len(sources),
    }


def search_knowledge(query: str, ctx: Context, top_k: int = 5) -> dict[str, Any]:
    """Search authorized organizational knowledge and return ranked source excerpts."""
    principal = _principal_from_context(ctx)
    normalized_query = query.strip() if isinstance(query, str) else ""
    if not normalized_query or len(normalized_query) > 4000:
        raise ValueError("query must contain between 1 and 4000 characters.")
    if not 1 <= top_k <= 10:
        raise ValueError("top_k must be between 1 and 10.")
    documents, sources, embeddings = _visible_documents(principal)
    if not documents:
        return {"results": [], "message": "No documents are available to this principal."}
    results = search_documents(
        normalized_query, documents, embeddings, sources=sources, top_k=top_k
    )
    return {"query": normalized_query, "results": results}


def ask_knowledge(question: str, ctx: Context) -> dict[str, Any]:
    """Generate an answer grounded in authorized documents and return its evidence."""
    principal = _principal_from_context(ctx)
    normalized_question = question.strip() if isinstance(question, str) else ""
    if not normalized_question or len(normalized_question) > 4000:
        raise ValueError("question must contain between 1 and 4000 characters.")
    documents, sources, embeddings = _visible_documents(principal)
    if not documents:
        return {
            "answer": "No documents are available to this principal.",
            "sources": [],
            "has_evidence": False,
        }
    evidence = search_documents(
        normalized_question, documents, embeddings, sources=sources, top_k=4
    )
    if not evidence:
        return {
            "answer": "I cannot find sufficient evidence in the available documents.",
            "sources": [],
            "has_evidence": False,
        }
    answer = generate_answer(normalized_question, evidence, [])
    return {
        "answer": answer,
        "sources": evidence,
        "has_evidence": True,
        "grounding_note": (
            "The answer was generated from retrieved evidence, but this tool does not run the separate "
            "LLM grounding judge. Retrieved sources are not an independent guarantee of factual correctness; "
            "verify important claims against the cited documents."
        ),
    }


async def run_knowledge_research(
    question: str, ctx: Context, top_k: int = 4
) -> dict[str, Any]:
    """Run and persist a multi-stage research workflow; requires operator or admin access."""
    principal = _principal_from_context(ctx)
    if principal["role"] not in {"operator", "admin"}:
        raise PermissionError("Running research workflows requires operator or admin access.")
    normalized_question = question.strip() if isinstance(question, str) else ""
    if not normalized_question or len(normalized_question) > 4000:
        raise ValueError("question must contain between 1 and 4000 characters.")
    if not 1 <= top_k <= 10:
        raise ValueError("top_k must be between 1 and 10.")

    # MCP calls share the general HTTP request limiter. Apply the API's tighter
    # expensive-operation budget as well because research invokes multiple LLM calls.
    from api import rate_limiter
    from rate_limit import rate_limit_settings

    settings = rate_limit_settings()
    decision = await rate_limiter.async_check(
        f"{principal['tenant_id']}:{principal['subject']}:expensive",
        limit=settings["expensive_limit"],
        window_seconds=settings["window_seconds"],
    )
    if not decision["allowed"]:
        raise RuntimeError(
            f"Research rate limit exceeded. Retry after {decision['retry_after']} seconds."
        )

    documents, sources, embeddings = _visible_documents(principal)
    if not documents:
        raise ValueError("Upload or share documents before starting a research workflow.")
    result = run_research_workflow(
        normalized_question, documents, sources, embeddings, top_k=top_k
    )
    storage.save_workflow_run(
        result, normalized_question, owner_subject=principal["subject"]
    )
    return result


def get_knowledge_research_run(run_id: str, ctx: Context) -> dict[str, Any]:
    """Retrieve a saved research run visible to the authenticated principal."""
    principal = _principal_from_context(ctx)
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id is required.")
    run = storage.get_workflow_run(
        run_id.strip(),
        subject=principal["subject"],
        role=principal["role"],
    )
    if run is None:
        raise ValueError("Research run not found or not accessible.")
    return run


def create_mcp_server() -> MCPServer:
    """Create a fresh MCP server instance for one ASGI application lifespan."""
    server = MCPServer("KnowledgeOps AI", instructions=MCP_INSTRUCTIONS)
    server.tool()(list_knowledge_documents)
    server.tool()(search_knowledge)
    server.tool()(ask_knowledge)
    server.tool()(run_knowledge_research)
    server.tool()(get_knowledge_research_run)
    return server
