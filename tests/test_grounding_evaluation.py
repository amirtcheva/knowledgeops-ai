import pytest

from grounding_evaluation import evaluate_grounding


def _case(expected="supported"):
    return {
        "id": "case-1",
        "question": "What is required?",
        "answer": "Use MFA.",
        "evidence": [{"source": "policy.pdf", "text": "Users must use MFA."}],
        "expected_verdict": expected,
    }


def test_grounding_evaluation_reports_agreement_and_confusion_matrix():
    cases = [_case("supported"), _case("unsupported"), _case("uncertain")]
    verdicts = iter(["supported", "supported", "uncertain"])

    def judge(*args):
        verdict = next(verdicts)
        return {
            "verdict": verdict,
            "supported_claims": ["Use MFA."] if verdict == "supported" else [],
            "unsupported_claims": [],
            "uncertain_claims": [],
            "reasoning": "Test result",
            "model": "test-judge",
        }

    report = evaluate_grounding(cases, judge_fn=judge)

    assert report["metrics"]["accuracy"] == pytest.approx(2 / 3)
    assert report["metrics"]["supported_precision"] == pytest.approx(1 / 2)
    assert report["metrics"]["uncertain_recall"] == 1.0
    assert report["confusion_matrix"]["unsupported"]["supported"] == 1
    assert report["results"][1]["passed"] is False


def test_grounding_evaluation_counts_provider_failures_as_unavailable():
    report = evaluate_grounding(
        [_case()],
        judge_fn=lambda *args: (_ for _ in ()).throw(RuntimeError("provider down")),
    )

    assert report["metrics"]["accuracy"] == 0.0
    assert report["metrics"]["unavailable_reviews"] == 1
    assert report["results"][0]["actual_verdict"] == "unavailable"
    assert report["results"][0]["error_type"] == "RuntimeError"


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda case: case.update(question=" "), "question"),
        (lambda case: case.update(answer=""), "answer"),
        (lambda case: case.update(evidence=[]), "evidence"),
        (lambda case: case.update(expected_verdict="maybe"), "expected_verdict"),
        (lambda case: case.update(evidence=[{"source": "policy.pdf"}]), "needs text"),
    ],
)
def test_grounding_evaluation_validates_cases(mutate, message):
    case = _case()
    mutate(case)
    with pytest.raises(ValueError, match=message):
        evaluate_grounding([case], judge_fn=lambda *args: {"verdict": "supported"})
