"""Approvals API (API_SPEC.md §5). Rules live in the service."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.approvals import service
from app.approvals.schemas import (
    ApprovalDetail,
    ApprovalPage,
    ApprovalStatus,
    DecisionRequest,
    DecisionResponse,
    ReviewKind,
)
from app.authz.domain import Action
from app.authz.router import RequireAction
from app.core.crypto import FieldCipher
from app.core.db import Database
from app.core.idempotency import IdempotentRequest
from app.identity.domain import Principal

router = APIRouter(prefix="/v1/approvals", tags=["approvals"])

# Decisions also need the approval kind's own action; the service checks it.
Reviewer = Annotated[Principal, Depends(RequireAction(Action.APPROVAL_READ))]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _cipher(request: Request) -> FieldCipher:
    cipher: FieldCipher = request.app.state.cipher
    return cipher


@router.get("")
async def list_approvals(
    principal: Reviewer,
    request: Request,
    status: ApprovalStatus = "pending",
    kind: ReviewKind | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> ApprovalPage:
    """Review items for the caller's role, oldest first."""
    return await service.list_approvals(
        _db(request), principal, status=status, kind=kind, limit=limit, cursor=cursor
    )


@router.get("/{approval_id}")
async def get_approval(
    principal: Reviewer, request: Request, approval_id: uuid.UUID
) -> ApprovalDetail:
    """One review item with what the reviewer needs to decide."""
    return await service.get_approval(_db(request), principal, approval_id)


@router.post("/{approval_id}/decision", response_model=DecisionResponse)
async def decide(
    principal: Reviewer,
    request: Request,
    approval_id: uuid.UUID,
    body: DecisionRequest,
    key: IdempotencyKey,
) -> JSONResponse:
    """Decide a pending review item (the first decision wins)."""
    idem = IdempotentRequest(key, f"{request.method} {request.url.path}", body.model_dump())
    status, saved = await service.decide(
        _db(request), principal, approval_id, body, idem, _cipher(request)
    )
    return JSONResponse(saved, status_code=status)
