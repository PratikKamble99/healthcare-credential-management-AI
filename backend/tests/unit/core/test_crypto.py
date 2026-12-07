import base64
import os

import pytest
from cryptography.exceptions import InvalidTag

from app.core.config import SettingsError
from app.core.crypto import KMS_CONTEXT, KMS_V2, LOCAL_V1, FieldCipher, KmsKeys
from tests.conftest import TEST_FIELD_KEY, make_settings
from tests.fakes.kms import DATA_KEY, KEY_ID, WRAPPED, kms_cipher, kms_client

pytestmark = pytest.mark.asyncio

PHONE = "555-0100"  # synthetic (555-01xx is reserved for fiction)
LOCAL_KEY = base64.b64decode(TEST_FIELD_KEY)


@pytest.fixture
def local() -> FieldCipher:
    return FieldCipher.from_settings(make_settings())


async def test_local_round_trip_and_nothing_readable_at_rest(local: FieldCipher) -> None:
    sealed = local.encrypt(PHONE, "employees.phone:org:emp-1")

    assert sealed[:1] == LOCAL_V1
    assert await local.decrypt(sealed, "employees.phone:org:emp-1") == PHONE
    assert PHONE.encode() not in sealed
    assert sealed != local.encrypt(PHONE, "employees.phone:org:emp-1")  # random nonce


async def test_value_moved_to_another_row_does_not_decrypt(local: FieldCipher) -> None:
    sealed = local.encrypt(PHONE, "employees.phone:org:emp-1")

    with pytest.raises(InvalidTag):
        await local.decrypt(sealed, "employees.phone:org:emp-2")


async def test_tampered_value_does_not_decrypt(local: FieldCipher) -> None:
    sealed = bytearray(local.encrypt(PHONE, "ctx"))
    sealed[-1] ^= 1

    with pytest.raises(InvalidTag):
        await local.decrypt(bytes(sealed), "ctx")


async def test_kms_writes_envelope_values_with_the_wrapped_key_inline() -> None:
    cipher = kms_cipher()

    sealed = cipher.encrypt(PHONE, "ctx")

    assert sealed[:1] == KMS_V2
    assert WRAPPED in sealed  # the wrapped data key, never the plaintext key
    assert DATA_KEY not in sealed
    assert await cipher.decrypt(sealed, "ctx") == PHONE  # cached: no KMS call needed


async def test_another_process_unwraps_the_data_key_once_through_kms() -> None:
    sealed = kms_cipher().encrypt(PHONE, "ctx")
    client, stub = kms_client()
    stub.add_response(  # the reader's own startup key
        "generate_data_key",
        {"CiphertextBlob": b"another-wrapped-key", "Plaintext": os.urandom(32), "KeyId": KEY_ID},
        {"KeyId": KEY_ID, "KeySpec": "AES_256", "EncryptionContext": KMS_CONTEXT},
    )
    stub.add_response(  # exactly one Decrypt: the second read uses the cache
        "decrypt",
        {"Plaintext": DATA_KEY, "KeyId": KEY_ID},
        {"CiphertextBlob": WRAPPED, "KeyId": KEY_ID, "EncryptionContext": KMS_CONTEXT},
    )

    with stub:
        reader = FieldCipher(kms=KmsKeys(client, KEY_ID))
        assert await reader.decrypt(sealed, "ctx") == PHONE
        assert await reader.decrypt(sealed, "ctx") == PHONE
    stub.assert_no_pending_responses()


async def test_old_local_values_stay_readable_after_moving_to_kms(local: FieldCipher) -> None:
    old = local.encrypt(PHONE, "ctx")

    migrated = kms_cipher(local_key=LOCAL_KEY)

    assert await migrated.decrypt(old, "ctx") == PHONE
    assert migrated.encrypt(PHONE, "ctx")[:1] == KMS_V2  # new writes use KMS


async def test_a_format_without_its_key_fails_closed(local: FieldCipher) -> None:
    kms_only = kms_cipher()

    with pytest.raises(ValueError, match="no key configured"):
        await kms_only.decrypt(local.encrypt(PHONE, "ctx"), "ctx")
    with pytest.raises(ValueError, match="no key configured"):
        await local.decrypt(kms_only.encrypt(PHONE, "ctx"), "ctx")


async def test_kms_unreachable_at_startup_stops_the_process() -> None:
    client, stub = kms_client()
    stub.add_client_error("generate_data_key", service_error_code="KMSInternalException")

    with stub, pytest.raises(Exception, match="KMSInternalException"):
        FieldCipher(kms=KmsKeys(client, KEY_ID))


async def test_no_key_at_all_is_refused() -> None:
    with pytest.raises(SettingsError):
        FieldCipher()
