"""Request and response models for user administration (API_SPEC.md §9)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.identity.domain import Role

UserStatus = Literal["invited", "active", "expired", "deactivated"]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
# Shape check only (no new dependency); the identity provider verifies the address.
Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InviteRequest(_Request):
    email: Email
    display_name: DisplayName
    role: Role
    employee_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _nurse_needs_employee(self) -> Self:
        if (self.role == "nurse") != (self.employee_id is not None):
            raise ValueError("employee_id is required for nurses and only allowed for nurses")
        return self


class UpdateRequest(_Request):
    role: Role | None = None
    display_name: DisplayName | None = None
    employee_id: uuid.UUID | None = None
    version: int


class DeactivateRequest(_Request):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class User(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: Role
    status: UserStatus
    employee_id: uuid.UUID | None
    last_login_at: datetime | None
    version: int


class UserPage(BaseModel):
    items: list[User]
    next_cursor: str | None


class HistoryItem(BaseModel):
    action: str
    old_value: str | None
    new_value: str | None
    actor_id: uuid.UUID | None
    at: datetime


class UserDetail(BaseModel):
    user: User
    history: list[HistoryItem]


class InviteResponse(BaseModel):
    id: uuid.UUID
    status: Literal["invited"]
    invite_expires_at: datetime


class StatusResponse(BaseModel):
    status: UserStatus


class ResendResponse(BaseModel):
    invite_expires_at: datetime
