import asyncio
import json
import os
import uuid

import pytest

from fastapi.testclient import TestClient

import api
import storage
from rate_limit import (
    RedisSlidingWindowRateLimiter,
    SlidingWindowRateLimiter,
    create_rate_limiter,
    rate_limit_settings,
)


def test_sliding_window_allows_limit_then_blocks_until_oldest_event_expires():
    limiter = SlidingWindowRateLimiter()
    assert limiter.check("tenant:alice:general", 2, 10, now=100)["remaining"] == 1
    assert limiter.check("tenant:alice:general", 2, 10, now=101)["remaining"] == 0

    blocked = limiter.check("tenant:alice:general", 2, 10, now=102)
    assert blocked["allowed"] is False
    assert blocked["retry_after"] == 8

    recovered = limiter.check("tenant:alice:general", 2, 10, now=110)
    assert recovered["allowed"] is True
    assert recovered["remaining"] == 0


def test_limiter_bounds_number_of_principal_buckets():
    limiter = SlidingWindowRateLimiter(max_buckets=2)
    limiter.check("one", 1, 60, now=1)
    limiter.check("two", 1, 60, now=1)
    limiter.check("three", 1, 60, now=1)

    assert len(limiter._events) == 2
    assert "one" not in limiter._events


def test_rate_limit_settings_require_positive_integers(monkeypatch):
    monkeypatch.setenv("KNOWLEDGEOPS_RATE_LIMIT_PER_MINUTE", "0")
    try:
        rate_limit_settings()
    except RuntimeError as exc:
        assert "positive integers" in str(exc)
    else:
        raise AssertionError("A zero request budget must be rejected.")


def test_api_limits_are_per_principal_and_expensive_routes_have_separate_budget(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "rate-limit.db"))
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({
            "tenant-a": [
                {"key": "a" * 40, "subject": "alice", "role": "admin"},
                {"key": "b" * 40, "subject": "bob", "role": "admin"},
            ]
        }),
    )
    monkeypatch.setenv("KNOWLEDGEOPS_RATE_LIMIT_PER_MINUTE", "1")
    monkeypatch.setenv("KNOWLEDGEOPS_EXPENSIVE_RATE_LIMIT_PER_MINUTE", "1")
    monkeypatch.setenv("KNOWLEDGEOPS_RATE_LIMIT_WINDOW_SECONDS", "60")
    api.rate_limiter.reset()

    with TestClient(api.app) as client:
        alice_first = client.get("/documents", headers={"X-API-Key": "a" * 40})
        alice_blocked = client.get("/auth/me", headers={"X-API-Key": "a" * 40})
        bob_first = client.get("/documents", headers={"X-API-Key": "b" * 40})
        alice_expensive_first = client.post(
            "/workflows/research",
            headers={"X-API-Key": "a" * 40},
            json={"question": "Find the policy."},
        )
        alice_expensive_blocked = client.post(
            "/workflows/research",
            headers={"X-API-Key": "a" * 40},
            json={"question": "Find the policy."},
        )

    assert alice_first.status_code == 200
    assert alice_first.headers["x-ratelimit-limit"] == "1"
    assert alice_first.headers["x-ratelimit-remaining"] == "0"
    assert alice_blocked.status_code == 429
    assert int(alice_blocked.headers["retry-after"]) >= 1
    assert alice_blocked.headers["x-request-id"]
    assert bob_first.status_code == 200
    assert alice_expensive_first.status_code == 409
    assert alice_expensive_blocked.status_code == 429

    token = storage.set_current_tenant("tenant-a")
    try:
        events = storage.list_audit_events(limit=20, offset=0, subject="alice")
    finally:
        storage.reset_current_tenant(token)
    assert any(event["status_code"] == 429 for event in events)



def test_redis_backend_requires_a_connection_url(monkeypatch):
    monkeypatch.setenv("KNOWLEDGEOPS_RATE_LIMIT_BACKEND", "redis")
    monkeypatch.delenv("KNOWLEDGEOPS_REDIS_URL", raising=False)
    with pytest.raises(RuntimeError, match="KNOWLEDGEOPS_REDIS_URL"):
        create_rate_limiter()


@pytest.mark.skipif(
    not os.getenv("TEST_REDIS_URL"),
    reason="Set TEST_REDIS_URL to run Redis integration tests.",
)
def test_redis_limiter_shares_atomic_sliding_window_counters():
    async def exercise():
        limiter = RedisSlidingWindowRateLimiter(
            os.environ["TEST_REDIS_URL"],
            key_prefix=f"knowledgeops:test:{uuid.uuid4().hex}",
        )
        try:
            first = await limiter.async_check("tenant-a:alice:general", 1, 30)
            blocked = await limiter.async_check("tenant-a:alice:general", 1, 30)
            separate_principal = await limiter.async_check(
                "tenant-a:bob:general", 1, 30
            )
            assert first["allowed"] is True
            assert first["remaining"] == 0
            assert blocked["allowed"] is False
            assert blocked["retry_after"] >= 1
            assert separate_principal["allowed"] is True
        finally:
            await limiter.close()

    asyncio.run(exercise())


def test_api_fails_closed_when_shared_rate_limiter_is_unavailable(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "redis-outage.db"))
    monkeypatch.setenv("KNOWLEDGEOPS_ENVIRONMENT", "production")
    monkeypatch.setenv(
        "KNOWLEDGEOPS_API_KEYS",
        json.dumps({
            "tenant-outage": [
                {"key": "c" * 40, "subject": "operator", "role": "admin"}
            ]
        }),
    )
    api.rate_limiter.reset()

    async def unavailable(*args, **kwargs):
        raise RuntimeError("Redis unavailable")

    monkeypatch.setattr(api.rate_limiter, "async_check", unavailable)
    with TestClient(api.app) as client:
        response = client.get(
            "/documents", headers={"X-API-Key": "c" * 40}
        )

    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
    assert response.headers["x-request-id"]
    token = storage.set_current_tenant("tenant-outage")
    try:
        events = storage.list_audit_events(limit=20, subject="operator")
    finally:
        storage.reset_current_tenant(token)
    assert any(event["status_code"] == 503 for event in events)
