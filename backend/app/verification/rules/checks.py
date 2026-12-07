"""Rule checks (PRD F3, ADR-007): plain, deterministic code; no I/O, no model.

Missing data is never a pass: a check that cannot decide answers `unknown`. Thresholds
come from settings (`EXPIRY_WARNING_DAYS`, `NAME_MATCH_THRESHOLD`). Details hold field
names, day counts and scores only, never names or license numbers.
"""

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from typing import Self

from app.core.config import Settings
from app.verification.domain import Check, Extracted, Result


@dataclass(frozen=True)
class RuleConfig:
    expiry_warning_days: int
    name_match_threshold: float

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        return cls(settings.expiry_warning_days, settings.name_match_threshold)


def _check(name: str, result: Result, **detail: object) -> Check:
    return Check(name, "rules", result, detail)


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def required_fields(extracted: Extracted, *, registry_check: bool) -> Check:
    """Credential type, holder name and expiry date always; license number and issuing
    state too when the job role's requirement is checked against a registry."""
    needed = ["credential_type", "holder_name", "expiry_date"]
    if registry_check:
        needed += ["license_number", "issuing_state"]
    missing = [name for name in needed if _blank(getattr(extracted, name))]
    return _check("required_fields", "fail" if missing else "pass", missing_fields=missing)


def expiry(expiry_date: date | None, *, today: date, warning_days: int) -> Check:
    """Past the date: fail. Within `warning_days` (expiring today counts as valid): warn."""
    if expiry_date is None:
        return _check("expiry", "unknown")
    days = (expiry_date - today).days
    result: Result = "fail" if days < 0 else "warn" if days <= warning_days else "pass"
    return _check("expiry", result, days_to_expiry=days)


def role_relevance(credential_type: str | None, required_types: Mapping[str, bool]) -> Check:
    """Pass if the job role requires this type; a type it doesn't require is kept but
    fills no requirement (warn)."""
    if _blank(credential_type):
        return _check("role_relevance", "unknown")
    required = credential_type in required_types
    return _check("role_relevance", "pass" if required else "warn", required_for_job_role=required)


def _tokens(name: str) -> list[str]:
    """Lower case, accents and punctuation removed, split into words."""
    plain = "".join(
        ch for ch in unicodedata.normalize("NFKD", name) if not unicodedata.combining(ch)
    )
    return "".join(ch if ch.isalnum() else " " for ch in plain.casefold()).split()


def name_score(holder_name: str, first_name: str, last_name: str) -> float:
    """1.0 when every word of the employee's name is in the holder name (extra middle
    names allowed, any order); otherwise the similarity of the sorted words."""
    held, employee = _tokens(holder_name), _tokens(f"{first_name} {last_name}")
    if not held or not employee:
        return 0.0
    if set(employee) <= set(held):
        return 1.0
    return SequenceMatcher(None, " ".join(sorted(employee)), " ".join(sorted(held))).ratio()


def name_match(
    holder_name: str | None, first_name: str, last_name: str, *, threshold: float
) -> Check:
    if holder_name is None or not _tokens(holder_name):
        return _check("name_match", "unknown")
    score = round(name_score(holder_name, first_name, last_name), 2)
    return _check("name_match", "pass" if score >= threshold else "fail", score=score)


def apply_rules(
    extracted: Extracted,
    *,
    first_name: str,
    last_name: str,
    required_types: Mapping[str, bool],
    today: date,
    config: RuleConfig,
) -> list[Check]:
    """Every rule check, in a fixed order. `required_types` maps the employee's job role's
    required credential types to their registry_check flag; `today` is the org's date."""
    registry_check = required_types.get(extracted.credential_type or "", False)
    return [
        required_fields(extracted, registry_check=registry_check),
        expiry(extracted.expiry_date, today=today, warning_days=config.expiry_warning_days),
        role_relevance(extracted.credential_type, required_types),
        name_match(
            extracted.holder_name, first_name, last_name, threshold=config.name_match_threshold
        ),
    ]
