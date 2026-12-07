"""Error codes, the base domain error, and RFC 9457 problem-details responses.

ERROR_HANDLING.md §2-§4. Services raise `AppError` (or feature subclasses) with a
catalogue code; only this module maps codes to HTTP. A new code goes into
ERROR_HANDLING.md first, then into `ErrorCode` and `_CATALOGUE`.
"""

import logging
from dataclasses import dataclass
from enum import StrEnum

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

log = structlog.get_logger()

PROBLEM_JSON = "application/problem+json"
TYPE_BASE = "https://errors.hc-credentials/"


class ErrorCode(StrEnum):
    MALFORMED_REQUEST = "malformed_request"
    VALIDATION_FAILED = "validation_failed"
    FILE_TOO_LARGE = "file_too_large"
    FILE_TYPE_NOT_ALLOWED = "file_type_not_allowed"
    FILE_REJECTED = "file_rejected"
    NOT_AUTHENTICATED = "not_authenticated"
    USER_NOT_REGISTERED = "user_not_registered"
    INVITE_EXPIRED = "invite_expired"
    EMAIL_NOT_VERIFIED = "email_not_verified"
    USER_DEACTIVATED = "user_deactivated"
    MFA_REQUIRED = "mfa_required"
    NOT_ALLOWED = "not_allowed"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    DUPLICATE = "duplicate"
    VERSION_CONFLICT = "version_conflict"
    APPROVAL_ALREADY_DECIDED = "approval_already_decided"
    IDEMPOTENCY_MISMATCH = "idempotency_mismatch"
    ACTION_NOT_ALLOWED = "action_not_allowed"
    COMMENT_REQUIRED = "comment_required"
    SELF_CHANGE_NOT_ALLOWED = "self_change_not_allowed"
    LAST_ADMIN = "last_admin"
    EMPLOYEE_ALREADY_LINKED = "employee_already_linked"
    WRONG_STATUS = "wrong_status"
    RATE_LIMITED = "rate_limited"
    BUDGET_EXCEEDED = "budget_exceeded"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True)
class _Entry:
    status: int
    title: str
    detail: str  # default user-facing message; never PHI
    log_level: int = logging.INFO
    retryable: bool = False


_ACCOUNT = "Contact an Admin to check your account."
_CATALOGUE: dict[ErrorCode, _Entry] = {
    ErrorCode.MALFORMED_REQUEST: _Entry(400, "Malformed request", "The request could not be read."),
    ErrorCode.VALIDATION_FAILED: _Entry(
        422, "Validation failed", "Some fields are invalid. Correct them and try again."
    ),
    ErrorCode.FILE_TOO_LARGE: _Entry(413, "File too large", "The file is over the size limit."),
    ErrorCode.FILE_TYPE_NOT_ALLOWED: _Entry(
        415, "File type not allowed", "Upload a PDF, PNG or JPEG file."
    ),
    ErrorCode.FILE_REJECTED: _Entry(
        422, "File rejected", "This file was rejected by the security scan.", logging.WARNING
    ),
    ErrorCode.NOT_AUTHENTICATED: _Entry(401, "Not signed in", "Sign in and try again."),
    ErrorCode.USER_NOT_REGISTERED: _Entry(
        403, "Account not registered", "You have not been added to this system. " + _ACCOUNT
    ),
    ErrorCode.INVITE_EXPIRED: _Entry(
        403, "Invitation expired", "Your invitation has expired. " + _ACCOUNT
    ),
    ErrorCode.EMAIL_NOT_VERIFIED: _Entry(
        403, "Email not verified", "Verify your email with your sign-in provider, then try again."
    ),
    ErrorCode.USER_DEACTIVATED: _Entry(
        403, "Account deactivated", "Your account has been deactivated. " + _ACCOUNT
    ),
    ErrorCode.MFA_REQUIRED: _Entry(
        403, "Multi-factor sign-in required",
        "Admin access needs multi-factor sign-in. Sign out, then sign in again with your "
        "second factor.",
    ),
    ErrorCode.NOT_ALLOWED: _Entry(
        403, "Not allowed", "You are not allowed to do this.", logging.WARNING
    ),
    ErrorCode.NOT_FOUND: _Entry(
        404, "Not found", "You don't have access to this, or it doesn't exist."
    ),
    ErrorCode.METHOD_NOT_ALLOWED: _Entry(
        405, "Method not allowed", "This action is not supported here."
    ),
    ErrorCode.DUPLICATE: _Entry(409, "Already exists", "A record with these details exists."),
    ErrorCode.VERSION_CONFLICT: _Entry(
        409, "Changed by someone else", "This record changed since you opened it. Refresh."
    ),
    ErrorCode.APPROVAL_ALREADY_DECIDED: _Entry(
        409, "Already decided", "Someone already decided this review. Refresh to see it."
    ),
    ErrorCode.IDEMPOTENCY_MISMATCH: _Entry(
        409, "Idempotency key reused", "This request key was already used with different data."
    ),
    ErrorCode.ACTION_NOT_ALLOWED: _Entry(
        422, "Action not allowed", "This action is not available for this review."
    ),
    ErrorCode.COMMENT_REQUIRED: _Entry(
        422, "Comment required", "Add a comment explaining this decision."
    ),
    ErrorCode.SELF_CHANGE_NOT_ALLOWED: _Entry(
        422, "Cannot change own account", "Another Admin must make this change."
    ),
    ErrorCode.LAST_ADMIN: _Entry(
        422, "Last Admin", "This would leave no active Admin. Add another Admin first."
    ),
    ErrorCode.EMPLOYEE_ALREADY_LINKED: _Entry(
        409, "Employee already linked", "This employee is linked to another user."
    ),
    ErrorCode.WRONG_STATUS: _Entry(
        409, "Not possible in this status", "This action is not possible in the current status."
    ),
    ErrorCode.RATE_LIMITED: _Entry(
        429, "Too many requests", "Wait a moment, then try again.", retryable=True
    ),
    ErrorCode.BUDGET_EXCEEDED: _Entry(
        429, "Usage limit reached", "The usage limit has been reached. Try again later.",
        retryable=True,
    ),
    ErrorCode.DEPENDENCY_UNAVAILABLE: _Entry(
        503, "Service unavailable", "A service is temporarily unavailable. Try again later.",
        logging.WARNING, retryable=True,
    ),
    ErrorCode.INTERNAL_ERROR: _Entry(
        500, "Internal error", "Something went wrong. Contact support with the request ID.",
        logging.ERROR,
    ),
}  # fmt: skip

