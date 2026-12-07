"""Documents API (API_SPEC.md §4). Rules live in the service."""

import hashlib
import re
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from starlette.datastructures import UploadFile

from app.authz.domain import Action
from app.authz.router import RequireAction
from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.core.idempotency import IdempotentRequest
from app.documents import service
from app.identity.domain import Principal

router = APIRouter(prefix="/v1/employees", tags=["documents"])

Uploader = Annotated[Principal, Depends(RequireAction(Action.DOCUMENT_UPLOAD))]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=200)]
_DOC_TYPE = re.compile(r"^[a-z0-9_]{1,64}$")
_FORM_OVERHEAD = 64 * 1024  # multipart boundaries, headers and the doc_type field


class UploadResponse(BaseModel):
    document_id: uuid.UUID
    run_id: uuid.UUID | None  # null until verification runs exist (M4)
    status: Literal["stored", "queued"]


def _too_large() -> AppError:
    return AppError(ErrorCode.FILE_TOO_LARGE)


@router.post(
    "/{employee_id}/documents",
    status_code=202,
    response_model=UploadResponse,
    openapi_extra={"requestBody": {"content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["file", "doc_type"],
        "properties": {"file": {"type": "string", "format": "binary"},
                       "doc_type": {"type": "string", "pattern": _DOC_TYPE.pattern}},
    }}}}},
)  # fmt: skip
async def upload_document(
    principal: Uploader, request: Request, employee_id: uuid.UUID, key: IdempotencyKey
) -> JSONResponse:
    """Upload a license or certificate (multipart `file` + `doc_type`) for an employee."""
    settings: Settings = request.app.state.settings
    limit = settings.upload_max_bytes
    # Refuse oversized bodies before any byte is parsed or spooled to disk.
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        raise AppError(ErrorCode.MALFORMED_REQUEST, "Send the file with a Content-Length.")
    if int(length) > limit + _FORM_OVERHEAD:
        raise _too_large()

    async with request.form(max_files=1, max_fields=1, max_part_size=1024) as form:
        upload, doc_type = form.get("file"), form.get("doc_type")
        if not isinstance(upload, UploadFile) or not isinstance(doc_type, str):
            raise AppError(ErrorCode.VALIDATION_FAILED, "Send a `file` and a `doc_type`.")
        if not _DOC_TYPE.match(doc_type):
            raise AppError(ErrorCode.VALIDATION_FAILED, "`doc_type` is not valid.")
        data = await upload.read(limit + 1)
    if len(data) > limit:
        raise _too_large()

    # Same key + same file and doc_type replays; a different file with the key is a 409.
    fingerprint = {"doc_type": doc_type, "sha256": hashlib.sha256(data).hexdigest()}
    idem = IdempotentRequest(key, f"{request.method} {request.url.path}", fingerprint)
    status, body = await service.upload(
        request.app.state.db, principal, employee_id, doc_type, data, idem,
        storage=request.app.state.storage, scanner=request.app.state.scanner,
        allowed_types=settings.upload_allowed_types,
    )  # fmt: skip
    return JSONResponse(body, status_code=status)


previews = APIRouter(prefix="/v1/documents", tags=["documents"])
Previewer = Annotated[Principal, Depends(RequireAction(Action.DOCUMENT_PREVIEW))]


@previews.get("/{document_id}/preview", response_class=Response)
async def preview_document(
    principal: Previewer, request: Request, document_id: uuid.UUID
) -> Response:
    """The document itself, for viewing in the browser. Never cached; scripts cannot run."""
    data, mime_type = await service.preview(
        request.app.state.db, principal, document_id, request.app.state.storage
    )
    return Response(data, media_type=mime_type, headers={
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f'inline; filename="document.{service.EXTENSIONS[mime_type]}"',
        "Content-Security-Policy": "sandbox; default-src 'none'",
    })  # fmt: skip
