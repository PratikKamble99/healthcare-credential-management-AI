"""Approval rules (API_SPEC.md §5 "Actions by kind"). Pure code: no I/O."""

from dataclasses import fields
from typing import Literal

from app.authz.domain import Action
from app.core.errors import AppError, ErrorCode
from app.verification.domain import Extracted

Kind = Literal["low_confidence", "failed_verification", "report_signoff", "chat_confirmation"]

KIND_ACTIONS: dict[str, frozenset[str]] = {
    "low_confidence": frozenset({"approve", "edit", "reject"}),
    "failed_verification": frozenset({"confirm_fail", "override_pass", "request_reupload"}),
    "report_signoff": frozenset({"sign", "reject"}),
    "chat_confirmation": frozenset({"confirm", "cancel", "edit"}),
}
COMMENT_REQUIRED = frozenset({
    ("low_confidence", "reject"), ("failed_verification", "override_pass"),
    ("failed_verification", "request_reupload"), ("report_signoff", "reject"),
})  # fmt: skip
# Kinds decided through the approvals API, with the action each needs. Chat confirmations
# are confirmed through the chat flow (T5.8), never here.
DECIDE_ACTION = {
    "low_confidence": Action.APPROVAL_DECIDE_LOW_CONFIDENCE,
    "failed_verification": Action.APPROVAL_DECIDE_FAILED_VERIFICATION,
    "report_signoff": Action.APPROVAL_DECIDE_REPORT_SIGNOFF,
}
EDITABLE_FIELDS = frozenset(f.name for f in fields(Extracted))


def check_allowed_actions(kind: str, allowed_actions: list[str]) -> None:
    """For creators (graphs): an approval may offer only its kind's actions."""
    if (
        kind not in KIND_ACTIONS
        or not allowed_actions
        or (not set(allowed_actions) <= KIND_ACTIONS[kind])
    ):
        raise ValueError("allowed actions must be a non-empty subset of the kind's actions")


def check_decision(
    kind: str, allowed_actions: list[str], action: str, comment: str | None,
    edits: dict[str, str | None] | None,
) -> None:  # fmt: skip
    """Refuse a decision the approval does not accept (422)."""
    if action not in allowed_actions:
        raise AppError(ErrorCode.ACTION_NOT_ALLOWED, "This review does not offer that action.")
    if (kind, action) in COMMENT_REQUIRED and not (comment and comment.strip()):
        raise AppError(ErrorCode.COMMENT_REQUIRED)
    if action == "edit":
        if not edits or not set(edits) <= EDITABLE_FIELDS:
            raise AppError(ErrorCode.VALIDATION_FAILED, "Edits must name extracted fields.")
    elif edits:
        raise AppError(ErrorCode.VALIDATION_FAILED, "Edits are only accepted with `edit`.")


def new_status(action: str) -> str:
    """The approval's status after `action`; the exact action is kept in `decision`."""
    return {"reject": "rejected", "edit": "edited"}.get(action, "approved")
