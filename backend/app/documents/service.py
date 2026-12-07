"""Document upload (PRD F3, SECURITY.md §Uploads, ARCHITECTURE.md §5.1).

Checks run before anything is stored: real file type (415), malware scan (422
`file_rejected`). The size limit (413) is enforced while the request is read (router).
Then, in one transaction: the employee must be visible to the caller (404 otherwise), the
same file for the same employee is linked instead of stored twice, the bytes go to
storage under a random key, and the row and audit event are written.

ponytail: until M4 there is no verification run: `run_id` is null and `status` "stored".
M4 creates the run and its outbox job in this same transaction.
"""

import hashlib
import uuid

from sqlalchemy import text

from app.audit.service import record
from app.authz.domain import Action, Resource
from app.authz.service import authorize
from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.core.idempotency import IdempotentRequest, Stored
from app.documents.checks import MalwareScanner, sniff_type
from app.documents.storage import DocumentStorage, new_key
from app.identity.domain import Principal

_EMPLOYEE = text("SELECT id, org_id FROM employees WHERE id = :id")
_SAME_FILE = text(
    "SELECT id FROM documents WHERE employee_id = :employee_id AND sha256 = :sha256"
    " ORDER BY created_at LIMIT 1"
)
_INSERT = text(
    "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type, storage_key,"
    " sha256, mime_type, size_bytes) VALUES (:id, :org_id, :employee_id, :uploaded_by,"
    " :doc_type, :storage_key, :sha256, :mime_type, :size_bytes)"
)


async def upload(
    db: Database, principal: Principal, employee_id: uuid.UUID, doc_type: str, data: bytes,
    idem: IdempotentRequest, *, storage: DocumentStorage, scanner: MalwareScanner,
    allowed_types: list[str],
) -> Stored:  # fmt: skip
    mime_type = sniff_type(data)
    if mime_type is None or mime_type not in allowed_types:
        raise AppError(ErrorCode.FILE_TYPE_NOT_ALLOWED)
    if not await scanner.is_clean(data):
        raise AppError(ErrorCode.FILE_REJECTED)
    sha256 = hashlib.sha256(data).hexdigest()

    async with db.unit_of_work(principal.rls()) as session:
        if (saved := await idem.replay(session, principal)) is not None:
            return saved
        employee = (await session.execute(_EMPLOYEE, {"id": employee_id})).one_or_none()
        if employee is None:  # missing or another org (RLS)
            raise AppError(ErrorCode.NOT_FOUND)
        target = Resource("document", employee.org_id, employee_id=employee.id)
        await authorize(db, principal, Action.DOCUMENT_UPLOAD, target)

        params = {"employee_id": employee.id, "sha256": sha256}
        document_id = (await session.execute(_SAME_FILE, params)).scalar_one_or_none()
        if document_id is None:  # a new file: store it, then record it
            document_id, key = uuid.uuid4(), new_key(principal.org_id)
            await storage.put(key, data, mime_type)
            await session.execute(_INSERT, {
                "id": document_id, "org_id": principal.org_id, "employee_id": employee.id,
                "uploaded_by": principal.user_id, "doc_type": doc_type, "storage_key": key,
                "sha256": sha256, "mime_type": mime_type, "size_bytes": len(data),
            })  # fmt: skip
        await record(session, principal, "document.upload", "document", document_id,
                     {"byte_count": len(data)})  # fmt: skip
        body = {"document_id": document_id, "run_id": None, "status": "stored"}
        return await idem.store(session, principal, 202, body)


_DOCUMENT = text(
    "SELECT id, org_id, employee_id, storage_key, mime_type FROM documents WHERE id = :id"
)
EXTENSIONS = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


async def preview(
    db: Database, principal: Principal, document_id: uuid.UUID, storage: DocumentStorage
) -> tuple[bytes, str]:
    """The document's bytes and type, audited as `document.preview`. 404 if the caller may
    not see it (RLS), 503 if storage fails (then nothing is audited)."""
    async with db.unit_of_work(principal.rls()) as session:
        row = (await session.execute(_DOCUMENT, {"id": document_id})).one_or_none()
        if row is None:  # missing, another org, or another nurse's document (RLS)
            raise AppError(ErrorCode.NOT_FOUND)
        target = Resource("document", row.org_id, id=row.id, employee_id=row.employee_id)
        await authorize(db, principal, Action.DOCUMENT_PREVIEW, target)
        data = await storage.get(row.storage_key)
        await record(session, principal, "document.preview", "document", row.id)
    return data, str(row.mime_type)
