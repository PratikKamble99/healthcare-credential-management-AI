"""Approval rules (T5.2, API_SPEC.md §5 "Actions by kind")."""

import pytest

from app.approvals.domain import (
    COMMENT_REQUIRED,
    DECIDE_ACTION,
    KIND_ACTIONS,
    check_allowed_actions,
    check_decision,
    new_status,
)
from app.core.errors import AppError


def test_every_comment_rule_names_a_real_action() -> None:
    assert all(action in KIND_ACTIONS[kind] for kind, action in COMMENT_REQUIRED)


def test_chat_confirmations_are_not_decided_through_the_approvals_api() -> None:
    assert set(DECIDE_ACTION) == set(KIND_ACTIONS) - {"chat_confirmation"}


@pytest.mark.parametrize(
    ("kind", "actions"),
    [("low_confidence", []), ("low_confidence", ["sign"]), ("unknown", ["approve"])],
)
def test_creators_offer_only_the_kinds_actions(kind: str, actions: list[str]) -> None:
    with pytest.raises(ValueError, match="allowed actions"):
        check_allowed_actions(kind, actions)


def test_a_subset_of_actions_is_fine() -> None:
    check_allowed_actions("failed_verification", ["confirm_fail"])


@pytest.mark.parametrize(
    ("kind", "action", "comment", "edits", "code"),
    [("low_confidence", "sign", None, None, "action_not_allowed"),
     ("low_confidence", "reject", None, None, "comment_required"),
     ("failed_verification", "request_reupload", " ", None, "comment_required"),
     ("low_confidence", "edit", None, {}, "validation_failed"),
     ("low_confidence", "edit", None, {"email": "x"}, "validation_failed"),
     ("low_confidence", "approve", None, {"holder_name": "x"}, "validation_failed")],
)  # fmt: skip
def test_refused_decisions(
    kind: str, action: str, comment: str | None, edits: dict[str, str | None] | None, code: str
) -> None:
    with pytest.raises(AppError) as raised:
        check_decision(kind, sorted(KIND_ACTIONS[kind]), action, comment, edits)

    assert raised.value.code == code


@pytest.mark.parametrize(
    ("kind", "action", "comment", "edits"),
    [("low_confidence", "approve", None, None),
     ("low_confidence", "edit", None, {"expiry_date": "2030-01-01", "holder_name": None}),
     ("failed_verification", "confirm_fail", None, None),
     ("failed_verification", "override_pass", "Registry lag", None),
     ("report_signoff", "sign", None, None)],
)  # fmt: skip
def test_accepted_decisions(
    kind: str, action: str, comment: str | None, edits: dict[str, str | None] | None
) -> None:
    check_decision(kind, sorted(KIND_ACTIONS[kind]), action, comment, edits)


@pytest.mark.parametrize(
    ("action", "status"),
    [("reject", "rejected"), ("edit", "edited"), ("approve", "approved"),
     ("override_pass", "approved"), ("request_reupload", "approved"), ("sign", "approved")],
)  # fmt: skip
def test_new_status(action: str, status: str) -> None:
    assert new_status(action) == status
