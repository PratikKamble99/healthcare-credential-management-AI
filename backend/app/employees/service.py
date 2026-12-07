"""Employee records (PRD F2, API_SPEC.md §3).

HR creates and updates; HR and Compliance Officers read the org; a nurse reads only their
own record (RLS hides the rest, so other records are 404). The phone number is stored
encrypted (`phone_enc`, bound to the org and employee). Audit detail is a field count
only: no names, emails or phone numbers.
"""

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Row
from sqlalchemy.exc import IntegrityError

from app.audit.service import record
from app.authz.domain import Action, Resource
from app.authz.service import authorize
from app.core.crypto import FieldCipher
from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.core.idempotency import IdempotentRequest, Stored
from app.core.paging import decode_cursor, encode_cursor
from app.credentials import service as credentials_service
from app.employees import repository
from app.employees.schemas import (
    CreateRequest,
    Directory,
    DirectoryEntry,
    Employee,
    EmployeeDetail,
    EmployeeListItem,
    EmployeePage,
    JobRole,
    Requirement,
    RequirementsUpdate,
    UpdateRequest,
)
from app.identity.domain import Principal

_DUPLICATE_EMAIL = "uq_employees_org_email"


def _phone_context(org_id: uuid.UUID, employee_id: uuid.UUID) -> str:
    return f"employees.phone:{org_id}:{employee_id}"


async def _employee(row: Row[Any], cipher: FieldCipher) -> Employee:
    context = _phone_context(row.org_id, row.id)
    phone = row.phone_enc and await cipher.decrypt(row.phone_enc, context)
    return Employee.model_validate({**row._mapping, "phone": phone or None})


def _resource(row: Row[Any]) -> Resource:
    return Resource("employee", row.org_id, id=row.id, employee_id=row.id)


def missing_credentials(required: Iterable[str], held: Iterable[str]) -> list[str]:
    """Required credential types the employee does not hold, sorted. `held` must contain
    verified credentials only: anything else (pending, failed, expired) is still missing."""
    return sorted(set(required) - set(held))


def _duplicate_or_raise(exc: IntegrityError) -> AppError:
    if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == _DUPLICATE_EMAIL:
        return AppError(ErrorCode.DUPLICATE, "An employee with this email already exists.")
    raise exc


async def create(
    db: Database, principal: Principal, request: CreateRequest, idem: IdempotentRequest,
    cipher: FieldCipher,
) -> Stored:  # fmt: skip
    async with db.unit_of_work(principal.rls()) as session:
        if (saved := await idem.replay(session, principal)) is not None:
            return saved
        await authorize(
            db, principal, Action.EMPLOYEE_CREATE, Resource("employee", principal.org_id)
        )
        employee_id = uuid.uuid4()
        values = request.model_dump(exclude={"phone"})
        values["id"], values["org_id"] = employee_id, principal.org_id
        values["phone_enc"] = request.phone and cipher.encrypt(
            request.phone, _phone_context(principal.org_id, employee_id)
        )
        try:
            async with session.begin_nested():
                await repository.insert(session, values)
        except IntegrityError as exc:
            raise _duplicate_or_raise(exc) from None
        given = len(request.model_dump(exclude_none=True))
        await record(session, principal, "employee.create", "employee", employee_id,
                     {"field_count": given})  # fmt: skip
        body = {"id": employee_id, "status": "onboarding", "version": 1}
        return await idem.store(session, principal, 201, body)


async def list_employees(
    db: Database, principal: Principal, *, status: str | None, job_role: str | None,
    department: str | None, q: str | None, limit: int, cursor: str | None,
) -> EmployeePage:  # fmt: skip
    after = decode_cursor(cursor) if cursor else None
    async with db.unit_of_work(principal.rls()) as session:  # RLS: a nurse sees only their own
        rows = await repository.list_page(
            session, status=status, job_role=job_role, department=department, q=q,
            after=after, limit=limit + 1,
        )  # fmt: skip
    page, more = rows[:limit], len(rows) > limit
    items = [
        EmployeeListItem(
            id=row.id,
            name=f"{row.first_name} {row.last_name}",
            job_role=row.job_role,
            department=row.department,
            status=row.status,
        )
        for row in page
    ]
    next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if more else None
    return EmployeePage(items=items, next_cursor=next_cursor)


async def get_employee(
    db: Database, principal: Principal, employee_id: uuid.UUID, cipher: FieldCipher
) -> EmployeeDetail:
    async with db.unit_of_work(principal.rls()) as session:
        row = await repository.get(session, employee_id)
        if row is None:  # missing, another org, or (for a nurse) someone else (RLS)
            raise AppError(ErrorCode.NOT_FOUND)
        await authorize(db, principal, Action.EMPLOYEE_READ, _resource(row))
        required = await repository.required_credentials(session, row.job_role)
        credentials = await credentials_service.for_employee(session, row.id)
    missing = missing_credentials(required, held=credentials_service.held_types(credentials))
    return EmployeeDetail(
        employee=await _employee(row, cipher), credentials=credentials, missing_credentials=missing
    )


