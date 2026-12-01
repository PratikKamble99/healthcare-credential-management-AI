"""Route-level authorization (AUTH.md §4 layer 1): every route declares its action.

    Caller = Annotated[Principal, Depends(RequireAction(Action.EMPLOYEE_READ))]

    @router.get("/employees")
    async def list_employees(principal: Caller) -> ...:

The dependency authenticates, then checks the role may perform the action at all. The
service still calls `authorize()` with the loaded record.
"""

from fastapi import Request

from app.authz.domain import Action, role_may
from app.authz.service import denied
from app.core.db import Database
from app.identity.dependencies import CurrentPrincipal
from app.identity.domain import Principal


class RequireAction:
    """A FastAPI dependency carrying its action, so the permission-matrix test (T1.11)
    can read which action each route declares."""

    def __init__(self, action: Action) -> None:
        self.action = action

    async def __call__(self, principal: CurrentPrincipal, request: Request) -> Principal:
        if not role_may(principal.role, self.action):
            db: Database = request.app.state.db
            raise await denied(db, principal, self.action, "route", None, "role_not_allowed")
        return principal
