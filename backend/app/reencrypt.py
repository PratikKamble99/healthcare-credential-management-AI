"""`make reencrypt-fields`: rewrite every encrypted field with the current key (ADR-028).

Run after changing FIELD_ENCRYPTION_BACKEND (e.g. local -> kms) while the old key is
still configured; afterwards the old key can be removed. Safe to run again: values
already in the current format are skipped. Runs through the app login (app_rw) as
`system`, one org at a time under RLS. The plaintext and `version` do not change.

Run: `uv run python -m app.reencrypt` (from backend/).
"""

import asyncio
import sys

import structlog
from sqlalchemy import text

from app.core.config import SettingsError, load_settings
from app.core.crypto import FieldCipher
from app.core.db import Database, RlsContext
from app.core.logging import configure_logging

log = structlog.get_logger()

_ORG_IDS = text("SELECT housekeeping_org_ids()")  # org IDs only (migration 0009)
# ponytail: one encrypted column so far; add each new `_enc` column here.
_STALE_PHONES = text(
    "SELECT id, org_id, phone_enc FROM employees"
    " WHERE phone_enc IS NOT NULL AND substring(phone_enc FROM 1 FOR 1) <> :current"
    " FOR UPDATE"
)
_SET_PHONE = text("UPDATE employees SET phone_enc = :value WHERE id = :id")


async def reencrypt(db: Database, cipher: FieldCipher) -> int:
    """Rewrite values not in the current format; returns how many were rewritten."""
    async with db.engine.connect() as conn:  # no RLS values: only the function returns data
        org_ids = list((await conn.execute(_ORG_IDS)).scalars())
    count = 0
    for org_id in org_ids:
        async with db.unit_of_work(RlsContext(org_id, "system")) as session:
            rows = await session.execute(_STALE_PHONES, {"current": cipher.write_format})
            for row in rows.all():
                context = f"employees.phone:{row.org_id}:{row.id}"
                value = cipher.encrypt(await cipher.decrypt(row.phone_enc, context), context)
                await session.execute(_SET_PHONE, {"value": value, "id": row.id})
                count += 1
    return count


async def _run() -> int:
    settings = load_settings()
    db = Database(settings)
    try:
        count = await reencrypt(db, FieldCipher.from_settings(settings))
    finally:
        await db.dispose()
    log.info("reencrypt.done", field_count=count)
    return 0


def main() -> int:
    configure_logging("INFO")
    try:
        # psycopg's async mode needs the selector loop (Windows defaults to Proactor).
        return asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop)
    except SettingsError as exc:
        log.error(str(exc), reason_code="settings")  # names settings, never values
        return 1


if __name__ == "__main__":
    sys.exit(main())
