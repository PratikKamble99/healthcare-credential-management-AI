"""Verification value objects shared by rules, registry and internal checks, and the
verdict (DATABASE.md `verification_checks`). Pure: no I/O."""

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

Result = Literal["pass", "warn", "fail", "unknown"]
Source = Literal["rules", "gov_api", "internal"]


@dataclass(frozen=True)
class Check:
    """One check's outcome. `detail` never holds PHI: field names, counts, scores only."""

    check_name: str
    source: Source
    result: Result
    detail: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Extracted:
    """Fields read from the document (after any HR correction). Any may be missing."""

    credential_type: str | None = None
    license_number: str | None = None
    issuing_state: str | None = None
    holder_name: str | None = None
    issue_date: date | None = None
    expiry_date: date | None = None
