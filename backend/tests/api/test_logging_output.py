"""End-to-end: what actually reaches stdout."""

import json
import logging
import uuid

import pytest
import structlog
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import MASK, configure_logging
from app.main import create_app

FAKE_EMAIL = "test.person@example.com"  # synthetic


def log_lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]


def test_structlog_entry_is_json_with_required_fields(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")

    structlog.get_logger().info("run.started", run_id="r-1", holder="Test Person")

    [line] = log_lines(capsys)
    assert {"timestamp", "level", "event", "module", "trace_id"} <= line.keys()
    assert line["event"] == "run.started"
    assert line["module"] == __name__
    assert line["holder"] == MASK


def test_library_logs_through_stdlib_are_masked_too(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")

    logging.getLogger("some.library").warning("could not reach %s", FAKE_EMAIL)

    [line] = log_lines(capsys)
    assert line["module"] == "some.library"
    assert FAKE_EMAIL not in json.dumps(line)


def test_exception_traceback_is_logged_and_masked(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO")

    try:
        raise ValueError(f"bad row for {FAKE_EMAIL}")
    except ValueError:
        structlog.get_logger().exception("import.failed")

    [line] = log_lines(capsys)
    assert "ValueError" in str(line["exception"])
    assert FAKE_EMAIL not in json.dumps(line)


def test_other_log_handlers_never_receive_the_raw_exception() -> None:
    configure_logging("INFO")
    records: list[logging.LogRecord] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record)

    root = logging.getLogger()
    collector = Collect()
    root.addHandler(collector)
    try:
        try:
            raise ValueError(f"bad row for {FAKE_EMAIL}")
        except ValueError:
            structlog.get_logger().exception("import.failed")
    finally:
        root.removeHandler(collector)

    [record] = records
    assert record.exc_info is None
    assert FAKE_EMAIL not in str(record.msg)


def test_level_below_configured_is_dropped(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING")

    structlog.get_logger().info("run.started")

    assert log_lines(capsys) == []


def test_each_request_gets_an_id_shared_by_its_log_and_response(
    capsys: pytest.CaptureFixture[str], settings: Settings
) -> None:
    client = TestClient(create_app(settings))
    capsys.readouterr()

    response = client.get("/v1/health", params={"q": "Test Person"})

    request_id = response.headers["X-Request-ID"]
    uuid.UUID(request_id)
    [line] = [line for line in log_lines(capsys) if line["event"] == "http.request"]
    assert line["request_id"] == request_id
    assert line["path"] == "/v1/health"
    assert line["status_code"] == 200
    assert line["method"] == "GET"


def test_query_strings_never_reach_the_logs(
    capsys: pytest.CaptureFixture[str], settings: Settings
) -> None:
    client = TestClient(create_app(settings))

    client.get("/v1/health", params={"q": "Test Person"})

    assert "Test" not in capsys.readouterr().out
    assert logging.getLogger("uvicorn.access").disabled


def test_request_ids_differ_between_requests(settings: Settings) -> None:
    client = TestClient(create_app(settings))

    first = client.get("/v1/health").headers["X-Request-ID"]
    second = client.get("/v1/health").headers["X-Request-ID"]

    assert first != second
