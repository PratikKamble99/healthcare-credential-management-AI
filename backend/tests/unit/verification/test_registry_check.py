"""The `registry` check (T4.5): every outcome, with synthetic names only."""

from datetime import date

import pytest

from app.registries.domain import LicenseStatus, RegistryResult
from app.verification.domain import Extracted
from app.verification.rules.registry import registry_check

DOC = Extracted(holder_name="Jane Doe", expiry_date=date(2028, 6, 30))


def found(
    status: LicenseStatus = "active", holder: str | None = "Jane Doe",
    expiry: date | None = date(2028, 6, 30),
) -> RegistryResult:  # fmt: skip
    return RegistryResult("found", "fake", status, holder, expiry)


def check(result: RegistryResult, extracted: Extracted = DOC) -> tuple[str, object]:
    outcome = registry_check(result, extracted, "Jane", "Doe", name_threshold=0.9)
    assert (outcome.check_name, outcome.source) == ("registry", "gov_api")
    return outcome.result, outcome.detail.get("problems")


def test_active_matching_license_passes() -> None:
    assert check(found()) == ("pass", [])


def test_unavailable_is_unknown_never_pass() -> None:
    assert check(RegistryResult("unavailable", "fake")) == ("unknown", None)


def test_not_found_fails() -> None:
    assert check(RegistryResult("not_found", "fake")) == ("fail", None)


@pytest.mark.parametrize("status", ["expired", "inactive", "suspended", "revoked"])
def test_any_status_but_active_fails(status: LicenseStatus) -> None:
    assert check(found(status=status)) == ("fail", [f"status_{status}"])


def test_registry_holder_must_be_the_employee() -> None:
    assert check(found(holder="Other Person")) == ("fail", ["name_mismatch"])
    assert check(found(holder="DOE, JANE M")) == ("pass", [])


def test_registry_expiry_earlier_than_the_document_fails_later_is_renewed() -> None:
    assert check(found(expiry=date(2027, 6, 30))) == ("fail", ["expiry_earlier_than_document"])
    assert check(found(expiry=date(2030, 6, 30))) == ("pass", [])
    assert check(found(expiry=None)) == ("pass", [])
    assert check(found(), Extracted(holder_name="Jane Doe")) == ("pass", [])


def test_every_problem_is_listed() -> None:
    result = found(status="revoked", holder="Other Person", expiry=date(2027, 1, 1))

    assert check(result) == (
        "fail", ["status_revoked", "name_mismatch", "expiry_earlier_than_document"],
    )  # fmt: skip


def test_no_holder_name_from_the_registry_is_unknown_unless_something_already_fails() -> None:
    assert check(found(holder=None)) == ("unknown", [])
    assert check(found(holder=None, status="revoked")) == ("fail", ["status_revoked"])


def test_detail_has_codes_only_never_names() -> None:
    detail = registry_check(found(), DOC, "Jane", "Doe", name_threshold=0.9).detail

    assert detail == {"outcome": "found", "registry": "fake", "status": "active", "problems": []}
