"""Pydantic schemas — documents, document revisions, generation jobs
(Fase 3, spec sections 5, 7, 11, 13)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import (
    DocumentStatus,
    GenerationEngine,
    GenerationJobKind,
    GenerationJobStatus,
    GenerationMode,
)


class GenerateRequest(BaseModel):
    """Single-document generation request (spec 13).

    ``engine`` defaults to ``template`` — the deterministic local draft
    generator. ``engine='provider'`` requires a configured provider
    adapter; without one it fails with a clear 503 and no content.
    """

    mode: GenerationMode = GenerationMode.CREATE
    engine: GenerationEngine = GenerationEngine.TEMPLATE
    provider_name: str | None = None
    instruction: str | None = None
    section: str | None = None
    target_format: str | None = None
    target_revision_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None
    template_version: int | None = None
    schema_id: uuid.UUID | None = None
    schema_version: int | None = None
    # Explicit, documented exception to the approved-plan gate.
    allow_unapproved_plan: bool = False


class ReviseRequest(BaseModel):
    instruction: str
    target_revision_id: uuid.UUID | None = None
    section: str | None = None
    engine: GenerationEngine = GenerationEngine.TEMPLATE
    provider_name: str | None = None


class BatchGenerateRequest(BaseModel):
    node_ids: list[str] | None = None
    engine: GenerationEngine = GenerationEngine.TEMPLATE
    provider_name: str | None = None
    instruction: str | None = None
    template_id: uuid.UUID | None = None
    template_version: int | None = None
    # Process at most this many documents, then PAUSE the job (resumable).
    stop_after: int | None = Field(default=None, ge=1)
    allow_unapproved_plan: bool = False


class DocumentRevisionResponse(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    version: int
    content: str
    format: str
    status: DocumentStatus
    generation_mode: GenerationMode
    generation_engine: GenerationEngine
    provider_name: str | None
    provider_model: str | None
    provider_request_id: str | None
    generation_job_id: uuid.UUID | None
    plan_id: uuid.UUID | None
    plan_version: int | None
    brief_revision_id: uuid.UUID | None
    template_id: uuid.UUID | None
    template_version: int | None
    schema_id: uuid.UUID | None
    schema_version: int | None
    source_refs: list[dict]
    depends_on: list[dict]
    provenance: dict
    instruction: str | None
    created_by_id: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class DocumentResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    plan_id: uuid.UUID
    node_id: str
    document_id: str
    path: str
    title: str
    format: str
    status: DocumentStatus
    current_revision_id: uuid.UUID | None
    current_revision: DocumentRevisionResponse | None = None
    created_by_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class GenerationJobResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    kind: GenerationJobKind
    mode: GenerationMode
    status: GenerationJobStatus
    engine: GenerationEngine
    provider_name: str | None
    provider_model: str | None
    plan_id: uuid.UUID | None
    target_document_id: uuid.UUID | None
    node_ids: list[str]
    items: list[dict]
    context_log: dict
    parameters: dict
    instruction: str | None
    attempts: int
    max_attempts: int
    cancel_requested: bool
    result_revision_id: uuid.UUID | None
    error_code: str | None
    error_message: str | None
    created_by_id: uuid.UUID
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
