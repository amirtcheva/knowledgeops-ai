"""Evaluate the model-based grounding reviewer against curated labeled examples.

Cases supply a question, candidate answer, and evidence directly. This isolates
reviewer quality from retrieval and answer-generation variability.
"""
from __future__ import annotations

from typing import Any, Callable

from rag import review_answer_grounding

VERDICTS = ("supported", "unsupported", "uncertain")


def evaluate_grounding(
    cases: list[dict[str, Any]],
    judge_fn: Callable[..., dict[str, Any]] = review_answer_grounding,
) -> dict[str, Any]:
    """Measure reviewer agreement with human-labeled grounding verdicts."""
    if not cases:
        raise ValueError("Grounding evaluation dataset must contain at least one case.")

    results: list[dict[str, Any]] = []
    confusion = {expected: {actual: 0 for actual in (*VERDICTS, "unavailable")} for expected in VERDICTS}

    for position, case in enumerate(cases, start=1):
        question = case.get("question")
        answer = case.get("answer")
        evidence = case.get("evidence")
        expected = case.get("expected_verdict")
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"Case {position}: 'question' must be a non-empty string.")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError(f"Case {position}: 'answer' must be a non-empty string.")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError(f"Case {position}: 'evidence' must be a non-empty list.")
        for evidence_position, item in enumerate(evidence, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"Case {position}: evidence item {evidence_position} must be an object.")
            if not isinstance(item.get("source"), str) or not item["source"].strip():
                raise ValueError(f"Case {position}: evidence item {evidence_position} needs a source.")
            if not isinstance(item.get("text"), str) or not item["text"].strip():
                raise ValueError(f"Case {position}: evidence item {evidence_position} needs text.")
        if expected not in VERDICTS:
            raise ValueError(
                f"Case {position}: 'expected_verdict' must be one of {', '.join(VERDICTS)}."
            )

        error_type = None
        try:
            review = judge_fn(question, answer, evidence)
            actual = review.get("verdict")
            if actual not in VERDICTS:
                actual = "unavailable"
                error_type = "InvalidReviewerVerdict"
        except Exception as exc:
            review = {}
            actual = "unavailable"
            error_type = type(exc).__name__

        passed = actual == expected
        confusion[expected][actual] += 1
        results.append({
            "id": case.get("id", f"case-{position}"),
            "question": question,
            "answer": answer,
            "expected_verdict": expected,
            "actual_verdict": actual,
            "supported_claims": review.get("supported_claims", []),
            "unsupported_claims": review.get("unsupported_claims", []),
            "uncertain_claims": review.get("uncertain_claims", []),
            "reasoning": review.get("reasoning", ""),
            "model": review.get("model"),
            "error_type": error_type,
            "passed": passed,
        })

    total = len(results)
    correct = sum(1 for item in results if item["passed"])
    metrics: dict[str, Any] = {
        "accuracy": correct / total,
        "correct_cases": correct,
        "total_cases": total,
        "unavailable_reviews": sum(row["unavailable"] for row in confusion.values()),
        "overall_case_pass_rate": correct / total,
    }
    for label in VERDICTS:
        true_positive = confusion[label][label]
        predicted = sum(confusion[expected][label] for expected in VERDICTS)
        actual = sum(confusion[label].values())
        metrics[f"{label}_precision"] = true_positive / predicted if predicted else None
        metrics[f"{label}_recall"] = true_positive / actual if actual else None

    return {
        "dataset_size": total,
        "metrics": metrics,
        "confusion_matrix": confusion,
        "results": results,
        "evaluation_scope": "llm_grounding_judge_agreement",
        "notes": [
            "Expected verdicts are human-provided labels; curate and review them carefully.",
            "The evaluation calls the configured LLM reviewer and may incur model usage costs.",
            "Agreement on this dataset does not prove general reviewer reliability; use representative held-out cases and inspect false positives and false negatives.",
            "The judge is a fallible advisory signal, not a replacement for human review.",
        ],
    }
