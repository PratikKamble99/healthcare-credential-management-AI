"""A fake OIDC identity provider: real RSA signatures, served over httpx.MockTransport."""

import json
import time
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm


class FakeIdp:
    def __init__(self, issuer: str, audience: str) -> None:
        self.issuer = issuer
        self.audience = audience
        self.available = True
        self.discovery_issuer = issuer
        self.jwks_requests = 0
        self.rotate()

    def rotate(self) -> None:
        """Replace the signing key (new key ID), like a provider key rotation."""
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = f"key-{id(self.key)}"

    def jwks(self) -> dict[str, Any]:
        public = json.loads(RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**public, "kid": self.kid, "use": "sig", "alg": "RS256"}]}

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            if not self.available:
                return httpx.Response(503)
            if request.url.path.endswith("/.well-known/openid-configuration"):
                jwks_uri = f"{self.issuer}/protocol/openid-connect/certs"
                return httpx.Response(
                    200, json={"issuer": self.discovery_issuer, "jwks_uri": jwks_uri}
                )
            if request.url.path.endswith("/certs"):
                self.jwks_requests += 1
                return httpx.Response(200, json=self.jwks())
            return httpx.Response(404)

        return httpx.MockTransport(handle)

    def token(
        self,
        subject: str = "subject-1",
        *,
        key: Any = None,
        algorithm: str = "RS256",
        kid: str | None = None,
        drop: tuple[str, ...] = (),
        **claims: Any,
    ) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "aud": self.audience,
            "sub": subject,
            "iat": now,
            "exp": now + 300,
            "email_verified": True,
            "amr": ["pwd", "otp"],  # signed in with password + one-time code (MFA)
            **claims,
        }
        for name in drop:
            payload.pop(name, None)
        signing_key = self.key if key is None else key
        return jwt.encode(
            payload, signing_key, algorithm=algorithm, headers={"kid": kid or self.kid}
        )
