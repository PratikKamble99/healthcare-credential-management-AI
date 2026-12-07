"""Approvals API shapes (API_SPEC.md §5)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

ApprovalStatus = Literal["pending", "approved", "rejected", "edited", "cancelled", "expired"]
ReviewKind = Literal["low_confidence", "failed_verification", "report_signoff"]


class Subject(BaseModel):
    run_id: uuid.UUID | None
    report_id: uuid.UUID | None = None  # with compliance reports (M8)
    employee_name: str | None


class ApprovalListItem(BaseModel):
    id: uuid.UUID
    kind: str
    subject: Subject
    created_at: datetime
    expires_at: datetime | None


class ApprovalPage(BaseModel):
    items: list[ApprovalListItem]
    next_cursor: str | None


class CheckItem(BaseModel):
    check_name: str
    source: str
    result: str
    detail: dict[str, Any]


class ApprovalDetail(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    allowed_actions: list[str]
    run_id: uuid.UUID | None
    document_id: uuid.UUID | None = None
    checks: list[CheckItem] | None = None
    # As the graph that paused put them in the approval's payload (T5.3), when present.
    extraction: dict[str, Any] | None = None
    field_confidence: dict[str, Any] | None = None
    low_fields: list[str] | None = None
    ocr_boxes: Any = None
    registry_result: dict[str, Any] | None = None
    report_id: uuid.UUID | None = None


Text = Annotated[str, StringConstraints(max_length=2000)]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Annotated[str, StringConstraints(min_length=1, max_length=50)]
    edits: dict[Annotated[str, StringConstraints(max_length=50)], Text | None] | None = None
    comment: Text | None = None


class DecisionResponse(BaseModel):
    approval_status: str
    subject_status: str | None
