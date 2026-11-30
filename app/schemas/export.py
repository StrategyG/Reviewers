"""Pydantic schemas — export packages (Fase 5, spec sections 11, 13)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class ExportCreateRequest(BaseModel):
    # Exact documents to export. Omit to export every document of the
    # approved plan that is ready (required documents must all be
    # ready; optional documents that are not ready are excluded and
    # listed, never silently included).
    document_ids: list[uuid.UUID] | None = None
    # Idempotency key: repeating the create with the same key + project
    # returns the original package instead of a new version.
    idempotency_key: str | None = Field(default=None, max_length=128)
    # Only "zip" is supported in this version (spec 11).
    package_format: str = "zip"


class ExportDocumentEntry(BaseModel):
    document_id: str
    document_code: str
    node_id: str
    title: str
    path: str
    format: str
    revision_id: str
    revision_version: int
    status: str
    sha256: str
    size_bytes: int


class ExportResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    plan_id: uuid.UUID | None
    plan_version: int | None
    version: int
    status: str
    integrity_status: str
    file_name: str
    size_bytes: int
    sha256: str
    app_version: str
    validation_status: str
    documents: list[ExportDocumentEntry]
    excluded_documents: list[dict] = []
    warnings: list[dict]
    waivers: list[dict]
    created_by_id: uuid.UUID
    created_at: datetime
    # Google Drive copy of this package (null when Drive is not
    # configured or the upload failed — the local ZIP is the source
    # of truth either way).
    drive_file_id: str | None = None
    drive_web_link: str | None = None
    drive_uploaded_at: datetime | None = None
    # Outcome of the Drive step for the call that just created this
    # package (uploaded / failed / disabled / skipped /
    # already_uploaded / not_uploaded). None on plain reads.
    drive_upload: dict | None = None
    # Full manifest snapshot (detail endpoint only; the list endpoint
    # uses the same shape with manifest=None to keep payloads small).
    manifest: dict | None = None
    # ZIP tree (archive member paths) for the UI preview.
    tree: list[str] = []

    model_config = {"from_attributes": True}


class OpsStatusResponse(BaseModel):
    app_version: str
    database: str
    projects: int
    documents: int
    exports: int
    jobs: dict[str, int]
    queue_depth: int
    # Worker queue (Item A): "redis" when a Redis queue is reachable
    # (batch jobs are processed by `python -m app.worker`),
    # "in-process" when batch jobs run synchronously in the API
    # process. redis_queue_depth is the total payloads waiting across
    # the per-project queues (R1.1) plus the legacy queue, None when
    # Redis is not configured/unreachable.
    queue_mode: str = "in-process"
    redis_queue_depth: int | None = None
    storage: dict
