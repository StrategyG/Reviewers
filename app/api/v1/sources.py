"""Source routes — upload, catalog, read, update, delete (Fase 1).

Upload is multipart/form-data: ``file`` + ``authority`` (mandatory) +
optional ``title`` / ``rights_note``. A JSON-only reference source can
be created instead with ``reference_url``.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.v1.deps import ProjectAccess, require_project_read, require_project_write
from app.domain.enums import SourceAuthority
from app.domain.errors import ValidationError
from app.infra.db.session import get_db
from app.schemas.source import SourceChunkResponse, SourceResponse, SourceUpdate
from app.services import source_service

router = APIRouter(prefix="/projects/{project_id}/sources", tags=["sources"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class ReferenceSourceCreate(BaseModel):
    title: str
    authority: SourceAuthority
    reference_url: str
    rights_note: str | None = None


@router.post("/upload", response_model=SourceResponse, status_code=201)
async def upload_source(
    file: UploadFile = File(...),
    authority: SourceAuthority = Form(...),
    title: str | None = Form(default=None),
    rights_note: str | None = Form(default=None),
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    # m1 (PR #1): read chunked and abort as soon as the 10 MB limit is
    # exceeded, instead of loading the whole file into RAM first.
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise ValidationError("file exceeds the 10 MB upload limit")
        chunks.append(chunk)
    data = b"".join(chunks)
    return source_service.add_file_source(
        db,
        project=access.project,
        actor=access.user,
        filename=file.filename or "file",
        data=data,
        title=title,
        authority=authority,
        rights_note=rights_note,
    )


@router.post("", response_model=SourceResponse, status_code=201)
def create_reference_source(
    payload: ReferenceSourceCreate,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    return source_service.add_reference_source(
        db,
        project=access.project,
        actor=access.user,
        title=payload.title,
        authority=payload.authority,
        reference_url=payload.reference_url,
        rights_note=payload.rights_note,
    )


@router.get("", response_model=list[SourceResponse])
def list_sources(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    return source_service.list_sources(db, project_id=access.project.id)


@router.get("/{source_id}", response_model=SourceResponse)
def get_source(
    source_id: uuid.UUID,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    return source_service.get_source(db, project_id=access.project.id, source_id=source_id)


@router.get("/{source_id}/chunks", response_model=list[SourceChunkResponse])
def list_chunks(
    source_id: uuid.UUID,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    source = source_service.get_source(db, project_id=access.project.id, source_id=source_id)
    return list(source.chunks)


@router.patch("/{source_id}", response_model=SourceResponse)
def update_source(
    source_id: uuid.UUID,
    payload: SourceUpdate,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    source = source_service.get_source(db, project_id=access.project.id, source_id=source_id)
    return source_service.update_source(
        db, project=access.project, actor=access.user, source=source,
        title=payload.title, authority=payload.authority, rights_note=payload.rights_note,
    )


@router.delete("/{source_id}", status_code=204)
def delete_source(
    source_id: uuid.UUID,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    source = source_service.get_source(db, project_id=access.project.id, source_id=source_id)
    source_service.remove_source(db, project=access.project, actor=access.user, source=source)
    return None
