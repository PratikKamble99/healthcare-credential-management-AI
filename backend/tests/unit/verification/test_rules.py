"""Rule checks (T4.4): every branch, with synthetic names only."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.verification.domain import Check, Extracted
from app.verification.rules.checks import (
    RuleConfig,
    apply_rules,
    expiry,
    name_match,
    name_score,
    required_fields,
    role_relevance,
)
from tests.conftest import make_settings

TODAY = date(2026, 6, 15)
CONFIG = RuleConfig(expiry_warning_days=60, name_match_threshold=0.90)
COMPLETE = Extracted(
    credential_type="rn_license", license_number="RN-000000", issuing_state="CA",
    holder_name="Jane Doe", expiry_date=TODAY + timedelta(days=400),
)  # fmt: skip
REQUIRED = {"rn_license": True, "bls_certification": False}


# --- required_fields -------------------------------------------------------------------


def test_complete_registry_credential_has_every_required_field() -> None:
    assert required_fields(COMPLETE, registry_check=True) == Check(
        "required_fields", "rules", "pass", {"missing_fields": []}
    )


@pytest.mark.parametrize(
    ("change", "registry_check", "missing"),
    [({"holder_name": None}, False, ["holder_name"]),
     ({"holder_name": "   "}, False, ["holder_name"]),
     ({"credential_type": None, "expiry_date": None}, False, ["credential_type", "expiry_date"]),
     ({"license_number": None, "issuing_state": ""}, True, ["license_number", "issuing_state"]),
     ({"license_number": None, "issuing_state": None}, False, [])],
    ids=["no-name", "blank-name", "no-type-or-date", "registry-license", "cert-no-license"],
)  # fmt: skip
def test_missing_fields_fail_and_are_named(
    change: dict[str, object], registry_check: bool, missing: list[str]
) -> None:
    check = required_fields(replace(COMPLETE, **change), registry_check=registry_check)  # type: ignore[arg-type]

    assert check.result == ("fail" if missing else "pass")
    assert check.detail == {"missing_fields": missing}


# --- expiry ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("days", "result"),
    [(-1, "fail"), (0, "warn"), (1, "warn"), (60, "warn"), (61, "pass"), (400, "pass")],
)
def test_expiry_fails_when_past_and_warns_within_the_warning_window(days: int, result: str) -> None:
    check = expiry(TODAY + timedelta(days=days), today=TODAY, warning_days=60)

    assert (check.result, check.detail) == (result, {"days_to_expiry": days})


def test_expiry_without_a_date_is_unknown_never_pass() -> None:
    assert expiry(None, today=TODAY, warning_days=60).result == "unknown"


# --- role_relevance --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("credential_type", "result"),
    [("rn_license", "pass"), ("bls_certification", "pass"), ("cdl_license", "warn"),
     (None, "unknown"), (" ", "unknown")],
)  # fmt: skip
def test_role_relevance(credential_type: str | None, result: str) -> None:
    assert role_relevance(credential_type, REQUIRED).result == result


def test_nothing_is_relevant_to_a_job_role_without_requirements() -> None:
    assert role_relevance("rn_license", {}).result == "warn"


# --- name_match ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "holder",
    ["Jane Doe", "JANE DOE", "Doe, Jane", "Jane Marie Doe", "Jane M. Doe", "  jane   doe "],
)
def test_same_person_written_differently_matches(holder: str) -> None:
    assert name_score(holder, "Jane", "Doe") == 1.0
    assert name_match(holder, "Jane", "Doe", threshold=0.9).result == "pass"


def test_accents_and_hyphens_are_ignored() -> None:
    assert name_score("Zoë Smith-Jones", "Zoe", "Smith Jones") == 1.0


def test_small_typo_is_scored_by_similarity() -> None:
    score = name_score("Jane Doee", "Jane", "Doe")

    assert 0.9 <= score < 1.0
    assert name_match("Jane Doee", "Jane", "Doe", threshold=0.9).result == "pass"


@pytest.mark.parametrize("holder", ["John Smith", "Jane Roe", "J Doe"])
def test_different_names_fail_with_a_score_only(holder: str) -> None:
    check = name_match(holder, "Jane", "Doe", threshold=0.9)

    assert check.result == "fail"
    assert set(check.detail) == {"score"}  # never the names themselves
    assert check.detail["score"] < 0.9  # type: ignore[operator]


@pytest.mark.parametrize("holder", [None, "", " ", "--"])
def test_no_readable_holder_name_is_unknown(holder: str | None) -> None:
    assert name_match(holder, "Jane", "Doe", threshold=0.9).result == "unknown"


def test_employee_without_a_readable_name_scores_zero() -> None:
    assert name_score("Jane Doe", "", "-") == 0.0


def test_threshold_is_respected() -> None:
    assert name_match("Jane Doee", "Jane", "Doe", threshold=1.0).result == "fail"


# --- apply_rules -----------------------------------------------------------------------


def test_apply_rules_runs_every_check_in_order() -> None:
    checks = apply_rules(
        COMPLETE, first_name="Jane", last_name="Doe", required_types=REQUIRED,
        today=TODAY, config=CONFIG,
    )  # fmt: skip

    assert [(c.check_name, c.source, c.result) for c in checks] == [
        ("required_fields", "rules", "pass"),
        ("expiry", "rules", "pass"),
        ("role_relevance", "rules", "pass"),
        ("name_match", "rules", "pass"),
    ]


def test_apply_rules_asks_for_a_license_number_only_for_registry_checked_types() -> None:
    cert = Extracted(credential_type="bls_certification", holder_name="Jane Doe",
                     expiry_date=TODAY + timedelta(days=400))  # fmt: skip
    unknown_type = replace(cert, credential_type=None)

    for extracted, result in ((cert, "pass"), (replace(cert, credential_type="rn_license"), "fail"),
                              (unknown_type, "fail")):  # fmt: skip
        checks = apply_rules(
            extracted, first_name="Jane", last_name="Doe", required_types=REQUIRED,
            today=TODAY, config=CONFIG,
        )  # fmt: skip
        assert checks[0].result == result


def test_nothing_extracted_is_never_a_pass() -> None:
    checks = apply_rules(
        Extracted(), first_name="Jane", last_name="Doe", required_types=REQUIRED,
        today=TODAY, config=CONFIG,
    )  # fmt: skip

    assert [c.result for c in checks] == ["fail", "unknown", "unknown", "unknown"]


def test_config_comes_from_settings() -> None:
    settings = make_settings().model_copy(
        update={"expiry_warning_days": 30, "name_match_threshold": 0.8}
    )

    assert RuleConfig.from_settings(settings) == RuleConfig(30, 0.8)
