import json

from fastapi.testclient import TestClient

import api
import storage


def test_request_audit_records_principal_status_and_request_id_per_tenant(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "knowledge.db"))
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({
            "tenant-a": [
                {"key": "a" * 40, "subject": "admin-a", "role": "admin"},
                {"key": "v" * 40, "subject": "viewer-a", "role": "viewer"},
            ],
            "tenant-b": [
                {"key": "b" * 40, "subject": "admin-b", "role": "admin"},
            ],
        }),
    )

    with TestClient(api.app) as client:
        unauthorized = client.get("/documents", headers={"Origin": "http://localhost:3000"})
        viewer_read = client.get("/documents", headers={"X-API-Key": "v" * 40})
        denied_audit = client.get("/audit/events", headers={"X-API-Key": "v" * 40})
        tenant_a_events = client.get("/audit/events", headers={"X-API-Key": "a" * 40})
        tenant_b_events = client.get("/audit/events", headers={"X-API-Key": "b" * 40})

    assert unauthorized.status_code == 401
    assert unauthorized.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "x-request-id" in unauthorized.headers["access-control-expose-headers"].lower()
    assert unauthorized.headers["x-request-id"]
    assert viewer_read.status_code == 200
    assert viewer_read.headers["x-request-id"]
    assert denied_audit.status_code == 403
    assert denied_audit.headers["x-request-id"]
    assert tenant_a_events.status_code == 200
    assert tenant_b_events.status_code == 200

    events = tenant_a_events.json()["events"]
    assert len(events) == 2
    assert {event["subject"] for event in events} == {"viewer-a"}
    assert {event["role"] for event in events} == {"viewer"}
    assert {event["status_code"] for event in events} == {200, 403}
    assert {event["method"] for event in events} == {"GET"}
    assert {event["path"] for event in events} == {"/documents", "/audit/events"}
    assert all(event["request_id"] for event in events)
    assert all(event["duration_ms"] >= 0 for event in events)
    assert all("api_key" not in event and "body" not in event for event in events)
    assert tenant_b_events.json()["events"] == []


def test_audit_endpoint_filters_by_subject_and_paginates(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "audit.db"))
    events = [
        {
            "event_id": f"event-{index}",
            "request_id": f"request-{index}",
            "subject": "alice" if index != 2 else "bob",
            "role": "admin",
            "method": "GET",
            "path": "/documents",
            "status_code": 200,
            "duration_ms": 2.5,
            "created_at": f"2026-12-27T00:00:0{index}+00:00",
        }
        for index in range(3)
    ]
    for event in events:
        storage.save_audit_event(event)

    first_page = storage.list_audit_events(limit=1, offset=0)
    alice_events = storage.list_audit_events(limit=10, offset=0, subject="alice")

    assert len(first_page) == 1
    assert first_page[0]["event_id"] == "event-2"
    assert [event["event_id"] for event in alice_events] == ["event-1", "event-0"]
