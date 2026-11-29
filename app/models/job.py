"""GenerationJob model (spec sections 5, 7, 14).

One row per generation run (single document or batch). The job is the
persistent checkpoint store for batch generation: ``items`` holds the
per-document state (node_id, status, revision_id, error, attempts),
so a paused/cancelled batch can resume without repeating completed
documents, and a failed document can be rerun on its own. ``context_log``
records exactly which context was assembled and which dependencies
were excluded (spec 7). Jobs run synchronously in-process when no
Redis queue is configured; with ``REDIS_URL`` set, batch jobs are
created QUEUED and processed by ``python -m app.worker``
(``app/services/job_queue.py``) — the job contract (states,
checkpoints, bounded retry) is the same either way.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import GenerationEngine, GenerationJobKind, GenerationJobStatus, GenerationMode
from app.infra.db.session import Base


class GenerationJob(Base):
    __tablename__ = "generation_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    kind: Mapped[GenerationJobKind] = mapped_column(
        Enum(GenerationJobKind, name="generation_job_kind"), nullable=False, default=GenerationJobKind.SINGLE
    )
    mode: Mapped[GenerationMode] = mapped_column(
        Enum(GenerationMode, name="generation_mode"), nullable=False, default=GenerationMode.CREATE
    )
    status: Mapped[GenerationJobStatus] = mapped_column(
        Enum(GenerationJobStatus, name="generation_job_status"), nullable=False, default=GenerationJobStatus.QUEUED
    )
    engine: Mapped[GenerationEngine] = mapped_column(
        Enum(GenerationEngine, name="generation_engine"), nullable=False, default=GenerationEngine.TEMPLATE
    )
    provider_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    provider_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=True
    )
    target_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), nullable=True
    )
    # Ordered node_ids the job covers (single jobs: one entry).
    node_ids: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Per-document checkpoints:
    # [{node_id, document_id, status: PENDING|RUNNING|SUCCEEDED|FAILED|SKIPPED,
    #   revision_id, revision_version, error, attempts}]
    items: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Context assembly log (spec 7): what was selected + what was excluded.
    context_log: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    parameters: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    instruction: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Bounded retry: attempts used so far / max allowed (transient only).
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    # Worker-level redelivery (delivery attempts, distinct from the
    # provider-call ``attempts`` above): how many times the worker has
    # tried to run this job and failed with an unexpected exception.
    # ``next_retry_at`` is when a RETRY_QUEUED job becomes eligible
    # again; PostgreSQL is the source of truth, the Redis retry sorted
    # set is only the wake-up timer.
    worker_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    result_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_revisions.id"), nullable=True
    )
    error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    started_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    result_revision: Mapped["DocumentRevision | None"] = relationship("DocumentRevision", foreign_keys=[result_revision_id])
