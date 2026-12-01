"""Append-only audit trail (SECURITY.md §Audit, DATABASE.md `audit_log`).

`record()` writes in the caller's transaction, so an action and its audit row commit or
roll back together. If the audit write fails, the action fails too: a sensitive action
must not complete without its audit record.
"""

import json
import uuid
from collections.abc import Mapping

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import mask_fields
from app.identity.domain import Principal

log = structlog.get_logger()

_INSERT = text(
    "INSERT INTO audit_log (org_id, user_id, actor_type, action, resource, resource_id,"
    " detail, request_id) VALUES (:org_id, :user_id, 'user', :action, :resource,"
    " :resource_id, CAST(:detail AS jsonb), :request_id)"
)


async def record(
    session: AsyncSession,
    principal: Principal,
    action: str,
    resource: str,
    resource_id: uuid.UUID | str | None = None,
    detail: Mapping[str, object] | None = None,
) -> None:
    """Write one audit row for `principal` in the session's transaction.

    `action` and `resource` are fixed names (e.g. "user.change_role", "user"). `detail`
    is masked like logs: only IDs, counts and allow-listed fields are kept as-is.

    Raises: whatever the database raises, after a CRITICAL log; never swallowed.
    """
    params = {
        "org_id": principal.org_id,
        "user_id": principal.user_id,
        "action": action,
        "resource": resource,
        "resource_id": str(resource_id) if resource_id is not None else None,
        "detail": json.dumps(mask_fields(detail or {})),
        "request_id": structlog.contextvars.get_contextvars().get("request_id"),
    }
    try:
        await session.execute(_INSERT, params)
    except Exception:
        log.critical("audit.write_failed", action=action, resource_type=resource)
        raise
