from fastapi.testclient import TestClient

import api


def test_retrieval_evaluation_endpoint_returns_report(monkeypatch):
    expected = {
        "dataset_size": 1,
        "metrics": {"hit_rate_at_k": 1.0},
        "results": [{"id": "case-1", "passed": True}],
        "evaluation_scope": "retrieval_only",
        "notes": [],
    }
    monkeypatch.setattr(api, "load_documents", lambda: (["chunk"], ["policy.pdf"], object()))
    captured = {}

    def fake_evaluate(cases, documents, sources, embeddings, top_k):
        captured["cases"] = cases
        captured["top_k"] = top_k
        return expected

    monkeypatch.setattr(api, "evaluate_retrieval", fake_evaluate)
    with TestClient(api.app) as client:
        response = client.post("/evaluations/run", json={
            "evaluation_type": "retrieval",
            "top_k": 3,
            "cases": [{"question": "What is required?", "relevant_sources": ["policy.pdf"]}],
        })

    assert response.status_code == 200
    assert response.json()["evaluation_type"] == "retrieval"
    assert response.json()["metrics"]["hit_rate_at_k"] == 1.0
    assert captured["top_k"] == 3


def test_answer_evaluation_endpoint_returns_report(monkeypatch):
    expected = {
        "dataset_size": 1,
        "metrics": {"required_fact_coverage": 1.0},
        "results": [{"id": "case-1", "passed": True}],
        "evaluation_scope": "deterministic_answer_quality_proxy",
        "notes": ["Phrase matching is not semantic evaluation."],
    }
    monkeypatch.setattr(api, "load_documents", lambda: (["chunk"], ["policy.pdf"], object()))
    monkeypatch.setattr(api, "evaluate_answers", lambda *args, **kwargs: expected)
    with api.TestClient(api.app) as client:
        response = client.post("/evaluations/run", json={
            "evaluation_type": "answer",
            "cases": [{
                "question": "What is required?",
                "relevant_sources": ["policy.pdf"],
                "required_facts": ["Use MFA"],
            }],
        })

    assert response.status_code == 200
    assert response.json()["evaluation_type"] == "answer"
    assert response.json()["metrics"]["required_fact_coverage"] == 1.0


def test_evaluation_requires_indexed_documents(monkeypatch):
    monkeypatch.setattr(api, "load_documents", lambda: ([], [], None))
    with api.TestClient(api.app) as client:
        response = client.post("/evaluations/run", json={
            "evaluation_type": "retrieval",
            "cases": [{"question": "What is required?", "relevant_sources": ["policy.pdf"]}],
        })

    assert response.status_code == 409


def test_evaluation_rejects_invalid_dataset(monkeypatch):
    monkeypatch.setattr(api, "load_documents", lambda: (["chunk"], ["policy.pdf"], object()))
    monkeypatch.setattr(api, "evaluate_retrieval", lambda *args, **kwargs: (_ for _ in ()).throw(ValueError("Invalid case.")))
    with api.TestClient(api.app) as client:
        response = client.post("/evaluations/run", json={
            "evaluation_type": "retrieval",
            "cases": [{"question": "", "relevant_sources": []}],
        })

    assert response.status_code == 422


def test_evaluation_validates_type_and_dataset_size():
    with api.TestClient(api.app) as client:
        invalid_type = client.post("/evaluations/run", json={
            "evaluation_type": "judge",
            "cases": [{"question": "A", "relevant_sources": []}],
        })
        empty_cases = client.post("/evaluations/run", json={
            "evaluation_type": "retrieval",
            "cases": [],
        })

    assert invalid_type.status_code == 422
    assert empty_cases.status_code == 422
