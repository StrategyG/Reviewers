"""M4 (R2.1) & M5 (R2.2): Autonomous self-validation loop and cross-document consistency.

Hard invariants enforced:
- M4 loop runs at most 3 iterations (generate -> validate -> revise) and
  escalates to a human with the exact failing findings attached if unresolved.
- M4 NEVER approves any document or revision; all outputs remain DRAFT.
- M5 checks shared glossary terms and labeled numeric facts across all
  documents in a plan, naming both contradicting documents explicitly.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import GenerationEngine, GenerationMode, ValidationStatus
from app.models.document import Document, DocumentRevision
from app.models.validation import ValidationFinding
from app.services import generation_service, validation_service

MAX_SELF_VALIDATION_ITERATIONS = 3

# Matches bold glossary definitions like:
#   - **Term Name**: Definition text
#   **Term Name**: Definition text
_GLOSSARY_BOLD_RE = re.compile(
    r"^\s*(?:[-*]\s+)?\*\*([A-Za-z0-9][A-Za-z0-9 _/\-]{1,60})\*\*\s*:\s*(.+?)\s*$"
)

# Matches labeled numeric lines like:
#   - **Budget**: $50,000
#   Target SLA: 99.9%
#   Max Retries: 3
_NUMERIC_FACT_RE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*\*)?([A-Za-z][A-Za-z0-9 _/\-]{1,50})(?:\*\*)?\s*:\s*"
    r"([$€£]?\s*\d[\d,]*(?:\.\d+)?(?:\s*%|\s*[A-Za-z]{1,15})?)\s*$"
)


def _serialize_finding(f: ValidationFinding) -> dict[str, Any]:
    return {
        "id": str(f.id),
        "rule_id": f.rule_id,
        "section": f.section,
        "severity": str(f.severity),
        "status": f.status.value if hasattr(f.status, "value") else str(f.status),
        "level": f.level,
        "message": f.message,
        "recommended_action": f.recommended_action,
    }


def _build_revision_instruction(
    failing: list[ValidationFinding],
    base_instruction: str | None = None,
) -> str:
    lines = ["Address the following validation findings without removing required sections:"]
    for idx, f in enumerate(failing, start=1):
        sec = f" [{f.section}]" if f.section else ""
        rec = f" Recommended: {f.recommended_action}" if f.recommended_action else ""
        lines.append(f"{idx}. ({f.rule_id}){sec} {f.message}{rec}")
    if base_instruction and base_instruction.strip():
        lines.append(f"Additional guidance: {base_instruction.strip()}")
    return "\n".join(lines)


def run_self_validation_loop(
    db: Session,
    *,
    document: Document,
    plan,
    node,
    actor,
    engine: GenerationEngine = GenerationEngine.TEMPLATE,
    provider_name: str | None = None,
    semantic_mode: str = "advisory",
    max_iterations: int = MAX_SELF_VALIDATION_ITERATIONS,
    instruction: str | None = None,
    allow_unapproved_plan: bool = False,
) -> dict[str, Any]:
    """Run generate -> validate -> revise up to ``max_iterations`` (<= 3).

    Never approves a document or revision. Returns CONVERGED when deterministic
    validation passes, or ESCALATED_TO_HUMAN with the exact failing findings.
    """
    if max_iterations < 1 or max_iterations > MAX_SELF_VALIDATION_ITERATIONS:
        raise ValueError(
            f"max_iterations must be between 1 and {MAX_SELF_VALIDATION_ITERATIONS}"
        )
    if semantic_mode not in ("advisory", "provider"):
        raise ValueError("semantic_mode must be 'advisory' or 'provider'")

    history: list[dict[str, Any]] = []

    # Generate an initial draft if the document has no revision yet.
    if document.current_revision_id is None:
        job, _rev, error = generation_service.generate_single(
            db,
            project=plan.project,
            plan=plan,
            node=node,
            actor=actor,
            mode=GenerationMode.GENERATE,
            engine=engine,
            provider_name=provider_name,
            instruction=instruction,
            allow_unapproved_plan=allow_unapproved_plan,
        )
        if error is not None:
            return {
                "outcome": "ESCALATED_TO_HUMAN",
                "escalated": True,
                "approved": False,
                "iterations_used": 0,
                "max_iterations": max_iterations,
                "document_id": str(document.id),
                "current_revision_id": None,
                "escalation_reason": f"Initial generation failed: [{error.code}] {error.message}",
                "failing_findings": [],
                "history": history,
                "last_job_id": str(job.id),
            }
        db.refresh(document)

    last_failing: list[dict[str, Any]] = []
    for iteration in range(1, max_iterations + 1):
        run = validation_service.run_validation(
            db, document=document, actor=actor, semantic_mode=semantic_mode
        )
        findings = list(
            db.execute(
                select(ValidationFinding)
                .where(ValidationFinding.run_id == run.id)
                .order_by(ValidationFinding.created_at)
            ).scalars().all()
        )
        blocking = [
            f
            for f in findings
            if f.status == ValidationStatus.FAIL and f.level == "error"
        ]
        last_failing = [_serialize_finding(f) for f in blocking]
        history.append(
            {
                "iteration": iteration,
                "run_id": str(run.id),
                "run_status": run.status.value,
                "revision_id": str(document.current_revision_id)
                if document.current_revision_id
                else None,
                "failing_count": len(blocking),
                "failing_findings": last_failing,
            }
        )

        if run.status == ValidationStatus.PASS or not blocking:
            return {
                "outcome": "CONVERGED",
                "escalated": False,
                "approved": False,
                "iterations_used": iteration,
                "max_iterations": max_iterations,
                "document_id": str(document.id),
                "current_revision_id": str(document.current_revision_id)
                if document.current_revision_id
                else None,
                "failing_findings": [],
                "history": history,
            }

        if iteration < max_iterations:
            revise_instruction = _build_revision_instruction(blocking, instruction)
            job, _rev, error = generation_service.generate_single(
                db,
                project=plan.project,
                plan=plan,
                node=node,
                actor=actor,
                mode=GenerationMode.REVISE,
                engine=engine,
                provider_name=provider_name,
                instruction=revise_instruction,
                allow_unapproved_plan=allow_unapproved_plan,
            )
            if error is not None:
                return {
                    "outcome": "ESCALATED_TO_HUMAN",
                    "escalated": True,
                    "approved": False,
                    "iterations_used": iteration,
                    "max_iterations": max_iterations,
                    "document_id": str(document.id),
                    "current_revision_id": str(document.current_revision_id)
                    if document.current_revision_id
                    else None,
                    "escalation_reason": (
                        f"Revision attempt {iteration} failed: [{error.code}] {error.message}"
                    ),
                    "failing_findings": last_failing,
                    "history": history,
                    "last_job_id": str(job.id),
                }
            db.refresh(document)

    return {
        "outcome": "ESCALATED_TO_HUMAN",
        "escalated": True,
        "approved": False,
        "iterations_used": max_iterations,
        "max_iterations": max_iterations,
        "document_id": str(document.id),
        "current_revision_id": str(document.current_revision_id)
        if document.current_revision_id
        else None,
        "escalation_reason": (
            f"Draft still has {len(last_failing)} failing finding(s) after "
            f"{max_iterations} iteration(s); escalated for human review."
        ),
        "failing_findings": last_failing,
        "history": history,
    }


def _norm_key(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().lower())


def _norm_text(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().lower()).rstrip(".")


def _norm_numeric(raw: str) -> str:
    compact = re.sub(r"\s+", "", raw.strip().lower()).replace(",", "")
    return compact


def extract_document_facts(content: str) -> tuple[dict[str, str], dict[str, str]]:
    """Extract (glossary_terms, labeled_numeric_facts) from markdown document content."""
    glossary: dict[str, str] = {}
    numerics: dict[str, str] = {}
    for line in (content or "").splitlines():
        m_num = _NUMERIC_FACT_RE.match(line)
        if m_num:
            label, val = m_num.group(1).strip(), m_num.group(2).strip()
            numerics[_norm_key(label)] = val
            continue
        m_gl = _GLOSSARY_BOLD_RE.match(line)
        if m_gl:
            term, defn = m_gl.group(1).strip(), m_gl.group(2).strip()
            glossary[_norm_key(term)] = defn
    return glossary, numerics


def check_cross_document_consistency(
    db: Session,
    *,
    plan,
    glossary: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Check glossary term definitions and numeric facts across all documents in ``plan``."""
    docs = list(
        db.execute(
            select(Document)
            .where(Document.plan_id == plan.id)
            .order_by(Document.document_id)
        ).scalars().all()
    )

    canonical_glossary: dict[str, str] = {
        _norm_key(k): v.strip() for k, v in (glossary or {}).items() if k.strip() and v.strip()
    }

    term_occurrences: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    numeric_occurrences: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    docs_checked: list[dict[str, Any]] = []

    for doc in docs:
        rev: DocumentRevision | None = None
        if doc.current_revision_id is not None:
            rev = db.get(DocumentRevision, doc.current_revision_id)
        content = rev.content if rev is not None else ""
        doc_label = f"{doc.document_id} ({doc.title})"
        docs_checked.append(
            {
                "document_id": str(doc.id),
                "key": doc.document_id,
                "title": doc.title,
                "revision_id": str(rev.id) if rev is not None else None,
            }
        )
        doc_glossary, doc_numerics = extract_document_facts(content)
        for term_key, defn in doc_glossary.items():
            term_occurrences[term_key].append((str(doc.id), doc_label, defn))
        for metric_key, val in doc_numerics.items():
            numeric_occurrences[metric_key].append((str(doc.id), doc_label, val))

    contradictions: list[dict[str, Any]] = []
    merged_glossary: dict[str, str] = dict(canonical_glossary)

    # 1. Check glossary contradictions against canonical glossary and between documents
    for term_key, entries in sorted(term_occurrences.items()):
        if term_key not in merged_glossary and entries:
            merged_glossary[term_key] = entries[0][2]

        if term_key in canonical_glossary:
            canon_norm = _norm_text(canonical_glossary[term_key])
            for doc_id, doc_label, defn in entries:
                if _norm_text(defn) != canon_norm:
                    contradictions.append(
                        {
                            "kind": "glossary_contradiction",
                            "term": term_key,
                            "documents": ["plan_glossary", doc_label],
                            "document_ids": ["plan_glossary", doc_id],
                            "definitions": {
                                "plan_glossary": canonical_glossary[term_key],
                                doc_label: defn,
                            },
                            "message": (
                                f"Glossary contradiction for term '{term_key}' between "
                                f"plan_glossary and {doc_label}."
                            ),
                        }
                    )

        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                id_a, label_a, def_a = entries[i]
                id_b, label_b, def_b = entries[j]
                if _norm_text(def_a) != _norm_text(def_b):
                    contradictions.append(
                        {
                            "kind": "glossary_contradiction",
                            "term": term_key,
                            "documents": [label_a, label_b],
                            "document_ids": [id_a, id_b],
                            "definitions": {label_a: def_a, label_b: def_b},
                            "message": (
                                f"Glossary contradiction for term '{term_key}' between "
                                f"{label_a} and {label_b}."
                            ),
                        }
                    )

    # 2. Check numeric contradictions between documents
    for metric_key, entries in sorted(numeric_occurrences.items()):
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                id_a, label_a, val_a = entries[i]
                id_b, label_b, val_b = entries[j]
                if _norm_numeric(val_a) != _norm_numeric(val_b):
                    contradictions.append(
                        {
                            "kind": "numeric_contradiction",
                            "metric": metric_key,
                            "documents": [label_a, label_b],
                            "document_ids": [id_a, id_b],
                            "values": {label_a: val_a, label_b: val_b},
                            "message": (
                                f"Numeric contradiction for '{metric_key}' between "
                                f"{label_a} ({val_a}) and {label_b} ({val_b})."
                            ),
                        }
                    )

    return {
        "plan_id": str(plan.id),
        "status": "PASS" if not contradictions else "FAIL",
        "documents_checked": docs_checked,
        "glossary": merged_glossary,
        "contradiction_count": len(contradictions),
        "contradictions": contradictions,
  }
