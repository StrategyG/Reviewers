"""DocumentPlan + DocumentNode + Dependency + PlanChangeLog models
(spec sections 5, 6).

- A DocumentPlan is versioned per project (unique ``(project_id,
  version)``). An APPROVED plan is immutable: any change creates a new
  plan row with ``version + 1`` (see ``plan_service.revise_plan``).
  Editing a DRAFT mutates that row but every change is recorded in
  PlanChangeLog (minimal change history) and ``updated_at`` moves.
- A DocumentNode is a planned deliverable. Its stable identity is
  ``node_id`` (e.g. ``N001``), unique per plan; ``document_id`` is the
  stable document code (e.g. ``DOC-001``) used in exports. ``path`` is
  unique per plan. Tree structure is ``parent_node_id`` (stable
  ``node_id`` string, not a FK) + ``sort_order``.
- A Dependency references nodes by their stable ``node_id`` strings,
  deliberately NOT by foreign key: a dependency whose target does not
  exist must be storable so the validator can report it as a dangling
  reference (spec section 6 plan validation, scenario 16-6). The
  service deletes dependencies that reference a removed node.
"""

from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import (
    DependencyDirection,
    DependencyStatus,
    DependencyType,
    DocumentNodeType,
    PlanStatus,
)
from app.infra.db.session import Base


class DocumentPlan(Base):
    __tablename__ = "document_plans"
    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_document_plan_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    brief_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("brief_revisions.id"), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[PlanStatus] = mapped_column(
        Enum(PlanStatus, name="plan_status"), nullable=False, default=PlanStatus.DRAFT
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    # Advisory classification from the deterministic proposal algorithm
    # (spec section 6 step 2): explanatory / operational / technical /
    # creative / analytical / policy / mixed.
    category: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Rationale for the plan as a whole (why these documents exist).
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Explicitly requested deliverables the plan must cover (from the
    # brief and/or the propose parameters), stored for validation.
    requested_deliverables: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Propose parameters as given (category/format preferences), for audit.
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Previous plan version this revision was derived from, if any.
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=True
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    approved_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    project: Mapped["Project"] = relationship("Project", back_populates="plans")
    nodes: Mapped[list["DocumentNode"]] = relationship(
        "DocumentNode", back_populates="plan", cascade="all, delete-orphan",
        order_by="DocumentNode.sort_order",
    )
    dependencies: Mapped[list["Dependency"]] = relationship(
        "Dependency", back_populates="plan", cascade="all, delete-orphan"
    )
    change_log: Mapped[list["PlanChangeLog"]] = relationship(
        "PlanChangeLog", back_populates="plan", cascade="all, delete-orphan",
        order_by="PlanChangeLog.created_at",
    )


class DocumentNode(Base):
    __tablename__ = "document_nodes"
    __table_args__ = (
        UniqueConstraint("plan_id", "node_id", name="uq_node_plan_node_id"),
        UniqueConstraint("plan_id", "document_id", name="uq_node_plan_document_id"),
        UniqueConstraint("plan_id", "path", name="uq_node_plan_path"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id", ondelete="CASCADE"), nullable=False
    )
    # Stable node ID within the plan (e.g. "N001"); used by dependencies.
    node_id: Mapped[str] = mapped_column(String(50), nullable=False)
    # Stable document code (e.g. "DOC-001"); used in exports / index.
    document_id: Mapped[str] = mapped_column(String(50), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    node_type: Mapped[DocumentNodeType] = mapped_column(
        Enum(DocumentNodeType, name="document_node_type"), nullable=False, default=DocumentNodeType.OTHER
    )
    purpose: Mapped[str] = mapped_column(Text, nullable=False, default="")
    intended_reader: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    format: Mapped[str] = mapped_column(String(50), nullable=False, default="markdown")
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    required_sections: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # R2.6 (prompt engine): exact clauses the generated output MUST
    # contain verbatim (VAL-REQUIRED-TEXT) and MUST NOT contain
    # (VAL-FORBIDDEN-TEXT). Declared on the node like required
    # sections — the per-document contract — so the renderer embeds
    # them in the prompt and validation checks the output against
    # them. An empty list means "no clause constraint".
    required_clauses: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    forbidden_clauses: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    optional_sections: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    inputs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    source_requirements: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    acceptance_criteria: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Why this document exists and what user outcome it serves (spec 6.7).
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    # True when the document was inferred by the proposal algorithm
    # rather than explicitly requested (spec 6 invariants).
    inferred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Tree position: stable node_id of the parent node (None = root).
    parent_node_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    plan: Mapped["DocumentPlan"] = relationship("DocumentPlan", back_populates="nodes")


class Dependency(Base):
    __tablename__ = "dependencies"
    __table_args__ = (
        UniqueConstraint(
            "plan_id", "source_node_id", "target_node_id", "type",
            name="uq_dependency_edge",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id", ondelete="CASCADE"), nullable=False
    )
    # Stable node_id of the dependent node (source) and of the node it
    # depends on (target). Strings, not FKs — see module docstring.
    source_node_id: Mapped[str] = mapped_column(String(50), nullable=False)
    target_node_id: Mapped[str] = mapped_column(String(50), nullable=False)
    direction: Mapped[DependencyDirection] = mapped_column(
        Enum(DependencyDirection, name="dependency_direction"),
        nullable=False, default=DependencyDirection.DEPENDS_ON,
    )
    type: Mapped[DependencyType] = mapped_column(
        Enum(DependencyType, name="dependency_type"), nullable=False, default=DependencyType.REQUIRES
    )
    mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[DependencyStatus] = mapped_column(
        Enum(DependencyStatus, name="dependency_status"), nullable=False, default=DependencyStatus.ACTIVE
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    plan: Mapped["DocumentPlan"] = relationship("DocumentPlan", back_populates="dependencies")


class PlanChangeLog(Base):
    """Minimal change history for DRAFT plan edits (spec 6: user edits
    before approval must be traceable). Append-only like AuditEvent;
    no update/delete API exists."""

    __tablename__ = "plan_change_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id", ondelete="CASCADE"), nullable=False
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    plan: Mapped["DocumentPlan"] = relationship("DocumentPlan", back_populates="change_log")
