"""Prompt variant (R2.6 prompt engine): one deterministic rendering
of the exact prompt text sent to a provider for one plan node, and
the ledger of what happened to it.

A variant is identified by ``variant_key`` — the sha256 of the
canonical rendering inputs (renderer version, document/node,
template pin, clause lists, instruction, style, character tags,
media refs, QC feedback). The same inputs always render the same
text (same ``prompt_sha256``) and resolve to the same variant row:
re-rendering never duplicates a variant, it reuses it.

A QC-failed variant grows a child: the revised variant carries the
QC findings as feedback, ``parent_variant_key`` pointing at the
failed one, and ``attempt`` one higher. The retake bound is enforced
on ``attempt`` (see ``prompt_engine.MAX_PROMPT_QC_RETAKES``) — a
chain that exhausts its retakes escalates to a human instead of
growing another variant.

Cost: ``tokens_total`` is summed from the audited ``provider_usage``
ledger (the same source Fase 4 / R3.3 prices from);
``cost_amount_usd`` stays NULL until the R3.3 pricing table exists —
a NULL cost is reported as "not priced", never as zero. ``uses``
counts provider generations executed with this exact prompt text;
``qc_passed`` / ``qc_failed`` count external QC verdicts submitted
against revisions produced from this variant.
"""

from __future__ import annotations

import uuid

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db.session import Base


class PromptVariant(Base):
    __tablename__ = "prompt_variants"
    __table_args__ = (
        Index(
            "uq_prompt_variant_project_key",
            "project_id",
            "variant_key",
            unique=True,
        ),
        Index("ix_prompt_variants_project_node", "project_id", "node_id"),
        Index("ix_prompt_variants_prompt_sha", "prompt_sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id"), nullable=False
    )
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("document_plans.id", ondelete="CASCADE"), nullable=True
    )
    # Stable node id within the plan (e.g. "N001") + stable document
    # code (e.g. "DOC-001") — the same pair revision tasks use.
    node_id: Mapped[str] = mapped_column(String(50), nullable=False)
    document_id: Mapped[str] = mapped_column(String(50), nullable=False)
    # sha256 hex of the canonical rendering inputs (see
    # prompt_render.variant_key_for). Unique per project.
    variant_key: Mapped[str] = mapped_column(String(64), nullable=False)
    # Renderer that produced the text (e.g. "prompt-render/1").
    renderer_version: Mapped[str] = mapped_column(String(20), nullable=False)
    # sha256 hex of the exact rendered prompt text.
    prompt_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # The exact prompt text (the auditable artifact).
    prompt_text: Mapped[str] = mapped_column(Text, nullable=False)
    # Previous variant in this QC chain (None for the first render);
    # attempt counts the chain position (1 = first render).
    parent_variant_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Inputs that shaped this variant (stored so a later reader can
    # see exactly what was rendered, without re-rendering).
    required_clauses: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    forbidden_clauses: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    character_tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    media_refs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # QC findings that shaped this variant ([] for the first render;
    # each entry: {rule_id, message, evidence}).
    qc_feedback: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    # Ledger counters (see module docstring).
    uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Currency cost once the R3.3 pricing table exists; NULL means
    # "not priced" (never zero). NUMERIC(12, 6) matches the Fase 4
    # cost ledger so the follow-up can fill it from the same table.
    cost_amount_usd: Mapped[object | None] = mapped_column(Numeric(12, 6), nullable=True)
    cost_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    qc_passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    qc_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Last external QC verdict on this variant ("pass" / "fail").
    last_qc_verdict: Mapped[str | None] = mapped_column(String(10), nullable=True)
    last_qc_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Verdict history (newest last, capped at 20 entries in the
    # service layer): {verdict, findings, evidence_ref, revision_id,
    # revision_version, by, at}.
    qc_history: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
