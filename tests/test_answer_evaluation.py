import pytest

from answer_evaluation import ABSTENTION_ANSWER, evaluate_answers, load_dataset


def test_answer_evaluation_measures_fact_coverage_citations_and_abstention():
    cases = [
        {
            "id": "mfa",
            "question": "What does the security policy require?",
            "relevant_sources": ["security.pdf"],
            "required_facts": ["Use multi-factor authentication", "Report lost devices"],
            "forbidden_facts": ["automatic termination"],
        },
        {
            "id": "unknown",
            "question": "What is the moon policy?",
            "relevant_sources": [],
            "required_facts": [],
            "forbidden_facts": [],
        },
    ]

    def fake_search(question, documents, embeddings, sources=None, top_k=5):
        if question == cases[0]["question"]:
            return [{"source": "security.pdf", "text": "Policy context"}]
        return []

    def fake_answer(question, evidence, history):
        return (
            "Use multi-factor authentication. [Source: security.pdf] "
            "Report lost devices promptly. [Source: security.pdf]"
        )

    report = evaluate_answers(
        cases, ["chunk"], ["security.pdf"], object(),
        search_fn=fake_search, answer_fn=fake_answer,
    )

    assert report["metrics"]["required_fact_coverage"] == 1.0
    assert report["metrics"]["citation_validity_rate"] == 1.0
    assert report["metrics"]["abstention_accuracy"] == 1.0
    assert report["metrics"]["answerable_case_pass_rate"] == 1.0
    assert report["metrics"]["overall_case_pass_rate"] == 1.0
    assert report["evaluation_scope"] == "deterministic_answer_quality_proxy"


def test_answer_evaluation_flags_missing_facts_forbidden_phrases_and_bad_citations():
    cases = [{
        "question": "What does the policy require?",
        "relevant_sources": ["security.pdf"],
        "required_facts": ["Use multi-factor authentication", "Report lost devices"],
        "forbidden_facts": ["automatic termination"],
    }]

    report = evaluate_answers(
        cases, ["chunk"], ["security.pdf"], object(),
        search_fn=lambda *args, **kwargs: [{"source": "security.pdf", "text": "Policy context"}],
        answer_fn=lambda *args, **kwargs: (
            "Use multi-factor authentication. Automatic termination applies. "
            "[Source: invented.pdf]"
        ),
    )

    result = report["results"][0]
    assert result["matched_facts"] == ["Use multi-factor authentication"]
    assert result["missing_facts"] == ["Report lost devices"]
    assert result["forbidden_matches"] == ["automatic termination"]
    assert result["invalid_citations"] == ["invented.pdf"]
    assert result["passed"] is False
    assert report["metrics"]["required_fact_coverage"] == 0.5
    assert report["metrics"]["citation_validity_rate"] == 0.0


def test_unanswerable_case_fails_if_retrieval_returns_evidence():
    report = evaluate_answers(
        [{"question": "Unknown question", "relevant_sources": [], "required_facts": []}],
        ["chunk"], ["policy.pdf"], object(),
        search_fn=lambda *args, **kwargs: [{"source": "policy.pdf", "text": "Unrelated"}],
        answer_fn=lambda *args, **kwargs: "Here is an unsupported answer.",
    )

    assert report["results"][0]["abstained"] is False
    assert report["results"][0]["passed"] is False
    assert report["metrics"]["abstention_accuracy"] == 0.0


@pytest.mark.parametrize("case", [
    {"question": "", "relevant_sources": [], "required_facts": []},
    {"question": "Valid", "relevant_sources": "policy.pdf", "required_facts": []},
    {"question": "Valid", "relevant_sources": ["policy.pdf"], "required_facts": []},
    {"question": "Valid", "relevant_sources": [], "required_facts": ["must use MFA"]},
    {"question": "Valid", "relevant_sources": [], "required_facts": [], "forbidden_facts": "bad"},
])
def test_answer_evaluation_rejects_invalid_cases(case):
    with pytest.raises(ValueError):
        evaluate_answers([case], ["chunk"], ["policy.pdf"], object())


@pytest.mark.parametrize("top_k", [0, 51])
def test_answer_evaluation_rejects_out_of_range_top_k(top_k):
    with pytest.raises(ValueError):
        evaluate_answers(
            [{"question": "Valid", "relevant_sources": [], "required_facts": []}],
            ["chunk"], ["policy.pdf"], object(), top_k=top_k,
        )


def test_unanswerable_answer_is_standard_abstention():
    report = evaluate_answers(
        [{"question": "Unknown", "relevant_sources": [], "required_facts": []}],
        ["chunk"], ["policy.pdf"], object(),
        search_fn=lambda *args, **kwargs: [],
    )
    assert report["results"][0]["answer"] == ABSTENTION_ANSWER
    assert report["results"][0]["passed"] is True


def test_load_dataset_requires_json_array(tmp_path):
    dataset = tmp_path / "dataset.json"
    dataset.write_text('{"question": "not an array"}', encoding="utf-8")
    with pytest.raises(ValueError, match="JSON array"):
        load_dataset(dataset)


def test_unanswerable_case_does_not_pass_when_evidence_was_retrieved_even_if_model_abstains():
    report = evaluate_answers(
        [{"question": "Unknown", "relevant_sources": [], "required_facts": []}],
        ["chunk"], ["policy.pdf"], object(),
        search_fn=lambda *args, **kwargs: [{"source": "policy.pdf", "text": "Unrelated"}],
        answer_fn=lambda *args, **kwargs: ABSTENTION_ANSWER,
    )

    assert report["results"][0]["abstained"] is False
    assert report["results"][0]["passed"] is False
    assert report["metrics"]["abstention_accuracy"] == 0.0


def test_answerable_case_fails_when_only_irrelevant_sources_are_retrieved():
    report = evaluate_answers(
        [{
            "question": "What does the security policy require?",
            "relevant_sources": ["security.pdf"],
            "required_facts": ["Use multi-factor authentication"],
        }],
        ["chunk"], ["other.pdf"], object(),
        search_fn=lambda *args, **kwargs: [{"source": "other.pdf", "text": "Unrelated"}],
        answer_fn=lambda *args, **kwargs: "Use multi-factor authentication. [Source: other.pdf]",
    )

    assert report["results"][0]["relevant_source_found"] is False
    assert report["results"][0]["passed"] is False
    assert report["metrics"]["relevant_source_hit_rate"] == 0.0
