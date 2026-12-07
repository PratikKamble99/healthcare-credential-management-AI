"""Fake registry for `REGISTRY_MODE=fake` and tests (TESTING.md §4). Synthetic data only.

Each fixture license number triggers one case; any other number is `not_found`. The
holder name is the demo nurse from `make seed`, so seeded uploads can match.
"""

import asyncio
from datetime import date

from app.registries.domain import LicenseStatus, RegistryQuery, RegistryResult

HOLDER = "Demo Nurse"
VALID_UNTIL = date(2030, 12, 31)


class RegistryServerError(Exception):
    """Stands in for a registry answering with a server error."""


def _found(
    status: LicenseStatus, *, holder: str = HOLDER, expiry: date = VALID_UNTIL
) -> RegistryResult:
    return RegistryResult("found", "fake", status, holder, expiry)


FIXTURES: dict[str, RegistryResult] = {
    "RN-ACTIVE-0001": _found("active"),
    "RN-EXPIRED-0001": _found("expired", expiry=date(2024, 1, 31)),
    "RN-REVOKED-0001": _found("revoked"),
    "RN-OTHERNAME-0001": _found("active", holder="Other Person"),
}
SLOW = "RN-SLOW-0001"  # answers (active), but only after `slow_seconds`
TIMEOUT = "RN-TIMEOUT-0001"  # never answers
SERVER_ERROR = "RN-ERROR-0001"  # fails like an HTTP 5xx


class FakeRegistry:
    source = "fake"

    def __init__(self, slow_seconds: float = 1.0) -> None:
        self._slow_seconds = slow_seconds

    async def lookup(self, query: RegistryQuery) -> RegistryResult:
        number = query.license_number.strip().upper()
        if number == SLOW:
            await asyncio.sleep(self._slow_seconds)
            return FIXTURES["RN-ACTIVE-0001"]
        if number == TIMEOUT:
            await asyncio.Event().wait()
        if number == SERVER_ERROR:
            raise RegistryServerError("503")
        return FIXTURES.get(number, RegistryResult("not_found", self.source))
