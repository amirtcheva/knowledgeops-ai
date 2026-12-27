"""Inspectable, model-planned research workflow for grounded knowledge answers.

The planner is an LLM agent; retrieval is an explicit tool; citation review is
a deterministic guardrail. Planner failures fall back to the original question.
"""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from rag import generate_answer, plan_research_queries, review_answer_grounding
from vector_store import search_documents

CITATION_PATTERN = re.compile(r"\[Source:\s*([^\]]+)\]")


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stage(name: str, agent: str, status: str, started: float, started_at: str, details: str) -> dict[str, Any]:
    return {
        "name": name,
        "agent": agent,
        "status": status,
        "started_at": started_at,
        "completed_at": _timestamp(),
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        "details": details,
    }


def _retrieve_research_evidence(queries, documents, sources, embeddings, top_k):
    """Execute the retrieval tool for each planned query and deduplicate passages."""
    collected = {}
    for query in queries:
        for item in search_documents(
            query, documents, embeddings, sources=sources, top_k=top_k
        ):
            key = (str(item.get("source", "")), str(item.get("text", "")))
            current = collected.get(key)
            if current is None or float(item.get("score", 0) or 0) > float(current.get("score", 0) or 0):
                collected[key] = item
    ranked = sorted(
        collected.values(),
        key=lambda item: float(item.get("score", 0) or 0),
        reverse=True,
    )
    return ranked[:top_k]


def run_research_workflow(
    question: str,
    documents: list[str],
    sources: list[str],
    embeddings: Any,
    top_k: int = 4,
    conversation_history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Plan searches, retrieve evidence, synthesize an answer, and review citations."""
    run_id = str(uuid.uuid4())
    workflow_started = time.perf_counter()
    started_at = _timestamp()
    stages: list[dict[str, Any]] = []

    stage_started_at = _timestamp()
    stage_started = time.perf_counter()
    planner_fallback = False
    try:
        queries = plan_research_queries(question)
        planner_details = f"Planned {len(queries)} focused search query(s)."
    except Exception as exc:
        # Retrieval remains available if the planning model is temporarily down.
        queries = [question]
        planner_fallback = True
        planner_details = (
            "Planner unavailable; used the original question instead "
            f"({type(exc).__name__})."
        )
    stages.append(
        _stage(
            "planning",
            "Research planner agent",
            "fallback" if planner_fallback else "completed",
            stage_started,
            stage_started_at,
            planner_details,
        )
    )

    stage_started_at = _timestamp()
    stage_started = time.perf_counter()
    evidence = _retrieve_research_evidence(
        queries, documents, sources, embeddings, top_k
    )
    stages.append(
        _stage(
            "research",
            "Document retrieval tool",
            "completed",
            stage_started,
            stage_started_at,
            f"Executed {len(queries)} search(es) and retained {len(evidence)} unique passage(s).",
        )
    )

    retry_queries: list[str] = []
    retry_fallback = False
    if not evidence and not planner_fallback:
        stage_started_at = _timestamp()
        stage_started = time.perf_counter()
        try:
            retry_queries = plan_research_queries(
                "Broaden the search for this question because the first searches returned no document evidence. "
                f"Original question: {question}. Previous searches: {', '.join(queries)}. "
                "Return alternative wording, related terminology, and likely document phrases."
            )
            retry_queries = [query for query in retry_queries if query not in queries]
            retry_details = (
                f"Generated {len(retry_queries)} alternative search query(s) after an empty first pass."
            )
            retry_status = "completed" if retry_queries else "skipped"
        except Exception as exc:
            retry_fallback = True
            retry_details = f"Adaptive planner unavailable ({type(exc).__name__}); no second search was attempted."
            retry_status = "fallback"
        stages.append(
            _stage(
                "adaptive_planning",
                "Research recovery agent",
                retry_status,
                stage_started,
                stage_started_at,
                retry_details,
            )
        )
        if retry_queries:
            stage_started_at = _timestamp()
            stage_started = time.perf_counter()
            evidence = _retrieve_research_evidence(
                retry_queries, documents, sources, embeddings, top_k
            )
            stages.append(
                _stage(
                    "adaptive_research",
                    "Document retrieval tool",
                    "completed",
                    stage_started,
                    stage_started_at,
                    f"Executed {len(retry_queries)} recovery search(es) and retained {len(evidence)} unique passage(s).",
                )
            )

    all_queries = queries + retry_queries

    answer = "I cannot find sufficient evidence in the uploaded documents."
    if evidence:
        stage_started_at = _timestamp()
        stage_started = time.perf_counter()
        answer = generate_answer(question, evidence, conversation_history or [])
        stages.append(
            _stage(
                "synthesis",
                "Answer synthesis agent",
                "completed",
                stage_started,
                stage_started_at,
                "Generated an answer using the deduplicated evidence set.",
            )
        )

    allowed_sources = {str(item.get("source", "")) for item in evidence}
    citations = set(CITATION_PATTERN.findall(answer))
    invalid_citations = sorted(citations - allowed_sources)
    missing_citations = bool(evidence) and not citations
    citation_passed = bool(evidence) and not invalid_citations and not missing_citations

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
            "Deterministic citation reviewer",
            quality_status,
            stage_started,
            stage_started_at,
            quality_details,
        )
    )

    grounding_review = {
        "verdict": "skipped",
        "supported_claims": [],
        "unsupported_claims": [],
        "uncertain_claims": [],
        "reasoning": "Skipped because evidence or citation prerequisites were not met.",
        "model": None,
    }
    grounding_passed = False
    if citation_passed:
        stage_started_at = _timestamp()
        stage_started = time.perf_counter()
        try:
            grounding_review = review_answer_grounding(question, answer, evidence)
            grounding_passed = grounding_review["verdict"] == "supported"
            grounding_status = "passed" if grounding_passed else "needs_review"
            grounding_details = grounding_review.get("reasoning") or (
                f"Model reviewer verdict: {grounding_review['verdict']}."
            )
        except Exception as exc:
            grounding_review = {
                **grounding_review,
                "verdict": "unavailable",
                "reasoning": f"Grounding reviewer unavailable ({type(exc).__name__}).",
            }
            grounding_status = "fallback"
            grounding_details = grounding_review["reasoning"]
        stages.append(
            _stage(
                "grounding_review",
                "LLM evidence-grounding reviewer",
                grounding_status,
                stage_started,
                stage_started_at,
                grounding_details,
            )
        )

    quality_passed = citation_passed and grounding_passed

    return {
        "run_id": run_id,
        "workflow": "planned_research_and_quality_review",
        "status": "completed" if quality_passed else "needs_review",
        "started_at": started_at,
        "completed_at": _timestamp(),
        "answer": answer,
        "sources": evidence,
        "stages": stages,
        "plan": {
            "queries": all_queries,
            "initial_queries": queries,
            "retry_queries": retry_queries,
            "used_fallback": planner_fallback,
            "retry_fallback": retry_fallback,
        },
        "quality": {
            "passed": quality_passed,
            "citations_found": sorted(citations),
            "invalid_citations": invalid_citations,
            "missing_citations": missing_citations,
            "reviewer_type": "deterministic + LLM" if citation_passed else "deterministic",
            "grounding_review": grounding_review,
        },
        "metrics": {
            "retrieved_chunks": len(evidence),
            "search_queries": len(all_queries),
            "elapsed_ms": round((time.perf_counter() - workflow_started) * 1000, 2),
            "token_usage": None,
            "cost_usd": None,
            "usage_note": "Provider token and cost usage are unavailable from the current model adapter. Query planning adds a model call when the planner is available.",
        },
    }
