"""Pydantic v2 schemas — brief + brief revisions.

A brief may be saved incomplete: every field is optional and the brief
stays DRAFT until explicitly completed in a later phase. Each save
creates a new immutable revision holding the full snapshot.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.domain.enums import BriefStatus


class BriefContent(BaseModel):
    """Free-form text + structured fields (spec section 12 brief intake)."""

    free_text: str | None = None
    project_name: str | None = None
    purpose: str | None = None
    background: str | None = None
    audience: str | None = None
    scope: str | None = None
    exclusions: str | None = None
    constraints: list[str] = []
    required_deliverables: list[str] = []
    formats: list[str] = []
    acceptance_criteria: list[str] = []
    open_questions: list[str] = []
    assumptions: list[str] = []
    language: str | None = None
    tone: str | None = None


class BriefRevisionResponse(BaseModel):
    id: uuid.UUID
    brief_id: uuid.UUID
    version: int
    snapshot: BriefContent
    author_id: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class BriefResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    status: BriefStatus
    current_revision_id: uuid.UUID | None
    current_revision: BriefRevisionResponse | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
