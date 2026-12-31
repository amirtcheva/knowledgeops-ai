from types import SimpleNamespace

import pytest

import mcp_server


def make_context(role="viewer", subject="alice", tenant_id="tenant-a"):
    state = SimpleNamespace(
        principal={"subject": subject, "role": role},
        tenant_id=tenant_id,
    )
    request = SimpleNamespace(state=state)
    return SimpleNamespace(
        request_context=SimpleNamespace(request=request)
    )


def test_mcp_tools_require_authenticated_request_context():
    context = SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(state=SimpleNamespace()))
    )
    with pytest.raises(PermissionError, match="Authentication is required"):
        mcp_server._principal_from_context(context)


def test_list_documents_uses_authenticated_subject_and_role(monkeypatch):
    calls = {}
    def fake_load_documents(subject=None, role=None):
        calls.update(subject=subject, role=role)
        return ["one", "two", "three"], ["handbook.pdf", "handbook.pdf", "policy.txt"], None
    monkeypatch.setattr(mcp_server.storage, "load_documents", fake_load_documents)

    result = mcp_server.list_knowledge_documents(make_context())

    assert calls == {"subject": "alice", "role": "viewer"}
    assert result["total_documents"] == 2
    assert result["total_chunks"] == 3
    assert result["documents"] == [
        {"filename": "handbook.pdf", "chunk_count": 2},
        {"filename": "policy.txt", "chunk_count": 1},
    ]


def test_search_rejects_out_of_range_top_k():
    with pytest.raises(ValueError, match="top_k"):
        mcp_server.search_knowledge("policy", make_context(), top_k=99)


def test_research_tool_rejects_viewer_before_loading_documents(monkeypatch):
    def unexpected_load(**kwargs):
        raise AssertionError("Viewer must be rejected before document access.")
    monkeypatch.setattr(mcp_server.storage, "load_documents", unexpected_load)

    import asyncio
    with pytest.raises(PermissionError, match="operator or admin"):
        asyncio.run(
            mcp_server.run_knowledge_research("Find gaps", make_context("viewer"))
        )


def test_research_tool_accepts_only_valid_roles():
    context = make_context(role="unknown")
    with pytest.raises(PermissionError, match="invalid"):
        mcp_server._principal_from_context(context)
