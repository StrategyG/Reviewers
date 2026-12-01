"""Revision task (R2.5): a batch node that failed terminally becomes
a persistent, audited work item instead of disappearing into the
job's checkpoint list.

One OPEN task per (plan_id, node_id) — enforced by a partial unique
index — so a node that fails in run after run is refreshed, not
duplicated, and a later successful run of the same node resolves the
one outstanding task. A resolved task is never reopened: a later
failure of the same node creates a NEW task (the partial index only
guards the OPEN one).

Lifecycle:
- OPEN: the node needs a human revision (fix the brief, template,
  source, or instruction, then re-run the node).
- RESOLVED with resolution "auto_resolved_on_success": a later run
  (resume or a fresh job) generated the node successfully.
- RESOLVED with resolution "manual": a human resolved the task
  explicitly through ``resolve_revision_task``.

What is NOT a revision task: BLOCKED/SKIPPED dependents (they never
ran — the failed upstream's task covers the work), PENDING items,
failures the worker redelivery will retry automatically (the run
never settles, so no task is created), and M2 sectional section
failures (a different entity — out of scope for R2.5).
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import RevisionTaskStatus
from app.infra.db.session import Base


class RevisionTask(Base):
    __tablename__ = "revision_tasks"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id", ondelete="CASCADE"), nullable=False
    )
    # Stable node id within the plan (e.g. "N003").
    node_id: Mapped[str] = mapped_column(String(50), nullable=False)
    # Stable document code of the node (e.g. "DOC-003"); null only
    # when the surfacing run never recorded one.
    document_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # The run that surfaced the failure (the task's origin).
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generation_jobs.id"), nullable=False
    )
    # Exact failure, copied from the job item at creation time
    # ("<code>: <message>", e.g. "validation_error: generated content
    # failed post-generation checks: GEN-DUPLICATE-SECTION: ...").
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Attempts the node had used when it failed (job.attempts).
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[RevisionTaskStatus] = mapped_column(
        Enum(RevisionTaskStatus, name="revision_task_status"),
        nullable=False, default=RevisionTaskStatus.OPEN,
    )
    # "auto_resolved_on_success" | "manual" (null while OPEN).
    resolution: Mapped[str | None] = mapped_column(String(50), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    # The run whose success resolved the task (auto-resolve only).
    resolved_job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generation_jobs.id"), nullable=True
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    resolved_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # One outstanding task per plan node. Declared exactly as the
        # Alembic migration creates it (R2.5): `alembic check` fails
        # if the model and the migration disagree on this index.
        Index(
            "uq_revision_task_open_plan_node", "plan_id", "node_id",
            unique=True, postgresql_where=(status == RevisionTaskStatus.OPEN),
        ),
        Index("ix_revision_tasks_project", "project_id"),
        Index("ix_revision_tasks_plan", "plan_id"),
    )
