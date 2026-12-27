"""Offline retrieval evaluation for curated knowledge-base question sets.

This harness evaluates retrieval only; it does not call an LLM or incur model
generation costs. Ground-truth source labels are supplied by the dataset owner.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Callable

from storage import load_documents
from vector_store import search_documents


def evaluate_retrieval(
    cases: list[dict[str, Any]],
    documents: list[str],
    sources: list[str],
    embeddings: Any,
    top_k: int = 5,
    search_fn: Callable[..., list[dict[str, Any]]] = search_documents,
) -> dict[str, Any]:
    """Compute hit rate, MRR, and abstention accuracy over labeled cases."""
    if not cases:
        raise ValueError("Evaluation dataset must contain at least one case.")
    if top_k < 1 or top_k > 50:
        raise ValueError("top_k must be between 1 and 50.")

    results = []
    reciprocal_ranks = []
    answerable_hits = []
    unanswerable_correct = []

    for position, case in enumerate(cases, start=1):
        question = case.get("question")
        relevant_sources = case.get("relevant_sources")
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"Case {position}: 'question' must be a non-empty string.")
        if not isinstance(relevant_sources, list) or any(
            not isinstance(source, str) or not source.strip()
            for source in relevant_sources
        ):
            raise ValueError(f"Case {position}: 'relevant_sources' must be a list of non-empty strings.")

        retrieved = search_fn(
            question, documents, embeddings, sources=sources, top_k=top_k
        )
        ranked_sources = [str(item.get("source", "")) for item in retrieved]
        relevant = set(relevant_sources)
        is_answerable = bool(relevant)
        first_relevant_rank = next(
            (rank for rank, source in enumerate(ranked_sources, start=1) if source in relevant),
            None,
        )

        if is_answerable:
            reciprocal_rank = 1 / first_relevant_rank if first_relevant_rank else 0.0
            reciprocal_ranks.append(reciprocal_rank)
            answerable_hits.append(1.0 if first_relevant_rank else 0.0)
        else:
            reciprocal_rank = None
            unanswerable_correct.append(1.0 if not ranked_sources else 0.0)

        results.append({
            "id": case.get("id", f"case-{position}"),
            "question": question,
            "retrieved_sources": ranked_sources,
            "relevant_sources": sorted(relevant),
            "first_relevant_rank": first_relevant_rank,
            "reciprocal_rank": reciprocal_rank,
            "expected_unanswerable": not is_answerable,
            "abstained": not ranked_sources,
            "passed": (first_relevant_rank is not None) if is_answerable else not ranked_sources,
        })

    return {
        "dataset_size": len(cases),
        "top_k": top_k,
        "metrics": {
            "answerable_cases": len(answerable_hits),
            "hit_rate_at_k": (
                sum(answerable_hits) / len(answerable_hits) if answerable_hits else None
            ),
            "mean_reciprocal_rank": (
                sum(reciprocal_ranks) / len(reciprocal_ranks) if reciprocal_ranks else None
            ),
            "unanswerable_cases": len(unanswerable_correct),
            "abstention_accuracy": (
                sum(unanswerable_correct) / len(unanswerable_correct)
                if unanswerable_correct else None
            ),
            "overall_case_pass_rate": sum(
                1.0 if item["passed"] else 0.0 for item in results
            ) / len(results),
        },
        "results": results,
        "evaluation_scope": "retrieval_only",
        "notes": [
            "Relevant source labels are supplied by the dataset owner.",
            "Unanswerable cases pass only when retrieval returns no passages.",
            "This report does not measure answer correctness, faithfulness, or generation quality.",
        ],
    }


def load_dataset(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as dataset_file:
        payload = json.load(dataset_file)
    if not isinstance(payload, list):
        raise ValueError("Evaluation dataset must be a JSON array of cases.")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate KnowledgeOps retrieval against a labeled JSON dataset.")
    parser.add_argument("--dataset", required=True, help="Path to a JSON array of labeled evaluation cases.")
    parser.add_argument("--top-k", type=int, default=5, help="Number of passages to retrieve (1-50).")
    parser.add_argument("--output", help="Optional path to write the full JSON report.")
    args = parser.parse_args()

    try:
        cases = load_dataset(args.dataset)
        documents, sources, embeddings = load_documents()
        if not documents:
            parser.error("No indexed documents found. Upload and index the evaluation corpus first.")
        report = evaluate_retrieval(cases, documents, sources, embeddings, top_k=args.top_k)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))

    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["metrics"]["overall_case_pass_rate"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
