"""Pydantic v2 schemas — projects, workspaces, members."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import ProjectState, Role


class WorkspaceResponse(BaseModel):
    id: uuid.UUID
    name: str
    owner_id: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    workspace_id: uuid.UUID | None = None  # defaults to caller's personal workspace


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    state: ProjectState | None = None  # Fase 1: only ARCHIVED / restore-to-SETUP


class ProjectResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str | None
    state: ProjectState
    created_by_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class MemberCreate(BaseModel):
    user_id: uuid.UUID | None = None
    email: str | None = None  # either user_id or email must be given
    role: Role


class MemberUpdate(BaseModel):
    role: Role


class MemberResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    user_id: uuid.UUID
    email: str | None = None
    role: Role
    created_at: datetime

    model_config = {"from_attributes": True}
