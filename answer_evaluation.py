"""Offline answer-quality evaluation using curated expected facts.

This is a deterministic proxy, not a semantic judge. It checks expected fact
phrases, prohibited phrases, and citation filenames; passing does not prove
that an answer is fully correct, complete, or faithful.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any, Callable

from rag import generate_answer
from storage import load_documents
from vector_store import search_documents

ABSTENTION_ANSWER = "I cannot find sufficient evidence in the uploaded documents."
CITATION_PATTERN = re.compile(r"\[Source:\s*([^\]]+)\]")


def _normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def evaluate_answers(
    cases: list[dict[str, Any]],
    documents: list[str],
    sources: list[str],
    embeddings: Any,
    top_k: int = 5,
    search_fn: Callable[..., list[dict[str, Any]]] = search_documents,
    answer_fn: Callable[..., str] = generate_answer,
) -> dict[str, Any]:
    """Evaluate generated answers against required/forbidden phrase labels."""
    if not cases:
        raise ValueError("Evaluation dataset must contain at least one case.")
    if top_k < 1 or top_k > 50:
        raise ValueError("top_k must be between 1 and 50.")

    results: list[dict[str, Any]] = []
    expected_fact_count = 0
    matched_fact_count = 0
    citation_count = 0
    valid_citation_count = 0
    answerable_passes: list[float] = []
    unanswerable_passes: list[float] = []
    forbidden_match_count = 0
    relevant_source_hits = 0

    for position, case in enumerate(cases, start=1):
        question = case.get("question")
        relevant_sources = case.get("relevant_sources")
        required_facts = case.get("required_facts")
        forbidden_facts = case.get("forbidden_facts", [])

        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"Case {position}: 'question' must be a non-empty string.")
        if not isinstance(relevant_sources, list) or any(
            not isinstance(item, str) or not item.strip() for item in relevant_sources
        ):
            raise ValueError(f"Case {position}: 'relevant_sources' must be a list of non-empty strings.")
        if not isinstance(required_facts, list) or any(
            not isinstance(item, str) or not item.strip() for item in required_facts
        ):
            raise ValueError(f"Case {position}: 'required_facts' must be a list of non-empty strings.")
        if not isinstance(forbidden_facts, list) or any(
            not isinstance(item, str) or not item.strip() for item in forbidden_facts
        ):
            raise ValueError(f"Case {position}: 'forbidden_facts' must be a list of non-empty strings.")

        answerable = bool(relevant_sources)
        if answerable and not required_facts:
            raise ValueError(f"Case {position}: answerable cases must define at least one required_fact.")
        if not answerable and required_facts:
            raise ValueError(f"Case {position}: unanswerable cases cannot define required_facts.")

        evidence = search_fn(question, documents, embeddings, sources=sources, top_k=top_k)
        retrieved_sources = [str(item.get("source", "")) for item in evidence]
        if evidence:
            answer = answer_fn(question, evidence, [])
        else:
            answer = ABSTENTION_ANSWER

        normalized_answer = _normalize(answer)
        matched_facts = [fact for fact in required_facts if _normalize(fact) in normalized_answer]
        missing_facts = [fact for fact in required_facts if fact not in matched_facts]
        forbidden_matches = [fact for fact in forbidden_facts if _normalize(fact) in normalized_answer]
        citations = CITATION_PATTERN.findall(answer)
        allowed_sources = set(retrieved_sources)
        relevant_source_found = bool(allowed_sources.intersection(relevant_sources))
        if relevant_source_found:
            relevant_source_hits += 1
        invalid_citations = sorted(set(citations) - allowed_sources)

        expected_fact_count += len(required_facts)
        matched_fact_count += len(matched_facts)
        citation_count += len(citations)
        valid_citation_count += sum(1 for citation in citations if citation in allowed_sources)
        forbidden_match_count += len(forbidden_matches)

        if answerable:
            passed = relevant_source_found and not missing_facts and not forbidden_matches and bool(citations) and not invalid_citations
            answerable_passes.append(1.0 if passed else 0.0)
            abstained = False
        else:
            abstained = not evidence and answer.strip() == ABSTENTION_ANSWER
            passed = abstained
            unanswerable_passes.append(1.0 if passed else 0.0)

        results.append({
            "id": case.get("id", f"case-{position}"),
            "question": question,
            "answer": answer,
            "retrieved_sources": retrieved_sources,
            "relevant_sources": relevant_sources,
            "relevant_source_found": relevant_source_found,
            "expected_unanswerable": not answerable,
            "abstained": abstained,
            "required_facts": required_facts,
            "matched_facts": matched_facts,
            "missing_facts": missing_facts,
            "forbidden_matches": forbidden_matches,
            "citations_found": citations,
            "invalid_citations": invalid_citations,
            "passed": passed,
        })

    return {
        "dataset_size": len(cases),
        "top_k": top_k,
        "metrics": {
            "answerable_cases": len(answerable_passes),
            "answerable_case_pass_rate": (
                sum(answerable_passes) / len(answerable_passes) if answerable_passes else None
            ),
            "relevant_source_hit_rate": (
                relevant_source_hits / len(answerable_passes) if answerable_passes else None
            ),
            "required_fact_coverage": (
                matched_fact_count / expected_fact_count if expected_fact_count else None
            ),
            "required_facts_matched": matched_fact_count,
            "required_facts_total": expected_fact_count,
            "citation_validity_rate": (
                valid_citation_count / citation_count if citation_count else None
            ),
            "citations_valid": valid_citation_count,
            "citations_total": citation_count,
            "unanswerable_cases": len(unanswerable_passes),
            "abstention_accuracy": (
                sum(unanswerable_passes) / len(unanswerable_passes) if unanswerable_passes else None
            ),
            "forbidden_phrase_matches": forbidden_match_count,
            "overall_case_pass_rate": sum(item["passed"] for item in results) / len(results),
        },
        "results": results,
        "evaluation_scope": "deterministic_answer_quality_proxy",
        "notes": [
            "Required and forbidden facts are checked by normalized phrase matching, not semantic interpretation.",
            "Answerable cases pass only when every required phrase appears, no forbidden phrase appears, and citations match retrieved source filenames.",
            "Unanswerable cases pass only when retrieval returns no evidence and the workflow abstains with its standard response.",
            "Passing does not prove factual correctness, completeness, or faithfulness; human review remains necessary.",
        ],
    }


def load_dataset(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as dataset_file:
        payload = json.load(dataset_file)
    if not isinstance(payload, list):
        raise ValueError("Evaluation dataset must be a JSON array of cases.")
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate KnowledgeOps answer quality against curated phrase labels.")
    parser.add_argument("--dataset", required=True, help="Path to a JSON array of labeled evaluation cases.")
    parser.add_argument("--top-k", type=int, default=5, help="Number of passages to retrieve (1-50).")
    parser.add_argument("--output", help="Optional path to write the full JSON report.")
    args = parser.parse_args()

    try:
        cases = load_dataset(args.dataset)
        documents, sources, embeddings = load_documents()
        if not documents:
            parser.error("No indexed documents found. Upload and index the evaluation corpus first.")
        report = evaluate_answers(cases, documents, sources, embeddings, top_k=args.top_k)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(str(exc))

    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if report["metrics"]["overall_case_pass_rate"] == 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
