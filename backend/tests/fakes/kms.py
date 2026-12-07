"""A field cipher that writes with a stubbed AWS KMS (no network, synthetic keys)."""

import os
from typing import Any

import boto3  # type: ignore[import-untyped]
from botocore.stub import Stubber  # type: ignore[import-untyped]

from app.core.crypto import KMS_CONTEXT, FieldCipher, KmsKeys

KEY_ID = "arn:aws:kms:us-east-1:000000000000:key/test"
DATA_KEY, WRAPPED = os.urandom(32), b"synthetic-wrapped-data-key"


def kms_client() -> tuple[Any, Stubber]:
    client = boto3.client(
        "kms", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test"
    )
    return client, Stubber(client)


def kms_cipher(*, local_key: bytes | None = None) -> FieldCipher:
    """Writes with KMS: one GenerateDataKey call at startup (stubbed). Reads its own values
    from the cache, and local-key values if `local_key` is given."""
    client, stub = kms_client()
    stub.add_response(
        "generate_data_key",
        {"CiphertextBlob": WRAPPED, "Plaintext": DATA_KEY, "KeyId": KEY_ID},
        {"KeyId": KEY_ID, "KeySpec": "AES_256", "EncryptionContext": KMS_CONTEXT},
    )
    with stub:
        return FieldCipher(local_key=local_key, kms=KmsKeys(client, KEY_ID))
