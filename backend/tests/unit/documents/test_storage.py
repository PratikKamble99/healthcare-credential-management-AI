import io
import uuid
from pathlib import Path

import boto3  # type: ignore[import-untyped]
import pytest
from botocore.response import StreamingBody  # type: ignore[import-untyped]
from botocore.stub import Stubber  # type: ignore[import-untyped]

from app.core.errors import AppError, ErrorCode
from app.documents.storage import LocalStorage, S3Storage, new_key

pytestmark = pytest.mark.asyncio

ORG = uuid.UUID("00000000-0000-7000-8000-000000500001")
DATA = b"%PDF-1.7 synthetic"


async def test_local_round_trip_under_the_root(tmp_path: Path) -> None:
    storage, key = LocalStorage(tmp_path), new_key(ORG)

    await storage.put(key, DATA, "application/pdf")

    assert (tmp_path / key).read_bytes() == DATA
    assert await storage.get(key) == DATA


@pytest.mark.parametrize("key", ["../escape", f"{ORG}/../../etc", "/abs/path", f"{ORG}/x.pdf"])
async def test_local_refuses_keys_it_did_not_make(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="invalid storage key"):
        await LocalStorage(tmp_path).put(key, DATA, "application/pdf")


async def test_local_failure_is_dependency_unavailable(tmp_path: Path) -> None:
    with pytest.raises(AppError) as raised:
        await LocalStorage(tmp_path).get(new_key(ORG))  # never written

    assert raised.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE


def s3() -> tuple[S3Storage, Stubber]:
    client = boto3.client(
        "s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test"
    )
    return S3Storage(client, "test-bucket", "test-kms-key"), Stubber(client)


async def test_s3_put_encrypts_with_the_kms_key_and_get_reads_it_back() -> None:
    storage, stub = s3()
    key = new_key(ORG)
    stub.add_response("put_object", {}, {
        "Bucket": "test-bucket", "Key": key, "Body": DATA, "ContentType": "application/pdf",
        "ServerSideEncryption": "aws:kms", "SSEKMSKeyId": "test-kms-key",
    })  # fmt: skip
    body = StreamingBody(io.BytesIO(DATA), len(DATA))
    stub.add_response("get_object", {"Body": body}, {"Bucket": "test-bucket", "Key": key})

    with stub:
        await storage.put(key, DATA, "application/pdf")
        assert await storage.get(key) == DATA
    stub.assert_no_pending_responses()


async def test_s3_error_is_dependency_unavailable() -> None:
    storage, stub = s3()
    stub.add_client_error("put_object", service_error_code="ServiceUnavailable")

    with stub, pytest.raises(AppError) as raised:
        await storage.put(new_key(ORG), DATA, "application/pdf")

    assert raised.value.code == ErrorCode.DEPENDENCY_UNAVAILABLE
