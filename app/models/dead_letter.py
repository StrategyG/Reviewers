"""DeadLetterJob model (worker redelivery).

One row per job that exhausted all worker delivery attempts
(``worker_max_attempts``, default 3) and entered the dead-letter
queue. The row snapshots the job's payload so a human can requeue it
later without depending on the original job row's items; the job row
itself is left FAILED with ``error_code="worker_attempts_exhausted"``.

There is deliberately NO automatic retry out of this table: requeue
is a human decision (``redelivery.requeue_dead_letter`` / the worker
CLI ``requeue`` command), consistent with the project's
never-auto-release rule — a dead-lettered job only runs again when a
person says so. The row stays after requeue with state REQUEUED as
the audit trail of the episode.
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, Enum, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.domain.enums import DeadLetterState
from app.infra.db.session import Base


class DeadLetterJob(Base):
    __tablename__ = "dead_letter_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # The failed job (kept as a plain UUID, no FK: the dead-letter row
    # is an archive that must survive even if the job row is removed).
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="BATCH")
    # Payload snapshot at dead-letter time: parameters, node_ids,
    # items, engine, provider_name, instruction.
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    last_error_code: Mapped[str | None] = mapped_column(String(100), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[DeadLetterState] = mapped_column(
        Enum(DeadLetterState, name="dead_letter_state"), nullable=False, default=DeadLetterState.DEAD
    )
    failed_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    requeued_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
