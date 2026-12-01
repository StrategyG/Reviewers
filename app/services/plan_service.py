"""DocumentArchitectureService — plan proposal, tree editing, validation,
approval, revision (Fase 2, spec sections 5, 6, 10, 13).

Rules enforced here (not in routes):
- Proposals are deterministic (rule algorithm in app/domain/rules.py);
  no AI provider is involved in Fase 2.
- Only DRAFT plans are mutable. Any mutation attempt on an APPROVED
  (or SUPERSEDED) plan raises ConflictError with an explicit message
  pointing at ``POST /document-plans/{id}/revise``.
- Approval requires OWNER/ADMIN (enforced in the route via
  ``require_plan_access``) and a validation run with zero FAIL findings.
- Approving sets the project state to PLAN_APPROVED; proposing or
  revising sets it to PLAN_DRAFT.
- Every propose/edit/approve/revise is recorded in the audit log and
  in PlanChangeLog (minimal DRAFT change history).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain import rules
from app.domain.enums import (
    APPROVE_PLAN_ROLES,
    AuditEventType,
    PlanStatus,
    ProjectState,
    Role,
    ValidationSeverity,
    ValidationStatus,
)
from app.domain.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.domain.rules import DependencyInput, NodeInput, PlanFinding
from app.models.brief import Brief
from app.models.plan import Dependency, DocumentNode, DocumentPlan, PlanChangeLog
from app.models.plan_validation import PlanValidationFinding, PlanValidationRun
from app.models.project import Project
from app.models.source import Source
from app.models.user import User
from app.schemas.plan import (
    DependencyCreate,
    NodeCreate,
    NodeUpdate,
    PlanUpdate,
    ProposePlanRequest,
)
from app.services import audit_service

_APPROVE_ROLES = APPROVE_PLAN_ROLES


# ---------------------------------------------------------------------------
# Lookups / guards
# ---------------------------------------------------------------------------

def get_plan(db: Session, *, plan_id: uuid.UUID) -> DocumentPlan:
    plan = db.get(DocumentPlan, plan_id)
    if plan is None:
        raise NotFoundError("document plan not found")
    return plan


def list_plans(db: Session, *, project_id: uuid.UUID) -> list[DocumentPlan]:
    return list(
        db.execute(
            select(DocumentPlan)
            .where(DocumentPlan.project_id == project_id)
            .order_by(DocumentPlan.version)
        ).scalars().all()
    )


def get_latest_plan(db: Session, *, project_id: uuid.UUID) -> DocumentPlan | None:
    return db.execute(
        select(DocumentPlan)
        .where(DocumentPlan.project_id == project_id)
        .order_by(DocumentPlan.version.desc())
        .limit(1)
    ).scalar_one_or_none()


def _require_draft(plan: DocumentPlan) -> None:
    if plan.status != PlanStatus.DRAFT:
        raise ConflictError(
            f"document plan v{plan.version} is {plan.status.value} and immutable; "
            "create a new revision with POST "
            f"/api/v1/document-plans/{plan.id}/revise instead of editing it"
        )


def _require_approver(role: Role) -> None:
    if role not in _APPROVE_ROLES:
        raise ForbiddenError(
            f"role {role.value} may not approve a document plan; "
            "approval requires OWNER or ADMIN "
            "(REVIEWER approval needs an explicit assignment, which is not implemented yet)"
        )


def _log_change(db: Session, *, plan: DocumentPlan, actor: User, action: str, detail: dict) -> None:
    db.add(PlanChangeLog(plan_id=plan.id, actor_id=actor.id, action=action, detail=detail))


def _audit(db: Session, *, event_type: AuditEventType, actor: User, plan: DocumentPlan, detail: dict) -> None:
    audit_service.record_event(
        db, event_type=event_type, user_id=actor.id, project_id=plan.project_id,
        entity_type="document_plan", entity_id=plan.id, detail=detail,
    )


# ---------------------------------------------------------------------------
# Validation (pure rule engine over the plan's current rows)
# ---------------------------------------------------------------------------

def _nodes_to_inputs(nodes: list[DocumentNode]) -> list[NodeInput]:
    return [
        NodeInput(
            node_id=n.node_id, document_id=n.document_id, path=n.path, title=n.title,
            node_type=n.node_type.value, purpose=n.purpose or "",
            intended_reader=n.intended_reader or "", format=n.format or "",
            required=n.required, required_sections=list(n.required_sections or []),
            required_clauses=list(n.required_clauses or []),
            forbidden_clauses=list(n.forbidden_clauses or []),
            optional_sections=list(n.optional_sections or []),
            acceptance_criteria=list(n.acceptance_criteria or []),
            parent_node_id=n.parent_node_id,
        )
        for n in nodes
    ]


def _deps_to_inputs(deps: list[Dependency]) -> list[DependencyInput]:
    return [
        DependencyInput(
            source_node_id=d.source_node_id, target_node_id=d.target_node_id,
            type=d.type.value, mandatory=d.mandatory, direction=d.direction.value,
        )
        for d in deps
    ]


def validate_plan_rows(plan: DocumentPlan) -> tuple[list[PlanFinding], bool]:
    findings = rules.validate_plan(
        _nodes_to_inputs(list(plan.nodes)),
        _deps_to_inputs(list(plan.dependencies)),
        requested_deliverables=list(plan.requested_deliverables or []),
    )
    return findings, rules.plan_is_valid(findings)


def _summary_dict(plan: DocumentPlan, findings: list[PlanFinding], valid: bool,
                  run_id: uuid.UUID | None = None) -> dict:
    return {
        "plan_id": plan.id,
        "version": plan.version,
        "ruleset_version": rules.PLAN_RULESET_VERSION,
        "valid": valid,
        "findings": [f.to_dict() for f in findings],
        "error_count": sum(1 for f in findings if f.status == "FAIL"),
        "warning_count": sum(1 for f in findings if f.level == "warning"),
        "run_id": run_id,
    }


def validation_summary(plan: DocumentPlan) -> dict:
    """Live-computed summary (no persistence). Used by plan responses
    and MCP ``get_plan`` where the caller only needs the current
    state of the tree, not a stored run."""
    findings, valid = validate_plan_rows(plan)
    return _summary_dict(plan, findings, valid)


def persist_validation_run(
    db: Session, *, plan: DocumentPlan, actor: User,
    findings: list[PlanFinding], valid: bool,
) -> PlanValidationRun:
    """Persist one validation execution (run + per-node findings) so
    it can be read back without recomputation. A re-run creates a NEW
    run; runs are never updated. Flushes but does not commit — the
    caller owns the transaction (``run_validation`` / ``approve_plan``
    commit; a failed approval still commits the run first, so the
    evidence survives the refusal)."""
    counts: dict[str, int] = {}
    for f in findings:
        counts[f.status] = counts.get(f.status, 0) + 1
    run = PlanValidationRun(
        project_id=plan.project_id, plan_id=plan.id, plan_version=plan.version,
        ruleset_version=rules.PLAN_RULESET_VERSION,
        status=ValidationStatus.PASS if valid else ValidationStatus.FAIL,
        summary={**counts, "valid": valid,
                 "error_count": sum(1 for f in findings if f.status == "FAIL"),
                 "warning_count": sum(1 for f in findings if f.level == "warning")},
        evidence={
            "checks_run": sorted({f.rule_id for f in findings}),
            "node_count": len(list(plan.nodes)),
            "dependency_count": len(list(plan.dependencies)),
        },
        created_by_id=actor.id,
    )
    db.add(run)
    db.flush()
    for f in findings:
        db.add(PlanValidationFinding(
            run_id=run.id, project_id=plan.project_id, plan_id=plan.id,
            plan_version=plan.version, target=f.target, rule_id=f.rule_id,
            severity=ValidationSeverity(f.severity), status=ValidationStatus(f.status),
            level=f.level, message=f.message, evidence={"detail": f.evidence or ""},
            expected=f.expected, recommended_action=f.recommended_action,
        ))
    db.flush()
    return run


def run_validation(db: Session, *, plan: DocumentPlan, actor: User) -> dict:
    findings, valid = validate_plan_rows(plan)
    run = persist_validation_run(db, plan=plan, actor=actor, findings=findings, valid=valid)
    summary = _summary_dict(plan, findings, valid, run_id=run.id)
    _audit(db, event_type=AuditEventType.PLAN_VALIDATED, actor=actor, plan=plan,
           detail={"version": plan.version, "valid": summary["valid"],
                   "error_count": summary["error_count"], "warning_count": summary["warning_count"],
                   "plan_validation_run_id": str(run.id)})
    db.commit()
    return summary


def list_validation_runs(db: Session, *, plan: DocumentPlan, limit: int = 20) -> list[PlanValidationRun]:
    """Stored validation runs for this plan, newest first."""
    return list(
        db.execute(
            select(PlanValidationRun)
            .where(PlanValidationRun.plan_id == plan.id)
            .order_by(PlanValidationRun.created_at.desc(), PlanValidationRun.id.desc())
            .limit(max(1, min(limit, 100)))
        ).scalars().all()
    )


def get_validation_run(db: Session, *, plan: DocumentPlan, run_id: uuid.UUID) -> PlanValidationRun:
    run = db.get(PlanValidationRun, run_id)
    if run is None or run.plan_id != plan.id:
        raise NotFoundError(f"plan validation run '{run_id}' not found for this plan")
    return run


def latest_validation_run(db: Session, *, plan: DocumentPlan) -> PlanValidationRun | None:
    runs = list_validation_runs(db, plan=plan, limit=1)
    return runs[0] if runs else None


# ---------------------------------------------------------------------------
# Proposal (deterministic, spec 6 algorithm)
# ---------------------------------------------------------------------------

def propose_plan(
    db: Session, *, project: Project, actor: User, payload: ProposePlanRequest
) -> DocumentPlan:
    if project.state == ProjectState.ARCHIVED:
        raise ConflictError("cannot propose a plan for an archived project")
    brief = db.execute(select(Brief).where(Brief.project_id == project.id)).scalar_one_or_none()
    if brief is None or brief.current_revision_id is None:
        raise ValidationError("a brief with at least one revision is required before proposing a plan")
    snapshot = dict(brief.current_revision.snapshot or {})

    requested = payload.requested_deliverables
    if requested is None:
        requested = [str(d) for d in (snapshot.get("required_deliverables") or [])]
    source_summaries = [
        f"{s.title} ({s.authority.value})"
        for s in db.execute(
            select(Source).where(Source.project_id == project.id).order_by(Source.created_at)
        ).scalars().all()
    ]
    category, proposed_nodes, proposed_deps = rules.propose_plan_nodes(
        brief_snapshot=snapshot,
        category=payload.category,
        format_preferences=payload.format_preferences or None,
        requested_deliverables=requested,
        source_summaries=source_summaries,
    )

    latest = get_latest_plan(db, project_id=project.id)
    version = (latest.version + 1) if latest else 1
    title = payload.title or f"{project.name} — Document Plan v{version}"
    plan = DocumentPlan(
        project_id=project.id,
        brief_revision_id=brief.current_revision_id,
        version=version,
        status=PlanStatus.DRAFT,
        title=title,
        category=category,
        rationale=(
            f"Deterministic proposal from brief revision "
            f"v{brief.current_revision.version} (category: {category}). "
            "Each document exists for a distinct purpose and reader; "
            "inferred documents are marked as such."
        ),
        requested_deliverables=requested,
        parameters={
            "category": payload.category,
            "format_preferences": payload.format_preferences or [],
            "requested_deliverables": requested,
            "ruleset_version": rules.PLAN_RULESET_VERSION,
            "algorithm": "deterministic-rule-proposal-v1",
        },
        supersedes_id=latest.id if latest and latest.status == PlanStatus.APPROVED else None,
        created_by_id=actor.id,
    )
    db.add(plan)
    db.flush()

    for i, pn in enumerate(proposed_nodes):
        db.add(DocumentNode(
            plan_id=plan.id, node_id=pn.node_id, document_id=pn.document_id,
            path=pn.path, title=pn.title, node_type=pn.node_type,
            purpose=pn.purpose, intended_reader=pn.intended_reader, format=pn.format,
            required=pn.required, required_sections=pn.required_sections,
            required_clauses=pn.required_clauses,
            forbidden_clauses=pn.forbidden_clauses,
            optional_sections=pn.optional_sections, inputs=pn.inputs,
            source_requirements=pn.source_requirements,
            approval_required=pn.approval_required,
            acceptance_criteria=pn.acceptance_criteria, rationale=pn.rationale,
            inferred=pn.inferred, parent_node_id=pn.parent_node_id, sort_order=i,
        ))
    for pd in proposed_deps:
        db.add(Dependency(
            plan_id=plan.id, source_node_id=pd.source_node_id,
            target_node_id=pd.target_node_id, direction=pd.direction,
            type=pd.type, mandatory=pd.mandatory, reason=pd.reason,
        ))
    if project.state != ProjectState.PLAN_DRAFT:
        project.state = ProjectState.PLAN_DRAFT
    _log_change(db, plan=plan, actor=actor, action="plan.proposed",
                detail={"version": version, "category": category,
                        "node_count": len(proposed_nodes),
                        "brief_revision_id": str(brief.current_revision_id)})
    _audit(db, event_type=AuditEventType.PLAN_PROPOSED, actor=actor, plan=plan,
           detail={"version": version, "category": category,
                   "node_count": len(proposed_nodes),
                   "brief_revision_id": str(brief.current_revision_id)})
    db.commit()
    db.refresh(plan)
    return plan


# ---------------------------------------------------------------------------
# Tree editor (DRAFT only)
# ---------------------------------------------------------------------------

def update_plan_metadata(
    db: Session, *, plan: DocumentPlan, actor: User, payload: PlanUpdate
) -> DocumentPlan:
    _require_draft(plan)
    changed: dict = {}
    if payload.title is not None and payload.title != plan.title:
        plan.title = payload.title
        changed["title"] = payload.title
    if payload.category is not None and payload.category != plan.category:
        plan.category = payload.category
        changed["category"] = payload.category
    if payload.rationale is not None and payload.rationale != plan.rationale:
        plan.rationale = payload.rationale
        changed["rationale"] = payload.rationale
    if changed:
        _log_change(db, plan=plan, actor=actor, action="plan.updated", detail=changed)
        _audit(db, event_type=AuditEventType.PLAN_UPDATED, actor=actor, plan=plan,
               detail={"version": plan.version, **changed})
        db.commit()
        db.refresh(plan)
    return plan


def _get_node(db: Session, *, plan: DocumentPlan, node_id: str) -> DocumentNode:
    node = db.execute(
        select(DocumentNode).where(
            DocumentNode.plan_id == plan.id, DocumentNode.node_id == node_id
        )
    ).scalar_one_or_none()
    if node is None:
        raise NotFoundError(f"node '{node_id}' not found in plan v{plan.version}")
    return node


def add_node(db: Session, *, plan: DocumentPlan, actor: User, payload: NodeCreate) -> DocumentNode:
    _require_draft(plan)
    for existing in plan.nodes:
        if existing.node_id == payload.node_id:
            raise ConflictError(f"node ID '{payload.node_id}' already exists in this plan")
        if existing.document_id == payload.document_id:
            raise ConflictError(f"document ID '{payload.document_id}' already exists in this plan")
        if existing.path == payload.path:
            raise ConflictError(f"path '{payload.path}' already exists in this plan")
    if payload.parent_node_id is not None and not any(
        n.node_id == payload.parent_node_id for n in plan.nodes
    ):
        raise ValidationError(f"parent node '{payload.parent_node_id}' does not exist in this plan")
    node = DocumentNode(
        plan_id=plan.id, node_id=payload.node_id, document_id=payload.document_id,
        path=payload.path, title=payload.title, node_type=payload.node_type,
        purpose=payload.purpose, intended_reader=payload.intended_reader,
        format=payload.format, required=payload.required,
        required_sections=payload.required_sections,
        required_clauses=payload.required_clauses,
        forbidden_clauses=payload.forbidden_clauses,
        optional_sections=payload.optional_sections, inputs=payload.inputs,
        source_requirements=payload.source_requirements,
        approval_required=payload.approval_required,
        acceptance_criteria=payload.acceptance_criteria, rationale=payload.rationale,
        inferred=payload.inferred, parent_node_id=payload.parent_node_id,
        sort_order=payload.sort_order,
    )
    db.add(node)
    _log_change(db, plan=plan, actor=actor, action="node.added",
                detail={"node_id": payload.node_id, "title": payload.title, "path": payload.path})
    _audit(db, event_type=AuditEventType.PLAN_NODE_CHANGED, actor=actor, plan=plan,
           detail={"action": "node.added", "node_id": payload.node_id})
    db.commit()
    db.refresh(node)
    return node


def update_node(
    db: Session, *, plan: DocumentPlan, actor: User, node_id: str, payload: NodeUpdate
) -> DocumentNode:
    _require_draft(plan)
    node = _get_node(db, plan=plan, node_id=node_id)
    data = payload.model_dump(exclude_unset=True)
    if "document_id" in data and data["document_id"] != node.document_id:
        if any(n.document_id == data["document_id"] and n.id != node.id for n in plan.nodes):
            raise ConflictError(f"document ID '{data['document_id']}' already exists in this plan")
    if "path" in data and data["path"] != node.path:
        if any(n.path == data["path"] and n.id != node.id for n in plan.nodes):
            raise ConflictError(f"path '{data['path']}' already exists in this plan")
    if "parent_node_id" in data and data["parent_node_id"] is not None:
        if data["parent_node_id"] == node.node_id:
            raise ValidationError("a node cannot be its own parent")
        if not any(n.node_id == data["parent_node_id"] for n in plan.nodes):
            raise ValidationError(f"parent node '{data['parent_node_id']}' does not exist in this plan")
    changed = {}
    for key, value in data.items():
        if getattr(node, key) != value:
            setattr(node, key, value)
            changed[key] = value
    if changed:
        _log_change(db, plan=plan, actor=actor, action="node.updated",
                    detail={"node_id": node_id, "changed": changed})
        _audit(db, event_type=AuditEventType.PLAN_NODE_CHANGED, actor=actor, plan=plan,
               detail={"action": "node.updated", "node_id": node_id, "changed": sorted(changed)})
        db.commit()
        db.refresh(node)
    return node


def move_node(
    db: Session, *, plan: DocumentPlan, actor: User, node_id: str,
    parent_node_id: str | None, sort_order: int | None,
) -> DocumentNode:
    _require_draft(plan)
    node = _get_node(db, plan=plan, node_id=node_id)
    if parent_node_id is not None:
        if parent_node_id == node.node_id:
            raise ValidationError("a node cannot be its own parent")
        if not any(n.node_id == parent_node_id for n in plan.nodes):
            raise ValidationError(f"parent node '{parent_node_id}' does not exist in this plan")
    old_parent, old_order = node.parent_node_id, node.sort_order
    node.parent_node_id = parent_node_id
    if sort_order is not None:
        node.sort_order = sort_order
    _log_change(db, plan=plan, actor=actor, action="node.moved",
                detail={"node_id": node_id, "from_parent": old_parent, "to_parent": parent_node_id,
                        "from_order": old_order, "to_order": node.sort_order})
    _audit(db, event_type=AuditEventType.PLAN_NODE_CHANGED, actor=actor, plan=plan,
           detail={"action": "node.moved", "node_id": node_id})
    db.commit()
    db.refresh(node)
    return node


def delete_node(db: Session, *, plan: DocumentPlan, actor: User, node_id: str) -> None:
    _require_draft(plan)
    node = _get_node(db, plan=plan, node_id=node_id)
    # Remove dependencies that reference this node (either end), so no
    # dangling edge survives the deletion; children are reparented to
    # the deleted node's parent instead of being orphaned.
    removed_deps = db.execute(
        select(Dependency).where(
            Dependency.plan_id == plan.id,
            (Dependency.source_node_id == node_id) | (Dependency.target_node_id == node_id),
        )
    ).scalars().all()
    for dep in removed_deps:
        db.delete(dep)
    for child in plan.nodes:
        if child.parent_node_id == node_id:
            child.parent_node_id = node.parent_node_id
    db.delete(node)
    _log_change(db, plan=plan, actor=actor, action="node.removed",
                detail={"node_id": node_id, "title": node.title,
                        "removed_dependencies": len(removed_deps)})
    _audit(db, event_type=AuditEventType.PLAN_NODE_CHANGED, actor=actor, plan=plan,
           detail={"action": "node.removed", "node_id": node_id,
                   "removed_dependencies": len(removed_deps)})
    db.commit()


def add_dependency(
    db: Session, *, plan: DocumentPlan, actor: User, payload: DependencyCreate
) -> Dependency:
    _require_draft(plan)
    existing = db.execute(
        select(Dependency).where(
            Dependency.plan_id == plan.id,
            Dependency.source_node_id == payload.source_node_id,
            Dependency.target_node_id == payload.target_node_id,
            Dependency.type == payload.type,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(
            f"dependency {payload.source_node_id} -> {payload.target_node_id} "
            f"({payload.type.value}) already exists in this plan"
        )
    dep = Dependency(
        plan_id=plan.id, source_node_id=payload.source_node_id,
        target_node_id=payload.target_node_id, direction=payload.direction,
        type=payload.type, mandatory=payload.mandatory, reason=payload.reason,
        status=payload.status,
    )
    db.add(dep)
    db.flush()
    _log_change(db, plan=plan, actor=actor, action="dependency.added",
                detail={"source": payload.source_node_id, "target": payload.target_node_id,
                        "type": payload.type.value, "mandatory": payload.mandatory})
    _audit(db, event_type=AuditEventType.PLAN_DEPENDENCY_CHANGED, actor=actor, plan=plan,
           detail={"action": "dependency.added", "source": payload.source_node_id,
                   "target": payload.target_node_id, "type": payload.type.value})
    db.commit()
    db.refresh(dep)
    return dep


def delete_dependency(db: Session, *, plan: DocumentPlan, actor: User, dependency_id: uuid.UUID) -> None:
    _require_draft(plan)
    dep = db.get(Dependency, dependency_id)
    if dep is None or dep.plan_id != plan.id:
        raise NotFoundError("dependency not found in this plan")
    db.delete(dep)
    _log_change(db, plan=plan, actor=actor, action="dependency.removed",
                detail={"source": dep.source_node_id, "target": dep.target_node_id,
                        "type": dep.type.value})
    _audit(db, event_type=AuditEventType.PLAN_DEPENDENCY_CHANGED, actor=actor, plan=plan,
           detail={"action": "dependency.removed", "source": dep.source_node_id,
                   "target": dep.target_node_id, "type": dep.type.value})
    db.commit()


# ---------------------------------------------------------------------------
# Approval / revision / impact
# ---------------------------------------------------------------------------

def approve_plan(db: Session, *, plan: DocumentPlan, actor: User, role: Role) -> DocumentPlan:
    _require_approver(role)
    if plan.status != PlanStatus.DRAFT:
        raise ConflictError(f"only a DRAFT plan can be approved; plan v{plan.version} is {plan.status.value}")
    # The validation that justifies (or refuses) this approval is
    # persisted as a run first — and committed immediately — so the
    # evidence survives even when the approval itself is refused.
    findings, valid = validate_plan_rows(plan)
    run = persist_validation_run(db, plan=plan, actor=actor, findings=findings, valid=valid)
    db.commit()
    if not valid:
        errors = [f for f in findings if f.status == "FAIL"]
        raise ValidationError(
            "plan cannot be approved: validation failed with "
            f"{len(errors)} error(s) — " + "; ".join(f"{e.rule_id} ({e.target}): {e.message}" for e in errors[:5])
            + f" (stored validation run {run.id})"
        )
    plan.status = PlanStatus.APPROVED
    plan.approved_by_id = actor.id
    plan.approved_at = datetime.now(timezone.utc)
    # A newly approved revision supersedes the plan it was revised from.
    if plan.supersedes_id is not None:
        previous = db.get(DocumentPlan, plan.supersedes_id)
        if previous is not None and previous.status == PlanStatus.APPROVED:
            previous.status = PlanStatus.SUPERSEDED
    project = db.get(Project, plan.project_id)
    if project is not None and project.state != ProjectState.ARCHIVED:
        project.state = ProjectState.PLAN_APPROVED
    _log_change(db, plan=plan, actor=actor, action="plan.approved",
                detail={"version": plan.version, "approved_by": str(actor.id),
                        "plan_validation_run_id": str(run.id)})
    _audit(db, event_type=AuditEventType.PLAN_APPROVED, actor=actor, plan=plan,
           detail={"version": plan.version, "approved_by": str(actor.id),
                   "plan_validation_run_id": str(run.id)})
    db.commit()
    db.refresh(plan)
    return plan


def revise_plan(db: Session, *, plan: DocumentPlan, actor: User) -> DocumentPlan:
    """Create a new DRAFT revision (version+1) copying the approved
    plan's nodes and dependencies. The source plan becomes SUPERSEDED
    only once the new revision is approved (until then both exist; the
    source stays the approved reference)."""
    if plan.status != PlanStatus.APPROVED:
        raise ConflictError(
            f"only an APPROVED plan can be revised; plan v{plan.version} is {plan.status.value}"
        )
    latest = get_latest_plan(db, project_id=plan.project_id)
    version = (latest.version + 1) if latest else plan.version + 1
    new_plan = DocumentPlan(
        project_id=plan.project_id,
        brief_revision_id=plan.brief_revision_id,
        version=version,
        status=PlanStatus.DRAFT,
        title=plan.title,
        category=plan.category,
        rationale=plan.rationale,
        requested_deliverables=list(plan.requested_deliverables or []),
        parameters=dict(plan.parameters or {}),
        supersedes_id=plan.id,
        created_by_id=actor.id,
    )
    db.add(new_plan)
    db.flush()
    for node in sorted(plan.nodes, key=lambda n: n.sort_order):
        db.add(DocumentNode(
            plan_id=new_plan.id, node_id=node.node_id, document_id=node.document_id,
            path=node.path, title=node.title, node_type=node.node_type,
            purpose=node.purpose, intended_reader=node.intended_reader, format=node.format,
            required=node.required, required_sections=list(node.required_sections or []),
            required_clauses=list(node.required_clauses or []),
            forbidden_clauses=list(node.forbidden_clauses or []),
            optional_sections=list(node.optional_sections or []),
            inputs=list(node.inputs or []),
            source_requirements=list(node.source_requirements or []),
            approval_required=node.approval_required,
            acceptance_criteria=list(node.acceptance_criteria or []),
            rationale=node.rationale, inferred=node.inferred,
            parent_node_id=node.parent_node_id, sort_order=node.sort_order,
        ))
    for dep in plan.dependencies:
        db.add(Dependency(
            plan_id=new_plan.id, source_node_id=dep.source_node_id,
            target_node_id=dep.target_node_id, direction=dep.direction,
            type=dep.type, mandatory=dep.mandatory, reason=dep.reason, status=dep.status,
        ))
    project = db.get(Project, plan.project_id)
    if project is not None and project.state != ProjectState.ARCHIVED:
        project.state = ProjectState.PLAN_DRAFT
    _log_change(db, plan=new_plan, actor=actor, action="plan.revised",
                detail={"version": version, "supersedes_version": plan.version,
                        "supersedes_id": str(plan.id)})
    _audit(db, event_type=AuditEventType.PLAN_REVISED, actor=actor, plan=new_plan,
           detail={"version": version, "supersedes_version": plan.version,
                   "supersedes_id": str(plan.id)})
    db.commit()
    db.refresh(new_plan)
    return new_plan


def compute_impact(db: Session, *, plan: DocumentPlan) -> dict:
    """Diff a plan against the plan version it supersedes (or the
    previous version in the project). Returns added/removed/changed
    nodes, affected dependent documents (nodes that depend on a
    changed/removed node), and dependency changes."""
    previous = None
    if plan.supersedes_id is not None:
        previous = db.get(DocumentPlan, plan.supersedes_id)
    if previous is None:
        previous = db.execute(
            select(DocumentPlan)
            .where(DocumentPlan.project_id == plan.project_id, DocumentPlan.version < plan.version)
            .order_by(DocumentPlan.version.desc())
            .limit(1)
        ).scalar_one_or_none()
    if previous is None:
        return {
            "plan_id": plan.id, "version": plan.version,
            "compared_to_plan_id": None, "compared_to_version": None,
            "added_nodes": [n.node_id for n in plan.nodes],
            "removed_nodes": [], "changed_nodes": [],
            "affected_dependent_nodes": [],
            "added_dependencies": [f"{d.source_node_id}->{d.target_node_id}" for d in plan.dependencies],
            "removed_dependencies": [],
        }

    def node_sig(n: DocumentNode) -> tuple:
        return (n.title, n.path, n.document_id, n.purpose, n.intended_reader,
                n.format, n.required, tuple(n.required_sections or []),
                tuple(n.acceptance_criteria or []), n.parent_node_id)

    prev_nodes = {n.node_id: n for n in previous.nodes}
    cur_nodes = {n.node_id: n for n in plan.nodes}
    added = [nid for nid in cur_nodes if nid not in prev_nodes]
    removed = [nid for nid in prev_nodes if nid not in cur_nodes]
    changed = [
        nid for nid in cur_nodes
        if nid in prev_nodes and node_sig(cur_nodes[nid]) != node_sig(prev_nodes[nid])
    ]
    changed_set = set(changed) | set(removed)
    affected = sorted({
        d.source_node_id for d in plan.dependencies
        if d.target_node_id in changed_set and d.source_node_id not in changed_set
    })
    prev_deps = {f"{d.source_node_id}->{d.target_node_id}:{d.type.value}" for d in previous.dependencies}
    cur_deps = {f"{d.source_node_id}->{d.target_node_id}:{d.type.value}" for d in plan.dependencies}
    return {
        "plan_id": plan.id, "version": plan.version,
        "compared_to_plan_id": previous.id, "compared_to_version": previous.version,
        "added_nodes": added, "removed_nodes": removed, "changed_nodes": changed,
        "affected_dependent_nodes": affected,
        "added_dependencies": sorted(cur_deps - prev_deps),
        "removed_dependencies": sorted(prev_deps - cur_deps),
    }


def list_change_log(db: Session, *, plan: DocumentPlan) -> list[PlanChangeLog]:
    return list(
        db.execute(
            select(PlanChangeLog)
            .where(PlanChangeLog.plan_id == plan.id)
            .order_by(PlanChangeLog.created_at)
        ).scalars().all()
    )
