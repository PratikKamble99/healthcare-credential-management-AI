"""Structured JSON logging with request/trace IDs and a PHI masking safety net.

ERROR_HANDLING.md §5: log IDs and counts, never content. Masking is the safety net, not
the plan. It fails closed: any field not on the allow-list below is replaced with
MASK, and every string that is kept is scanned for email, phone and SSN-like patterns.

Use: `log = structlog.get_logger()` then `log.info("run.started", run_id=run_id)`.
"""

import logging
import re
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from starlette.requests import Request
from starlette.responses import Response
from structlog.typing import EventDict, Processor, WrappedLogger

from app.core.errors import internal_error_response

MASK = "[MASKED]"

# Fields logged as-is (strings are still pattern-scanned). Add a field here only if it
# can never hold PHI; prefer logging an ID or a count instead.
SAFE_KEYS = frozenset(
    {
        "timestamp", "level", "event", "module", "exception",
        "request_id", "trace_id", "org_id", "user_id", "role",
        "method", "path", "status_code", "duration_ms",
        # Fixed vocabularies set by our code (error catalogue codes, exception class
        # names, short reason words); never free text. No `_code` suffix rule: it would
        # also pass fields like postal_code.
        "error_code", "error_type", "reason_code", "action", "resource_type",
        # User administration audit values: roles and account statuses only.
        "old_role", "new_role", "old_status", "new_status",
        # Required-credentials audit values: credential type codes (`[a-z0-9_]`), not PHI.
        "old_credential_types", "new_credential_types",
        # Approval decision audit: the kind (fixed vocabulary, API_SPEC.md §5).
        "approval_kind",
    }
)  # fmt: skip
SAFE_SUFFIXES = ("_id", "_ids", "_count", "_ms")
# structlog's own bookkeeping keys, removed before rendering.
_META_KEYS = frozenset({"_record", "_from_structlog"})

_PII_PATTERNS = (
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),  # email
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),  # SSN
    re.compile(r"(?:\+\d{1,3}[\s.-]?)?\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}\b"),  # phone
)

REQUEST_ID_HEADER = "X-Request-ID"

log = structlog.get_logger()


def _scrub(text: str) -> str:
    for pattern in _PII_PATTERNS:
        text = pattern.sub(MASK, text)
    return text


def _mask_value(value: object) -> object:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, str):
        return _scrub(value)
    if isinstance(value, list | tuple) and all(isinstance(v, str | int | uuid.UUID) for v in value):
        return [_mask_value(v) for v in value]
    return MASK  # nested structures can hide anything


def _mask_field(key: str, value: object) -> object:
    is_safe = key in SAFE_KEYS or key.endswith(SAFE_SUFFIXES)
    return _mask_value(value) if is_safe else MASK


def mask_fields(fields: Mapping[str, object]) -> dict[str, object]:
    """The masking rule as a plain function, for anything stored outside logs (audit
    detail). Allow-listed fields pass (pattern-scanned); all others become MASK."""
    return {key: _mask_field(key, value) for key, value in fields.items()}


def mask_phi(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """structlog processor: allow-listed fields pass (pattern-scanned), all others are masked."""
    for key, value in event_dict.items():
        if key == "timestamp" or key in _META_KEYS:
            continue
        event_dict[key] = _mask_field(key, value)
    return event_dict


class _BoundLogger(structlog.stdlib.BoundLogger):
    """stdlib's Logger.exception() re-attaches the raw exception to the log record, where any
    other handler (exporters, test capture) would see unmasked text. Route it through
    error(): format_exc_info has already turned it into the masked `exception` field."""

    def exception(self, event: str | None = None, *args: Any, **kw: Any) -> Any:
        kw.setdefault("exc_info", True)
        return self.error(event, *args, **kw)


def add_trace_id(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Add the current OpenTelemetry trace ID, or None when no span is active."""
    context = trace.get_current_span().get_span_context()
    event_dict["trace_id"] = format(context.trace_id, "032x") if context.is_valid else None
    return event_dict


def add_module(logger: WrappedLogger, method: str, event_dict: EventDict) -> EventDict:
    """Name the emitting module (the stdlib logger name, e.g. `app.verification.service`)."""
    event_dict = structlog.stdlib.add_logger_name(logger, method, event_dict)
    event_dict.setdefault("module", event_dict.pop("logger", None))
    return event_dict


# Runs for structlog loggers and for stdlib loggers (uvicorn, libraries). Masking is last.
_CHAIN: list[Processor] = [
    structlog.contextvars.merge_contextvars,
    structlog.stdlib.add_log_level,
    add_module,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    add_trace_id,
    structlog.processors.format_exc_info,  # plain traceback text; never local variables
    mask_phi,
]


def configure_logging(level: str) -> None:
    """Send all logs to stdout as masked JSON (DEPLOYMENT.md §2: no log files)."""
    structlog.configure(
        processors=[*_CHAIN, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=_BoundLogger,
        cache_logger_on_first_use=False,
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=_CHAIN,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.processors.JSONRenderer(),
            ],
        )
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # These print full URLs, and query strings can hold names (e.g. registry lookups).
    # request_logging covers incoming requests; adapters log their own sanitized events.
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("httpx", "httpx2", "httpcore", "httpcore2"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def request_logging(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """HTTP middleware: one request ID per request, bound to every log line and returned
    in X-Request-ID; one trace span per request, so log lines carry its trace_id. Logs
    method, path (no query string), status and duration."""
    request_id = str(uuid.uuid4())
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id)
    started = time.perf_counter()
    status_code = 500
    tracer = getattr(request.app.state, "tracer", None) or trace.get_tracer(__name__)
    # Exceptions are never recorded on the span: their messages can hold PHI.
    with tracer.start_as_current_span(
        request.method, kind=SpanKind.SERVER, record_exception=False,
        set_status_on_exception=False,
    ) as span:  # fmt: skip
        try:
            try:
                response = await call_next(request)
            except Exception as exc:
                # The boundary for unexpected errors: logged once here with the (masked)
                # traceback, answered with a generic 500. Not re-raised, so uvicorn won't
                # log it again.
                log.exception("request.unhandled_error")
                span.set_attribute("error.type", type(exc).__name__)
                response = internal_error_response()
            status_code = response.status_code
            response.headers[REQUEST_ID_HEADER] = request_id
            return response
        finally:
            _finish_span(span, request, status_code, request_id)
            log.info(
                "http.request",
                method=request.method,
                path=request.url.path,
                status_code=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )


def _finish_span(span: Span, request: Request, status_code: int, request_id: str) -> None:
    # The route template (`/v1/admin/users/{user_id}`), never the query string or body.
    route = getattr(request.scope.get("route"), "path", None) or "unmatched"
    span.update_name(f"{request.method} {route}")
    span.set_attributes(
        {
            "http.request.method": request.method,
            "http.route": route,
            "http.response.status_code": status_code,
            "request_id": request_id,
        }
    )
    if status_code >= 500:
        span.set_status(Status(StatusCode.ERROR))
