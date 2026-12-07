"""Approvals: human-review items paused graphs wait on (PRD F4, API_SPEC.md §5).

Graphs create them with `create_approval()` (an upsert, so a re-run node creates one).
HR and Compliance Officers list, read and decide the items for their role; RLS hides the
rest (404). The first decision wins: the update only matches a row that is still
`pending` and not expired, so a concurrent second decision gets 409. Edited values can be
PHI, so they are stored encrypted, never in plain text.

Resuming the paused graph after a decision is the graph side's job (T5.3).
"""

import base64
import json
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvals.domain import DECIDE_ACTION, check_allowed_actions, check_decision, new_status
from app.approvals.schemas import (
    ApprovalDetail,
    ApprovalListItem,
    ApprovalPage,
    CheckItem,
    DecisionRequest,
    Subject,
)
from app.audit.service import record
from app.authz.domain import Action, Resource
from app.authz.service import authorize
from app.core.crypto import FieldCipher
from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.core.idempotency import IdempotentRequest, Stored
from app.core.paging import decode_cursor, encode_cursor
from app.identity.domain import Principal

_CREATE = text(
    "INSERT INTO approvals (id, org_id, thread_id, kind, step, required_role,"
    " requested_for_user_id, run_id, payload, allowed_actions, expires_at)"
    " VALUES (:id, :org_id, :thread_id, :kind, :step, :required_role, :requested_for_user_id,"
    " :run_id, CAST(:payload AS jsonb), :allowed_actions, :expires_at)"
    " ON CONFLICT (thread_id, kind, step) DO NOTHING"
)
_EXISTING = text(
    "SELECT id FROM approvals WHERE thread_id = :thread_id AND kind = :kind AND step = :step"
)
# RLS limits rows to the caller's org and role; chat confirmations belong to the chat flow.
_LIST = text(
    "SELECT a.id, a.kind, a.run_id, a.created_at, a.expires_at,"
    " e.first_name || ' ' || e.last_name AS employee_name"
    " FROM approvals a"
    " LEFT JOIN verification_runs r ON r.org_id = a.org_id AND r.id = a.run_id"
    " LEFT JOIN documents d ON d.org_id = r.org_id AND d.id = r.document_id"
    " LEFT JOIN employees e ON e.org_id = d.org_id AND e.id = d.employee_id"
    " WHERE a.kind <> 'chat_confirmation' AND a.status = :status"
    " AND (CAST(:kind AS text) IS NULL OR a.kind = :kind)"
    " AND (CAST(:after_at AS timestamptz) IS NULL OR (a.created_at, a.id) > (:after_at, :after_id))"
    " ORDER BY a.created_at, a.id LIMIT :limit"
)
_COLUMNS = (
    "id, org_id, kind, required_role, run_id, payload, allowed_actions, status, expires_at,"
    " expires_at IS NOT NULL AND expires_at <= now() AS expired"
)
_GET = text(f"SELECT {_COLUMNS} FROM approvals WHERE id = :id")  # noqa: S608  # constants
_RUN = text("SELECT document_id, status FROM verification_runs WHERE id = :id")
_CHECKS = text(
    "SELECT check_name, source, result, detail FROM verification_checks"
    " WHERE run_id = :run_id ORDER BY created_at, check_name"
)
_DECIDE = text(
    "UPDATE approvals SET status = :status, decided_by = :user_id, decided_at = now(),"
    " decision = CAST(:decision AS jsonb), comment = :comment"
    " WHERE id = :id AND status = 'pending' AND (expires_at IS NULL OR expires_at > now())"
)
_PAYLOAD_FIELDS = ("extraction", "field_confidence", "low_fields", "ocr_boxes", "registry_result")


async def create_approval(
    session: AsyncSession, *, org_id: uuid.UUID, thread_id: str, kind: str, step: str,
    required_role: str, allowed_actions: list[str], payload: dict[str, Any] | None = None,
    run_id: uuid.UUID | None = None, requested_for_user_id: uuid.UUID | None = None,
    expires_at: datetime | None = None,
) -> uuid.UUID:  # fmt: skip
    """Create the approval for (thread, kind, step), or return the one that exists. Runs in
    the caller's transaction (the graph's `system` unit of work)."""
    check_allowed_actions(kind, allowed_actions)
    key = {"thread_id": thread_id, "kind": kind, "step": step}
    await session.execute(_CREATE, {
        **key, "id": uuid.uuid4(), "org_id": org_id, "required_role": required_role,
        "requested_for_user_id": requested_for_user_id, "run_id": run_id,
        "payload": json.dumps(payload or {}, default=str), "allowed_actions": allowed_actions,
        "expires_at": expires_at,
    })  # fmt: skip
    approval_id: uuid.UUID = (await session.execute(_EXISTING, key)).scalar_one()
    return approval_id


def _resource(row: Row[Any]) -> Resource:
    return Resource("approval", row.org_id, id=row.id, required_role=row.required_role)