DIRECTORY_LIMIT = 25


async def directory(
    db: Database, principal: Principal, *, q: str, unlinked_only: bool
) -> Directory:
    """Admin lookup for linking nurses: matches the name only (searching hidden fields such
    as email would reveal them), at most DIRECTORY_LIMIT results, audited."""
    async with db.unit_of_work(principal.rls()) as session:
        resource = Resource("employee", principal.org_id)
        await authorize(db, principal, Action.EMPLOYEE_DIRECTORY, resource)
        rows = await repository.directory(
            session, q=q, unlinked_only=unlinked_only, limit=DIRECTORY_LIMIT
        )
        await record(session, principal, "employee.directory", "employee", None,
                     {"result_count": len(rows)})  # fmt: skip
    return Directory(items=[
        DirectoryEntry(
            employee_id=row.id, name=f"{row.first_name} {row.last_name}", job_role=row.job_role,
            department=row.department, linked_user_id=row.linked_user_id,
        )
        for row in rows
    ])  # fmt: skip


async def replace_requirements(
    db: Database, principal: Principal, job_role: str, request: RequirementsUpdate
) -> list[Requirement]:
    """Replace a job role's required credentials (Compliance Officer); audited with the
    old and new credential types. Returns the new list, sorted by credential type."""
    async with db.unit_of_work(principal.rls()) as session:
        resource = Resource("required_credentials", principal.org_id)
        await authorize(db, principal, Action.REQUIRED_CREDENTIALS_MANAGE, resource)
        items = [item.model_dump() for item in request.items]
        old = await repository.replace_required_credentials(
            session, principal.org_id, job_role, items
        )
        new = sorted(request.items, key=lambda item: item.credential_type)
        await record(
            session, principal, "required_credentials.update", "required_credentials", job_role,
            {"old_credential_types": old,
             "new_credential_types": [item.credential_type for item in new]},
        )  # fmt: skip
    return new


async def required_for_job_role(
    db: Database, principal: Principal, job_role: str
) -> list[Requirement]:
    """The org's required credentials for `job_role`; 404 if it requires none."""
    async with db.unit_of_work(principal.rls()) as session:
        resource = Resource("required_credentials", principal.org_id)
        await authorize(db, principal, Action.REQUIRED_CREDENTIALS_READ, resource)
        rows = await repository.requirements(session, job_role)
    if not rows:
        raise AppError(ErrorCode.NOT_FOUND)
    return [Requirement(credential_type=r.credential_type, registry_check=r.registry_check)
            for r in rows]  # fmt: skip


async def job_roles(db: Database, principal: Principal) -> list[JobRole]:
    """Every job role in the org (from employees and requirements) with its number of
    required credentials, sorted by name."""
    async with db.unit_of_work(principal.rls()) as session:
        resource = Resource("required_credentials", principal.org_id)
        await authorize(db, principal, Action.REQUIRED_CREDENTIALS_READ, resource)
        rows = await repository.job_roles(session)
    return [JobRole(job_role=r.job_role, requirement_count=r.requirement_count) for r in rows]


async def update_employee(
    db: Database, principal: Principal, employee_id: uuid.UUID, request: UpdateRequest,
    cipher: FieldCipher,
) -> Employee:  # fmt: skip
    async with db.unit_of_work(principal.rls()) as session:
        row = await repository.get(session, employee_id, for_update=True)
        if row is None:
            raise AppError(ErrorCode.NOT_FOUND)
        await authorize(db, principal, Action.EMPLOYEE_UPDATE, _resource(row))
        if row.version != request.version:
            raise AppError(ErrorCode.VERSION_CONFLICT)

        current = (await _employee(row, cipher)).model_dump()
        sent = request.model_dump(include=request.model_fields_set - {"version"})
        changed = {field: value for field, value in sent.items() if value != current[field]}
        if not changed:
            return await _employee(row, cipher)
        changes = {k: v for k, v in changed.items() if k != "phone"}
        if "phone" in changed:
            phone = changed["phone"]
            context = _phone_context(row.org_id, row.id)
            changes["phone_enc"] = phone and cipher.encrypt(phone, context)
        try:
            async with session.begin_nested():
                updated = await repository.update(session, row.id, changes)
        except IntegrityError as exc:
            raise _duplicate_or_raise(exc) from None
        await record(session, principal, "employee.update", "employee", row.id,
                     {"field_count": len(changed)})  # fmt: skip
    return await _employee(updated, cipher)
