"""AuditService — append-only audit events (spec sections 5, 10).

Only INSERTs happen here. Nothing in the application updates or deletes
audit rows, and no API endpoint exposes mutation of the audit log.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType
from app.models.audit import AuditEvent


def record_event(
    db: Session,
    *,
    event_type: AuditEventType,
    user_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    detail: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        event_type=event_type,
        user_id=user_id,
        project_id=project_id,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        detail=detail or {},
    )
    db.add(event)
    return event
