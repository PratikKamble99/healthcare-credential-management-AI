"""`make reencrypt-fields` (ADR-028): moving encrypted values to the current key."""

import base64
import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest
import pytest_asyncio
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.crypto import KMS_V2, LOCAL_V1, FieldCipher
from app.core.db import Database
from app.reencrypt import reencrypt
from tests.conftest import TEST_FIELD_KEY
from tests.fakes.kms import kms_cipher
from tests.integration.pg import APP_LOGIN, db_url, insert_employee, superuser_url

pytestmark = pytest.mark.asyncio

ORGS = (uuid.uuid4(), uuid.uuid4())
LOCAL_KEY = base64.b64decode(TEST_FIELD_KEY)
PHONES = ["555-0101", "555-0102"]  # synthetic


@pytest.fixture
def seeded(postgres: PostgresContainer, fresh_db: str) -> dict[uuid.UUID, str]:
    """A database of its own (the command touches every org) with one local-key phone in
    each of two orgs; returns employee id -> phone."""
    local = FieldCipher(local_key=LOCAL_KEY)
    phones = {}
    with psycopg.connect(superuser_url(postgres, fresh_db), autocommit=True) as conn:
        for org, phone in zip(ORGS, PHONES, strict=True):
            conn.execute(
                "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Re Org', 'UTC')",
                (org,),
            )
            employee = uuid.uuid4()
            insert_employee(conn, employee, org)
            sealed = local.encrypt(phone, f"employees.phone:{org}:{employee}")
            conn.execute("UPDATE employees SET phone_enc = %s WHERE id = %s", (sealed, employee))
            phones[employee] = phone
    return phones


@pytest_asyncio.fixture
async def db(
    db_settings: Settings, postgres: PostgresContainer, fresh_db: str
) -> AsyncIterator[Database]:
    url = SecretStr(db_url(postgres, APP_LOGIN, fresh_db))
    database = Database(db_settings.model_copy(update={"database_url": url}))
    yield database
    await database.dispose()


def stored(url: str, employee: uuid.UUID) -> tuple[uuid.UUID, bytes]:
    with psycopg.connect(url) as conn:
        [(org, value)] = conn.execute(
            "SELECT org_id, phone_enc FROM employees WHERE id = %s", (employee,)
        ).fetchall()
    return org, bytes(value)


async def test_local_values_move_to_kms_in_every_org_and_rerunning_is_a_no_op(
    db: Database, postgres: PostgresContainer, fresh_db: str, seeded: dict[uuid.UUID, str]
) -> None:
    url = superuser_url(postgres, fresh_db)
    cipher = kms_cipher(local_key=LOCAL_KEY)
    assert {stored(url, e)[1][:1] for e in seeded} == {LOCAL_V1}

    first = await reencrypt(db, cipher)
    again = await reencrypt(db, cipher)

    assert (first, again) == (len(seeded), 0)
    for employee, phone in seeded.items():
        org, value = stored(url, employee)
        assert value[:1] == KMS_V2
        assert await cipher.decrypt(value, f"employees.phone:{org}:{employee}") == phone
