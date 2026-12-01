"""ValidationRun + ValidationFinding models (spec sections 5, 9).

- A ValidationRun is one persisted execution of the deterministic
  validation ruleset (``validation-ruleset-1.1``) — and, when
  requested, the heuristic semantic-advisory ruleset
  (``semantic-advisory-1.0``) — against one exact document revision.
  Re-running validation creates a NEW run; runs are never updated, so
  the full history is preserved.
- A ValidationFinding is one check result and carries the full finding
  contract (spec 9): finding ID, target document + section/locator,
  rule ID + ruleset version, severity, status, observed evidence,
  expected condition, explanation, recommended action, and reviewer
  disposition (set by a waiver or a review decision).
- Advisory (semantic) findings are labelled ``advisory=True`` in
  ``evidence`` and ALWAYS have status NOT_VERIFIED — they are never
  silently converted into a deterministic PASS (spec 9.E, D22).
"""

from __future__ import annotations

import uuid

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import ValidationSeverity, ValidationStatus
from app.infra.db.session import Base

# Deterministic document-validation ruleset (Fase 4, D21).
# 1.1 adds the R2.6 verbatim-clause rules (VAL-REQUIRED-TEXT /
# VAL-FORBIDDEN-TEXT); 1.0 runs stay readable as 1.0 runs.
VALIDATION_RULESET_VERSION = "validation-ruleset-1.1"
# Heuristic semantic-advisory ruleset (Fase 4, D21/D22). Advisory
# findings are labelled and never become a deterministic PASS.
SEMANTIC_ADVISORY_RULESET_VERSION = "semantic-advisory-1.0"


class ValidationRun(Base):
    __tablename__ = "validation_runs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), nullable=False
    )
    # The exact revision that was validated.
    target_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_revisions.id"), nullable=False
    )
    target_revision_version: Mapped[int] = mapped_column(Integer, nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(50), nullable=False, default=VALIDATION_RULESET_VERSION)
    # Which semantic-review path was used: "advisory" (heuristic rules)
    # or "provider" (a configured AI provider adapter).
    semantic_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="advisory")
    # Overall run status: FAIL when any error-level finding FAILs,
    # otherwise PASS (advisory NOT_VERIFIED findings do not fail a run).
    status: Mapped[ValidationStatus] = mapped_column(
        Enum(ValidationStatus, name="validation_status"), nullable=False, default=ValidationStatus.PASS
    )
    # Counts by finding status, e.g. {"PASS": 5, "FAIL": 2, "NOT_VERIFIED": 3}.
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # What was checked and what was NOT checked, in plain language.
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Limitations of this run (e.g. "semantic findings are heuristic
    # advisory only; no AI provider is configured").
    limitations: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_by_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    findings: Mapped[list["ValidationFinding"]] = relationship(
        "ValidationFinding", back_populates="run", cascade="all, delete-orphan",
        order_by="ValidationFinding.created_at",
    )


class ValidationFinding(Base):
    __tablename__ = "validation_findings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("validation_runs.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), nullable=False
    )
    target_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_revisions.id"), nullable=False
    )
    # Section title / locator inside the document (e.g. "Introduction",
    # "line 42", "front matter"). May be null for whole-document checks.
    section: Mapped[str | None] = mapped_column(String(500), nullable=True)
    locator: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Layer A/B/C/D/E (spec 9) that produced this finding.
    layer: Mapped[str] = mapped_column(String(20), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(100), nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(50), nullable=False, default=VALIDATION_RULESET_VERSION)
    severity: Mapped[ValidationSeverity] = mapped_column(
        Enum(ValidationSeverity, name="validation_severity"), nullable=False
    )
    status: Mapped[ValidationStatus] = mapped_column(
        Enum(ValidationStatus, name="validation_status"), nullable=False
    )
    # "error" (blocks release when FAIL) or "warning" (advisory, does
    # not block). Warnings keep status PASS.
    level: Mapped[str] = mapped_column(String(20), nullable=False, default="error")
    # True only for semantic-advisory findings (ruleset
    # semantic-advisory-1.0). Advisory findings are never PASS.
    advisory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    # Observed evidence (quoted text, counts, values found).
    evidence: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    expected: Mapped[str] = mapped_column(Text, nullable=False, default="")
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    recommended_action: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Reviewer disposition, when set: {"status": "accepted"|"rejected"|
    # "waived", "by": <user id>, "at": <iso>, "note": ...}. Null until
    # a reviewer or waiver acts on the finding.
    disposition: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # Waiver that covers this finding, if any (set at read time by the
    # service; also stored when a waiver is created after the run).
    waived_by_waiver_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("waivers.id"), nullable=True
    )
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    run: Mapped["ValidationRun"] = relationship("ValidationRun", back_populates="findings")
