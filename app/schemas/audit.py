"""Pydantic v2 schemas — audit events."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.domain.enums import AuditEventType


class AuditEventResponse(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    user_id: uuid.UUID | None
    event_type: AuditEventType
    entity_type: str | None
    entity_id: str | None
    detail: dict
    created_at: datetime

    model_config = {"from_attributes": True}
