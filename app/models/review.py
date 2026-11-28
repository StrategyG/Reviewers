"""Review + Approval + Waiver models (spec sections 5, 9, 10).

- Review: a human review request bound to ONE exact document
  revision, with an assigned reviewer (D24). The reviewer's decision
  (approve / request-changes / comment) is recorded on the review.
- Approval: a human approval bound to ONE exact document revision
  (or, for plans, one exact plan version). An approval is *valid*
  only while its revision is still the document's current revision —
  a later revision is unapproved until a human approves it (spec 10,
  scenario 16). Approvals are never deleted or rewritten.
- Waiver: an explicit, authorized exception. Records approver,
  reason, scope, and timestamp (spec 9, 10). Scope is one of FINDING
  (one finding), RULE (one rule, optionally on one document) or
  DOCUMENT (all findings on one document). A waiver only covers
  findings inside its scope (D23).
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import ReviewDecision, ReviewStatus, WaiverScopeType
from app.infra.db.session import Base


class Review(Base):
    __tablename__ = "reviews"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), nullable=False
    )
    # The exact revision under review.
    revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_revisions.id"), nullable=False
    )
    revision_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # The assigned reviewer (must be a project member; OWNER/ADMIN may
    # also decide, see review_service).
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    assigned_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    status: Mapped[ReviewStatus] = mapped_column(
        Enum(ReviewStatus, name="review_status"), nullable=False, default=ReviewStatus.PENDING
    )
    decision: Mapped[ReviewDecision | None] = mapped_column(
        Enum(ReviewDecision, name="review_decision"), nullable=True
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    decided_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    # "document_revision" or "plan_version".
    target_type: Mapped[str] = mapped_column(String(30), nullable=False, default="document_revision")
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), nullable=True
    )
    # The exact revision approved (null for plan approvals).
    revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_revisions.id"), nullable=True
    )
    revision_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=True
    )
    plan_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    # The review that produced this approval, when there is one.
    review_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("reviews.id"), nullable=True
    )
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Waiver(Base):
    __tablename__ = "waivers"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    scope_type: Mapped[WaiverScopeType] = mapped_column(
        Enum(WaiverScopeType, name="waiver_scope_type"), nullable=False
    )
    # Exactly one of these identifies the scope, per scope_type:
    # FINDING -> scope_finding_id; RULE -> scope_rule_id (+ optional
    # scope_document_id); DOCUMENT -> scope_document_id.
    scope_finding_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("validation_findings.id"), nullable=True
    )
    scope_rule_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    scope_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), nullable=True
    )
    # m4 (PR #1): the exact revision this waiver was granted against.
    # Null = unbound (legacy waivers, e.g. a RULE waiver granted
    # before this field existed): covers findings on any revision.
    # When set, the waiver only covers findings whose
    # ``target_revision_id`` matches — a waiver on v1 never waives
    # the same finding re-appearing on v2.
    target_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_revisions.id"), nullable=True
    )
    # Human-readable scope description, stored for the report.
    scope: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    approver_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
