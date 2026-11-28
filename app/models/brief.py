"""Brief + BriefRevision models (spec sections 1, 5, 10).

A Brief is the stable logical identity (one per project). Every edit
creates a new immutable BriefRevision holding the full snapshot, a
monotonic version number, a timestamp, and the author. Revisions are
never updated in place.
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import BriefStatus
from app.infra.db.session import Base


class Brief(Base):
    __tablename__ = "briefs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False, unique=True
    )
    status: Mapped[BriefStatus] = mapped_column(
        Enum(BriefStatus, name="brief_status"), nullable=False, default=BriefStatus.DRAFT
    )
    current_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("brief_revisions.id", use_alter=True, name="fk_briefs_current_revision"),
        nullable=True,
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    project: Mapped["Project"] = relationship("Project", back_populates="brief")
    revisions: Mapped[list["BriefRevision"]] = relationship(
        "BriefRevision",
        back_populates="brief",
        cascade="all, delete-orphan",
        foreign_keys="BriefRevision.brief_id",
        order_by="BriefRevision.version",
    )
    current_revision: Mapped["BriefRevision | None"] = relationship(
        "BriefRevision", foreign_keys=[current_revision_id], post_update=True
    )


class BriefRevision(Base):
    __tablename__ = "brief_revisions"
    __table_args__ = (UniqueConstraint("brief_id", "version", name="uq_brief_revision_version"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    brief_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("briefs.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # Full snapshot: free-form text + structured fields (see schemas/brief.py).
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    brief: Mapped["Brief"] = relationship(
        "Brief", back_populates="revisions", foreign_keys=[brief_id]
    )
    author: Mapped["User"] = relationship("User")
