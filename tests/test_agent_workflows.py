from agent_workflows import run_research_workflow
import agent_workflows
from fastapi.testclient import TestClient

import api


def test_research_workflow_passes_when_citation_matches_retrieved_source(monkeypatch):
    evidence = [{"source": "security-policy.pdf", "text": "Use MFA.", "score": 0.91}]
    monkeypatch.setattr(agent_workflows, "search_documents", lambda *args, **kwargs: evidence)
    monkeypatch.setattr(
        agent_workflows,
        "generate_answer",
        lambda *args, **kwargs: "Employees must use MFA. [Source: security-policy.pdf]",
    )

    result = run_research_workflow("What is required?", ["chunk"], ["security-policy.pdf"], object())

    assert result["status"] == "completed"
    assert result["quality"]["passed"] is True
    assert result["quality"]["invalid_citations"] == []
    assert [stage["name"] for stage in result["stages"]] == [
        "research", "synthesis", "quality_review"
    ]
    assert result["metrics"]["token_usage"] is None
    assert result["metrics"]["cost_usd"] is None


def test_research_workflow_flags_citation_not_in_retrieved_sources(monkeypatch):
    evidence = [{"source": "security-policy.pdf", "text": "Use MFA.", "score": 0.91}]
    monkeypatch.setattr(agent_workflows, "search_documents", lambda *args, **kwargs: evidence)
    monkeypatch.setattr(
        agent_workflows,
        "generate_answer",
        lambda *args, **kwargs: "Employees must use MFA. [Source: invented.pdf]",
    )

    result = run_research_workflow("What is required?", ["chunk"], ["security-policy.pdf"], object())

    assert result["status"] == "needs_review"
    assert result["quality"]["passed"] is False
    assert result["quality"]["invalid_citations"] == ["invented.pdf"]


def test_research_workflow_requests_review_when_no_evidence_is_found(monkeypatch):
    monkeypatch.setattr(agent_workflows, "search_documents", lambda *args, **kwargs: [])

    result = run_research_workflow("Unanswerable question", ["chunk"], ["policy.pdf"], object())

    assert result["status"] == "needs_review"
    assert result["sources"] == []
    assert result["stages"][-1]["status"] == "needs_review"


def test_research_workflow_endpoint_returns_execution_trace(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "load_documents", lambda: (["chunk"], ["policy.pdf"], object()))
    expected = {
        "run_id": "run-123",
        "status": "completed",
        "stages": [{"name": "research", "status": "completed"}],
    }
    monkeypatch.setattr(api, "run_research_workflow", lambda *args, **kwargs: expected)
    saved = {}
    monkeypatch.setattr(
        api, "save_workflow_run",
        lambda run, question: saved.update({"run": run, "question": question}),
    )

    with TestClient(api.app) as client:
        response = client.post("/workflows/research", json={"question": "What is the policy?"})

    assert response.status_code == 200
    assert response.json() == expected
    assert saved == {"run": expected, "question": "What is the policy?"}


def test_research_workflow_endpoint_requires_documents(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "load_documents", lambda: ([], [], None))

    with TestClient(api.app) as client:
        response = client.post("/workflows/research", json={"question": "What is the policy?"})

    assert response.status_code == 409
