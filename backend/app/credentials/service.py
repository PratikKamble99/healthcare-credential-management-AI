"""Credentials read side (API_SPEC.md §3): a nurse's own list, and the list shown on an
employee's record. Credentials are written by the verification pipeline (M4)."""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.authz.domain import Action, Resource
from app.authz.service import authorize
from app.core.db import Database
from app.identity.domain import Principal

CredentialStatus = Literal["pending", "verified", "failed", "needs_review", "expired", "rejected"]


class CredentialItem(BaseModel):
    credential_id: uuid.UUID
    credential_type: str
    issuing_state: str | None
    expiry_date: date | None
    status: CredentialStatus
    days_to_expiry: int | None  # from today in the org's time zone; negative once expired


class MyCredentials(BaseModel):
    items: list[CredentialItem]


# Soonest expiry first, no expiry date last. RLS limits the rows to what the caller may see.
_FOR_EMPLOYEE = text(
    "SELECT c.id AS credential_id, c.credential_type, c.issuing_state, c.expiry_date,"
    " c.status, c.expiry_date - (now() AT TIME ZONE o.timezone)::date AS days_to_expiry"
    " FROM credentials c JOIN organizations o ON o.id = c.org_id"
    " WHERE c.employee_id = :employee_id"
    " ORDER BY c.expiry_date NULLS LAST, c.credential_type, c.id"
)


async def for_employee(session: AsyncSession, employee_id: uuid.UUID) -> list[CredentialItem]:
    rows = await session.execute(_FOR_EMPLOYEE, {"employee_id": employee_id})
    return [CredentialItem.model_validate(row._mapping) for row in rows]


def held_types(items: list[CredentialItem]) -> list[str]:
    """Credential types that count as held: verified and not past their expiry date."""
    return [
        item.credential_type
        for item in items
        if item.status == "verified" and (item.days_to_expiry is None or item.days_to_expiry >= 0)
    ]


async def my_credentials(db: Database, principal: Principal) -> MyCredentials:
    """The calling nurse's own credentials, whatever their status."""
    async with db.unit_of_work(principal.rls()) as session:
        own = Resource("credential", principal.org_id, employee_id=principal.employee_id)
        await authorize(db, principal, Action.CREDENTIAL_READ_OWN, own)
        employee_id = principal.employee_id  # set: authorize refuses a nurse without one
        items = await for_employee(session, employee_id) if employee_id else []
    return MyCredentials(items=items)
