"""Inspectable research workflow for grounded knowledge answers.

The quality reviewer is intentionally deterministic: it validates citations
against retrieved source filenames rather than pretending to be a second LLM.
"""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from rag import generate_answer
from vector_store import search_documents

CITATION_PATTERN = re.compile(r"\[Source:\s*([^\]]+)\]")


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stage(name: str, agent: str, status: str, started: float, started_at: str, details: str) -> dict[str, Any]:
    completed_at = _timestamp()
    return {
        "name": name,
        "agent": agent,
        "status": status,
        "started_at": started_at,
        "completed_at": completed_at,
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        "details": details,
    }


def run_research_workflow(
    question: str,
    documents: list[str],
    sources: list[str],
    embeddings: Any,
    top_k: int = 4,
    conversation_history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Run retrieval, grounded synthesis, and deterministic citation review."""
    run_id = str(uuid.uuid4())
    workflow_started = time.perf_counter()
    started_at = _timestamp()
    stages: list[dict[str, Any]] = []

    stage_started_at = _timestamp()
    stage_started = time.perf_counter()
    evidence = search_documents(
        question, documents, embeddings, sources=sources, top_k=top_k
    )
    stages.append(
        _stage(
            "research",
            "Research agent",
            "completed",
            stage_started,
            stage_started_at,
            f"Retrieved {len(evidence)} relevant passage(s).",
        )
    )

    answer = "I cannot find sufficient evidence in the uploaded documents."
    if evidence:
        stage_started_at = _timestamp()
        stage_started = time.perf_counter()
        answer = generate_answer(question, evidence, conversation_history or [])
        stages.append(
            _stage(
                "synthesis",
                "Research agent",
                "completed",
                stage_started,
                stage_started_at,
                "Generated an answer using retrieved document passages.",
            )
        )

    allowed_sources = {str(item.get("source", "")) for item in evidence}
    citations = set(CITATION_PATTERN.findall(answer))
    invalid_citations = sorted(citations - allowed_sources)
    missing_citations = bool(evidence) and not citations
    quality_passed = bool(evidence) and not invalid_citations and not missing_citations

    stage_started_at = _timestamp()
    stage_started = time.perf_counter()
    if not evidence:
        quality_status = "needs_review"
        quality_details = "No supporting passages were retrieved."
    elif invalid_citations:
        quality_status = "needs_review"
        quality_details = "The answer cites source filenames that were not retrieved."
    elif missing_citations:
        quality_status = "needs_review"
        quality_details = "The answer did not include a verifiable source citation."
    else:
        quality_status = "passed"
        quality_details = "Every cited filename matches a retrieved source."
    stages.append(
        _stage(
            "quality_review",
            "Citation quality reviewer",
            quality_status,
            stage_started,
            stage_started_at,
            quality_details,
        )
    )

    return {
        "run_id": run_id,
        "workflow": "research_and_quality_review",
        "status": "completed" if quality_passed else "needs_review",
        "started_at": started_at,
        "completed_at": _timestamp(),
        "answer": answer,
        "sources": evidence,
        "stages": stages,
        "quality": {
            "passed": quality_passed,
            "citations_found": sorted(citations),
            "invalid_citations": invalid_citations,
            "missing_citations": missing_citations,
            "reviewer_type": "deterministic",
        },
        "metrics": {
            "retrieved_chunks": len(evidence),
            "elapsed_ms": round((time.perf_counter() - workflow_started) * 1000, 2),
            "token_usage": None,
            "cost_usd": None,
            "usage_note": "Provider token and cost usage are unavailable from the current model adapter.",
        },
    }
