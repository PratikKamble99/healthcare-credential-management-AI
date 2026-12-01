"""Who is calling (AUTH.md §2). Built only by the identity service from a verified token
and the `users` row; never from request bodies, tool arguments or model output."""

import uuid
from dataclasses import dataclass
from typing import Literal

from app.core.db import RlsContext

Role = Literal["hr", "nurse", "compliance_officer", "admin"]


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    org_id: uuid.UUID
    role: Role
    employee_id: uuid.UUID | None  # nurses only
    request_id: str
    status: Literal["active"] = "active"  # anything else is refused before a Principal exists

    def rls(self) -> RlsContext:
        """The database context for this caller's transactions."""
        return RlsContext(
            org_id=self.org_id, role=self.role, user_id=self.user_id, employee_id=self.employee_id
        )