_CODE_FOR_STATUS = {
    400: ErrorCode.MALFORMED_REQUEST,
    401: ErrorCode.NOT_AUTHENTICATED,
    403: ErrorCode.NOT_ALLOWED,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    413: ErrorCode.FILE_TOO_LARGE,
    415: ErrorCode.FILE_TYPE_NOT_ALLOWED,
    422: ErrorCode.VALIDATION_FAILED,
    429: ErrorCode.RATE_LIMITED,
    503: ErrorCode.DEPENDENCY_UNAVAILABLE,
}


class AppError(Exception):
    """Base domain error. `detail` is shown to the user: plain language, never PHI."""

    def __init__(
        self, code: ErrorCode, detail: str | None = None, *, retry_after_seconds: int | None = None
    ) -> None:
        self.code = code
        self.detail = detail or _CATALOGUE[code].detail
        self.retry_after_seconds = retry_after_seconds
        super().__init__(code.value)  # message is the code only, so logs never carry the detail


class FieldError(BaseModel):
    field: str
    message: str


class ProblemDetails(BaseModel):
    """RFC 9457 body (ERROR_HANDLING.md §3)."""

    type: str
    title: str
    status: int
    detail: str
    code: ErrorCode
    request_id: str | None
    retryable: bool
    errors: list[FieldError] | None = None


def problem_response(
    code: ErrorCode,
    detail: str | None = None,
    *,
    errors: list[FieldError] | None = None,
    retry_after_seconds: int | None = None,
) -> JSONResponse:
    """Build a problem-details response; the request ID comes from the log context."""
    entry = _CATALOGUE[code]
    body = ProblemDetails(
        type=TYPE_BASE + code.value.replace("_", "-"),
        title=entry.title,
        status=entry.status,
        detail=detail or entry.detail,
        code=code,
        request_id=structlog.contextvars.get_contextvars().get("request_id"),
        retryable=entry.retryable,
        errors=errors,
    )
    headers: dict[str, str] = {}
    if retry_after_seconds:
        headers["Retry-After"] = str(retry_after_seconds)
    if entry.status == 401:
        headers["WWW-Authenticate"] = "Bearer"  # RFC 6750
    return JSONResponse(
        body.model_dump(mode="json", exclude_none=True),
        status_code=entry.status,
        media_type=PROBLEM_JSON,
        headers=headers or None,
    )


async def _app_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):  # registered for this type only
        raise exc
    log.log(_CATALOGUE[exc.code].log_level, "request.failed", error_code=exc.code.value)
    return problem_response(exc.code, exc.detail, retry_after_seconds=exc.retry_after_seconds)


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):  # registered for this type only
        raise exc
    errors = [
        # Location without the "body"/"query" prefix; messages never include the input value.
        FieldError(field=".".join(str(p) for p in err["loc"][1:]) or str(err["loc"][0]),
                   message=err["msg"])
        for err in exc.errors()
    ]  # fmt: skip
    log.info("request.failed", error_code=ErrorCode.VALIDATION_FAILED.value)
    return problem_response(ErrorCode.VALIDATION_FAILED, errors=errors)


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):  # registered for this type only
        raise exc
    code = _CODE_FOR_STATUS.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
    log.log(_CATALOGUE[code].log_level, "request.failed", error_code=code.value)
    return problem_response(code)  # framework detail text is discarded: it may echo input


def internal_error_response() -> JSONResponse:
    """500 for unexpected exceptions. The caller logs the exception once, with its traceback."""
    return problem_response(ErrorCode.INTERNAL_ERROR)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
