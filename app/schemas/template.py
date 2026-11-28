"""Pydantic schemas — templates and schemas (Fase 3, spec section 8)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.enums import TemplateScope


class TemplateCreate(BaseModel):
    scope: TemplateScope = TemplateScope.GLOBAL
    workspace_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=100)
    document_type: str = Field(default="REPORT", max_length=100)
    description: str | None = None
    content: dict


class TemplateRevisionCreate(BaseModel):
    content: dict


class TemplateRevisionResponse(BaseModel):
    id: uuid.UUID
    template_id: uuid.UUID
    version: int
    content: dict
    author_id: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class TemplateResponse(BaseModel):
    id: uuid.UUID
    scope: TemplateScope
    workspace_id: uuid.UUID | None
    project_id: uuid.UUID | None
    name: str
    document_type: str
    description: str | None
    current_revision_id: uuid.UUID | None
    current_revision: TemplateRevisionResponse | None = None
    created_by_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class SchemaField(BaseModel):
    name: str
    type: str  # string / integer / number / boolean / date / string_list
    required: bool = False
    allowed_values: list[str] | None = None
    constraints: dict | None = None


class SchemaCreate(BaseModel):
    scope: TemplateScope = TemplateScope.GLOBAL
    workspace_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    fields: list[SchemaField]


class SchemaRevisionCreate(BaseModel):
    fields: list[SchemaField]


class SchemaRevisionResponse(BaseModel):
    id: uuid.UUID
    schema_id: uuid.UUID
    version: int
    fields: list[dict]
    author_id: uuid.UUID
    created_at: datetime

    model_config = {"from_attributes": True}


class SchemaResponse(BaseModel):
    id: uuid.UUID
    scope: TemplateScope
    workspace_id: uuid.UUID | None
    project_id: uuid.UUID | None
    name: str
    description: str | None
    current_revision_id: uuid.UUID | None
    current_revision: SchemaRevisionResponse | None = None
    created_by_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
