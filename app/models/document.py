"""Document + DocumentRevision models (spec sections 5, 10, 11).

- A Document is the stable logical identity (one per plan node).
- Every content change creates a new immutable DocumentRevision
  (version+1); revisions are never updated in place and an approved
  revision is never overwritten — a later revision is unapproved
  until a human approves it (Fase 4).
- Each revision pins the exact provenance (spec 3): brief revision,
  plan id/version, template id/version, schema id/version, source
  refs with locators, upstream revision ids, generation mode/engine,
  provider/model (where used), generation job id, and the user
  instruction that caused it.
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import DocumentStatus, GenerationEngine, GenerationMode
from app.infra.db.session import Base


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("plan_id", "node_id", name="uq_document_plan_node"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=False
    )
    # Stable node_id within the plan (e.g. "N001").
    node_id: Mapped[str] = mapped_column(String(50), nullable=False)
    # Stable document code (e.g. "DOC-001").
    document_id: Mapped[str] = mapped_column(String(50), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    format: Mapped[str] = mapped_column(String(50), nullable=False, default="markdown")
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(DocumentStatus, name="document_status"), nullable=False, default=DocumentStatus.DRAFT
    )
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("document_revisions.id", use_alter=True, name="fk_documents_current_revision"),
        nullable=True,
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    revisions: Mapped[list["DocumentRevision"]] = relationship(
        "DocumentRevision", back_populates="document", cascade="all, delete-orphan",
        foreign_keys="DocumentRevision.document_id", order_by="DocumentRevision.version",
    )
    current_revision: Mapped["DocumentRevision | None"] = relationship(
        "DocumentRevision", foreign_keys=[current_revision_id], post_update=True
    )


class DocumentRevision(Base):
    __tablename__ = "document_revisions"
    __table_args__ = (
        UniqueConstraint("document_id", "version", name="uq_document_revision_version"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # Full document text (Markdown with YAML front matter, or the
    # target format for TRANSFORM results).
    content: Mapped[str] = mapped_column(Text, nullable=False)
    format: Mapped[str] = mapped_column(String(50), nullable=False, default="markdown")
    status: Mapped[DocumentStatus] = mapped_column(
        Enum(DocumentStatus, name="document_status"), nullable=False, default=DocumentStatus.DRAFT
    )
    generation_mode: Mapped[GenerationMode] = mapped_column(
        Enum(GenerationMode, name="generation_mode"), nullable=False, default=GenerationMode.CREATE
    )
    # TEMPLATE = deterministic local draft generator; PROVIDER = AI adapter.
    generation_engine: Mapped[GenerationEngine] = mapped_column(
        Enum(GenerationEngine, name="generation_engine"), nullable=False, default=GenerationEngine.TEMPLATE
    )
    provider_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_request_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    generation_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generation_jobs.id"), nullable=True
    )
    # Pinned provenance (spec 3): exact versions used at generation.
    plan_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    plan_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    brief_revision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    template_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    template_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schema_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    schema_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # [{source_id, title, authority, locator}] — exact locators.
    source_refs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # [{node_id, document_id, revision_id, revision_version}]
    depends_on: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # {mode, labels used, markers: {NEEDS_INPUT: n, ...}, derived_from}
    provenance: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # The explicit user instruction / change request for this revision.
    instruction: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    document: Mapped["Document"] = relationship(
        "Document", back_populates="revisions", foreign_keys=[document_id]
    )
