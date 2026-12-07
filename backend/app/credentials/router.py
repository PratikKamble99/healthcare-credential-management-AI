"""Credentials API (API_SPEC.md §3)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.authz.domain import Action
from app.authz.router import RequireAction
from app.credentials import service
from app.credentials.service import MyCredentials
from app.identity.domain import Principal

router = APIRouter(prefix="/v1/me", tags=["credentials"])

OwnReader = Annotated[Principal, Depends(RequireAction(Action.CREDENTIAL_READ_OWN))]


@router.get("/credentials")
async def my_credentials(principal: OwnReader, request: Request) -> MyCredentials:
    """The signed-in nurse's credentials, soonest expiry first."""
    return await service.my_credentials(request.app.state.db, principal)
