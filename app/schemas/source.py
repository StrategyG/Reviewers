"""Pydantic v2 schemas — sources."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.domain.enums import ExtractionStatus, SourceAuthority


class SourceResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    authority: SourceAuthority
    filename: str | None
    locator: str
    mime_type: str | None
    size_bytes: int
    sha256: str | None
    extraction_status: ExtractionStatus
    rights_note: str | None
    uploaded_by_id: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class SourceUpdate(BaseModel):
    title: str | None = None
    authority: SourceAuthority | None = None
    rights_note: str | None = None


class SourceChunkResponse(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    chunk_index: int
    text: str
    char_start: int
    char_end: int

    model_config = {"from_attributes": True}
