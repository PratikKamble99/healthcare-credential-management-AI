"""AUTH.md §6 token checks. No network: the identity provider is a fake transport."""

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.identity.tokens import REFETCH_COOLDOWN_SECONDS, TokenVerifier
from tests.fakes.idp import FakeIdp

pytestmark = pytest.mark.asyncio


def _b64(data: bytes) -> bytes:
    return base64.urlsafe_b64encode(data).rstrip(b"=")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def idp(settings: Settings) -> FakeIdp:
    return FakeIdp(settings.oidc_issuer_url, settings.oidc_audience)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def verifier_for(settings: Settings, idp: FakeIdp, clock: Clock) -> TokenVerifier:
    return TokenVerifier(settings, httpx.AsyncClient(transport=idp.transport()), clock=clock)


@pytest.fixture
def verifier(settings: Settings, idp: FakeIdp, clock: Clock) -> TokenVerifier:
    return verifier_for(settings, idp, clock)


async def rejected(verifier: TokenVerifier, token: str) -> ErrorCode:
    with pytest.raises(AppError) as raised:
        await verifier.verify(token)
    return raised.value.code


async def test_valid_token_gives_issuer_subject_and_email(
    verifier: TokenVerifier, idp: FakeIdp
) -> None:
    result = await verifier.verify(idp.token("sub-9", email="test.person@example.com"))

    assert (result.issuer, result.subject) == (idp.issuer, "sub-9")
    assert result.email == "test.person@example.com"
    assert result.email_verified is True


@pytest.mark.parametrize(
    "claims",
    [
        {"iss": "https://evil.example.com/realms/test"},
        {"aud": "some-other-api"},
        {"exp": int(time.time()) - 3600},
        {"nbf": int(time.time()) + 3600},
    ],
    ids=["wrong-issuer", "wrong-audience", "expired", "not-yet-valid"],
)
async def test_bad_claims_are_rejected(
    verifier: TokenVerifier, idp: FakeIdp, claims: dict[str, Any]
) -> None:
    assert await rejected(verifier, idp.token(**claims)) == ErrorCode.NOT_AUTHENTICATED


@pytest.mark.parametrize("missing", ["sub", "exp", "iat", "aud"])
async def test_missing_required_claim_is_rejected(
    verifier: TokenVerifier, idp: FakeIdp, missing: str
) -> None:
    assert await rejected(verifier, idp.token(drop=(missing,))) == ErrorCode.NOT_AUTHENTICATED


async def test_unsigned_token_is_rejected(verifier: TokenVerifier, idp: FakeIdp) -> None:
    token = jwt.encode({"iss": idp.issuer, "sub": "x"}, "", algorithm="none")

    assert await rejected(verifier, token) == ErrorCode.NOT_AUTHENTICATED


async def test_hmac_token_signed_with_the_public_key_is_rejected(
    verifier: TokenVerifier, idp: FakeIdp
) -> None:
    # Classic algorithm-confusion attack: use the public key as an HS256 secret.
    # PyJWT refuses to build this token, so it is assembled by hand.
    public_pem = idp.key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT", "kid": idp.kid}
    claims = {"iss": idp.issuer, "aud": idp.audience, "sub": "x", "iat": now, "exp": now + 300}
    signing_input = b".".join(_b64(json.dumps(part).encode()) for part in (header, claims))
    signature = hmac.new(public_pem, signing_input, hashlib.sha256).digest()
    token = (signing_input + b"." + _b64(signature)).decode()

    assert await rejected(verifier, token) == ErrorCode.NOT_AUTHENTICATED


async def test_token_signed_by_another_key_is_rejected(
    verifier: TokenVerifier, idp: FakeIdp
) -> None:
    impostor = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    assert await rejected(verifier, idp.token(key=impostor)) == ErrorCode.NOT_AUTHENTICATED


async def test_malformed_token_is_rejected(verifier: TokenVerifier) -> None:
    assert await rejected(verifier, "not-a-jwt") == ErrorCode.NOT_AUTHENTICATED


async def test_unknown_key_ids_refetch_at_most_once_per_cooldown(
    verifier: TokenVerifier, idp: FakeIdp, clock: Clock
) -> None:
    await verifier.verify(idp.token())
    clock.now += REFETCH_COOLDOWN_SECONDS

    for n in range(5):
        await rejected(verifier, idp.token(kid=f"random-{n}"))

    assert idp.jwks_requests == 2  # initial fetch + one refetch for the whole burst


async def test_rotated_key_is_picked_up_after_the_cooldown(
    verifier: TokenVerifier, idp: FakeIdp, clock: Clock
) -> None:
    await verifier.verify(idp.token())
    idp.rotate()
    clock.now += REFETCH_COOLDOWN_SECONDS

    assert (await verifier.verify(idp.token())).subject == "subject-1"


async def test_unreachable_provider_fails_closed(verifier: TokenVerifier, idp: FakeIdp) -> None:
    idp.available = False

    assert await rejected(verifier, idp.token()) == ErrorCode.DEPENDENCY_UNAVAILABLE


async def test_discovery_for_a_different_issuer_is_refused(
    verifier: TokenVerifier, idp: FakeIdp
) -> None:
    idp.discovery_issuer = "https://evil.example.com"

    assert await rejected(verifier, idp.token()) == ErrorCode.DEPENDENCY_UNAVAILABLE


async def test_app_access_group_is_required_when_configured(
    settings: Settings, idp: FakeIdp, clock: Clock
) -> None:
    gated = verifier_for(
        settings.model_copy(update={"oidc_app_access_group": "hc-users"}), idp, clock
    )

    assert await rejected(gated, idp.token(groups=["other"])) == ErrorCode.NOT_AUTHENTICATED
    assert (await gated.verify(idp.token(groups=["hc-users"]))).subject == "subject-1"


async def test_email_verified_must_be_a_real_boolean(verifier: TokenVerifier, idp: FakeIdp) -> None:
    result = await verifier.verify(idp.token(email="a@example.com", email_verified="true"))

    assert result.email_verified is False
