"""R5.4 wiring: durable template lifecycle state.

The branch's ``TemplateLifecycleRegistry`` is pure in-memory logic:
it cannot survive across MCP stdio calls (a fresh server process is
spawned per call), so on its own ``deprecate`` would be forgotten by
the next call. This module is the durable store — it hydrates a
registry from ``template_lifecycle`` rows, applies the transition
through the registry (so the transition rules live in exactly one
place), and persists the resulting record. Every function takes a
session; callers commit.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType, TemplateLifecycleState
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.models.template import Template, TemplateLifecycle, TemplateRevision
from app.services import audit_service
from app.services.governance_service import TemplateLifecycleRegistry


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _load_template(db: Session, template_id: uuid.UUID) -> Template:
    template = db.get(Template, template_id)
    if template is None:
        raise NotFoundError("template not found")
    return template


def _hydrate(db: Session, template: Template) -> TemplateLifecycleRegistry:
    """Build a registry from the template's revisions + stored rows."""
    revisions = db.execute(
        select(TemplateRevision).where(
            TemplateRevision.template_id == template.id)
    ).scalars().all()
    rows = {
        row.version: row
        for row in db.execute(
            select(TemplateLifecycle).where(
                TemplateLifecycle.template_id == template.id)
        ).scalars().all()
    }
    registry = TemplateLifecycleRegistry()
    for revision in revisions:
        stored = rows.get(revision.version)
        if stored is None:
            registry.register_version(str(template.id), str(revision.version))
        else:
            registry.restore_record(
                str(template.id), str(revision.version),
                state=stored.state,
                replaced_by_version=(
                    str(stored.replaced_by_version)
                    if stored.replaced_by_version is not None else None),
                migration_guide=stored.migration_guide,
            )
    return registry


def _persist(db: Session, *, template_id: uuid.UUID, version: int,
             state: TemplateLifecycleState,
             replaced_by_version: int | None,
             migration_guide: str | None,
             actor_id: uuid.UUID | None) -> None:
    row = db.execute(
        select(TemplateLifecycle).where(
            TemplateLifecycle.template_id == template_id,
            TemplateLifecycle.version == version)
    ).scalars().first()
    if row is None:
        row = TemplateLifecycle(
            template_id=template_id, version=version, state=state,
            replaced_by_version=replaced_by_version,
            migration_guide=migration_guide, updated_by_id=actor_id,
        )
        db.add(row)
    else:
        row.state = state
        row.replaced_by_version = replaced_by_version
        row.migration_guide = migration_guide
        row.updated_by_id = actor_id
        row.updated_at = _utcnow()
    db.flush()


def _audit(db: Session, *, event_type: AuditEventType, template: Template,
           actor_id: uuid.UUID | None, detail: dict) -> None:
    audit_service.record_event(
        db, event_type=event_type, user_id=actor_id,
        project_id=template.project_id, entity_type="template",
        entity_id=str(template.id), detail=detail,
    )


def list_lifecycle(db: Session, *, template_id: uuid.UUID) -> list[dict]:
    """Every revision of the template with its lifecycle state."""
    template = _load_template(db, template_id)
    registry = _hydrate(db, template)
    versions = db.execute(
        select(TemplateRevision.version).where(
            TemplateRevision.template_id == template.id)
        .order_by(TemplateRevision.version)
    ).scalars().all()
    return [
        registry.get_migration_guide(str(template.id), str(version))
        for version in versions
    ]


def get_migration_guide(db: Session, *, template_id: uuid.UUID,
                        version: int) -> dict:
    """The lifecycle record for one revision (404 when unknown)."""
    template = _load_template(db, template_id)
    registry = _hydrate(db, template)
    try:
        return registry.get_migration_guide(str(template.id), str(version))
    except KeyError:
        raise NotFoundError("template version not found") from None


def deprecate_template_version(
    db: Session, *, template_id: uuid.UUID, version: int,
    replaced_by_version: int, migration_guide: str,
    actor_id: uuid.UUID | None,
) -> dict:
    """Deprecate one revision: ACTIVE -> DEPRECATED.

    Requires the revision AND the replacement revision to exist, and
    a non-empty migration guide. Audited as ``template.deprecated``.
    Caller commits.
    """
    template = _load_template(db, template_id)
    versions = set(db.execute(
        select(TemplateRevision.version).where(
            TemplateRevision.template_id == template.id)
    ).scalars().all())
    if version not in versions:
        raise NotFoundError("template version not found")
    if replaced_by_version not in versions:
        raise NotFoundError("replacement template version not found")
    registry = _hydrate(db, template)
    try:
        record = registry.deprecate_version(
            str(template.id), str(version),
            replaced_by_version=str(replaced_by_version),
            migration_guide=migration_guide,
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from None
    _persist(
        db, template_id=template.id, version=version,
        state=record.state,
        replaced_by_version=replaced_by_version,
        migration_guide=record.migration_guide,
        actor_id=actor_id,
    )
    _audit(db, event_type=AuditEventType.TEMPLATE_DEPRECATED,
           template=template, actor_id=actor_id, detail={
               "version": version,
               "replaced_by_version": replaced_by_version,
               "migration_guide": record.migration_guide,
           })
    return record.to_dict()


def retire_template_version(
    db: Session, *, template_id: uuid.UUID, version: int,
    actor_id: uuid.UUID | None,
) -> dict:
    """Retire one revision: DEPRECATED -> RETIRED.

    A revision that was never deprecated cannot be retired (the
    operator must deprecate it first, with a replacement + guide).
    Audited as ``template.retired``. Caller commits.
    """
    template = _load_template(db, template_id)
    registry = _hydrate(db, template)
    try:
        record = registry.retire_version(str(template.id), str(version))
    except KeyError:
        raise NotFoundError("template version not found") from None
    except ValueError as exc:
        raise ConflictError(str(exc)) from None
    _persist(
        db, template_id=template.id, version=version,
        state=record.state,
        replaced_by_version=(
            int(record.replaced_by_version)
            if record.replaced_by_version is not None else None),
        migration_guide=record.migration_guide,
        actor_id=actor_id,
    )
    _audit(db, event_type=AuditEventType.TEMPLATE_RETIRED,
           template=template, actor_id=actor_id, detail={
               "version": version,
               "previous_state": TemplateLifecycleState.DEPRECATED.value,
           })
    return record.to_dict()
