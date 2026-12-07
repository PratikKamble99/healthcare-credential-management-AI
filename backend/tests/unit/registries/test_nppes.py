"""NPPES adapter (T4.7) against recorded-shape, synthetic responses. No live calls."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.registries.domain import RegistryResult
from app.registries.nppes import NppesClient
from app.verification.domain import Extracted
from app.verification.rules.registry import registry_check

pytestmark = pytest.mark.asyncio

BASE = "https://nppes.test/api/"
NPI = "1234567893"  # synthetic


def person(first: str = "Demo", last: str = "Nurse", status: str = "A") -> dict[str, Any]:
    basic = {"first_name": first, "last_name": last, "status": status}
    return {"result_count": 1, "results": [{"enumeration_type": "NPI-1", "basic": basic}]}


async def ask(
    handler: Callable[[httpx.Request], httpx.Response],
) -> tuple[RegistryResult, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(record)) as http:
        result = await NppesClient(http, BASE).lookup_npi(
            NPI, timeout_seconds=1, max_retries=1, retry_wait_seconds=0
        )
    return result, seen


@pytest.mark.parametrize(
    ("body", "expected"),
    [(person(), RegistryResult("found", "nppes", "active", "Demo Nurse")),
     (person(status="D"), RegistryResult("found", "nppes", "inactive", "Demo Nurse")),
     ({"result_count": 0, "results": []}, RegistryResult("not_found", "nppes"))],
    ids=["active", "deactivated", "not-found"],
)  # fmt: skip
async def test_answers_are_normalized(body: dict[str, Any], expected: RegistryResult) -> None:
    result, seen = await ask(lambda _: httpx.Response(200, json=body))

    assert result == expected
    assert dict(seen[0].url.params) == {"version": "2.1", "number": NPI}


@pytest.mark.parametrize(
    "response",
    [httpx.Response(500), httpx.Response(200, text="not json"),
     httpx.Response(200, json={"Errors": [{"description": "bad"}]}),
     httpx.Response(200, json={"result_count": 2, "results": [{}, {}]})],
    ids=["server-error", "not-json", "error-body", "two-results"],
)  # fmt: skip
async def test_failures_and_odd_answers_are_unavailable(response: httpx.Response) -> None:
    result, seen = await ask(lambda _: response)

    assert result == RegistryResult("unavailable", "nppes")
    assert len(seen) == 2  # retried once


async def test_npi_check_uses_the_registry_rules() -> None:
    found, _ = await ask(lambda _: httpx.Response(200, json=person(first="Other")))

    check = registry_check(found, Extracted(), "Demo", "Nurse", name_threshold=0.85,
                           check_name="npi")  # fmt: skip

    assert (check.check_name, check.source, check.result) == ("npi", "gov_api", "fail")
    assert check.detail["problems"] == ["name_mismatch"]
