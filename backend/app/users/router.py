"""User administration API (API_SPEC.md §9). Admin only; rules live in the service."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse

from app.authz.domain import Action
from app.authz.router import RequireAction
from app.core.db import Database
from app.core.idempotency import IdempotentRequest, Stored
from app.identity.domain import Principal, Role
from app.users import service
from app.users.schemas import (
    DeactivateRequest,
    InviteRequest,
    InviteResponse,
    ResendResponse,
    StatusResponse,
    UpdateRequest,
    User,
    UserDetail,
    UserPage,
    UserStatus,
)

router = APIRouter(prefix="/v1/admin/users", tags=["users"])

Reader = Annotated[Principal, Depends(RequireAction(Action.USER_READ))]
Inviter = Annotated[Principal, Depends(RequireAction(Action.USER_INVITE))]
Updater = Annotated[Principal, Depends(RequireAction(Action.USER_UPDATE))]
Deactivator = Annotated[Principal, Depends(RequireAction(Action.USER_DEACTIVATE))]
Reactivator = Annotated[Principal, Depends(RequireAction(Action.USER_REACTIVATE))]
Resender = Annotated[Principal, Depends(RequireAction(Action.USER_RESEND_INVITE))]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _idem(request: Request, key: str, body: Any) -> IdempotentRequest:
    return IdempotentRequest(key, f"{request.method} {request.url.path}", body)


def _respond(stored: Stored) -> JSONResponse:
    status, body = stored
    return JSONResponse(body, status_code=status)


@router.get("")
async def list_users(
    principal: Reader,
    request: Request,
    role: Role | None = None,
    status: UserStatus | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> UserPage:
    """Users in the caller's org, oldest first."""
    return await service.list_users(
        _db(request), principal, role=role, status=status, q=q, limit=limit, cursor=cursor
    )


@router.post("", status_code=201, response_model=InviteResponse)
async def invite(
    principal: Inviter, request: Request, body: InviteRequest, key: IdempotencyKey
) -> JSONResponse:
    """Add a user as `invited`; they become active on first sign-in."""
    settings = request.app.state.settings
    stored = await service.invite(
        _db(request), principal, body, _idem(request, key, body.model_dump(mode="json")),
        expiry_days=settings.invite_expiry_days,
    )  # fmt: skip
    return _respond(stored)


@router.get("/{user_id}")
async def get_user(principal: Reader, request: Request, user_id: uuid.UUID) -> UserDetail:
    """One user with their administration history."""
    return await service.get_user(_db(request), principal, user_id)


@router.patch("/{user_id}")
async def update_user(
    principal: Updater, request: Request, user_id: uuid.UUID, body: UpdateRequest
) -> User:
    """Change role, display name or employee link (send the current `version`)."""
    return await service.update_user(_db(request), principal, user_id, body)


@router.post("/{user_id}/deactivate", response_model=StatusResponse)
async def deactivate(
    principal: Deactivator,
    request: Request,
    user_id: uuid.UUID,
    body: DeactivateRequest,
    key: IdempotencyKey,
) -> JSONResponse:
    """Block the user from the next request on."""
    idem = _idem(request, key, body.model_dump(mode="json"))
    return _respond(await service.deactivate(_db(request), principal, user_id, body, idem))


@router.post("/{user_id}/reactivate", response_model=StatusResponse)
async def reactivate(
    principal: Reactivator, request: Request, user_id: uuid.UUID, key: IdempotencyKey
) -> JSONResponse:
    """Restore access (or a fresh invitation if they never signed in)."""
    settings = request.app.state.settings
    stored = await service.reactivate(
        _db(request), principal, user_id, _idem(request, key, None),
        expiry_days=settings.invite_expiry_days,
    )  # fmt: skip
    return _respond(stored)


@router.post("/{user_id}/resend-invite")
async def resend_invite(
    principal: Resender, request: Request, user_id: uuid.UUID
) -> ResendResponse:
    """Renew an invited or expired user's invitation."""
    settings = request.app.state.settings
    expires = await service.resend_invite(
        _db(request), principal, user_id, expiry_days=settings.invite_expiry_days
    )
    return ResendResponse(invite_expires_at=expires)
