from agent_workflows import run_research_workflow
import agent_workflows
from fastapi.testclient import TestClient

import api


def _planned(monkeypatch, queries=None):
    monkeypatch.setattr(
        agent_workflows,
        "plan_research_queries",
        lambda question: queries or [question],
    )


def test_research_workflow_plans_queries_retrieves_and_deduplicates_evidence(monkeypatch):
    evidence_a = {"source": "security-policy.pdf", "text": "Use MFA.", "score": 0.91}
    evidence_b = {"source": "security-policy.pdf", "text": "Rotate keys.", "score": 0.82}
    calls = []

    _planned(monkeypatch, ["MFA requirement", "credential rotation"])
    def fake_search(query, *args, **kwargs):
        calls.append(query)
        return [evidence_a] if query == "MFA requirement" else [evidence_a, evidence_b]

    monkeypatch.setattr(agent_workflows, "search_documents", fake_search)
    monkeypatch.setattr(
        agent_workflows,
        "generate_answer",
        lambda *args, **kwargs: "Employees must use MFA. [Source: security-policy.pdf]",
    )
    monkeypatch.setattr(agent_workflows, "review_answer_grounding", lambda *args: {
        "verdict": "supported", "supported_claims": ["Employees must use MFA."],
        "unsupported_claims": [], "uncertain_claims": [], "reasoning": "The evidence states this.",
        "model": "test-judge",
    })

    result = run_research_workflow(
        "What are the credential controls?", ["chunk"], ["security-policy.pdf"], object()
    )

    assert calls == ["MFA requirement", "credential rotation"]
    assert len(result["sources"]) == 2
    assert result["plan"]["queries"] == calls
    assert result["plan"]["used_fallback"] is False
    assert result["metrics"]["search_queries"] == 2
    assert result["status"] == "completed"
    assert [stage["name"] for stage in result["stages"]] == [
        "planning", "research", "synthesis", "quality_review", "grounding_review"
    ]


def test_research_workflow_falls_back_to_original_question_when_planner_fails(monkeypatch):
    monkeypatch.setattr(
        agent_workflows,
        "plan_research_queries",
        lambda question: (_ for _ in ()).throw(RuntimeError("planner unavailable")),
    )
    calls = []
    monkeypatch.setattr(
        agent_workflows,
        "search_documents",
        lambda query, *args, **kwargs: calls.append(query) or [],
    )

    result = run_research_workflow(
        "What is the retention policy?", ["chunk"], ["policy.pdf"], object()
    )

    assert calls == ["What is the retention policy?"]
    assert result["plan"]["used_fallback"] is True
    assert result["stages"][0]["status"] == "fallback"
    assert result["status"] == "needs_review"


def test_research_workflow_flags_citation_not_in_retrieved_sources(monkeypatch):
    evidence = [{"source": "security-policy.pdf", "text": "Use MFA.", "score": 0.91}]
    _planned(monkeypatch)
    monkeypatch.setattr(agent_workflows, "search_documents", lambda *args, **kwargs: evidence)
    monkeypatch.setattr(
        agent_workflows,
        "generate_answer",
        lambda *args, **kwargs: "Employees must use MFA. [Source: invented.pdf]",
    )

    result = run_research_workflow(
        "What is required?", ["chunk"], ["security-policy.pdf"], object()
    )

    assert result["status"] == "needs_review"
    assert result["quality"]["passed"] is False
    assert result["quality"]["invalid_citations"] == ["invented.pdf"]


def test_research_workflow_requests_review_when_no_evidence_is_found(monkeypatch):
    _planned(monkeypatch)
    monkeypatch.setattr(agent_workflows, "search_documents", lambda *args, **kwargs: [])

    result = run_research_workflow(
        "Unanswerable question", ["chunk"], ["policy.pdf"], object()
    )

    assert result["status"] == "needs_review"
    assert result["sources"] == []
    assert result["stages"][-1]["status"] == "needs_review"


def test_research_workflow_endpoint_returns_execution_trace(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "load_documents", lambda *args, **kwargs: (["chunk"], ["policy.pdf"], object()))
    expected = {
        "run_id": "run-123",
        "status": "completed",
        "stages": [{"name": "planning", "status": "completed"}],
    }
    monkeypatch.setattr(api, "run_research_workflow", lambda *args, **kwargs: expected)
    saved = {}
    monkeypatch.setattr(
        api,
        "save_workflow_run",
        lambda run, question, **kwargs: saved.update({"run": run, "question": question}),
    )

    with TestClient(api.app) as client:
        response = client.post(
            "/workflows/research", json={"question": "What is the policy?"}
        )

    assert response.status_code == 200
    assert response.json() == expected
    assert saved == {"run": expected, "question": "What is the policy?"}


