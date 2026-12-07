"""The authorization policy (AUTH.md §3). Pure code: no I/O, fully unit-tested.

POLICY is the single source of truth for who may do what; a test keeps it in sync with
the AUTH.md table. Anything not listed is denied.
"""

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from app.identity.domain import Principal, Role


class Action(StrEnum):
    EMPLOYEE_CREATE = "employee.create"
    EMPLOYEE_UPDATE = "employee.update"
    EMPLOYEE_READ = "employee.read"
    EMPLOYEE_DIRECTORY = "employee.directory"
    REQUIRED_CREDENTIALS_READ = "required_credentials.read"
    REQUIRED_CREDENTIALS_MANAGE = "required_credentials.manage"
    CREDENTIAL_READ_OWN = "credential.read_own"
    DOCUMENT_UPLOAD = "document.upload"
    DOCUMENT_PREVIEW = "document.preview"
    VERIFICATION_READ = "verification.read"
    APPROVAL_READ = "approval.read"
    APPROVAL_DECIDE_LOW_CONFIDENCE = "approval.decide.low_confidence"
    APPROVAL_DECIDE_FAILED_VERIFICATION = "approval.decide.failed_verification"
    APPROVAL_DECIDE_REPORT_SIGNOFF = "approval.decide.report_signoff"
    POLICY_UPLOAD = "policy.upload"
    POLICY_READ = "policy.read"
    CHAT_USE = "chat.use"
    ORGDATA_QUERY = "orgdata.query"
    COMPLIANCE_ASK = "compliance.ask"
    REPORT_CREATE = "report.create"
    REPORT_READ = "report.read"
    REPORT_SIGN = "report.sign"
    DASHBOARD_READ = "dashboard.read"
    INSIGHTS_USAGE_READ = "insights.usage.read"
    INSIGHTS_AUDIT_READ = "insights.audit.read"
    USER_READ = "user.read"
    USER_INVITE = "user.invite"
    USER_UPDATE = "user.update"  # display name only
    USER_RESEND_INVITE = "user.resend_invite"
    USER_CHANGE_ROLE = "user.change_role"
    USER_LINK_EMPLOYEE = "user.link_employee"
    USER_DEACTIVATE = "user.deactivate"
    USER_REACTIVATE = "user.reactivate"
    USER_ADMIN_AUDIT_READ = "user_admin_audit.read"
    NOTIFICATION_READ = "notification.read"
    PROFILE_READ = "profile.read"


class Scope(StrEnum):
    """How far an allowed role reaches. Every scope also requires the same org."""

    ORG = "org"  # any record in the caller's org
    OWN_EMPLOYEE = "own_employee"  # records of the caller's linked employee (nurses)
    OWN_USER = "own_user"  # records addressed to the caller's user account
    ORG_NOT_SELF = "org_not_self"  # any user in the org except the caller (Admin safeguard)
    AUDIENCE = "audience"  # policies whose audience includes the caller's role
    REQUIRED_ROLE = "required_role"  # approvals whose required role is the caller's


_ORG, _OWN, _MINE = Scope.ORG, Scope.OWN_EMPLOYEE, Scope.OWN_USER
_ADMIN_ORG: dict[Role, Scope] = {"admin": Scope.ORG}
_ADMIN_NOT_SELF: dict[Role, Scope] = {"admin": Scope.ORG_NOT_SELF}
_EVERYONE_MINE: dict[Role, Scope] = {
    r: _MINE for r in ("hr", "nurse", "compliance_officer", "admin")
}

