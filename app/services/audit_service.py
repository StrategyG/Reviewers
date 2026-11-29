"""AuditService — append-only audit events (spec sections 5, 10).

Only INSERTs happen here. Nothing in the application updates or deletes
audit rows, and no API endpoint exposes mutation of the audit log.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType
from app.infra.db.session import SessionLocal
from app.models.audit import AuditEvent

logger = logging.getLogger(__name__)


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


def record_event_standalone(
    *,
    event_type: AuditEventType,
    user_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | str | None = None,
    detail: dict | None = None,
) -> bool:
    """Record one audit event in its own short transaction.

    Used when the caller's transaction is about to roll back (or has
    already failed) — a rate-limit refusal, a token-budget breach:
    the refusal itself must stay in the audit trail even though the
    refused call's work is discarded. Never raises: losing the audit
    row is logged, never fatal to the caller.
    """
    db = SessionLocal()
    try:
        record_event(
            db, event_type=event_type, user_id=user_id, project_id=project_id,
            entity_type=entity_type, entity_id=entity_id, detail=detail,
        )
        db.commit()
        return True
    except Exception:
        logger.warning(
            "standalone audit event %s not recorded", event_type.value,
            exc_info=True,
        )
        db.rollback()
        return False
    finally:
        db.close()
