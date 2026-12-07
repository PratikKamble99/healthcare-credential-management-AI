"""Government registry lookups behind one interface (ARCHITECTURE.md `RegistryClient`).

Adapters (Nursys: T4.6; NPPES; the fake) turn each registry's answer into a
`RegistryResult`. Every call goes through `guarded()` (license lookups via `lookup()`),
which applies the timeout and retry from settings and turns any failure into
`unavailable`: a registry problem can never pass.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal, Protocol

import structlog

from app.core.config import Settings

log = structlog.get_logger()

Outcome = Literal["found", "not_found", "unavailable"]
LicenseStatus = Literal["active", "expired", "inactive", "suspended", "revoked"]
RETRY_WAIT_SECONDS = 0.5


@dataclass(frozen=True)
class RegistryQuery:
    license_number: str
    issuing_state: str
    credential_type: str


@dataclass(frozen=True)
class RegistryResult:
    outcome: Outcome
    source: str  # which registry answered, e.g. "nursys", "fake"
    status: LicenseStatus | None = None
    holder_name: str | None = None
    expiry_date: date | None = None

    def __post_init__(self) -> None:
        if (self.outcome == "found") != (self.status is not None):
            raise ValueError("a found license needs a status, and only a found one has one")


class RegistryClient(Protocol):
    source: str

    async def lookup(self, query: RegistryQuery) -> RegistryResult:
        """The registry's normalized answer. May raise or hang: `lookup()` handles that."""


async def guarded(
    source: str,
    call: Callable[[], Awaitable[RegistryResult]],
    *,
    timeout_seconds: float,
    max_retries: int,
    retry_wait_seconds: float = RETRY_WAIT_SECONDS,
) -> RegistryResult:
    """Run one registry call with a timeout per attempt and `max_retries` retries after a
    short wait. Anything that is not a proper answer ends as `unavailable`
    (ERROR_HANDLING.md). Every registry lookup goes through here."""
    for attempt in range(1, max_retries + 2):
        if attempt > 1:
            await asyncio.sleep(retry_wait_seconds)
        try:
            async with asyncio.timeout(timeout_seconds):
                result = await call()
        except Exception as exc:  # logged, then fails closed as "unavailable"
            log.warning(
                "registry.lookup_failed", error_type=type(exc).__name__, attempt_count=attempt
            )
            continue
        if isinstance(result, RegistryResult):
            return result
        log.warning("registry.lookup_failed", error_type="bad_answer", attempt_count=attempt)
    return RegistryResult("unavailable", source)


async def lookup(client: RegistryClient, query: RegistryQuery, **limits: Any) -> RegistryResult:
    """A license lookup through `guarded`; `limits` as from `retry_limits(settings)`."""
    return await guarded(client.source, lambda: client.lookup(query), **limits)


def retry_limits(settings: Settings) -> dict[str, Any]:
    return {
        "timeout_seconds": settings.registry_timeout_seconds,
        "max_retries": settings.registry_max_retries,
    }
