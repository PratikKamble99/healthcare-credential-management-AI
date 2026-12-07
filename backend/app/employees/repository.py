"""SQL for employees. Runs in the caller's RLS-scoped session; never commits."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.paging import like_pattern

COLUMNS = (
    "id, org_id, first_name, last_name, email, phone_enc, job_role, department, npi,"
    " hire_date, status, version"
)

_GET = text(f"SELECT {COLUMNS} FROM employees WHERE id = :id")  # noqa: S608  # constant columns
_GET_FOR_UPDATE = text(f"SELECT {COLUMNS} FROM employees WHERE id = :id FOR UPDATE")  # noqa: S608
_LIST = text(
    "SELECT id, first_name, last_name, job_role, department, status, created_at FROM employees"
    " WHERE (CAST(:status AS text) IS NULL OR status = :status)"
    " AND (CAST(:job_role AS text) IS NULL OR job_role = :job_role)"
    " AND (CAST(:department AS text) IS NULL OR department = :department)"
    " AND (CAST(:q AS text) IS NULL OR first_name || ' ' || last_name ILIKE :q ESCAPE '\\'"
    " OR email ILIKE :q ESCAPE '\\')"
    " AND (CAST(:after_at AS timestamptz) IS NULL OR (created_at, id) > (:after_at, :after_id))"
    " ORDER BY created_at, id LIMIT :limit"
)
_INSERT = text(
    "INSERT INTO employees (id, org_id, first_name, last_name, email, phone_enc, job_role,"
    " department, npi, hire_date) VALUES (:id, :org_id, :first_name, :last_name, :email,"
    " :phone_enc, :job_role, :department, :npi, :hire_date)"
)


_REQUIRED = text(
    "SELECT credential_type FROM required_credentials WHERE job_role = :job_role"
    " ORDER BY credential_type"
)
_REQUIREMENTS = text(
    "SELECT credential_type, registry_check FROM required_credentials"
    " WHERE job_role = :job_role ORDER BY credential_type"
)
# Every job role the org uses: held by an employee or given requirements (RLS: own org).
_JOB_ROLES = text(
    "SELECT j.job_role, (SELECT count(*) FROM required_credentials r"
    " WHERE r.job_role = j.job_role) AS requirement_count"
    " FROM (SELECT job_role FROM employees UNION SELECT job_role FROM required_credentials) j"
    " ORDER BY j.job_role"
)


# One writer per (org, job role) at a time, so concurrent replacements cannot interleave.
_LOCK_JOB_ROLE = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
_DELETE_REQUIRED = text("DELETE FROM required_credentials WHERE job_role = :job_role")
_INSERT_REQUIRED = text(
    "INSERT INTO required_credentials (org_id, job_role, credential_type, registry_check)"
    " VALUES (:org_id, :job_role, :credential_type, :registry_check)"
)


async def replace_required_credentials(
    session: AsyncSession, org_id: uuid.UUID, job_role: str, items: list[dict[str, Any]]
) -> list[str]:
    """Replace the job role's list; returns the old credential types, sorted."""
    await session.execute(_LOCK_JOB_ROLE, {"key": f"required_credentials:{org_id}:{job_role}"})
    old = await required_credentials(session, job_role)
    await session.execute(_DELETE_REQUIRED, {"job_role": job_role})
    for item in items:
        await session.execute(_INSERT_REQUIRED, {"org_id": org_id, "job_role": job_role, **item})
    return old


async def required_credentials(session: AsyncSession, job_role: str) -> list[str]:
    """Credential types the org requires for `job_role` (RLS: the caller's org)."""
    return list((await session.execute(_REQUIRED, {"job_role": job_role})).scalars())


async def requirements(session: AsyncSession, job_role: str) -> list[Row[Any]]:
    """`(credential_type, registry_check)` rows for `job_role`, sorted by type."""
    return list((await session.execute(_REQUIREMENTS, {"job_role": job_role})).all())


async def job_roles(session: AsyncSession) -> list[Row[Any]]:
    """`(job_role, requirement_count)` for every job role in the caller's org."""
    return list((await session.execute(_JOB_ROLES)).all())


# Name, job role and department only: the Admin's view of employees (AUTH.md §2).
_DIRECTORY = text(
    "SELECT e.id, e.first_name, e.last_name, e.job_role, e.department, u.id AS linked_user_id"
    " FROM employees e LEFT JOIN users u ON u.org_id = e.org_id AND u.employee_id = e.id"
    " WHERE e.first_name || ' ' || e.last_name ILIKE :q ESCAPE '\\'"
    " AND (NOT :unlinked_only OR u.id IS NULL)"
    " ORDER BY e.last_name, e.first_name, e.id LIMIT :limit"
)


async def directory(
    session: AsyncSession, *, q: str, unlinked_only: bool, limit: int
) -> list[Row[Any]]:
    params = {"q": like_pattern(q), "unlinked_only": unlinked_only, "limit": limit}
    return list((await session.execute(_DIRECTORY, params)).all())


async def get(
    session: AsyncSession, employee_id: uuid.UUID, *, for_update: bool = False
) -> Row[Any] | None:
    """The employee row (locked if `for_update`); None if missing or not visible (RLS)."""
    statement = _GET_FOR_UPDATE if for_update else _GET
    return (await session.execute(statement, {"id": employee_id})).one_or_none()


async def list_page(
    session: AsyncSession,
    *,
    status: str | None,
    job_role: str | None,
    department: str | None,
    q: str | None,
    after: tuple[datetime, uuid.UUID] | None,
    limit: int,
) -> list[Row[Any]]:
    params = {
        "status": status, "job_role": job_role, "department": department,
        "q": like_pattern(q), "limit": limit,
        "after_at": after[0] if after else None, "after_id": after[1] if after else None,
    }  # fmt: skip
    return list((await session.execute(_LIST, params)).all())


async def insert(session: AsyncSession, values: dict[str, Any]) -> None:
    await session.execute(_INSERT, values)


async def update(
    session: AsyncSession, employee_id: uuid.UUID, changes: dict[str, Any]
) -> Row[Any]:
    """Apply `changes` (column -> value), bump the version, return the updated row."""
    assignments = ", ".join(f"{column} = :{column}" for column in changes)  # service constants
    statement = text(
        f"UPDATE employees SET {assignments}, version = version + 1, updated_at = now()"  # noqa: S608
        f" WHERE id = :employee_id RETURNING {COLUMNS}"
    )
    return (await session.execute(statement, {**changes, "employee_id": employee_id})).one()
