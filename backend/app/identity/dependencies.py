"""FastAPI dependency that authenticates the caller. Routes do not use it directly: they
declare an action with `app.authz.router.require`, which builds on it."""

from typing import Annotated

import structlog
from fastapi import Depends, Request

from app.core.config import Settings, get_settings
from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.identity.domain import Principal
from app.identity.service import resolve_principal
from app.identity.tokens import TokenVerifier


def _bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AppError(ErrorCode.NOT_AUTHENTICATED)
    return token.strip()


async def get_principal(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> Principal:
    """The verified caller. 401 for a bad token; 403 with the account state code
    (user_not_registered, invite_expired, ...) for a valid token we refuse."""
    verifier: TokenVerifier = request.app.state.token_verifier
    db: Database = request.app.state.db
    token = await verifier.verify(_bearer_token(request))
    request_id = str(structlog.contextvars.get_contextvars().get("request_id", ""))
    principal = await resolve_principal(
        db,
        token,
        require_verified_email=settings.oidc_require_verified_email,
        request_id=request_id,
        admin_mfa=settings.oidc_admin_mfa,
    )
    structlog.contextvars.bind_contextvars(
        org_id=str(principal.org_id), user_id=str(principal.user_id), role=principal.role
    )
    return principal


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]
