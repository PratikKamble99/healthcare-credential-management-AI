"""User administration (AUTH.md §1.3-1.4): the only code path that sets a role or status.

Every change runs in one transaction with its audit rows. Rules:
- Admins cannot change their own role or status (authz `org_not_self`: 422).
- The org's last active Admin cannot be demoted or deactivated. The org's active Admin
  rows are locked (in ID order, before the target row), so two Admins cannot demote each
  other at the same time and the locks never deadlock.
- Granting the Admin role notifies the other Admins (outbox).
- Audit detail holds roles, statuses and employee IDs only; never names, emails or the
  deactivation reason.
"""

import base64
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Row
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import record
from app.authz.domain import Action, Resource
from app.authz.service import authorize
from app.core import outbox
from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.core.idempotency import IdempotentRequest, Stored
from app.identity.domain import Principal
from app.users import repository
from app.users.schemas import (
    DeactivateRequest,
    HistoryItem,
    InviteRequest,
    UpdateRequest,
    User,
    UserDetail,
    UserPage,
)

ADMIN_GRANTED = "notifications.admin_granted"
_CONSTRAINT_ERRORS = {
    "uq_users_org_email": ErrorCode.DUPLICATE,
    "uq_users_employee_id": ErrorCode.EMPLOYEE_ALREADY_LINKED,
    "ck_users_nurse_has_employee": ErrorCode.VALIDATION_FAILED,
}


def _user(row: Row[Any]) -> User:
    return User.model_validate(row, from_attributes=True)


def _target(principal: Principal, row: Row[Any]) -> Resource:
    return Resource("user", principal.org_id, id=row.id, user_id=row.id)


async def _load(session: AsyncSession, user_id: uuid.UUID) -> Row[Any]:
    row = await repository.get_for_update(session, user_id)
    if row is None:  # missing, or in another org (RLS)
        raise AppError(ErrorCode.NOT_FOUND)
    return row


async def _keep_an_admin(session: AsyncSession, leaving: uuid.UUID) -> None:
    if not [admin for admin in await repository.lock_active_admins(session) if admin != leaving]:
        raise AppError(ErrorCode.LAST_ADMIN)


def _constraint_error(exc: IntegrityError) -> AppError:
    name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    code = _CONSTRAINT_ERRORS.get(name or "")
    if code is None:
        raise exc
    return AppError(code)


# --- Reads -----------------------------------------------------------------------------


