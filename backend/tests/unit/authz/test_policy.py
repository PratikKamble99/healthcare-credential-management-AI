import re
import uuid
from types import SimpleNamespace
from typing import get_args

import pytest
from starlette.requests import Request

from app.authz.domain import POLICY, Action, Resource, Scope, decide, role_may
from app.authz.router import RequireAction
from app.core.config import REPO_ROOT
from app.core.errors import AppError, ErrorCode
from app.identity.domain import Principal, Role

ROLES: tuple[Role, ...] = get_args(Role)
ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
ME, SOMEONE_ELSE = uuid.uuid4(), uuid.uuid4()
MY_EMPLOYEE, OTHER_EMPLOYEE = uuid.uuid4(), uuid.uuid4()


def principal(role: Role, *, employee: uuid.UUID | None = None) -> Principal:
    return Principal(user_id=ME, org_id=ORG, role=role, employee_id=employee, request_id="r")


def own_resource(role: Role, org: uuid.UUID = ORG) -> Resource:
    """A record that matches the caller on every field a scope can check."""
    return Resource(
        kind="test", org_id=org, employee_id=MY_EMPLOYEE, user_id=SOMEONE_ELSE,
        audience=frozenset({role}), required_role=role,
    )  # fmt: skip


def caller(role: Role) -> Principal:
    return principal(role, employee=MY_EMPLOYEE if role == "nurse" else None)


def test_every_action_has_a_policy() -> None:
    assert set(POLICY) == set(Action)
    assert all(POLICY[action] for action in Action)


@pytest.mark.parametrize("action", list(Action))
@pytest.mark.parametrize("role", ROLES)
def test_another_orgs_record_is_never_visible(action: Action, role: Role) -> None:
    decision = decide(caller(role), action, own_resource(role, org=OTHER_ORG))

    assert decision.denial in ("not_visible", "role_not_allowed")


@pytest.mark.parametrize("action", list(Action))
@pytest.mark.parametrize("role", ROLES)
def test_role_not_in_policy_is_refused_with_403_reason(action: Action, role: Role) -> None:
    decision = decide(caller(role), action, own_resource(role))

    if role in POLICY[action]:
        assert decision.denial != "role_not_allowed"
    else:
        assert decision.denial == "role_not_allowed"
        assert not role_may(role, action)


ADMIN_FORBIDDEN_PREFIXES = (
    "employee.read", "employee.create", "employee.update", "document.", "verification.",
    "approval.", "report.", "policy.", "chat.", "orgdata.", "compliance.", "dashboard.",
    "insights.",
)  # fmt: skip


@pytest.mark.parametrize("action", [a for a in Action if a.startswith(ADMIN_FORBIDDEN_PREFIXES)])
def test_admin_reaches_no_credential_or_clinical_data(action: Action) -> None:
    assert not role_may("admin", action)


def test_nurse_sees_only_records_of_their_own_employee() -> None:
    nurse = caller("nurse")
    own = Resource(kind="document", org_id=ORG, employee_id=MY_EMPLOYEE)
    other = Resource(kind="document", org_id=ORG, employee_id=OTHER_EMPLOYEE)

    assert decide(nurse, Action.DOCUMENT_PREVIEW, own).allowed
    assert decide(nurse, Action.DOCUMENT_PREVIEW, other).denial == "not_visible"


def test_nurse_without_employee_link_sees_nothing() -> None:
    unlinked = principal("nurse", employee=None)
    record = Resource(kind="document", org_id=ORG, employee_id=None)

    assert decide(unlinked, Action.DOCUMENT_PREVIEW, record).denial == "not_visible"


def test_admin_cannot_change_their_own_account() -> None:
    admin = caller("admin")

    assert decide(admin, Action.USER_DEACTIVATE, Resource("user", ORG, user_id=ME)).denial == (
        "self_change"
    )
    assert decide(
        admin, Action.USER_DEACTIVATE, Resource("user", ORG, user_id=SOMEONE_ELSE)
    ).allowed
    assert decide(admin, Action.USER_READ, Resource("user", ORG, user_id=ME)).allowed


