"""Counts for the internal checks (`rules/internal.py`). Run inside the verification
worker's `system` unit of work for the run's org; RLS keeps every count inside that org."""

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_OTHER_HOLDERS = text(
    "SELECT count(DISTINCT employee_id) FROM credentials"
    " WHERE license_number_hash = :hash AND employee_id <> :employee_id"
    " AND status <> 'rejected'"
)
_FAILED_RUNS = text(
    "SELECT count(*) FROM verification_runs r"
    " JOIN documents d ON d.org_id = r.org_id AND d.id = r.document_id"
    " WHERE d.employee_id = :employee_id AND r.verdict = 'fail' AND r.id <> :run_id"
)


@dataclass(frozen=True)
class InternalCounts:
    other_employee_count: int | None  # None: no license hash to compare
    failed_run_count: int


async def internal_counts(
    session: AsyncSession, *, employee_id: uuid.UUID, run_id: uuid.UUID,
    license_hash: bytes | None,
) -> InternalCounts:  # fmt: skip
    ids = {"employee_id": employee_id, "run_id": run_id}
    others = None
    if license_hash is not None:
        params = {"hash": license_hash, "employee_id": employee_id}
        others = (await session.execute(_OTHER_HOLDERS, params)).scalar_one()
    failed = (await session.execute(_FAILED_RUNS, ids)).scalar_one()
    return InternalCounts(others, failed)
