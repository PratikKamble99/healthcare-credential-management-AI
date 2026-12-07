"""Employees API (API_SPEC.md §3). Rules live in the service."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request
from fastapi.responses import JSONResponse

from app.authz.domain import Action
from app.authz.router import RequireAction
from app.core.crypto import FieldCipher
from app.core.db import Database
from app.core.idempotency import IdempotentRequest
from app.employees import service
from app.employees.schemas import (
    CreateRequest,
    CreateResponse,
    Directory,
    Employee,
    EmployeeDetail,
    EmployeePage,
    EmployeeStatus,
    JobRoles,
    RequiredCredentials,
    RequirementsUpdate,
    UpdateRequest,
)
from app.identity.domain import Principal

router = APIRouter(prefix="/v1/employees", tags=["employees"])
job_roles_router = APIRouter(prefix="/v1/job-roles", tags=["employees"])
directory_router = APIRouter(prefix="/v1/admin/employee-directory", tags=["users"])

RequirementManager = Annotated[
    Principal, Depends(RequireAction(Action.REQUIRED_CREDENTIALS_MANAGE))
]
RequirementReader = Annotated[Principal, Depends(RequireAction(Action.REQUIRED_CREDENTIALS_READ))]
DirectoryReader = Annotated[Principal, Depends(RequireAction(Action.EMPLOYEE_DIRECTORY))]
Creator = Annotated[Principal, Depends(RequireAction(Action.EMPLOYEE_CREATE))]
Reader = Annotated[Principal, Depends(RequireAction(Action.EMPLOYEE_READ))]
Updater = Annotated[Principal, Depends(RequireAction(Action.EMPLOYEE_UPDATE))]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]
Filter = Annotated[str | None, Query(max_length=200)]


def _db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def _cipher(request: Request) -> FieldCipher:
    cipher: FieldCipher = request.app.state.cipher
    return cipher


@router.post("", status_code=201, response_model=CreateResponse)
async def create_employee(
    principal: Creator, request: Request, body: CreateRequest, key: IdempotencyKey
) -> JSONResponse:
    """Add an employee as `onboarding`."""
    idem = IdempotentRequest(
        key, f"{request.method} {request.url.path}", body.model_dump(mode="json")
    )
    status, saved = await service.create(_db(request), principal, body, idem, _cipher(request))
    return JSONResponse(saved, status_code=status)


@router.get("")
async def list_employees(
    principal: Reader,
    request: Request,
    status: EmployeeStatus | None = None,
    job_role: Filter = None,
    department: Filter = None,
    q: Filter = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Filter = None,
) -> EmployeePage:
    """Employees the caller may see, oldest first (a nurse sees only their own record)."""
    return await service.list_employees(
        _db(request), principal, status=status, job_role=job_role, department=department,
        q=q, limit=limit, cursor=cursor,
    )  # fmt: skip


@router.get("/{employee_id}")
async def get_employee(
    principal: Reader, request: Request, employee_id: uuid.UUID
) -> EmployeeDetail:
    """One employee with their credentials and missing credentials."""
    return await service.get_employee(_db(request), principal, employee_id, _cipher(request))


@router.patch("/{employee_id}")
async def update_employee(
    principal: Updater, request: Request, employee_id: uuid.UUID, body: UpdateRequest
) -> Employee:
    """Change fields (send the current `version`)."""
    return await service.update_employee(
        _db(request), principal, employee_id, body, _cipher(request)
    )


@job_roles_router.get("")
async def list_job_roles(principal: RequirementReader, request: Request) -> JobRoles:
    """Every job role in the org with its number of required credentials."""
    return JobRoles(items=await service.job_roles(_db(request), principal))


@job_roles_router.get("/{job_role}/required-credentials")
async def required_credentials(
    principal: RequirementReader,
    request: Request,
    job_role: Annotated[str, Path(max_length=100)],
) -> RequiredCredentials:
    """Credentials the org requires for a job role, with their registry-check flag."""
    return RequiredCredentials(
        items=await service.required_for_job_role(_db(request), principal, job_role)
    )


@directory_router.get("")
async def employee_directory(
    principal: DirectoryReader,
    request: Request,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    unlinked_only: bool = False,
) -> Directory:
    """Find employees by name to link a nurse account (name, job role, department only)."""
    return await service.directory(_db(request), principal, q=q, unlinked_only=unlinked_only)


@job_roles_router.put("/{job_role}/required-credentials")
async def replace_required_credentials(
    principal: RequirementManager,
    request: Request,
    job_role: Annotated[str, Path(min_length=1, max_length=100)],
    body: RequirementsUpdate,
) -> RequiredCredentials:
    """Replace a job role's required credentials (an empty list removes them all)."""
    items = await service.replace_requirements(_db(request), principal, job_role, body)
    return RequiredCredentials(items=items)
