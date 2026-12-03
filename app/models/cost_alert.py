"""CostAlert model (Fase 4 / R3.3).

One row per cost-budget threshold crossing, fired at most once per
(scope, project, provider, threshold, UTC day): the 80% and 100%
alerts for a budget are events an operator can list, not a stream
of repeats. The row is the durable record; the same firing is also
written to the audit log (``AuditEventType.COST_ALERT``) so the
alert is visible in the audit trail.

Scopes:

- ``project_tokens`` — the per-project daily token budget
  (``mcp_provider_tokens_per_day_per_project``); ``project_id`` set,
  ``provider_name`` NULL.
- ``provider_tokens`` — a per-provider daily token budget;
  ``provider_name`` set, ``project_id`` NULL (the budget is global
  across projects).
- ``provider_cost`` — a per-provider daily cost (USD) budget; same
  shape as ``provider_tokens``.

``used_*`` / ``limit_*`` snapshot the totals at firing time, so a
later reader sees what crossed, not a recomputed present.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, Numeric, String, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db.session import Base


class CostAlert(Base):
    __tablename__ = "cost_alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    scope: Mapped[str] = mapped_column(String(40), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=True
    )
    provider_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    threshold_percent: Mapped[int] = mapped_column(Integer, nullable=False)
    window_date: Mapped[date] = mapped_column(Date, nullable=False)
    used_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_cost_usd: Mapped[object | None] = mapped_column(Numeric(12, 6), nullable=True)
    limit_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    limit_cost_usd: Mapped[object | None] = mapped_column(Numeric(12, 6), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index(
            "uq_cost_alerts_scope_window",
            "scope", "project_id", "provider_name", "threshold_percent", "window_date",
            unique=True, postgresql_nulls_not_distinct=True,
        ),
        Index("ix_cost_alerts_project_created", "project_id", "created_at"),
    )