async def list_approvals(
    db: Database, principal: Principal, *, status: str, kind: str | None, limit: int,
    cursor: str | None,
) -> ApprovalPage:  # fmt: skip
    after_at, after_id = decode_cursor(cursor) if cursor else (None, None)
    async with db.unit_of_work(principal.rls()) as session:
        resource = Resource("approval", principal.org_id, required_role=principal.role)
        await authorize(db, principal, Action.APPROVAL_READ, resource)
        rows = (await session.execute(_LIST, {
            "status": status, "kind": kind, "after_at": after_at, "after_id": after_id,
            "limit": limit + 1,
        })).all()  # fmt: skip
    page, more = rows[:limit], len(rows) > limit
    items = [
        ApprovalListItem(
            id=row.id, kind=row.kind, created_at=row.created_at, expires_at=row.expires_at,
            subject=Subject(run_id=row.run_id, employee_name=row.employee_name),
        )
        for row in page
    ]  # fmt: skip
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if more else None
    return ApprovalPage(items=items, next_cursor=next_cursor)


async def get_approval(
    db: Database, principal: Principal, approval_id: uuid.UUID
) -> ApprovalDetail:
    async with db.unit_of_work(principal.rls()) as session:
        row = (await session.execute(_GET, {"id": approval_id})).one_or_none()
        if row is None or row.kind not in DECIDE_ACTION:  # hidden, or a chat confirmation
            raise AppError(ErrorCode.NOT_FOUND)
        await authorize(db, principal, Action.APPROVAL_READ, _resource(row))
        document_id, checks = None, None
        if row.run_id is not None:
            run = (await session.execute(_RUN, {"id": row.run_id})).one()
            found = (await session.execute(_CHECKS, {"run_id": row.run_id})).all()
            document_id, checks = run.document_id, [CheckItem(**c._mapping) for c in found]
    shown = {name: row.payload[name] for name in _PAYLOAD_FIELDS if name in row.payload}
    return ApprovalDetail(
        id=row.id, kind=row.kind, status=row.status, allowed_actions=row.allowed_actions,
        run_id=row.run_id, document_id=document_id, checks=checks, **shown,
    )  # fmt: skip


def _edits_context(org_id: uuid.UUID, approval_id: uuid.UUID) -> str:
    return f"approvals.edits:{org_id}:{approval_id}"


async def decide(
    db: Database, principal: Principal, approval_id: uuid.UUID, request: DecisionRequest,
    idem: IdempotentRequest, cipher: FieldCipher,
) -> Stored:  # fmt: skip
    async with db.unit_of_work(principal.rls()) as session:
        if (saved := await idem.replay(session, principal)) is not None:
            return saved
        row = (await session.execute(_GET, {"id": approval_id})).one_or_none()
        if row is None or row.kind not in DECIDE_ACTION:
            raise AppError(ErrorCode.NOT_FOUND)
        await authorize(db, principal, DECIDE_ACTION[row.kind], _resource(row))
        check_decision(row.kind, row.allowed_actions, request.action, request.comment,
                       request.edits)  # fmt: skip
        if row.status != "pending" or row.expired:
            raise AppError(ErrorCode.APPROVAL_ALREADY_DECIDED)

        decision: dict[str, Any] = {"action": request.action}
        if request.edits:
            sealed = cipher.encrypt(json.dumps(request.edits), _edits_context(row.org_id, row.id))
            decision |= {"edited_fields": sorted(request.edits),
                         "edits_enc": base64.b64encode(sealed).decode()}  # fmt: skip
        status = new_status(request.action)
        updated = await session.execute(_DECIDE, {
            "id": row.id, "status": status, "user_id": principal.user_id,
            "decision": json.dumps(decision), "comment": request.comment,
        })  # fmt: skip
        if updated.rowcount != 1:  # type: ignore[attr-defined]  # decided meanwhile: first wins
            raise AppError(ErrorCode.APPROVAL_ALREADY_DECIDED)
        await record(session, principal, "approval.decide", "approval", row.id, {
            "approval_kind": row.kind, "action": request.action,
            "field_count": len(request.edits or {}),
        })  # fmt: skip
        run_status = None
        if row.run_id is not None:
            run_status = (await session.execute(_RUN, {"id": row.run_id})).one().status
        body = {"approval_status": status, "subject_status": run_status}
        return await idem.store(session, principal, 200, body)


async def decided_edits(cipher: FieldCipher, org_id: uuid.UUID, approval_id: uuid.UUID,
                        decision: dict[str, Any]) -> dict[str, str | None]:  # fmt: skip
    """The edited values of a decision (for the graph that resumes)."""
    if "edits_enc" not in decision:
        return {}
    sealed = base64.b64decode(decision["edits_enc"])
    edits: dict[str, str | None] = json.loads(
        await cipher.decrypt(sealed, _edits_context(org_id, approval_id))
    )
    return edits
