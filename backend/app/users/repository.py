"""SQL for user administration. Runs in the caller's RLS-scoped session; never commits."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = "id, email, display_name, role, status, employee_id, last_login_at, version"

_GET = text(f"SELECT {_COLUMNS}, idp_subject FROM users WHERE id = :id FOR UPDATE")  # noqa: S608
_LIST = text(
    f"SELECT {_COLUMNS}, created_at FROM users"  # noqa: S608  # constant column list
    " WHERE (CAST(:role AS text) IS NULL OR role = :role)"
    " AND (CAST(:status AS text) IS NULL OR status = :status)"
    " AND (CAST(:q AS text) IS NULL OR email ILIKE :q ESCAPE '\\' OR display_name ILIKE :q"
    " ESCAPE '\\')"
    " AND (CAST(:after_at AS timestamptz) IS NULL OR (created_at, id) > (:after_at, :after_id))"
    " ORDER BY created_at, id LIMIT :limit"
)
# Locked in ID order so concurrent transactions never deadlock on each other.
_ACTIVE_ADMINS = text(
    "SELECT id FROM users WHERE role = 'admin' AND status = 'active' ORDER BY id FOR UPDATE"
)
_INSERT = text(
    "INSERT INTO users (id, org_id, email, display_name, role, status, employee_id, invited_by,"
    " invited_at, invite_expires_at) VALUES (:id, :org_id, :email, :display_name, :role,"
    " 'invited', :employee_id, :invited_by, now(), now() + make_interval(days => :days))"
    " RETURNING invite_expires_at"
)
_HISTORY = text(
    "SELECT action, detail, user_id, at FROM audit_log"
    " WHERE resource = 'user' AND resource_id = :id ORDER BY at, id"
)


async def get_for_update(session: AsyncSession, user_id: uuid.UUID) -> Row[Any] | None:
    """The user row, locked for the rest of the transaction; None if missing or not visible."""
    return (await session.execute(_GET, {"id": user_id})).one_or_none()


async def list_page(
    session: AsyncSession,
    *,
    role: str | None,
    status: str | None,
    q: str | None,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[Row[Any]]:
    pattern = None
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
    params = {
        "role": role, "status": status, "q": pattern, "limit": limit,
        "after_at": after[0] if after else None, "after_id": after[1] if after else None,
    }  # fmt: skip
    return list((await session.execute(_LIST, params)).all())


async def lock_active_admins(session: AsyncSession) -> list[uuid.UUID]:
    """Lock the org's active Admins so concurrent changes count them one at a time."""
    return list((await session.execute(_ACTIVE_ADMINS)).scalars())


async def insert(session: AsyncSession, values: dict[str, Any], expiry_days: int) -> datetime:
    expires: datetime = (
        await session.execute(_INSERT, {**values, "days": expiry_days})
    ).scalar_one()
    return expires


async def update(
    session: AsyncSession, user_id: uuid.UUID, changes: dict[str, Any], *, sql_values: str = ""
) -> Row[Any]:
    """Apply `changes` (column -> value) plus raw `sql_values` (constant SQL assignments),
    bump the version, and return the updated row."""
    assignments = [f"{column} = :{column}" for column in changes]  # columns: service constants
    if sql_values:
        assignments.append(sql_values)
    statement = text(
        f"UPDATE users SET {', '.join(assignments)}, version = version + 1, updated_at = now()"  # noqa: S608
        f" WHERE id = :user_id RETURNING {_COLUMNS}, invite_expires_at"
    )
    return (await session.execute(statement, {**changes, "user_id": user_id})).one()


async def history(session: AsyncSession, user_id: uuid.UUID) -> list[Row[Any]]:
    return list((await session.execute(_HISTORY, {"id": str(user_id)})).all())
