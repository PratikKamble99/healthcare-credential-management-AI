"""Internal checks and the license keyed hash (T4.8). Synthetic values only."""

import uuid

import pytest

from app.core.crypto import license_hash
from app.verification.rules.internal import duplicate_license_check, prior_failures_check

KEY = b"k" * 32
ORG = uuid.UUID(int=1)


@pytest.mark.parametrize(
    ("count", "result"), [(None, "unknown"), (0, "pass"), (1, "fail"), (3, "fail")]
)
def test_duplicate_license(count: int | None, result: str) -> None:
    check = duplicate_license_check(count)

    assert (check.check_name, check.source, check.result) == (
        "duplicate_license",
        "internal",
        result,
    )


@pytest.mark.parametrize(("count", "result"), [(0, "pass"), (1, "warn"), (4, "warn")])
def test_prior_failures(count: int, result: str) -> None:
    check = prior_failures_check(count)

    assert (check.check_name, check.result, check.detail) == (
        "prior_failures", result, {"run_count": count}
    )  # fmt: skip


def test_license_hash_ignores_case_spaces_and_punctuation() -> None:
    assert license_hash(KEY, ORG, "ca", "rn-123 456") == license_hash(KEY, ORG, "CA", "RN123456")


@pytest.mark.parametrize(
    "other",
    [(KEY, uuid.UUID(int=2), "CA", "RN123456"),  # another org
     (KEY, ORG, "NY", "RN123456"),  # another state
     (KEY, ORG, "CA", "RN123457"),  # another number
     (b"j" * 32, ORG, "CA", "RN123456")],  # another key
    ids=["org", "state", "number", "key"],
)  # fmt: skip
def test_license_hash_differs(other: tuple[bytes, uuid.UUID, str, str]) -> None:
    assert license_hash(*other) != license_hash(KEY, ORG, "CA", "RN123456")


def test_state_and_number_cannot_run_together() -> None:
    assert license_hash(KEY, ORG, "CA", "1234") != license_hash(KEY, ORG, "CA1", "234")
