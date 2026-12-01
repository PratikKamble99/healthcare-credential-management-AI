"""Enforce the policy in services and tools (AUTH.md §4 layers 2 and 3)."""

import uuid

import structlog

from app.audit.service import record
from app.authz.domain import Action, DenialReason, Resource, decide
from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.identity.domain import Principal

log = structlog.get_logger()

_ERRORS = {
    "role_not_allowed": ErrorCode.NOT_ALLOWED,  # 403
    "not_visible": ErrorCode.NOT_FOUND,  # 404: never reveal that the record exists
    "self_change": ErrorCode.SELF_CHANGE_NOT_ALLOWED,  # 422
}


async def authorize(db: Database, principal: Principal, action: Action, resource: Resource) -> None:
    """Raise AppError unless `principal` may perform `action` on `resource`.

    Call it with the loaded record, even when the route already checked the role:
    services are also reached from tools and jobs.
    """
    denial = decide(principal, action, resource).denial
    if denial is not None:
        raise await denied(db, principal, action, resource.kind, resource.id, denial)


async def denied(
    db: Database,
    principal: Principal,
    action: Action,
    resource_kind: str,
    resource_id: uuid.UUID | None,
    reason: DenialReason,
) -> AppError:
    """Audit the denial (AUTH.md §5.6) and build the error to raise.

    The audit row is written in its own transaction: the caller's transaction rolls back
    when the error is raised and would take the row with it. If that write fails the
    request is still denied (fail closed); `record()` has already logged it as CRITICAL.
    """
    log.warning(
        "authz.denied", action=action.value, resource_type=resource_kind, reason_code=reason
    )
    detail = {"action": action.value, "reason_code": reason}
    try:
        async with db.unit_of_work(principal.rls()) as session:
            await record(session, principal, "authz.denied", resource_kind, resource_id, detail)
    except Exception:  # documented safe default: deny regardless
        log.critical("authz.denial_audit_failed", action=action.value)
    return AppError(_ERRORS[reason])