def _encode_cursor(at: datetime, user_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{user_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        at, user_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(at), uuid.UUID(user_id)
    except ValueError:
        raise AppError(ErrorCode.VALIDATION_FAILED, "The cursor is not valid.") from None


async def list_users(
    db: Database,
    principal: Principal,
    *,
    role: str | None,
    status: str | None,
    q: str | None,
    limit: int,
    cursor: str | None,
) -> UserPage:
    after = _decode_cursor(cursor) if cursor else None
    async with db.unit_of_work(principal.rls()) as session:
        rows = await repository.list_page(
            session, role=role, status=status, q=q, after=after, limit=limit + 1
        )
    page, more = ro
    ws[:limit], len(rows) > limit
    next_cursor = _encode_cursor(page[-1].created_at, page[-1].id) if more else None
    return UserPage(items=[_user(row) for row in page], next_cursor=next_cursor)


_HISTORY_FIELDS = ("role", "employee_id", "status")


def _history_item(row: Row[Any]) -> HistoryItem:
    detail: dict[str, Any] = row.detail or {}
    field = next((f for f in _HISTORY_FIELDS if f"old_{f}" in detail or f"new_{f}" in detail), "")
    old, new = detail.get(f"old_{field}"), detail.get(f"new_{field}")
    return HistoryItem(
        action=row.action,
        old_value=None if old is None else str(old),
        new_value=None if new is None else str(new),
        actor_id=row.user_id,
        at=row.at,
    )


async def get_user(db: Database, principal: Principal, user_id: uuid.UUID) -> UserDetail:
    async with db.unit_of_work(principal.rls()) as session:
        row = await _load(session, user_id)
        await authorize(db, principal, Action.USER_READ, _target(principal, row))
        history = await repository.history(session, user_id)
    return UserDetail(user=_user(row), history=[_history_item(h) for h in history])


# --- Changes ---------------------------------------------------------------------------


async def invite(
    db: Database, principal: Principal, request: InviteRequest, idem: IdempotentRequest,
    *, expiry_days: int,
) -> Stored:  # fmt: skip
    async with db.unit_of_work(principal.rls()) as session:
        if (saved := await idem.replay(session, principal)) is not None:
            return saved
        await authorize(db, principal, Action.USER_INVITE, Resource("user", principal.org_id))
        user_id = uuid.uuid4()
        values = {
            "id": user_id, "org_id": principal.org_id, "email": request.email,
            "display_name": request.display_name, "role": request.role,
            "employee_id": request.employee_id, "invited_by": principal.user_id,
        }  # fmt: skip
        try:
            async with session.begin_nested():
                expires = await repository.insert(session, values, expiry_days)
        except IntegrityError as exc:
            raise _constraint_error(exc) from None
        await record(
            session, principal, "user.invite", "user", user_id,
            {"new_role": request.role, "new_status": "invited",
             "new_employee_id": request.employee_id},
        )  # fmt: skip
        if request.role == "admin":
            await _notify_admin_granted(session, principal, user_id)
        body = {"id": user_id, "status": "invited", "invite_expires_at": expires}
        return await idem.store(session, principal, 201, body)


async def update_user(
    db: Database, principal: Principal, user_id: uuid.UUID, request: UpdateRequest
) -> User:
    sent = request.model_fields_set - {"version"}
    async with db.unit_of_work(principal.rls()) as session:
        if "role" in sent:  # lock order: Admins first, then the target (no deadlocks)
            await repository.lock_active_admins(session)
        row = await _load(session, user_id)
        target = _target(principal, row)
        if row.version != request.version:
            raise AppError(ErrorCode.VERSION_CONFLICT)

        changes: dict[str, Any] = {}
        role_changes = "role" in sent and request.role != row.role
        new_role = request.role if role_changes and request.role else row.role
        employee = request.employee_id if "employee_id" in sent else row.employee_id
        if new_role != "nurse":
            employee = None  # only nurses are linked to an employee
        if role_changes:
            await authorize(db, principal, Action.USER_CHANGE_ROLE, target)
            if row.role == "admin" and row.status == "active":
                await _keep_an_admin(session, row.id)
            changes["role"] = new_role
        if employee != row.employee_id:
            await authorize(db, principal, Action.USER_LINK_EMPLOYEE, target)
            changes["employee_id"] = employee
        if "display_name" in sent and request.display_name != row.display_name:
            await authorize(db, principal, Action.USER_UPDATE, target)
            changes["display_name"] = request.display_name
        if not changes:
            return _user(row)

        try:
            async with session.begin_nested():
                updated = await repository.update(session, row.id, changes)
        except IntegrityError as exc:
            raise _constraint_error(exc) from None

        if "role" in changes:
            await record(session, principal, "user.change_role", "user", row.id,
                         {"old_role": row.role, "new_role": new_role})  # fmt: skip
            if new_role == "admin":
                await _notify_admin_granted(session, principal, row.id)
        if "employee_id" in changes:
            link = {"old_employee_id": row.employee_id, "new_employee_id": employee}
            await record(session, principal, "user.link_employee", "user", row.id, link)
        if "display_name" in changes:
            await record(session, principal, "user.update", "user", row.id)
    return _user(updated)


async def deactivate(
    db: Database, principal: Principal, user_id: uuid.UUID, request: DeactivateRequest,
    idem: IdempotentRequest,
) -> Stored:  # fmt: skip
    async with db.unit_of_work(principal.rls()) as session:
        if (saved := await idem.replay(session, principal)) is not None:
            return saved
        await repository.lock_active_admins(session)  # lock order: Admins, then the target
        row = await _load(session, user_id)
        await authorize(db, principal, Action.USER_DEACTIVATE, _target(principal, row))
        if row.status == "deactivated":
            raise AppError(ErrorCode.WRONG_STATUS)
        if row.role == "admin" and row.status == "active":
            await _keep_an_admin(session, row.id)
        await repository.update(
            session, row.id,
            {"status": "deactivated", "deactivated_by": principal.user_id,
             "deactivation_reason": request.reason},
            sql_values="deactivated_at = now()",
        )  # fmt: skip
        await record(session, principal, "user.deactivate", "user", row.id,
                     {"old_status": row.status, "new_status": "deactivated"})  # fmt: skip
        return await idem.store(session, principal, 200, {"status": "deactivated"})


async def reactivate(
    db: Database, principal: Principal, user_id: uuid.UUID, idem: IdempotentRequest,
    *, expiry_days: int,
) -> Stored:  # fmt: skip
    async with db.unit_of_work(principal.rls()) as session:
        if (saved := await idem.replay(session, principal)) is not None:
            return saved
        row = await _load(session, user_id)
        await authorize(db, principal, Action.USER_REACTIVATE, _target(principal, row))
        if row.status != "deactivated":
            raise AppError(ErrorCode.WRONG_STATUS)
        # Someone who never signed in goes back to a fresh invitation.
        status = "active" if row.idp_subject else "invited"
        cleared = {"status": status, "deactivated_by": None, "deactivation_reason": None}
        expiry = "" if row.idp_subject else _new_expiry(expiry_days)
        await repository.update(
            session, row.id, cleared,
            sql_values="deactivated_at = NULL" + (f", {expiry}" if expiry else ""),
        )  # fmt: skip
        await record(session, principal, "user.reactivate", "user", row.id,
                     {"old_status": "deactivated", "new_status": status})  # fmt: skip
        if row.role == "admin" and status == "active":
            await _notify_admin_granted(session, principal, row.id)
        return await idem.store(session, principal, 200, {"status": status})


async def resend_invite(
    db: Database, principal: Principal, user_id: uuid.UUID, *, expiry_days: int
) -> datetime:
    async with db.unit_of_work(principal.rls()) as session:
        row = await _load(session, user_id)
        await authorize(db, principal, Action.USER_RESEND_INVITE, _target(principal, row))
        if row.status not in ("invited", "expired"):
            raise AppError(ErrorCode.WRONG_STATUS)
        updated = await repository.update(
            session, row.id, {"status": "invited"}, sql_values=_new_expiry(expiry_days)
        )
        await record(session, principal, "user.resend_invite", "user", row.id,
                     {"old_status": row.status, "new_status": "invited"})  # fmt: skip
    expires: datetime = updated.invite_expires_at
    return expires


def _new_expiry(days: int) -> str:
    # `days` is a validated positive int from settings, never request input.
    return f"invite_expires_at = now() + make_interval(days => {int(days)})"


async def _notify_admin_granted(
    session: AsyncSession, principal: Principal, user_id: uuid.UUID
) -> None:
    await outbox.add(
        session, principal.org_id, ADMIN_GRANTED,
        {"user_id": user_id, "granted_by_id": principal.user_id},
    )  # fmt: skip
