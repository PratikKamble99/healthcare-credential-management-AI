import uuid

import pytest

from app.credentials.service import CredentialItem, CredentialStatus, held_types


def item(status: CredentialStatus, days: int | None) -> CredentialItem:
    return CredentialItem(
        credential_id=uuid.uuid4(), credential_type="t", issuing_state=None, expiry_date=None,
        status=status, days_to_expiry=days,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("status", "days", "held"),
    [("verified", 10, True), ("verified", 0, True), ("verified", None, True),
     ("verified", -1, False), ("pending", 10, False), ("needs_review", 10, False),
     ("failed", 10, False), ("expired", 10, False), ("rejected", 10, False)],
)  # fmt: skip
def test_only_verified_and_unexpired_counts_as_held(
    status: CredentialStatus, days: int | None, held: bool
) -> None:
    assert (held_types([item(status, days)]) == ["t"]) is held