def test_research_workflow_endpoint_requires_documents(monkeypatch):
    monkeypatch.setattr(api, "initialize_database", lambda: None)
    monkeypatch.setattr(api, "load_documents", lambda *args, **kwargs: ([], [], None))

    with TestClient(api.app) as client:
        response = client.post(
            "/workflows/research", json={"question": "What is the policy?"}
        )

    assert response.status_code == 409



def test_research_workflow_runs_one_adaptive_search_pass_when_initial_retrieval_is_empty(monkeypatch):
    planning_calls = []
    planned = iter([["initial wording"], ["alternative terminology"]])

    def fake_plan(question):
        planning_calls.append(question)
        return next(planned)

    evidence = [{"source": "retention-policy.pdf", "text": "Records are retained for seven years.", "score": 0.88}]
    search_calls = []

    monkeypatch.setattr(agent_workflows, "plan_research_queries", fake_plan)

    def fake_search(query, *args, **kwargs):
        search_calls.append(query)
        return evidence if query == "alternative terminology" else []

    monkeypatch.setattr(agent_workflows, "search_documents", fake_search)
    monkeypatch.setattr(
        agent_workflows,
        "generate_answer",
        lambda *args, **kwargs: "Records are retained for seven years. [Source: retention-policy.pdf]",
    )
    monkeypatch.setattr(agent_workflows, "review_answer_grounding", lambda *args: {
        "verdict": "supported", "supported_claims": ["Records are retained for seven years."],
        "unsupported_claims": [], "uncertain_claims": [], "reasoning": "The evidence states this.",
        "model": "test-judge",
    })

    result = run_research_workflow(
        "How long are records retained?", ["chunk"], ["retention-policy.pdf"], object()
    )

    assert len(planning_calls) == 2
    assert "first searches returned no document evidence" in planning_calls[1]
    assert search_calls == ["initial wording", "alternative terminology"]
    assert result["plan"]["initial_queries"] == ["initial wording"]
    assert result["plan"]["retry_queries"] == ["alternative terminology"]
    assert result["metrics"]["search_queries"] == 2
    assert result["status"] == "completed"
    assert "adaptive_planning" in [stage["name"] for stage in result["stages"]]
    assert "adaptive_research" in [stage["name"] for stage in result["stages"]]



def test_research_workflow_flags_unsupported_claims_from_grounding_reviewer(monkeypatch):
    evidence = [{"source": "security-policy.pdf", "text": "Use MFA.", "score": 0.91}]
    _planned(monkeypatch)
    monkeypatch.setattr(agent_workflows, "search_documents", lambda *args, **kwargs: evidence)
    monkeypatch.setattr(
        agent_workflows, "generate_answer",
        lambda *args, **kwargs: "Use MFA and rotate keys weekly. [Source: security-policy.pdf]",
    )
    monkeypatch.setattr(agent_workflows, "review_answer_grounding", lambda *args: {
        "verdict": "unsupported",
        "supported_claims": ["Use MFA."],
        "unsupported_claims": ["Rotate keys weekly."],
        "uncertain_claims": [],
        "reasoning": "The evidence mentions MFA but not key rotation.",
        "model": "test-judge",
    })

    result = run_research_workflow(
        "What controls are required?", ["chunk"], ["security-policy.pdf"], object()
    )

    assert result["status"] == "needs_review"
    assert result["quality"]["passed"] is False
    assert result["quality"]["grounding_review"]["verdict"] == "unsupported"
    assert result["quality"]["grounding_review"]["unsupported_claims"] == ["Rotate keys weekly."]
    assert result["stages"][-1]["name"] == "grounding_review"
    assert result["stages"][-1]["status"] == "needs_review"


def test_research_workflow_fails_closed_when_grounding_reviewer_is_unavailable(monkeypatch):
    evidence = [{"source": "security-policy.pdf", "text": "Use MFA.", "score": 0.91}]
    _planned(monkeypatch)
    monkeypatch.setattr(agent_workflows, "search_documents", lambda *args, **kwargs: evidence)
    monkeypatch.setattr(
        agent_workflows, "generate_answer",
        lambda *args, **kwargs: "Use MFA. [Source: security-policy.pdf]",
    )
    monkeypatch.setattr(
        agent_workflows, "review_answer_grounding",
        lambda *args: (_ for _ in ()).throw(RuntimeError("provider unavailable")),
    )

    result = run_research_workflow(
        "What is required?", ["chunk"], ["security-policy.pdf"], object()
    )

    assert result["status"] == "needs_review"
    assert result["quality"]["grounding_review"]["verdict"] == "unavailable"
    assert result["stages"][-1]["status"] == "fallback"
