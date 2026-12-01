"""Notification jobs, queued through the outbox.

ponytail: until the notifications table and service exist (T9.1, T9.4), "notifying" is
one INFO log line per recipient (IDs only). T9.4 replaces it with in-app notifications.
"""

import uuid

import procrastinate
import structlog
from sqlalchemy import text

from app.core.db import Database, RlsContext
from app.core.jobs import RETRY, job_app

log = structlog.get_logger()

_OTHER_ADMINS = text(
    "SELECT id FROM users WHERE role = 'admin' AND status = 'active' AND id <> :user_id"
)


@job_app.task(name="notifications.admin_granted", pass_context=True, retry=RETRY)
async def admin_granted(
    context: procrastinate.JobContext, org_id: str, user_id: str, granted_by_id: str
) -> None:
    """Tell every other active Admin that `user_id` now has the Admin role (AUTH.md §1.4)."""
    db: Database = context.additional_context["db"]
    async with db.unit_of_work(RlsContext(uuid.UUID(org_id), "system")) as session:
        recipients = list((await session.execute(_OTHER_ADMINS, {"user_id": user_id})).scalars())
    for recipient in recipients:
        log.info(
            "notification.admin_granted",
            recipient_id=recipient, user_id=user_id, granted_by_id=granted_by_id,
        )  # fmt: skip
