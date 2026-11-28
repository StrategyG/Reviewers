"""PlanValidationRun + PlanValidationFinding models (Item B — Roadmap
follow-up, closes D16: "Plan validation results are computed live,
not persisted").

Before Item B, plan validation was computed live on every call
(``plan_service.validate_plan_rows`` -> ``rules.validate_plan`` over
the plan's current rows) and ``run_validation`` only wrote an audit
event with counts. After a plan edit or a process restart the
previous result was gone: it had to be recomputed, and an approval
decision had no stored validation evidence behind it.

A PlanValidationRun is one persisted execution of the deterministic
plan ruleset (``plan-ruleset-1.0``) against one exact plan version.
A PlanValidationFinding is one check result; ``target`` is the node
ID / path the rule targets, or ``"plan"`` for plan-wide rules — the
same per-node granularity ``rules.PlanFinding`` already carries.
Re-running validation (or approving) creates a NEW run; runs are
never updated, so the full history is preserved and survives a
restart without recomputation.

This mirrors the document-validation persistence (``ValidationRun`` /
``ValidationFinding``, spec 9) but targets a plan, not a document
revision: plan validation has no semantic/advisory layer and no
waiver disposition — a failing error-level finding blocks approval,
a warning does not.
"""

from __future__ import annotations

import uuid

from sqlalchemy import DateTime, Enum, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import ValidationSeverity, ValidationStatus
from app.domain.rules import PLAN_RULESET_VERSION
from app.infra.db.session import Base


class PlanValidationRun(Base):
    __tablename__ = "plan_validation_runs"
    __table_args__ = (Index("ix_plan_validation_runs_plan_id", "plan_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=False
    )
    # The exact plan version that was validated. A plan revision
    # (version+1) is a different plan row, so its runs never collide
    # with the previous version's history.
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(50), nullable=False, default=PLAN_RULESET_VERSION)
    # Overall run status: FAIL when any error-level finding FAILs,
    # otherwise PASS (warnings keep status PASS).
    status: Mapped[ValidationStatus] = mapped_column(
        Enum(ValidationStatus, name="validation_status"), nullable=False, default=ValidationStatus.PASS
    )
    # Counts, e.g. {"PASS": 8, "FAIL": 1, "valid": false,
    # "error_count": 1, "warning_count": 0}.
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # What was checked, e.g. {"checks_run": ["PLAN-DUP-ID", ...],
    # "node_count": 4, "dependency_count": 2}.
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    findings: Mapped[list["PlanValidationFinding"]] = relationship(
        "PlanValidationFinding", back_populates="run", cascade="all, delete-orphan",
        order_by="PlanValidationFinding.created_at",
    )


class PlanValidationFinding(Base):
    __tablename__ = "plan_validation_findings"
    __table_args__ = (Index("ix_plan_validation_findings_run_id", "run_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("plan_validation_runs.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id"), nullable=False
    )
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # Node ID / path the rule targets, or "plan" for plan-wide rules.
    # May be null only if the rule carries no target at all.
    target: Mapped[str | None] = mapped_column(String(200), nullable=True)
    rule_id: Mapped[str] = mapped_column(String(100), nullable=False)
    severity: Mapped[ValidationSeverity] = mapped_column(
        Enum(ValidationSeverity, name="validation_severity"), nullable=False
    )
    status: Mapped[ValidationStatus] = mapped_column(
        Enum(ValidationStatus, name="validation_status"), nullable=False
    )
    # "error" (blocks approval when FAIL) or "warning" (advisory, does
    # not block). Warnings keep status PASS.
    level: Mapped[str] = mapped_column(String(20), nullable=False, default="error")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # Observed evidence. ``rules.PlanFinding.evidence`` is a plain
    # string, stored here as {"detail": <string>} to keep the JSONB
    # contract identical to ValidationFinding.evidence.
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    expected: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommended_action: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    run: Mapped["PlanValidationRun"] = relationship("PlanValidationRun", back_populates="findings")
