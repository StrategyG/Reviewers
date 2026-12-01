"""Template + TemplateRevision and Schema + SchemaRevision models
(spec sections 5, 8).

Versioning rule (spec 8): a template/schema is a stable identity;
every change creates a new revision row (version+1). The latest
revision is the current one. Updating a template/schema NEVER rewrites
an existing document: documents pin ``template_id`` + ``template_version``
(and schema version) on their revision at generation time, so a later
template revision only affects documents generated afterwards.
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import TemplateLifecycleState, TemplateScope
from app.infra.db.session import Base


class Template(Base):
    __tablename__ = "templates"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scope: Mapped[TemplateScope] = mapped_column(
        Enum(TemplateScope, name="template_scope"), nullable=False, default=TemplateScope.GLOBAL
    )
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    document_type: Mapped[str] = mapped_column(String(100), nullable=False, default="REPORT")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("template_revisions.id", use_alter=True, name="fk_templates_current_revision"),
        nullable=True,
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    revisions: Mapped[list["TemplateRevision"]] = relationship(
        "TemplateRevision", back_populates="template", cascade="all, delete-orphan",
        foreign_keys="TemplateRevision.template_id", order_by="TemplateRevision.version",
    )
    current_revision: Mapped["TemplateRevision | None"] = relationship(
        "TemplateRevision", foreign_keys=[current_revision_id], post_update=True
    )


class TemplateRevision(Base):
    """One immutable version of a template.

    ``content`` holds the template definition (spec 8): ``sections``
    (ordered list of ``{title, instruction, required}``),
    ``front_matter_required`` (list of field names),
    ``formatting`` (conventions), ``output_formats``,
    ``schema_id`` / ``schema_version`` (associated schema, optional),
    ``validation_rules`` (list of rule ids / checks).
    """

    __tablename__ = "template_revisions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    template: Mapped["Template"] = relationship(
        "Template", back_populates="revisions", foreign_keys=[template_id]
    )


class TemplateLifecycle(Base):
    """Lifecycle state of one template revision (R5.4).

    One row per (template_id, version); a revision with NO row is
    ACTIVE. The row is the durable store for the
    ``TemplateLifecycleRegistry`` rules in
    ``app/services/governance_service.py`` — the registry itself is
    in-memory and cannot survive across MCP stdio calls, so the
    service hydrates a registry from these rows, applies the
    transition, and persists the result here.
    """

    __tablename__ = "template_lifecycle"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("templates.id"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[TemplateLifecycleState] = mapped_column(
        Enum(TemplateLifecycleState, name="template_lifecycle_state"),
        nullable=False, default=TemplateLifecycleState.ACTIVE,
    )
    replaced_by_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    migration_guide: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        # One lifecycle record per revision.
        UniqueConstraint("template_id", "version", name="uq_template_lifecycle_template_version"),
        # Named exactly as the Alembic migration creates it
        # (59eec2d58166): `alembic check` fails if the model and the
        # migration disagree on this index.
        Index("ix_template_lifecycle_template", "template_id"),
    )


class SchemaDefinition(Base):
    """A versioned schema (spec 8). Named ``SchemaDefinition`` in code
    to avoid colliding with the ``app.schemas`` package; the table and
    the API resource are both called ``schemas``."""

    __tablename__ = "schemas"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scope: Mapped[TemplateScope] = mapped_column(
        Enum(TemplateScope, name="template_scope"), nullable=False, default=TemplateScope.GLOBAL
    )
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("schema_revisions.id", use_alter=True, name="fk_schemas_current_revision"),
        nullable=True,
    )
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    revisions: Mapped[list["SchemaRevision"]] = relationship(
        "SchemaRevision", back_populates="schema", cascade="all, delete-orphan",
        foreign_keys="SchemaRevision.schema_id", order_by="SchemaRevision.version",
    )
    current_revision: Mapped["SchemaRevision | None"] = relationship(
        "SchemaRevision", foreign_keys=[current_revision_id], post_update=True
    )


class SchemaRevision(Base):
    """One immutable version of a schema.

    ``fields`` is a list of ``{name, type, required, allowed_values,
    constraints}`` (spec 8). ``type`` is one of ``string`` / ``integer``
    / ``number`` / ``boolean`` / ``date`` / ``string_list``.
    """

    __tablename__ = "schema_revisions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    schema_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("schemas.id"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    fields: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    schema: Mapped["SchemaDefinition"] = relationship(
        "SchemaDefinition", back_populates="revisions", foreign_keys=[schema_id]
    )
