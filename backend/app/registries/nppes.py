"""NPPES NPI Registry adapter (CMS, public, no credentials).

`GET {NPPES_API_BASE_URL}?version=2.1&number=<npi>` answers `{"result_count": 0,
"results": []}` when the NPI is unknown, or one result whose `basic` holds `first_name`,
`last_name` and `status` ("A" = active). Anything else is treated as a failed call, which
`guarded()` turns into `unavailable`. Responses are data: nothing in them is followed.
"""

from typing import Any

import httpx

from app.registries.domain import RegistryResult, guarded

SOURCE = "nppes"


def parse_npi_response(body: Any) -> RegistryResult:
    """The normalized result, or ValueError for an answer we don't understand."""
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        raise ValueError("unexpected NPPES response")
    results = body["results"]
    if body.get("result_count") == 0 and not results:
        return RegistryResult("not_found", SOURCE)
    if len(results) != 1 or not isinstance(basic := results[0].get("basic"), dict):
        raise ValueError("unexpected NPPES response")
    names = [basic.get("first_name"), basic.get("last_name")]
    holder = " ".join(n for n in names if isinstance(n, str) and n.strip()) or None
    active = basic.get("status") == "A"
    return RegistryResult("found", SOURCE, "active" if active else "inactive", holder)


class NppesClient:
    source = SOURCE

    def __init__(self, http: httpx.AsyncClient, base_url: str) -> None:
        self._http, self._base_url = http, base_url

    async def _fetch(self, npi: str) -> RegistryResult:
        response = await self._http.get(self._base_url, params={"version": "2.1", "number": npi})
        response.raise_for_status()
        return parse_npi_response(response.json())

    async def lookup_npi(self, npi: str, **limits: Any) -> RegistryResult:
        """Through `guarded()`: `limits` as from `retry_limits(settings)`."""
        return await guarded(SOURCE, lambda: self._fetch(npi), **limits)
