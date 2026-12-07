"""Field-level encryption for `_enc` columns (SECURITY.md §Encryption, ADR-028).

AES-256-GCM with a random 96-bit nonce. Each value is bound to where it lives (the
`context`, e.g. `employees.phone:<org_id>:<employee_id>`), so a ciphertext copied to
another row or column fails to decrypt instead of showing the wrong person's data.

Stored formats, told apart by the first byte:
- `\\x01` local key:  01 | nonce(12) | ciphertext+tag
- `\\x02` AWS KMS:    02 | wrapped-key length (2, big-endian) | wrapped data key | nonce(12)
  | ciphertext+tag. Envelope encryption: one data key per process (KMS GenerateDataKey at
  startup); readers unwrap each distinct data key once (KMS Decrypt) and cache it.

New values use the configured backend; older formats stay readable while their key is
configured, so `make reencrypt-fields` can move data to the current key. A failed
decrypt raises (fail closed); it is never turned into an empty value.
"""

import asyncio
import base64
import hashlib
import hmac
import os
import re
import uuid
from typing import Any

import boto3  # type: ignore[import-untyped]  # no stubs; two call sites
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import Settings, SettingsError

LOCAL_V1 = b"\x01"
KMS_V2 = b"\x02"
_NONCE_BYTES = 12
# Bound into every KMS data key: a wrapped key from another purpose will not unwrap.
KMS_CONTEXT = {"purpose": "hc-credentials-field-encryption"}


class KmsKeys:
    """Data keys from AWS KMS. `client` is a boto3 KMS client (or a stubbed one)."""

    def __init__(self, client: Any, key_id: str) -> None:
        self._client, self._key_id = client, key_id
        self._unwrapped: dict[bytes, AESGCM] = {}  # ponytail: one entry per process start ever

    def new_data_key(self) -> tuple[bytes, AESGCM]:
        """(wrapped key, cipher). Blocking: called once, at startup."""
        reply = self._client.generate_data_key(
            KeyId=self._key_id, KeySpec="AES_256", EncryptionContext=KMS_CONTEXT
        )
        aead = AESGCM(reply["Plaintext"])
        self._unwrapped[reply["CiphertextBlob"]] = aead
        return reply["CiphertextBlob"], aead

    async def unwrap(self, wrapped: bytes) -> AESGCM:
        if (aead := self._unwrapped.get(wrapped)) is None:
            reply = await asyncio.to_thread(
                self._client.decrypt,
                CiphertextBlob=wrapped, KeyId=self._key_id, EncryptionContext=KMS_CONTEXT,
            )  # fmt: skip
            aead = self._unwrapped[wrapped] = AESGCM(reply["Plaintext"])
        return aead


def license_hash(key: bytes, org_id: uuid.UUID, issuing_state: str, number: str) -> bytes:
    """Keyed hash for `credentials.license_number_hash` (FIELD_HASH_KEY): finds the same
    license in the org without decrypting. Case, spaces and punctuation are ignored; the
    org is part of the input, so hashes never match across orgs."""
    parts = [str(org_id), *(re.sub(r"[^0-9A-Z]", "", p.upper()) for p in (issuing_state, number))]
    return hmac.new(key, "|".join(parts).encode(), hashlib.sha256).digest()


class FieldCipher:
    def __init__(self, *, local_key: bytes | None = None, kms: KmsKeys | None = None) -> None:
        if local_key is None and kms is None:
            raise SettingsError("field encryption needs a local key or a KMS key")
        self._local = AESGCM(local_key) if local_key is not None else None
        self._kms = kms
        self._write = kms.new_data_key() if kms is not None else None

    @property
    def write_format(self) -> bytes:
        return KMS_V2 if self._write is not None else LOCAL_V1

    @classmethod
    def from_settings(cls, settings: Settings) -> "FieldCipher":
        local = settings.field_encryption_local_key
        local_key = base64.b64decode(local.get_secret_value()) if local else None
        kms = None
        key_id = settings.field_encryption_kms_key_id
        if settings.field_encryption_backend == "kms":
            if key_id is None:  # Settings already requires it; never guess
                raise SettingsError("FIELD_ENCRYPTION_KMS_KEY_ID is required")
            kms = KmsKeys(boto3.client("kms", region_name=settings.aws_region), key_id)
        return cls(local_key=local_key, kms=kms)

    def encrypt(self, value: str, context: str) -> bytes:
        nonce = os.urandom(_NONCE_BYTES)
        if self._write is not None:
            wrapped, aead = self._write
            sealed = aead.encrypt(nonce, value.encode(), context.encode())
            return KMS_V2 + len(wrapped).to_bytes(2, "big") + wrapped + nonce + sealed
        if self._local is None:  # unreachable: __init__ requires one of the two keys
            raise SettingsError("no field-encryption key configured")
        return LOCAL_V1 + nonce + self._local.encrypt(nonce, value.encode(), context.encode())

    async def decrypt(self, blob: bytes, context: str) -> str:
        kind, rest = blob[:1], blob[1:]
        if kind == LOCAL_V1 and self._local is not None:
            aead = self._local
        elif kind == KMS_V2 and self._kms is not None:
            size = int.from_bytes(rest[:2], "big")
            aead, rest = await self._kms.unwrap(rest[2 : 2 + size]), rest[2 + size :]
        else:
            raise ValueError("no key configured for this field-encryption format")
        nonce, sealed = rest[:_NONCE_BYTES], rest[_NONCE_BYTES:]
        return aead.decrypt(nonce, sealed, context.encode()).decode()
