"""OIG LEIE parsing and the `oig_exclusion` check (T4.7). Synthetic rows only."""

import csv
import io
from datetime import UTC, date, datetime, timedelta

import pytest

from app.registries.oig import BadExclusionFileError, ExclusionMatch, parse
from app.verification.rules.oig import MAX_LIST_AGE, oig_check

HEADER = ["LASTNAME", "FIRSTNAME", "MIDNAME", "BUSNAME", "GENERAL", "SPECIALTY", "UPIN",
          "NPI", "DOB", "ADDRESS", "CITY", "STATE", "ZIP", "EXCLTYPE", "EXCLDATE",
          "REINDATE", "WAIVERDATE", "WVRSTATE"]  # fmt: skip


def row(last: str = "NURSE", first: str = "DEMO", npi: str = "0000000000",
        excl_date: str = "20200115", business: str = "") -> list[str]:  # fmt: skip
    return [last, first, "Q", business, "", "", "", npi, "19700101", "1 Fake St", "Town",
            "CA", "00000", "1128a1", excl_date, "00000000", "", ""]  # fmt: skip


def csv_text(*rows: list[str], header: list[str] = HEADER) -> str:
    out = io.StringIO()
    csv.writer(out).writerows([header, *rows])
    return out.getvalue()


def test_rows_keep_only_names_npi_state_and_exclusion() -> None:
    [first, second] = parse(
        csv_text(row(npi="1234567893"), row(last="OTHER", excl_date="00000000"),
                 row(last="", first="", business="Fake Clinic LLC")),
        min_rows=2,
    )  # fmt: skip

    assert first == {
        "last_name": "NURSE", "first_name": "DEMO", "middle_name": "Q", "npi": "1234567893",
        "state": "CA", "excl_type": "1128a1", "excl_date": date(2020, 1, 15),
    }  # fmt: skip
    assert (second["npi"], second["excl_date"]) == (None, None)  # zeros = empty
    assert "19700101" not in str([first, second])  # no date of birth or address


@pytest.mark.parametrize(
    "content",
    [csv_text(row(), header=["A", *HEADER[1:]]), csv_text(row()[:5]), csv_text(),
     "<html>maintenance</html>"],
    ids=["wrong-header", "short-row", "too-few-rows", "not-csv"],
)  # fmt: skip
def test_unusable_files_are_refused(content: str) -> None:
    with pytest.raises(BadExclusionFileError):
        parse(content, min_rows=1)


NOW = datetime(2026, 12, 7, tzinfo=UTC)
FRESH = NOW - timedelta(days=3)


@pytest.mark.parametrize(
    ("match", "result", "reason"),
    [(ExclusionMatch(FRESH, npi_match=True, name_match=True), "fail", "npi_excluded"),
     (ExclusionMatch(FRESH, npi_match=False, name_match=True), "unknown", "name_match"),
     (ExclusionMatch(FRESH, npi_match=False, name_match=False), "pass", None),
     (ExclusionMatch(None, npi_match=False, name_match=False), "unknown", "list_not_loaded"),
     (ExclusionMatch(NOW - MAX_LIST_AGE - timedelta(seconds=1), False, False), "unknown",
      "list_stale")],
    ids=["npi", "name-only", "clear", "never-loaded", "stale"],
)  # fmt: skip
def test_oig_check(match: ExclusionMatch, result: str, reason: str | None) -> None:
    check = oig_check(match, now=NOW)

    assert (check.check_name, check.source, check.result) == ("oig_exclusion", "gov_api", result)
    assert check.detail.get("reason_code") == reason
