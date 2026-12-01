"""OpenTelemetry tracing (TECH_STACK.md; no PHI in traces, SECURITY.md).

Each app gets its own TracerProvider (on app.state, not the process-global one). Spans
are exported only when OTEL_EXPORTER_OTLP_ENDPOINT is set; otherwise they are dropped.
The request span is opened by `core.logging.request_logging`, so every log line of a
request carries its trace_id.

Span attributes follow the log rules: set them only through `span_attributes()`, which
applies the same allow-list masking. Exceptions are never recorded on spans (their
messages can hold PHI); record the error type instead.
"""

from collections.abc import Mapping

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.util.types import AttributeValue

from app.core.config import Settings
from app.core.logging import mask_fields


def configure_tracing(settings: Settings) -> TracerProvider:
    provider = TracerProvider(
        resource=Resource.create({"service.name": settings.otel_service_name})
    )
    if settings.otel_exporter_otlp_endpoint:
        # The setting is the collector's base URL (OTel convention); traces go to /v1/traces.
        endpoint = settings.otel_exporter_otlp_endpoint.rstrip("/") + "/v1/traces"
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    return provider


def span_attributes(fields: Mapping[str, object]) -> dict[str, AttributeValue]:
    """Masked like logs: IDs, counts and allow-listed fields pass; anything else is masked."""
    attributes: dict[str, AttributeValue] = {}
    for key, value in mask_fields(fields).items():
        if value is None:
            continue
        if isinstance(value, bool | int | float | str):
            attributes[key] = value
        else:  # lists of IDs
            attributes[key] = [str(item) for item in value]  # type: ignore[attr-defined]
    return attributes
