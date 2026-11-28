"""SourceService — upload, catalog, authority, extraction (Fase 1).

Rules (spec sections 3, 5, 14):
- Authority classification is mandatory on every source.
- Files are capped at ``settings.max_upload_bytes`` (10 MB) and
  executable/dangerous extensions are rejected before any byte is stored.
- SHA-256, size, and MIME are computed from the actual bytes.
- Text-like content (txt/md/json/csv and other text/*) is extracted and
  chunked (1,000 characters per chunk, with character locators).
  Binary formats (pdf/docx/...) are stored with extraction_status
  UNSUPPORTED — never silently claimed as extracted.
- Source content is DATA: it is stored verbatim and chunked, and it is
  never interpreted as instructions. No function in this service (or
  anywhere in Fase 1) reads source text to decide permissions, policy,
  or configuration. That invariant is covered by test scenario 3.
"""

from __future__ import annotations

import hashlib
import mimetypes
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.domain.enums import AuditEventType, ExtractionStatus
from app.domain.errors import NotFoundError, ValidationError
from app.infra.storage import LocalStorageAdapter, sanitize_filename
from app.models.project import Project
from app.models.source import Source, SourceChunk
from app.models.user import User
from app.services import audit_service

# Extensions that must never be accepted as uploaded sources.
BLOCKED_EXTENSIONS = frozenset({
    ".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".dll", ".so", ".dylib",
    ".bin", ".sh", ".bash", ".zsh", ".ps1", ".jar", ".war", ".apk", ".app",
    ".vbs", ".js", ".py", ".php", ".pl", ".rb", ".elf",
})

# Extensions whose content is plain text and safe to extract in Fase 1.
TEXT_EXTENSIONS = frozenset({".txt", ".md", ".markdown", ".json", ".csv", ".tsv", ".xml", ".yaml", ".yml"})

CHUNK_SIZE = 1000


def _extension(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def validate_upload(*, filename: str, size_bytes: int) -> None:
    if size_bytes > settings.max_upload_bytes:
        raise ValidationError(
            f"file exceeds the {settings.max_upload_bytes} byte upload limit"
        )
    ext = _extension(filename)
    if ext in BLOCKED_EXTENSIONS:
        raise ValidationError(f"file type {ext} is not allowed")


def _extract_text(data: bytes, filename: str) -> tuple[str | None, ExtractionStatus]:
    """Return (text, status). Binary formats are UNSUPPORTED, never faked."""
    ext = _extension(filename)
    if ext in TEXT_EXTENSIONS:
        try:
            return data.decode("utf-8"), ExtractionStatus.EXTRACTED
        except UnicodeDecodeError:
            return None, ExtractionStatus.FAILED
    mime, _ = mimetypes.guess_type(filename)
    if mime and mime.startswith("text/"):
        try:
            return data.decode("utf-8"), ExtractionStatus.EXTRACTED
        except UnicodeDecodeError:
            return None, ExtractionStatus.FAILED
    return None, ExtractionStatus.UNSUPPORTED


def _chunk_text(db: Session, *, source: Source, text: str) -> int:
    """Split extracted text into fixed-size chunks with locators."""
    count = 0
    for index, start in enumerate(range(0, len(text), CHUNK_SIZE)):
        end = min(start + CHUNK_SIZE, len(text))
        db.add(SourceChunk(
            source_id=source.id,
            chunk_index=index,
            text=text[start:end],
            char_start=start,
            char_end=end,
        ))
        count += 1
    return count


def add_file_source(
    db: Session,
    *,
    project: Project,
    actor: User,
    filename: str,
    data: bytes,
    title: str | None,
    authority,
    rights_note: str | None = None,
    storage: LocalStorageAdapter | None = None,
) -> Source:
    validate_upload(filename=filename, size_bytes=len(data))
    storage = storage or LocalStorageAdapter()
    source_id = uuid.uuid4()
    safe_name = sanitize_filename(filename)
    locator = storage.save(project_id=str(project.id), source_id=str(source_id), data=data)
    mime_type, _ = mimetypes.guess_type(safe_name)
    text, extraction_status = _extract_text(data, safe_name)
    source = Source(
        id=source_id,
        project_id=project.id,
        title=title or safe_name,
        authority=authority,
        filename=safe_name,
        locator=locator,
        mime_type=mime_type or "application/octet-stream",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        extraction_status=extraction_status,
        rights_note=rights_note,
        uploaded_by_id=actor.id,
    )
    db.add(source)
    db.flush()
    if text is not None:
        _chunk_text(db, source=source, text=text)
    audit_service.record_event(
        db, event_type=AuditEventType.SOURCE_ADDED, user_id=actor.id,
        project_id=project.id, entity_type="source", entity_id=source.id,
        detail={"title": source.title, "authority": authority.value, "sha256": source.sha256},
    )
    db.commit()
    db.refresh(source)
    return source


def add_reference_source(
    db: Session,
    *,
    project: Project,
    actor: User,
    title: str,
    authority,
    reference_url: str,
    rights_note: str | None = None,
) -> Source:
    """A source that points at an external location (no file uploaded)."""
    source = Source(
        project_id=project.id,
        title=title,
        authority=authority,
        filename=None,
        locator=reference_url,
        mime_type=None,
        size_bytes=0,
        sha256=None,
        extraction_status=ExtractionStatus.UNSUPPORTED,
        rights_note=rights_note,
        uploaded_by_id=actor.id,
    )
    db.add(source)
    db.flush()
    audit_service.record_event(
        db, event_type=AuditEventType.SOURCE_ADDED, user_id=actor.id,
        project_id=project.id, entity_type="source", entity_id=source.id,
        detail={"title": title, "authority": authority.value, "reference": True},
    )
    db.commit()
    db.refresh(source)
    return source


def list_sources(db: Session, *, project_id: uuid.UUID) -> list[Source]:
    return list(
        db.execute(
            select(Source).where(Source.project_id == project_id).order_by(Source.created_at)
        ).scalars().all()
    )


def get_source(db: Session, *, project_id: uuid.UUID, source_id: uuid.UUID) -> Source:
    source = db.execute(
        select(Source).where(Source.id == source_id, Source.project_id == project_id)
    ).scalar_one_or_none()
    if source is None:
        raise NotFoundError("source not found")
    return source


def update_source(
    db: Session, *, project: Project, actor: User, source: Source,
    title: str | None, authority, rights_note: str | None,
) -> Source:
    changed: dict = {}
    if title is not None and title != source.title:
        source.title = title
        changed["title"] = title
    if authority is not None and authority != source.authority:
        source.authority = authority
        changed["authority"] = authority.value
    if rights_note is not None and rights_note != source.rights_note:
        source.rights_note = rights_note
        changed["rights_note"] = rights_note
    if changed:
        audit_service.record_event(
            db, event_type=AuditEventType.SOURCE_UPDATED, user_id=actor.id,
            project_id=project.id, entity_type="source", entity_id=source.id, detail=changed,
        )
        db.commit()
        db.refresh(source)
    return source


def remove_source(
    db: Session, *, project: Project, actor: User, source: Source,
    storage: LocalStorageAdapter | None = None,
) -> None:
    # Only delete the stored file for uploaded sources (locator is a
    # relative storage path); URL references have no stored file.
    if source.filename is not None:
        (storage or LocalStorageAdapter()).delete(source.locator)
    audit_service.record_event(
        db, event_type=AuditEventType.SOURCE_REMOVED, user_id=actor.id,
        project_id=project.id, entity_type="source", entity_id=source.id,
        detail={"title": source.title, "sha256": source.sha256},
    )
    db.delete(source)
    db.commit()
