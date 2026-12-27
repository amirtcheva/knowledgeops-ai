from fastapi.testclient import TestClient

import api
from observability import _parse_headers, configure_tracing


def test_readiness_reports_database_and_rate_limiter_health(monkeypatch):
    monkeypatch.setattr(api.storage, "check_database_connection", lambda: True)

    async def healthy_limiter():
        return True

    monkeypatch.setattr(api.rate_limiter, "async_healthcheck", healthy_limiter)
    with TestClient(api.app) as client:
        response = client.get("/ready")
        liveness = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "rate_limiter": "ok"},
    }
    assert liveness.status_code == 200
    assert liveness.json()["status"] == "ok"


def test_readiness_returns_service_unavailable_when_database_is_down(monkeypatch):
    def unavailable_database():
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(api.storage, "check_database_connection", unavailable_database)

    async def healthy_limiter():
        return True

    monkeypatch.setattr(api.rate_limiter, "async_healthcheck", healthy_limiter)
    with TestClient(api.app) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "unavailable", "rate_limiter": "ok"},
    }


def test_readiness_returns_service_unavailable_when_redis_is_down(monkeypatch):
    monkeypatch.setattr(api.storage, "check_database_connection", lambda: True)

    async def unavailable_limiter():
        return False

    monkeypatch.setattr(api.rate_limiter, "async_healthcheck", unavailable_limiter)
    with TestClient(api.app) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["rate_limiter"] == "unavailable"


def test_tracing_stays_disabled_without_an_otlp_endpoint(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", raising=False)
    assert configure_tracing(api.FastAPI()) is False


def test_otlp_headers_parse_as_comma_separated_pairs():
    assert _parse_headers("authorization=Bearer abc, x-team=demo") == {
        "authorization": "Bearer abc",
        "x-team": "demo",
    }
