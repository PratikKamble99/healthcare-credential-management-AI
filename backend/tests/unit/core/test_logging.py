import uuid

import pytest
from structlog.typing import EventDict

from app.core.logging import MASK, mask_fields, mask_phi

# Synthetic values only.
FAKE_EMAIL = "test.person@example.com"
UUID = "12345678-1234-5678-1234-567812345678"


def masked(**fields: object) -> EventDict:
    return mask_phi(None, "info", dict(fields))


def test_unknown_field_is_masked_even_when_it_looks_harmless() -> None:
    assert masked(holder="Test Person")["holder"] == MASK


def test_allow_listed_and_id_fields_are_kept() -> None:
    out = masked(event="run.started", role="hr", run_id=UUID, document_count=3, duration_ms=1.5)

    assert out == {
        "event": "run.started",
        "role": "hr",
        "run_id": UUID,
        "document_count": 3,
        "duration_ms": 1.5,
    }


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        (f"invite sent to {FAKE_EMAIL}", FAKE_EMAIL),
        ("call 555-010-0199 back", "010-0199"),
        ("call (555) 010-0199 back", "010-0199"),
        ("call +1 555 010 0199 back", "010 0199"),
        ("ssn 000-12-3456 on file", "12-3456"),
    ],
)
def test_contact_details_inside_kept_strings_are_masked(text: str, secret: str) -> None:
    out = str(masked(event=text)["event"])

    assert secret not in out
    assert MASK in out


def test_email_used_as_an_id_is_masked() -> None:
    assert masked(user_id=FAKE_EMAIL)["user_id"] == MASK


def test_ids_and_timestamps_are_not_mistaken_for_phone_numbers() -> None:
    out = masked(timestamp="2026-11-27T05:48:35.599Z", request_id=UUID, path=f"/v1/runs/{UUID}")

    assert out["timestamp"] == "2026-11-27T05:48:35.599Z"
    assert out["request_id"] == UUID
    assert out["path"] == f"/v1/runs/{UUID}"


def test_nested_structures_under_safe_keys_are_masked() -> None:
    assert masked(run_id={"holder": "Test Person"})["run_id"] == MASK


def test_mask_fields_applies_the_same_rule_outside_logs() -> None:
    run = uuid.UUID(UUID)

    assert mask_fields({"run_id": run, "holder": "Test Person", "action": "user.invite"}) == {
        "run_id": UUID,  # UUIDs are kept, as strings
        "holder": MASK,
        "action": "user.invite",
    }


def test_lists_of_ids_are_kept_and_scanned() -> None:
    assert masked(run_ids=[UUID, FAKE_EMAIL])["run_ids"] == [UUID, MASK]
