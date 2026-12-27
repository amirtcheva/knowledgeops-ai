"""Optional OpenTelemetry tracing for the KnowledgeOps API.

Tracing stays disabled unless an OTLP HTTP traces endpoint is configured.
No request bodies, document contents, API keys, or principal subjects are added
to spans by this module.
"""
from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)
_provider: Any = None


def _parse_headers(raw: str) -> dict[str, str]:
    headers: dict[str, str] = {}
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        key, separator, value = entry.partition("=")
        if not separator or not key.strip():
            raise ValueError("OTEL_EXPORTER_OTLP_HEADERS must contain comma-separated key=value pairs.")
        headers[key.strip()] = value.strip()
    return headers


def configure_tracing(app) -> bool:
    """Instrument FastAPI when an OTLP HTTP traces endpoint is configured."""
    global _provider
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "").strip()
    if not endpoint:
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create({
            "service.name": os.getenv("OTEL_SERVICE_NAME", "knowledgeops-ai-api"),
            "deployment.environment.name": os.getenv("KNOWLEDGEOPS_ENVIRONMENT", "development"),
        })
        provider = TracerProvider(resource=resource)
        exporter = OTLPSpanExporter(
            endpoint=endpoint,
            headers=_parse_headers(os.getenv("OTEL_EXPORTER_OTLP_HEADERS", "")),
        )
        provider.add_span_processor(BatchSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(app)
        _provider = provider
        logger.info("OpenTelemetry tracing enabled service=%s", resource.attributes.get("service.name"))
        return True
    except Exception:
        logger.exception("OpenTelemetry tracing could not be initialized; continuing without tracing.")
        return False


def annotate_request_span(request_id: str, tenant_id: str, role: str) -> None:
    """Attach safe request metadata to the current server span."""
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        if not span.is_recording():
            return
        span.set_attribute("knowledgeops.request_id", request_id)
        span.set_attribute("knowledgeops.tenant_id", tenant_id)
        span.set_attribute("knowledgeops.principal.role", role)
    except Exception:
        logger.debug("Could not annotate the current trace span.", exc_info=True)


def shutdown_tracing() -> None:
    """Flush pending spans on application shutdown."""
    global _provider
    if _provider is not None:
        try:
            _provider.shutdown()
        finally:
            _provider = None
