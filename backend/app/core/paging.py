"""Keyset paging cursors: an opaque token for `(created_at, id)` of a page's last row."""

import base64
import uuid
from datetime import datetime

from app.core.errors import AppError, ErrorCode


def encode_cursor(at: datetime, row_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{at.isoformat()}|{row_id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        at, row_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(at), uuid.UUID(row_id)
    except ValueError:
        raise AppError(ErrorCode.VALIDATION_FAILED, "The cursor is not valid.") from None


def like_pattern(q: str | None) -> str | None:
    """`%q%` for ILIKE ... ESCAPE '\\', with the user's wildcards taken literally."""
    if not q:
        return None
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
