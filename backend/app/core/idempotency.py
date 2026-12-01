"""Idempotency keys for creating endpoints (API_SPEC.md §1, routes marked ⓘ).

The key is claimed in the same transaction as the change, before it runs:

    async with db.unit_of_work(principal.rls()) as session:
        if (saved := await request.replay(session, principal)) is not None:
            return saved
        ...  # the change
        return await request.store(session, principal, 201, body)

The first request with a key inserts the row; a concurrent duplicate waits on that
insert and then replays the stored response. If the change fails, the transaction rolls
back and the key is free again. Same key with a different request: 409.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.identity.domain import Principal

Stored = tuple[int, dict[str, Any]]  # HTTP status, JSON body

_CLAIM = text(
    "INSERT INTO idempotency_keys (org_id, user_id, key, endpoint, request_hash)"
    " VALUES (:org_id, :user_id, :key, :endpoint, :request_hash) ON CONFLICT DO NOTHING"
)
_SAVED = text(
    "SELECT request_hash, response FROM idempotency_keys"
    " WHERE org_id = :org_id AND user_id = :user_id AND key = :key"
)
_STORE = text(
    "UPDATE idempotency_keys SET response = CAST(:response AS jsonb)"
    " WHERE org_id = :org_id AND user_id = :user_id AND key = :key"
)


@dataclass(frozen=True)
class IdempotentRequest:
    key: str
    endpoint: str  # method and concrete path, e.g. "POST /v1/admin/users/<id>/deactivate"
    body: Any  # JSON-able request body

    @property
    def request_hash(self) -> str:
        canonical = json.dumps([self.endpoint, self.body], sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode()).hexdigest()

    def _ids(self, principal: Principal) -> dict[str, Any]:
        return {"org_id": principal.org_id, "user_id": principal.user_id, "key": self.key}

    async def replay(self, session: AsyncSession, principal: Principal) -> Stored | None:
        """Claim the key. None means "run the change"; otherwise the response to return."""
        params = {**self._ids(principal), "endpoint": self.endpoint}
        claimed = await session.execute(_CLAIM, {**params, "request_hash": self.request_hash})
        if claimed.rowcount == 1:  # type: ignore[attr-defined]  # CursorResult at runtime
            return None
        row = (await session.execute(_SAVED, self._ids(principal))).one()
        if row.request_hash != self.request_hash or row.response is None:
            raise AppError(ErrorCode.IDEMPOTENCY_MISMATCH)
        return row.response["status"], row.response["body"]

    async def store(
        self, session: AsyncSession, principal: Principal, status: int, body: dict[str, Any]
    ) -> Stored:
        response = json.dumps({"status": status, "body": body}, default=str)
        await session.execute(_STORE, {**self._ids(principal), "response": response})
        return status, json.loads(response)["body"]