POLICY: dict[Action, dict[Role, Scope]] = {
    Action.EMPLOYEE_CREATE: {"hr": _ORG},
    Action.EMPLOYEE_UPDATE: {"hr": _ORG},
    Action.EMPLOYEE_READ: {"hr": _ORG, "nurse": _OWN, "compliance_officer": _ORG},
    Action.EMPLOYEE_DIRECTORY: _ADMIN_ORG,  # name, job role, department only
    Action.REQUIRED_CREDENTIALS_READ: {"hr": _ORG, "compliance_officer": _ORG},
    Action.REQUIRED_CREDENTIALS_MANAGE: {"compliance_officer": _ORG},
    Action.CREDENTIAL_READ_OWN: {"nurse": _OWN},
    Action.DOCUMENT_UPLOAD: {"hr": _ORG},
    Action.DOCUMENT_PREVIEW: {"hr": _ORG, "nurse": _OWN, "compliance_officer": _ORG},
    Action.VERIFICATION_READ: {"hr": _ORG, "nurse": _OWN, "compliance_officer": _ORG},
    Action.APPROVAL_READ: {"hr": Scope.REQUIRED_ROLE, "compliance_officer": Scope.REQUIRED_ROLE},
    Action.APPROVAL_DECIDE_LOW_CONFIDENCE: {"hr": Scope.REQUIRED_ROLE},
    Action.APPROVAL_DECIDE_FAILED_VERIFICATION: {"compliance_officer": Scope.REQUIRED_ROLE},
    Action.APPROVAL_DECIDE_REPORT_SIGNOFF: {"compliance_officer": Scope.REQUIRED_ROLE},
    Action.POLICY_UPLOAD: {"compliance_officer": _ORG},
    Action.POLICY_READ: {
        "hr": Scope.AUDIENCE,
        "nurse": Scope.AUDIENCE,
        "compliance_officer": _ORG,
    },
    Action.CHAT_USE: {"hr": _ORG, "nurse": _ORG, "compliance_officer": _ORG},
    # HR is limited to HR views by the SQL tool itself (ADR-009); authz only gates the role.
    Action.ORGDATA_QUERY: {"hr": _ORG, "compliance_officer": _ORG},
    Action.COMPLIANCE_ASK: {"compliance_officer": _ORG},
    Action.REPORT_CREATE: {"compliance_officer": _ORG},
    Action.REPORT_READ: {"compliance_officer": _ORG},
    Action.REPORT_SIGN: {"compliance_officer": _ORG},
    Action.DASHBOARD_READ: {"hr": _ORG, "compliance_officer": _ORG},
    Action.INSIGHTS_USAGE_READ: {"compliance_officer": _ORG},
    Action.INSIGHTS_AUDIT_READ: {"compliance_officer": _ORG},
    Action.USER_READ: _ADMIN_ORG,
    Action.USER_INVITE: _ADMIN_ORG,
    Action.USER_UPDATE: _ADMIN_ORG,
    Action.USER_RESEND_INVITE: _ADMIN_ORG,
    Action.USER_CHANGE_ROLE: _ADMIN_NOT_SELF,
    Action.USER_LINK_EMPLOYEE: _ADMIN_NOT_SELF,
    Action.USER_DEACTIVATE: _ADMIN_NOT_SELF,
    Action.USER_REACTIVATE: _ADMIN_NOT_SELF,
    Action.USER_ADMIN_AUDIT_READ: _ADMIN_ORG,
    Action.NOTIFICATION_READ: _EVERYONE_MINE,
    Action.PROFILE_READ: _EVERYONE_MINE,
}


@dataclass(frozen=True)
class Resource:
    """Facts about the record being accessed, taken from the loaded record (never from
    the request). Only the fields the action's scope needs are read."""

    kind: str  # resource type for denial logs and audit, e.g. "employee"
    org_id: uuid.UUID
    id: uuid.UUID | None = None  # the record's ID, for the denial audit
    employee_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    audience: frozenset[str] = frozenset()
    required_role: str | None = None


DenialReason = Literal["role_not_allowed", "not_visible", "self_change"]


@dataclass(frozen=True)
class Decision:
    denial: DenialReason | None = None  # None means allowed

    @property
    def allowed(self) -> bool:
        return self.denial is None


ALLOW = Decision()


def role_may(role: Role, action: Action) -> bool:
    """Route-level check: may this role ever perform the action?"""
    return role in POLICY.get(action, {})


def decide(principal: Principal, action: Action, resource: Resource) -> Decision:
    """Full check against a loaded record. Other orgs and other people's records are
    `not_visible` (the API answers 404 so their existence is not revealed)."""
    scope = POLICY.get(action, {}).get(principal.role)
    if scope is None:
        return Decision("role_not_allowed")
    if resource.org_id != principal.org_id:
        return Decision("not_visible")
    if scope is Scope.ORG_NOT_SELF and resource.user_id == principal.user_id:
        return Decision("self_change")
    return ALLOW if _in_scope(scope, principal, resource) else Decision("not_visible")


def _in_scope(scope: Scope, principal: Principal, resource: Resource) -> bool:
    match scope:
        case Scope.ORG:
            return True
        case Scope.OWN_EMPLOYEE:
            return (
                principal.employee_id is not None and resource.employee_id == principal.employee_id
            )
        case Scope.OWN_USER:
            return resource.user_id == principal.user_id
        case Scope.ORG_NOT_SELF:
            return resource.user_id is not None
        case Scope.AUDIENCE:
            return principal.role in resource.audience
        case Scope.REQUIRED_ROLE:
            return resource.required_role == principal.role
