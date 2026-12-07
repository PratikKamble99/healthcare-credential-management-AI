"""Verdict function (T4.9): the TESTING.md scenarios, then every combination of results."""

import itertools

import pytest

from app.verification.domain import Check, Result
from app.verification.verdict import (
    BASE_CHECKS,
    INFORMATIONAL_WARNINGS,
    Decision,
    decide,
    expected_checks,
)

EXPECTED = expected_checks(registry=True, npi=False)
SOURCES = {"registry": "gov_api", "oig_exclusion": "gov_api", "npi": "gov_api",
           "duplicate_license": "internal", "prior_failures": "internal"}  # fmt: skip
RESULTS: tuple[Result, ...] = ("pass", "warn", "fail", "unknown")


def checks(**results: Result) -> list[Check]:
    """Every expected check passing, except those named."""
    return [
        Check(name, SOURCES.get(name, "rules"), results.get(name, "pass"))  # type: ignore[arg-type]
        for name in sorted(EXPECTED)
    ]


@pytest.mark.parametrize(
    ("results", "expected"),
    [({}, Decision("pass")),
     ({"expiry": "fail"}, Decision("fail", ("expiry:fail",))),
     ({"expiry": "warn"}, Decision("needs_review", ("expiry:warn",))),  # expiring soon
     ({"role_relevance": "warn"}, Decision("pass")),  # warning only
     ({"prior_failures": "warn"}, Decision("pass")),  # warning only
     ({"name_match": "fail"}, Decision("fail", ("name_match:fail",))),
     ({"registry": "fail"}, Decision("fail", ("registry:fail",))),  # not found / inactive
     ({"registry": "unknown"}, Decision("needs_review", ("registry:unknown",))),  # timeout
     ({"duplicate_license": "fail"}, Decision("fail", ("duplicate_license:fail",))),
     ({"oig_exclusion": "unknown"}, Decision("needs_review", ("oig_exclusion:unknown",))),
     ({"expiry": "fail", "registry": "unknown", "name_match": "fail"},
      Decision("fail", ("expiry:fail", "name_match:fail"))),  # fail beats unknown
     ({"registry": "unknown", "expiry": "warn"},
      Decision("needs_review", ("registry:unknown",)))],
    ids=["valid", "expired", "expiring-soon", "type-not-required", "prior-failures",
         "name-mismatch", "registry-fail", "registry-timeout", "duplicate", "oig-stale",
         "fail-wins", "unknown-before-warn"],
)  # fmt: skip
def test_scenarios(results: dict[str, Result], expected: Decision) -> None:
    assert decide(checks(**results), expected=EXPECTED) == expected


def test_rejected_needs_no_checks() -> None:
    assert decide([], expected=EXPECTED, rejected=True) == Decision("rejected")


def test_a_missing_check_never_passes() -> None:
    without_registry = [c for c in checks() if c.check_name != "registry"]

    assert decide(without_registry, expected=EXPECTED) == Decision(
        "needs_review", ("registry:missing",)
    )
    assert decide([], expected=EXPECTED).verdict == "needs_review"


def test_expected_checks() -> None:
    assert expected_checks(registry=False, npi=False) == BASE_CHECKS
    assert expected_checks(registry=True, npi=True) == BASE_CHECKS | {"registry", "npi"}


def test_every_combination_of_results() -> None:
    names = sorted(EXPECTED)
    for combo in itertools.product(RESULTS, repeat=len(names)):
        by_name = dict(zip(names, combo, strict=True))
        verdict = decide(checks(**by_name), expected=EXPECTED).verdict

        if "fail" in combo:
            assert verdict == "fail", by_name
        elif all(r == "pass" or (r == "warn" and n in INFORMATIONAL_WARNINGS)
                 for n, r in by_name.items()):  # fmt: skip
            assert verdict == "pass", by_name
        else:
            assert verdict == "needs_review", by_name