def test_policy_audience_limits_hr_and_nurse_but_not_compliance() -> None:
    nurse_only = Resource("policy", ORG, audience=frozenset({"nurse"}))

    assert decide(caller("nurse"), Action.POLICY_READ, nurse_only).allowed
    assert decide(caller("hr"), Action.POLICY_READ, nurse_only).denial == "not_visible"
    assert decide(caller("compliance_officer"), Action.POLICY_READ, nurse_only).allowed


def test_approval_must_be_for_the_callers_role() -> None:
    for_co = Resource("approval", ORG, required_role="compliance_officer")

    assert decide(caller("hr"), Action.APPROVAL_DECIDE_LOW_CONFIDENCE, for_co).denial == (
        "not_visible"
    )
    assert decide(
        caller("compliance_officer"), Action.APPROVAL_DECIDE_FAILED_VERIFICATION, for_co
    ).allowed


def test_notifications_are_own_user_only() -> None:
    mine = Resource("notification", ORG, user_id=ME)
    theirs = Resource("notification", ORG, user_id=SOMEONE_ELSE)

    assert decide(caller("hr"), Action.NOTIFICATION_READ, mine).allowed
    assert decide(caller("hr"), Action.NOTIFICATION_READ, theirs).denial == "not_visible"


@pytest.mark.asyncio
class _BrokenDb:
    """The denial audit cannot be written (database down)."""

    def unit_of_work(self, _ctx: object) -> object:
        raise RuntimeError("database unavailable")


def _request(db: object) -> Request:
    app = SimpleNamespace(state=SimpleNamespace(db=db))
    return Request({"type": "http", "app": app})


@pytest.mark.asyncio
async def test_route_dependency_refuses_a_role_with_403_even_if_audit_fails() -> None:
    with pytest.raises(AppError) as raised:
        await RequireAction(Action.USER_INVITE)(caller("hr"), _request(_BrokenDb()))

    assert raised.value.code == ErrorCode.NOT_ALLOWED


@pytest.mark.asyncio
async def test_route_dependency_passes_an_allowed_role_without_touching_the_db() -> None:
    admin = caller("admin")

    assert await RequireAction(Action.USER_INVITE)(admin, _request(_BrokenDb())) is admin


# --- AUTH.md §3 table stays identical to POLICY -------------------------------------

_COLUMNS: tuple[Role, ...] = ("hr", "nurse", "compliance_officer", "admin")
_CELL_SCOPE = {"Own": None, "Audience": Scope.AUDIENCE, "Org (not self)": Scope.ORG_NOT_SELF}


def documented_policy() -> dict[str, dict[Role, str]]:
    doc = (REPO_ROOT / "docs" / "AUTH.md").read_text(encoding="utf-8")
    table = doc.split("| Action | HR | Nurse | Compliance Officer | Admin |", 1)[1].split("\n\n")[0]
    policy: dict[str, dict[Role, str]] = {}
    for line in table.splitlines()[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        for action in re.findall(r"`([a-z_.]+)`", cells[0]):
            policy[action] = {role: cell for role, cell in zip(_COLUMNS, cells[1:], strict=True)}
    return policy


def test_policy_matches_the_auth_doc_table() -> None:
    documented = documented_policy()

    assert set(documented) == {a.value for a in Action}
    for action in Action:
        for role, cell in documented[action.value].items():
            scope = POLICY[action].get(role)
            assert (cell != "No") == (scope is not None), f"{action} / {role}"
            expected = _CELL_SCOPE.get(cell)
            if expected is not None:
                assert scope == expected, f"{action} / {role}"
            if cell == "Own":
                assert scope in (Scope.OWN_EMPLOYEE, Scope.OWN_USER), f"{action} / {role}"
