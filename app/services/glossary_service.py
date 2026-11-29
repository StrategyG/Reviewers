"""Plan-glossary service (M5; ROADMAP R2.2 / MCP_ROADMAP M5).

The shared term list of one plan: one canonical definition (and an
optional canonical value) per term. Validation layer C checks every
document against this list, so the glossary is the plan's single
source of truth for what a term means and which number must agree
wherever the term is used.

A term's spelling is immutable once created (rename = remove +
add); its definition and canonical value are updatable — agreeing
one definition is the human decision that resolves a
VAL-TERM-CONFLICT, so the update path is the one a reviewer uses.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.models.glossary import GlossaryTerm, normalize_term
from app.models.plan import DocumentPlan
from app.models.user import User
from app.services import audit_service


def list_terms(db: Session, *, plan: DocumentPlan) -> list[GlossaryTerm]:
    """All glossary terms of a plan, alphabetical by term."""
    return list(db.execute(
        select(GlossaryTerm).where(GlossaryTerm.plan_id == plan.id)
        .order_by(GlossaryTerm.term_norm)
    ).scalars().all())


def get_term(db: Session, *, term_id: uuid.UUID) -> GlossaryTerm:
    term = db.get(GlossaryTerm, term_id)
    if term is None:
        raise NotFoundError(f"glossary term '{term_id}' not found")
    return term


def add_term(
    db: Session, *, plan: DocumentPlan, actor: User,
    term: str, definition: str, canonical_value: str | None = None,
) -> GlossaryTerm:
    """Add one term to a plan's glossary. Duplicate (normalized)
    terms are a conflict — one term has one canonical definition."""
    term = (term or "").strip()
    definition = (definition or "").strip()
    if not term:
        raise ValidationError("glossary term must not be empty")
    if not definition:
        raise ValidationError("glossary term definition must not be empty")
    if len(term) > 255:
        raise ValidationError("glossary term is too long (max 255 characters)")
    term_norm = normalize_term(term)
    existing = db.execute(
        select(GlossaryTerm).where(
            GlossaryTerm.plan_id == plan.id, GlossaryTerm.term_norm == term_norm
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(
            f"glossary term '{term}' already exists in this plan "
            f"(definition: {existing.definition!r}); update it instead of adding a duplicate"
        )
    row = GlossaryTerm(
        plan_id=plan.id, term=term, term_norm=term_norm, definition=definition,
        canonical_value=(canonical_value or "").strip() or None,
        created_by_id=actor.id,
    )
    db.add(row)
    db.flush()
    audit_service.record_event(
        db, event_type=AuditEventType.GLOSSARY_TERM_ADDED, user_id=actor.id,
        project_id=plan.project_id, entity_type="glossary_term", entity_id=row.id,
        detail={"plan_id": str(plan.id), "term": term, "definition": definition,
                "canonical_value": row.canonical_value},
    )
    return row


def update_term(
    db: Session, *, term: GlossaryTerm, actor: User,
    definition: str | None = None, canonical_value: str | None = None,
) -> GlossaryTerm:
    """Update a term's definition and/or canonical value. The term
    spelling itself never changes here. Passing canonical_value=None
    leaves the value untouched; pass "" to clear it."""
    changed: dict = {}
    if definition is not None:
        definition = definition.strip()
        if not definition:
            raise ValidationError("glossary term definition must not be empty")
        if definition != term.definition:
            changed["definition"] = definition
            term.definition = definition
    if canonical_value is not None:
        new_value = canonical_value.strip() or None
        if new_value != term.canonical_value:
            changed["canonical_value"] = new_value
            term.canonical_value = new_value
    if not changed:
        return term
    db.flush()
    plan = db.get(DocumentPlan, term.plan_id)
    audit_service.record_event(
        db, event_type=AuditEventType.GLOSSARY_TERM_UPDATED, user_id=actor.id,
        project_id=plan.project_id if plan else None,
        entity_type="glossary_term", entity_id=term.id,
        detail={"plan_id": str(term.plan_id), "term": term.term, **changed},
    )
    return term


def remove_term(db: Session, *, term: GlossaryTerm, actor: User) -> None:
    """Remove a term from a plan's glossary. Documents that defined
    the term differently stop being checked against it — the removal
    itself is the human decision that the term is no longer canonical."""
    plan = db.get(DocumentPlan, term.plan_id)
    audit_service.record_event(
        db, event_type=AuditEventType.GLOSSARY_TERM_REMOVED, user_id=actor.id,
        project_id=plan.project_id if plan else None,
        entity_type="glossary_term", entity_id=term.id,
        detail={"plan_id": str(term.plan_id), "term": term.term,
                "definition": term.definition},
    )
    db.delete(term)
    db.flush()
