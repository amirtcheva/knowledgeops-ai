import pytest

from evaluation import evaluate_retrieval, load_dataset


def test_retrieval_metrics_measure_hit_rate_and_mrr():
    cases = [
        {"id": "policy", "question": "What is the MFA policy?", "relevant_sources": ["security.pdf"]},
        {"id": "benefits", "question": "What are the benefits?", "relevant_sources": ["benefits.pdf"]},
        {"id": "unknown", "question": "What is the moon policy?", "relevant_sources": []},
    ]

    def fake_search(question, documents, embeddings, sources=None, top_k=5):
        if question == "What is the MFA policy?":
            return [{"source": "other.pdf"}, {"source": "security.pdf"}]
        if question == "What are the benefits?":
            return [{"source": "benefits.pdf"}]
        return []

    report = evaluate_retrieval(
        cases, ["chunk"], ["security.pdf"], object(), search_fn=fake_search
    )

    assert report["metrics"]["hit_rate_at_k"] == 1.0
    assert report["metrics"]["mean_reciprocal_rank"] == 0.75
    assert report["metrics"]["abstention_accuracy"] == 1.0
    assert report["metrics"]["overall_case_pass_rate"] == 1.0
    assert report["results"][0]["first_relevant_rank"] == 2
    assert report["evaluation_scope"] == "retrieval_only"


def test_retrieval_metrics_flag_missed_relevant_source():
    cases = [{"question": "What is required?", "relevant_sources": ["policy.pdf"]}]
    report = evaluate_retrieval(
        cases, ["chunk"], ["policy.pdf"], object(),
        search_fn=lambda *args, **kwargs: [{"source": "other.pdf"}],
    )

    assert report["metrics"]["hit_rate_at_k"] == 0.0
    assert report["metrics"]["mean_reciprocal_rank"] == 0.0
    assert report["results"][0]["passed"] is False


@pytest.mark.parametrize("cases", [[], [{"question": "", "relevant_sources": []}], [{"question": "Valid", "relevant_sources": "policy.pdf"}]])
def test_retrieval_evaluation_rejects_invalid_cases(cases):
    with pytest.raises(ValueError):
        evaluate_retrieval(cases, ["chunk"], ["policy.pdf"], object())


@pytest.mark.parametrize("top_k", [0, 51])
def test_retrieval_evaluation_rejects_out_of_range_top_k(top_k):
    with pytest.raises(ValueError):
        evaluate_retrieval(
            [{"question": "Valid", "relevant_sources": []}],
            ["chunk"], ["policy.pdf"], object(), top_k=top_k,
        )


def test_load_dataset_requires_json_array(tmp_path):
    dataset = tmp_path / "dataset.json"
    dataset.write_text('{"question": "not an array"}', encoding="utf-8")

    with pytest.raises(ValueError, match="JSON array"):
        load_dataset(dataset)
