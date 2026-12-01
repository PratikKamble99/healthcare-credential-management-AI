"""OIDC access-token validation (AUTH.md §1.2). Every failure is `not_authenticated`;
an unreachable identity provider is `dependency_unavailable` (fail closed)."""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import jwt
import structlog

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode

log = structlog.get_logger()

# An unknown key ID refetches the key set at most this often, so tokens with random key
# IDs cannot make us hammer the identity provider.
REFETCH_COOLDOWN_SECONDS = 60
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub"]


@dataclass(frozen=True)
class VerifiedToken:
    issuer: str
    subject: str
    email: str | None
    email_verified: bool
    amr: tuple[str, ...] | None = None  # RFC 8176 sign-in methods; None if not in the token


def _not_authenticated(reason: str) -> AppError:
    log.info("auth.token_rejected", reason_code=reason)  # a fixed word, never token data
    return AppError(ErrorCode.NOT_AUTHENTICATED)


class TokenVerifier:
    """Validates bearer tokens against the issuer's published signing keys (JWKS)."""

    def __init__(
        self,
        settings: Settings,
        http: httpx.AsyncClient,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._issuer = settings.oidc_issuer_url
        self._audience = settings.oidc_audience
        self._algorithms = list(settings.oidc_algorithms)
        self._leeway = settings.oidc_clock_skew_seconds
        self._cache_seconds = settings.oidc_jwks_cache_seconds
        self._required_group = settings.oidc_app_access_group
        self._http = http
        self._clock = clock
        self._keys: jwt.PyJWKSet | None = None
        self._fetched_at = 0.0
        self._lock = asyncio.Lock()

    async def verify(self, token: str) -> VerifiedToken:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise _not_authenticated("malformed") from None
        if header.get("alg") not in self._algorithms:
            raise _not_authenticated("algorithm")
        key = await self._signing_key(str(header.get("kid", "")))
        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=self._algorithms,
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": REQUIRED_CLAIMS},
            )
        except jwt.PyJWTError as exc:
            raise _not_authenticated(type(exc).__name__) from None
        return self._to_verified(claims)

    def _to_verified(self, claims: dict[str, Any]) -> VerifiedToken:
        if self._required_group and self._required_group not in (claims.get("groups") or []):
            raise _not_authenticated("app_access_group")
        email = claims.get("email")
        amr = claims.get("amr")
        return VerifiedToken(
            issuer=str(claims["iss"]),
            subject=str(claims["sub"]),
            email=email if isinstance(email, str) and email else None,
            email_verified=claims.get("email_verified") is True,
            # A malformed amr counts as present but proving nothing (fail closed).
            amr=tuple(str(m) for m in amr) if isinstance(amr, list) else (() if amr else None),
        )

    async def _signing_key(self, kid: str) -> jwt.PyJWK:
        if not kid:
            raise _not_authenticated("no_key_id")
        async with self._lock:
            age = self._clock() - self._fetched_at
            if self._keys is None or age >= self._cache_seconds:
                await self._refresh()
            elif not self._has(kid) and age >= REFETCH_COOLDOWN_SECONDS:
                await self._refresh()  # the provider may have rotated keys
            if self._keys is None or not self._has(kid):
                raise _not_authenticated("unknown_key")
            return self._keys[kid]

    def _has(self, kid: str) -> bool:
        return self._keys is not None and any(k.key_id == kid for k in self._keys.keys)

    async def _refresh(self) -> None:
        try:
            discovery = await self._get_json(f"{self._issuer}/.well-known/openid-configuration")
            if discovery.get("issuer") != self._issuer:
                raise ValueError("discovery issuer mismatch")
            self._keys = jwt.PyJWKSet.from_dict(await self._get_json(str(discovery["jwks_uri"])))
        except (httpx.HTTPError, ValueError, KeyError, jwt.PyJWKSetError) as exc:
            log.warning("auth.jwks_unavailable", error_type=type(exc).__name__)
            raise AppError(ErrorCode.DEPENDENCY_UNAVAILABLE) from exc
        self._fetched_at = self._clock()

    async def _get_json(self, url: str) -> dict[str, Any]:
        response = await self._http.get(url)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("expected a JSON object")
        return body
