"""The verdict (ARCHITECTURE.md §4.1 `decide`, ADR-007): pure code over the checks.

In order: HR rejected the extraction → rejected. An expected check is missing (it never
ran) → needs_review. Any fail → fail. Any unknown → needs_review. Any warn → needs_review,
except informational warnings (`role_relevance`, `prior_failures`). Otherwise pass.
Nothing unexpected can pass: every path that isn't a clean pass ends in a human.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from app.verification.domain import Check

Verdict = Literal["pass", "fail", "needs_review", "rejected"]

BASE_CHECKS = frozenset({
    "required_fields", "expiry", "role_relevance", "name_match",
    "duplicate_license", "prior_failures", "oig_exclusion",
})  # fmt: skip
INFORMATIONAL_WARNINGS = frozenset({"role_relevance", "prior_failures"})


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reasons: tuple[str, ...] = ()  # "<check>:<result>" or "<check>:missing"; stored for audit


def expected_checks(*, registry: bool, npi: bool) -> frozenset[str]:
    """`registry` when the requirement has `registry_check`; `npi` when the employee has one."""
    return BASE_CHECKS | {name for name, on in (("registry", registry), ("npi", npi)) if on}


def decide(checks: Iterable[Check], *, expected: Iterable[str], rejected: bool = False) -> Decision:
    if rejected:
        return Decision("rejected")
    checks = list(checks)
    missing = sorted(set(expected) - {c.check_name for c in checks})
    if missing:
        return Decision("needs_review", tuple(f"{name}:missing" for name in missing))
    if failed := _reasons(c for c in checks if c.result == "fail"):
        return Decision("fail", failed)
    if unsure := _reasons(c for c in checks if c.result == "unknown"):
        return Decision("needs_review", unsure)
    warned = (c for c in checks if c.result == "warn")
    if warnings := _reasons(c for c in warned if c.check_name not in INFORMATIONAL_WARNINGS):
        return Decision("needs_review", warnings)
    return Decision("pass")


def _reasons(checks: Iterable[Check]) -> tuple[str, ...]:
    return tuple(f"{c.check_name}:{c.result}" for c in checks)
