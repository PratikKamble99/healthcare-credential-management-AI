"""Registry interface, fail-closed wrapper and fake (T4.5). Synthetic data only."""

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from app.core.logging import configure_logging
from app.registries.domain import (
    RegistryQuery,
    RegistryResult,
    lookup,
    retry_limits,
)
from app.registries.fake import FakeRegistry
from tests.conftest import LogReader, make_settings

pytestmark = pytest.mark.asyncio


def query(number: str) -> RegistryQuery:
    return RegistryQuery(license_number=number, issuing_state="CA", credential_type="rn_license")


async def ask(client: Any, number: str, *, wait: float = 0.2, retries: int = 1) -> RegistryResult:
    return await lookup(
        client, query(number), timeout_seconds=wait, max_retries=retries, retry_wait_seconds=0
    )


@pytest.mark.parametrize(
    ("number", "outcome", "status", "holder"),
    [("RN-ACTIVE-0001", "found", "active", "Demo Nurse"),
     ("rn-active-0001 ", "found", "active", "Demo Nurse"),  # case and spaces ignored
     ("RN-EXPIRED-0001", "found", "expired", "Demo Nurse"),
     ("RN-REVOKED-0001", "found", "revoked", "Demo Nurse"),
     ("RN-OTHERNAME-0001", "found", "active", "Other Person"),
     ("RN-UNKNOWN-9999", "not_found", None, None)],
    ids=["active", "normalized-number", "expired", "revoked", "name-mismatch", "not-found"],
)  # fmt: skip
async def test_fake_fixture_cases(
    number: str, outcome: str, status: str | None, holder: str | None
) -> None:
    result = await ask(FakeRegistry(), number)

    assert (result.outcome, result.status, result.holder_name) == (outcome, status, holder)
    assert result.source == "fake"


async def test_slow_registry_answers_within_the_timeout() -> None:
    result = await ask(FakeRegistry(slow_seconds=0.05), "RN-SLOW-0001", wait=1)

    assert (result.outcome, result.status) == ("found", "active")


@pytest.mark.parametrize("number", ["RN-TIMEOUT-0001", "RN-ERROR-0001"])
async def test_timeouts_and_server_errors_end_as_unavailable(number: str) -> None:
    result = await ask(FakeRegistry(), number)

    assert result == RegistryResult("unavailable", "fake")


async def test_too_slow_counts_as_a_timeout() -> None:
    assert (await ask(FakeRegistry(slow_seconds=1), "RN-SLOW-0001", wait=0.05)).outcome == (
        "unavailable"
    )


class Flaky:
    """Fails `failures` times, then answers."""

    source = "flaky"

    def __init__(self, failures: int, answer: object = None) -> None:
        self.failures, self.calls = failures, 0
        self.answer = answer or RegistryResult("not_found", "flaky")

    async def lookup(self, query: RegistryQuery) -> Any:
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionError
        return self.answer


async def test_one_retry_recovers_from_a_single_failure() -> None:
    client = Flaky(failures=1)

    assert (await ask(client, "X", retries=1)).outcome == "not_found"
    assert client.calls == 2


async def test_gives_up_after_the_retries_and_logs_without_phi(
    capture_logs: Callable[[], LogReader],
) -> None:
    configure_logging("INFO")
    read = capture_logs()
    client = Flaky(failures=5)

    assert (await ask(client, "RN-PRIVATE-1234", retries=1)).outcome == "unavailable"
    assert client.calls == 2
    events = [e for e in read() if e["event"] == "registry.lookup_failed"]
    assert [(e["error_type"], e["attempt_count"]) for e in events] == [
        ("ConnectionError", 1), ("ConnectionError", 2),
    ]  # fmt: skip
    assert "RN-PRIVATE-1234" not in str(read())


async def test_a_bad_answer_is_unavailable() -> None:
    assert (await ask(Flaky(failures=0, answer={"status": "active"}), "X")).outcome == (
        "unavailable"
    )


async def test_a_found_result_must_carry_a_status_and_only_then() -> None:
    with pytest.raises(ValueError, match="status"):
        RegistryResult("found", "x")
    with pytest.raises(ValueError, match="status"):
        RegistryResult("not_found", "x", "active")


async def test_settings_supply_timeout_and_retries() -> None:
    settings = make_settings().model_copy(
        update={"registry_timeout_seconds": 1, "registry_max_retries": 0}
    )
    client = Flaky(failures=1)

    result = await lookup(client, query("X"), **retry_limits(settings))

    assert (result.outcome, client.calls) == ("unavailable", 1)  # no retry configured


async def test_cancellation_is_not_swallowed() -> None:
    task = asyncio.create_task(ask(FakeRegistry(), "RN-TIMEOUT-0001", wait=10))
    await asyncio.sleep(0.01)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
