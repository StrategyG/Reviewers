"""ProviderUsage model (P4; minimal slice of ROADMAP R3.3).

One row per provider generation call that returned a response:
what was spent (prompt / completion / total tokens, as the adapter
reported them), on which project, for which job. This is the ledger
the daily per-project token budget is enforced against — the sum of
``total_tokens`` since UTC midnight.

Rows are written from their own short transaction (see
``app.services.provider_usage.record_provider_usage``), never from
the caller's transaction: tokens were spent even when the
generation that used them later fails, so the spend must survive
the caller's rollback.
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db.session import Base


class ProviderUsage(Base):
    __tablename__ = "provider_usage"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("generation_jobs.id"), nullable=True
    )
    provider_name: Mapped[str] = mapped_column(String(100), nullable=False)
    model_name: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Fase 4 (R3.3): USD cost of this call from the price table
    # (NULL = provider/model unpriced — never an invented price) and
    # the price-table version the cost was computed against, so a
    # later reader can reproduce or correct the figure.
    cost_usd: Mapped[object | None] = mapped_column(Numeric(12, 6), nullable=True)
    pricing_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_provider_usage_project_created", "project_id", "created_at"),
        Index("ix_provider_usage_provider_created", "provider_name", "created_at"),
    )
