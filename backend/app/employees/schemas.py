"""Request and response models for employees (API_SPEC.md §3)."""

import uuid
from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.credentials.service import CredentialItem
from app.users.schemas import Email

EmployeeStatus = Literal["onboarding", "active", "inactive"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Phone = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=30, pattern=r"^\+?[0-9 ()\-.]+$"
    ),
]
Npi = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{10}$")]

# Fields that may never be null; PATCH may leave them out but not clear them.
REQUIRED_FIELDS = ("first_name", "last_name", "email", "job_role", "status")


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateRequest(_Request):
    first_name: Name
    last_name: Name
    email: Email
    phone: Phone | None = None
    job_role: Label
    department: Label | None = None
    hire_date: date | None = None
    npi: Npi | None = None


class UpdateRequest(_Request):
    first_name: Name | None = None
    last_name: Name | None = None
    email: Email | None = None
    phone: Phone | None = None
    job_role: Label | None = None
    department: Label | None = None
    hire_date: date | None = None
    npi: Npi | None = None
    status: EmployeeStatus | None = None
    version: int

    @model_validator(mode="after")
    def _required_fields_stay_set(self) -> Self:
        cleared = [
            f for f in REQUIRED_FIELDS if f in self.model_fields_set and getattr(self, f) is None
        ]
        if cleared:
            raise ValueError(f"{', '.join(cleared)} cannot be empty")
        return self


class Employee(BaseModel):
    id: uuid.UUID
    first_name: str
    last_name: str
    email: str
    phone: str | None
    job_role: str
    department: str | None
    npi: str | None
    hire_date: date | None
    status: EmployeeStatus
    version: int


class EmployeeListItem(BaseModel):
    id: uuid.UUID
    name: str
    job_role: str
    department: str | None
    status: EmployeeStatus
    compliance_status: str | None = None  # null until verification exists (M4)


class EmployeePage(BaseModel):
    items: list[EmployeeListItem]
    next_cursor: str | None


class EmployeeDetail(BaseModel):
    employee: Employee
    credentials: list[CredentialItem] = []
    missing_credentials: list[str] = []  # required for the job role and not held (verified)


class DirectoryEntry(BaseModel):
    """What an Admin may see of an employee: no contact details, NPI or credentials."""

    employee_id: uuid.UUID
    name: str
    job_role: str
    department: str | None
    linked_user_id: uuid.UUID | None


class Directory(BaseModel):
    items: list[DirectoryEntry]


CredentialType = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,64}$")]


class Requirement(_Request):
    credential_type: CredentialType
    registry_check: bool = False


class RequirementsUpdate(_Request):
    """The job role's whole list; an empty list removes every requirement."""

    items: Annotated[list[Requirement], Field(max_length=50)]

    @model_validator(mode="after")
    def _no_duplicates(self) -> Self:
        types = [item.credential_type for item in self.items]
        if len(types) != len(set(types)):
            raise ValueError("each credential_type may appear once")
        return self


class RequiredCredentials(BaseModel):
    items: list[Requirement]  # sorted by credential type


class JobRole(BaseModel):
    job_role: str
    requirement_count: int


class JobRoles(BaseModel):
    items: list[JobRole]  # sorted by job role


class CreateResponse(BaseModel):
    id: uuid.UUID
    status: Literal["onboarding"]
    version: int
