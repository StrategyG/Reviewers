"""GlossaryTerm model (M5; ROADMAP R2.2 / MCP_ROADMAP M5).

One row per canonical term of a plan's shared glossary: the term,
its one canonical definition, and an optional canonical value — the
number that must agree wherever the term is used (e.g. a rate limit
of "100 requests per minute"). Validation layer C checks every
document against this list (VAL-TERM-CONFLICT against the plan
glossary, VAL-NUMBER-CONFLICT for the canonical value), so a
contradiction is caught even when only one document states the term.

``term`` is stored as written; ``term_norm`` (lowercased, whitespace
collapsed) is the lookup key and is unique per plan.
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db.session import Base


def normalize_term(term: str) -> str:
    """Canonical lookup form of a glossary term."""
    return " ".join((term or "").strip().lower().split())


class GlossaryTerm(Base):
    __tablename__ = "glossary_terms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=False
    )
    term: Mapped[str] = mapped_column(String(255), nullable=False)
    term_norm: Mapped[str] = mapped_column(String(255), nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_value: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("plan_id", "term_norm", name="uq_glossary_term_plan_norm"),
        Index("ix_glossary_terms_plan", "plan_id"),
    )
