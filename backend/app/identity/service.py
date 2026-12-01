"""Turn a verified token into a Principal (AUTH.md §1.3). Role and status are read from
`users` on every request, so an Admin's change applies on the user's next request."""

import hashlib
from typing import Any, Literal

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.identity.domain import Principal
from app.identity.tokens import VerifiedToken

log = structlog.get_logger()

_BY_SUBJECT = text("SELECT * FROM auth_user_by_subject(:issuer, :subject)")
_FIRST_SIGN_IN = text("SELECT * FROM auth_first_sign_in(:issuer, :subject, :email, :request_id)")
_REFUSE = text(
    "SELECT auth_record_refusal(:org_id, :user_id, :issuer, :subject_hash, :reason, :request_id)"
)
_TOUCH_LAST_LOGIN = text("SELECT auth_touch_last_login(:user_id)")
_REFUSAL_CODES = {
    "not_registered": ErrorCode.USER_NOT_REGISTERED,
    "ambiguous": ErrorCode.USER_NOT_REGISTERED,
    "invite_expired": ErrorCode.INVITE_EXPIRED,
    "email_not_verified": ErrorCode.EMAIL_NOT_VERIFIED,
    "deactivated": ErrorCode.USER_DEACTIVATED,
    "mfa_required": ErrorCode.MFA_REQUIRED,
}
# RFC 8176 methods that prove more than a password. `mfa` means the provider combined several.
MFA_METHODS = frozenset(
    {"mfa", "otp", "hwk", "swk", "sms", "tel", "fpt", "face", "iris", "retina", "vbm", "sc"}
)
AdminMfa = Literal["required", "when_claimed"]


def proves_mfa(amr: tuple[str, ...] | None, policy: AdminMfa) -> bool:
    """AUTH.md §1.4. With `when_claimed`, a token without an amr claim is trusted to the
    provider's own MFA; with `required` (the default) it is refused."""
    if amr is None:
        return policy == "when_claimed"
    return not MFA_METHODS.isdisjoint(amr)


async def resolve_principal(
    db: Database,
    token: VerifiedToken,
    *,
    require_verified_email: bool,
    request_id: str,
    admin_mfa: AdminMfa = "required",
) -> Principal:
    """Return the caller's Principal, or raise AppError with the refusal code.

    The refusal's audit row commits before the error is raised.
    """
    async with db.identity_transaction() as conn:
        user = await _find_or_activate(conn, token, require_verified_email, request_id)
        if (
            not isinstance(user, str)
            and user["role"] == "admin"
            and not proves_mfa(token.amr, admin_mfa)
        ):
            user = await _refuse(conn, token, user, "mfa_required", request_id)
        if not isinstance(user, str):  # accepted: record the sign-in (at most every 15 min)
            await conn.execute(_TOUCH_LAST_LOGIN, {"user_id": user["user_id"]})
    if isinstance(user, str):
        log.warning("auth.sign_in_refused", reason_code=user)
        raise AppError(_REFUSAL_CODES[user])
    return Principal(
        user_id=user["user_id"],
        org_id=user["org_id"],
        role=user["role"],
        employee_id=user["employee_id"],
        request_id=request_id,
    )


async def _find_or_activate(
    conn: AsyncConnection, token: VerifiedToken, require_verified_email: bool, request_id: str
) -> dict[str, Any] | str:
    """The active user's row, or the refusal reason (already audited)."""
    ids = {"issuer": token.issuer, "subject": token.subject}
    user = (await conn.execute(_BY_SUBJECT, ids)).mappings().first()
    if user is None:
        if token.email is None:
            return await _refuse(conn, token, None, "not_registered", request_id)
        if require_verified_email and not token.email_verified:
            return await _refuse(conn, token, None, "email_not_verified", request_id)
        params = {**ids, "email": token.email, "request_id": request_id}
        user = (await conn.execute(_FIRST_SIGN_IN, params)).mappings().one()
        if user["outcome"] == "invite_expired":
            return "invite_expired"  # audited inside auth_first_sign_in
        if user["outcome"] != "activated":
            return await _refuse(conn, token, None, str(user["outcome"]), request_id)
    if user["status"] == "deactivated":
        return await _refuse(conn, token, dict(user), "deactivated", request_id)
    if user["status"] != "active":
        return await _refuse(conn, token, dict(user), "not_registered", request_id)
    return dict(user)


async def _refuse(
    conn: AsyncConnection,
    token: VerifiedToken,
    user: dict[str, Any] | None,
    reason: str,
    request_id: str,
) -> str:
    await conn.execute(
        _REFUSE,
        {
            "org_id": user["org_id"] if user else None,
            "user_id": user["user_id"] if user else None,
            "issuer": token.issuer,
            # The subject is an identity-provider ID; store a hash, not the value.
            "subject_hash": hashlib.sha256(token.subject.encode()).hexdigest(),
            "reason": reason,
            "request_id": request_id,
        },
    )
    return "not_registered" if reason == "ambiguous" else reason
