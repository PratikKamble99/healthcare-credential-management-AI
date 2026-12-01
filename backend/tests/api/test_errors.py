import json
import re
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import REPO_ROOT, Settings
from app.core.errors import _CATALOGUE, AppError, ErrorCode
from app.main import create_app

FAKE_EMAIL = "test.person@example.com"  # synthetic


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/raise/{code}")
    async def raise_code(code: ErrorCode) -> None:
        raise AppError(code)

    @app.get("/conflict")
    async def conflict() -> None:
        raise AppError(ErrorCode.VERSION_CONFLICT, "Reload the employee and try again.")

    @app.get("/limited")
    async def limited() -> None:
        raise AppError(ErrorCode.RATE_LIMITED, retry_after_seconds=30)

    @app.get("/items")
    async def items(limit: int) -> dict[str, int]:
        return {"limit": limit}

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError(f"unexpected state for {FAKE_EMAIL}")

    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


def test_domain_error_becomes_problem_details(client: TestClient) -> None:
    response = client.get("/raise/approval_already_decided")

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body == {
        "type": "https://errors.hc-credentials/approval-already-decided",
        "title": "Already decided",
        "status": 409,
        "detail": "Someone already decided this review. Refresh to see it.",
        "code": "approval_already_decided",
        "request_id": response.headers["X-Request-ID"],
        "retryable": False,
    }


def test_service_can_give_a_specific_detail(client: TestClient) -> None:
    assert client.get("/conflict").json()["detail"] == "Reload the employee and try again."


def test_rate_limit_sends_retry_after_and_is_retryable(client: TestClient) -> None:
    response = client.get("/limited")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "30"
    assert response.json()["retryable"] is True


def test_validation_error_lists_fields_without_echoing_input(client: TestClient) -> None:
    response = client.get("/items", params={"limit": "Test Person"})

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_failed"
    assert [e["field"] for e in body["errors"]] == ["limit"]
    assert "Test Person" not in response.text


def test_unknown_route_is_not_found(client: TestClient) -> None:
    response = client.get("/v1/nothing-here")

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_wrong_method_is_method_not_allowed(client: TestClient) -> None:
    response = client.post("/v1/health")

    assert response.status_code == 405
    assert response.json()["code"] == "method_not_allowed"


def test_unexpected_exception_is_a_generic_500_logged_once(
    client: TestClient, capture_logs: Callable[[], Callable[[], list[dict[str, object]]]]
) -> None:
    read_logs = capture_logs()

    response = client.get("/boom")

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert body["request_id"] == response.headers["X-Request-ID"]
    assert FAKE_EMAIL not in response.text
    assert "RuntimeError" not in response.text
    lines = read_logs()
    [error] = [line for line in lines if line["event"] == "request.unhandled_error"]
    assert "RuntimeError" in str(error["exception"])
    assert FAKE_EMAIL not in json.dumps(lines)
    assert [line["status_code"] for line in lines if line["event"] == "http.request"] == [500]


def test_error_message_is_the_code_only_so_logs_never_carry_the_detail() -> None:
    assert str(AppError(ErrorCode.NOT_FOUND, "custom words")) == "not_found"


def test_catalogue_matches_error_handling_doc() -> None:
    doc = (REPO_ROOT / "docs" / "ERROR_HANDLING.md").read_text(encoding="utf-8")
    documented = dict(re.findall(r"^\| `([a-z_]+)` \| (\d{3}) \|", doc, flags=re.MULTILINE))

    in_code = {code.value: str(entry.status) for code, entry in _CATALOGUE.items()}
    assert in_code == documented
    assert set(_CATALOGUE) == set(ErrorCode)
