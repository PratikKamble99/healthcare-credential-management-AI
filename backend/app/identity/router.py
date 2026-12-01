"""GET /v1/me."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import text

from app.authz.domain import Action
from app.authz.router import RequireAction
from app.core.db import Database
from app.identity.domain import Principal, Role

router = APIRouter(prefix="/v1")

ProfileReader = Annotated[Principal, Depends(RequireAction(Action.PROFILE_READ))]


class Me(BaseModel):
    user_id: uuid.UUID
    org_id: uuid.UUID
    role: Role
    status: str
    employee_id: uuid.UUID | None
    display_name: str
    feature_flags: list[str]


_ME = text("SELECT display_name FROM users WHERE id = :user_id")
# A flag applies when enabled and either unrestricted, or listing the caller's role or ID.
_FLAGS = text(
    "SELECT key FROM feature_flags WHERE enabled AND ("
    " (cardinality(roles) = 0 AND cardinality(user_ids) = 0)"
    " OR :role = ANY(roles) OR :user_id = ANY(user_ids)) ORDER BY key"
)


@router.get("/me")
async def me(principal: ProfileReader, request: Request) -> Me:
    """The signed-in user's account, as the app sees it."""
    db: Database = request.app.state.db
    params = {"user_id": principal.user_id, "role": principal.role}
    async with db.unit_of_work(principal.rls()) as session:
        display_name = (await session.execute(_ME, params)).scalar_one()
        flags = list((await session.execute(_FLAGS, params)).scalars())
    return Me(
        user_id=principal.user_id,
        org_id=principal.org_id,
        role=principal.role,
        status=principal.status,
        employee_id=principal.employee_id,
        display_name=display_name,
        feature_flags=flags,
    )
