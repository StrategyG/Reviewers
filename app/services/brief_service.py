"""BriefService — brief revisions (Fase 1).

Every save creates a new immutable BriefRevision with the full snapshot.
Incomplete briefs are allowed and stay DRAFT (spec sections 12, 15):
no field is required before saving.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType, BriefStatus
from app.domain.errors import NotFoundError
from app.models.brief import Brief, BriefRevision
from app.models.project import Project
from app.models.user import User
from app.schemas.brief import BriefContent
from app.services import audit_service


def get_brief(db: Session, *, project_id: uuid.UUID) -> Brief | None:
    return db.execute(select(Brief).where(Brief.project_id == project_id)).scalar_one_or_none()


def is_brief_complete(content: BriefContent) -> bool:
    """Completion rule (Fase 3, decision D19): a brief is COMPLETE
    when it states a purpose, an audience, a scope, at least one
    required deliverable, and either a project name or free-form text.
    Open questions / assumptions may still be outstanding — they are
    carried into generation as NEEDS_INPUT, not as incompleteness."""
    return bool(
        content.purpose and content.purpose.strip()
        and content.audience and content.audience.strip()
        and content.scope and content.scope.strip()
        and content.required_deliverables
        and (content.project_name or content.free_text)
    )


def save_brief(db: Session, *, project: Project, actor: User, content: BriefContent) -> Brief:
    """Create the brief if needed, then append a new revision (version+1)."""
    brief = get_brief(db, project_id=project.id)
    if brief is None:
        brief = Brief(project_id=project.id, status=BriefStatus.DRAFT)
        db.add(brief)
        db.flush()
        next_version = 1
    else:
        last = db.execute(
            select(BriefRevision.version)
            .where(BriefRevision.brief_id == brief.id)
            .order_by(BriefRevision.version.desc())
            .limit(1)
        ).scalar_one_or_none()
        next_version = (last or 0) + 1
    revision = BriefRevision(
        brief_id=brief.id,
        version=next_version,
        snapshot=content.model_dump(mode="json"),
        author_id=actor.id,
    )
    db.add(revision)
    db.flush()
    brief.current_revision_id = revision.id
    brief.status = BriefStatus.COMPLETE if is_brief_complete(content) else BriefStatus.DRAFT
    audit_service.record_event(
        db, event_type=AuditEventType.BRIEF_REVISION_CREATED, user_id=actor.id,
        project_id=project.id, entity_type="brief_revision", entity_id=revision.id,
        detail={"brief_id": str(brief.id), "version": next_version},
    )
    db.commit()
    db.refresh(brief)
    return brief


def complete_brief(db: Session, *, project: Project, actor: User) -> Brief:
    """Explicitly mark the active brief COMPLETE. Fails (422) when the
    completion rule is not met, listing the missing fields."""
    from app.domain.errors import ValidationError

    brief = get_brief(db, project_id=project.id)
    if brief is None or brief.current_revision is None:
        raise ValidationError("no brief revision exists to complete")
    content = BriefContent.model_validate(brief.current_revision.snapshot)
    missing = []
    if not (content.purpose or "").strip():
        missing.append("purpose")
    if not (content.audience or "").strip():
        missing.append("audience")
    if not (content.scope or "").strip():
        missing.append("scope")
    if not content.required_deliverables:
        missing.append("required_deliverables")
    if not (content.project_name or content.free_text):
        missing.append("project_name or free_text")
    if missing:
        raise ValidationError(
            "brief cannot be marked COMPLETE; missing required fields: " + ", ".join(missing)
        )
    brief.status = BriefStatus.COMPLETE
    audit_service.record_event(
        db, event_type=AuditEventType.BRIEF_COMPLETED, user_id=actor.id,
        project_id=project.id, entity_type="brief", entity_id=brief.id,
        detail={"version": brief.current_revision.version},
    )
    db.commit()
    db.refresh(brief)
    return brief


def list_revisions(db: Session, *, brief_id: uuid.UUID) -> list[BriefRevision]:
    return list(
        db.execute(
            select(BriefRevision)
            .where(BriefRevision.brief_id == brief_id)
            .order_by(BriefRevision.version)
        ).scalars().all()
    )


def get_revision(db: Session, *, brief_id: uuid.UUID, version: int) -> BriefRevision:
    revision = db.execute(
        select(BriefRevision).where(
            BriefRevision.brief_id == brief_id, BriefRevision.version == version
        )
    ).scalar_one_or_none()
    if revision is None:
        raise NotFoundError(f"brief revision v{version} not found")
    return revision
