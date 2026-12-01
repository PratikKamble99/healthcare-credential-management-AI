"""Request spans and trace IDs (T1.20). Spans are captured in memory; nothing is exported."""

import json
import uuid
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from app.core import tracing
from app.core.config import Settings
from app.core.tracing import configure_tracing, span_attributes
from app.main import create_app
from tests.conftest import LogReader

FAKE_EMAIL = "test.person@example.com"  # synthetic


def traced_app(settings: Settings) -> tuple[FastAPI, InMemorySpanExporter]:
    app = create_app(settings)
    exporter = InMemorySpanExporter()
    app.state.tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))

    @app.get("/v1/probe/{item_id}")
    async def probe(item_id: uuid.UUID) -> dict[str, str]:
        return {"item_id": str(item_id)}

    @app.get("/v1/boom")
    async def boom() -> None:
        raise ValueError(f"bad row for {FAKE_EMAIL}")

    return app, exporter


def only_span(exporter: InMemorySpanExporter) -> ReadableSpan:
    [span] = exporter.get_finished_spans()
    return span


def test_request_span_uses_the_route_template_and_safe_attributes(settings: Settings) -> None:
    app, exporter = traced_app(settings)
    item = uuid.uuid4()

    response = TestClient(app).get(f"/v1/probe/{item}", params={"q": "Test Person"})

    span = only_span(exporter)
    assert span.name == "GET /v1/probe/{item_id}"
    assert span.kind == SpanKind.SERVER
    assert dict(span.attributes or {}) == {
        "http.request.method": "GET",
        "http.route": "/v1/probe/{item_id}",
        "http.response.status_code": 200,
        "request_id": response.headers["X-Request-ID"],
    }
    assert "Test Person" not in str(span.to_json())


def test_log_lines_carry_the_span_trace_id(
    settings: Settings, capture_logs: Callable[[], LogReader]
) -> None:
    app, exporter = traced_app(settings)
    logs = capture_logs()

    TestClient(app).get("/v1/health")

    trace_id = format(only_span(exporter).context.trace_id, "032x")
    [line] = [line for line in logs() if line["event"] == "http.request"]
    assert line["trace_id"] == trace_id


def test_unhandled_error_marks_the_span_without_the_exception_text(settings: Settings) -> None:
    app, exporter = traced_app(settings)

    response = TestClient(app).get("/v1/boom")

    span = only_span(exporter)
    assert response.status_code == 500
    assert span.status.status_code == StatusCode.ERROR
    assert (span.attributes or {})["error.type"] == "ValueError"
    assert span.events == ()  # no recorded exception event
    assert FAKE_EMAIL not in json.dumps(json.loads(span.to_json()))


def test_spans_are_exported_only_when_an_endpoint_is_set(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[str] = []

    class RecordingExporter(InMemorySpanExporter):
        def __init__(self, *, endpoint: str) -> None:
            super().__init__()
            created.append(endpoint)

    monkeypatch.setattr(tracing, "OTLPSpanExporter", RecordingExporter)
    with_endpoint = settings.model_copy(
        update={"otel_exporter_otlp_endpoint": "http://collector.test:4318/"}
    )

    configure_tracing(settings)
    assert created == []
    configure_tracing(with_endpoint)
    assert created == ["http://collector.test:4318/v1/traces"]


def test_span_attributes_are_masked_like_logs() -> None:
    run = uuid.uuid4()

    assert span_attributes({"run_id": run, "holder": "Test Person", "page_count": 2}) == {
        "run_id": str(run),
        "holder": "[MASKED]",
        "page_count": 2,
    }
