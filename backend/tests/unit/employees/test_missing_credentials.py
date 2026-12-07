from app.employees.service import missing_credentials


def test_missing_is_required_minus_held_sorted_and_deduplicated() -> None:
    required = ["rn_license", "bls_certification", "acls_certification"]

    assert missing_credentials(required, held=["bls_certification", "bls_certification"]) == [
        "acls_certification", "rn_license",
    ]  # fmt: skip


def test_nothing_required_means_nothing_missing() -> None:
    assert missing_credentials([], held=["rn_license"]) == []


def test_holding_extra_credentials_does_not_hide_a_missing_one() -> None:
    assert missing_credentials(["rn_license"], held=["lpn_license", "bls_certification"]) == [
        "rn_license"
    ]
