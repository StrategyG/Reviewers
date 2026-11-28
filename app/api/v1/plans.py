"""Document plan routes — propose, preview, tree editor, validate,
approve, revise, impact (Fase 2, spec sections 6, 13).

Route handlers are thin; all business logic lives in PlanService.
Project isolation: propose/list go through the project dependency
(non-member -> 404); plan-scoped routes go through ``require_plan_*``
which resolves the plan's project server-side (non-member -> 404,
insufficient role -> 403).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    PlanAccess,
    ProjectAccess,
    require_plan_approve,
    require_plan_read,
    require_plan_write,
    require_project_read,
    require_project_write,
)
from app.domain.errors import NotFoundError
from app.infra.db.session import get_db
from app.models.plan import DocumentPlan
from app.schemas.plan import (
    DependencyCreate,
    DependencyResponse,
    ImpactReportResponse,
    NodeCreate,
    NodeMove,
    NodeResponse,
    NodeUpdate,
    PlanChangeLogResponse,
    PlanResponse,
    PlanSummary,
    PlanUpdate,
    PlanValidationFindingResponse,
    PlanValidationResponse,
    PlanValidationRunResponse,
    ProposePlanRequest,
)
from app.services import plan_service

router = APIRouter(tags=["document-plans"])


def _to_response(plan: DocumentPlan, *, include_validation: bool = False) -> PlanResponse:
    nodes = sorted(plan.nodes, key=lambda n: n.sort_order)
    required = sum(1 for n in nodes if n.required)
    summary = PlanSummary(
        node_count=len(nodes),
        required_count=required,
        optional_count=len(nodes) - required,
        dependency_count=len(plan.dependencies),
        mandatory_dependency_count=sum(1 for d in plan.dependencies if d.mandatory),
        approved=plan.status.value == "APPROVED",
    )
    validation = None
    if include_validation:
        summary_data = plan_service.validation_summary(plan)
        validation = PlanValidationResponse(**summary_data)
    return PlanResponse(
        id=plan.id,
        project_id=plan.project_id,
        brief_revision_id=plan.brief_revision_id,
        version=plan.version,
        status=plan.status,
        title=plan.title,
        category=plan.category,
        rationale=plan.rationale,
        requested_deliverables=list(plan.requested_deliverables or []),
        parameters=dict(plan.parameters or {}),
        supersedes_id=plan.supersedes_id,
        created_by_id=plan.created_by_id,
        approved_by_id=plan.approved_by_id,
        approved_at=plan.approved_at,
        created_at=plan.created_at,
        updated_at=plan.updated_at,
        nodes=[NodeResponse.model_validate(n) for n in nodes],
        dependencies=[DependencyResponse.model_validate(d) for d in plan.dependencies],
        summary=summary,
        validation=validation,
    )


# --- Propose + list (project-scoped) ---


@router.post(
    "/projects/{project_id}/document-plans/propose",
    response_model=PlanResponse,
    status_code=201,
)
def propose_plan(
    payload: ProposePlanRequest,
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_write),
):
    """Propose a document plan from the project's active brief revision.

    Deterministic rule algorithm (spec 6): no AI provider is called.
    The proposal is saved as a DRAFT plan (new version) for user
    editing before approval. The response includes the live validation
    summary of the proposed tree.
    """
    plan = plan_service.propose_plan(db, project=access.project, actor=access.user, payload=payload)
    return _to_response(plan, include_validation=True)


@router.get("/projects/{project_id}/document-plans", response_model=list[PlanResponse])
def list_plans(
    db: Session = Depends(get_db),
    access: ProjectAccess = Depends(require_project_read),
):
    return [
        _to_response(p, include_validation=False)
        for p in plan_service.list_plans(db, project_id=access.project.id)
    ]


# --- Preview / get (plan-scoped) ---


@router.get("/document-plans/{plan_id}", response_model=PlanResponse)
def get_plan(access: PlanAccess = Depends(require_plan_read)):
    """Preview the full tree: nodes + dependencies + summary + live
    validation status, for the plan editor UI (spec 12)."""
    return _to_response(access.plan, include_validation=True)


# --- Metadata edit (DRAFT only) ---


@router.patch("/document-plans/{plan_id}", response_model=PlanResponse)
def update_plan(
    payload: PlanUpdate,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    plan = plan_service.update_plan_metadata(db, plan=access.plan, actor=access.user, payload=payload)
    return _to_response(plan, include_validation=True)


# --- Tree editor: nodes (DRAFT only) ---


@router.post(
    "/document-plans/{plan_id}/nodes",
    response_model=NodeResponse,
    status_code=201,
)
def add_node(
    payload: NodeCreate,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    return plan_service.add_node(db, plan=access.plan, actor=access.user, payload=payload)


@router.patch("/document-plans/{plan_id}/nodes/{node_id}", response_model=NodeResponse)
def update_node(
    node_id: str,
    payload: NodeUpdate,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    return plan_service.update_node(db, plan=access.plan, actor=access.user, node_id=node_id, payload=payload)


@router.post("/document-plans/{plan_id}/nodes/{node_id}/move", response_model=NodeResponse)
def move_node(
    node_id: str,
    payload: NodeMove,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    return plan_service.move_node(
        db, plan=access.plan, actor=access.user, node_id=node_id,
        parent_node_id=payload.parent_node_id, sort_order=payload.sort_order,
    )


@router.delete("/document-plans/{plan_id}/nodes/{node_id}", status_code=204)
def delete_node(
    node_id: str,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    plan_service.delete_node(db, plan=access.plan, actor=access.user, node_id=node_id)
    return None


# --- Tree editor: dependencies (DRAFT only) ---


@router.post(
    "/document-plans/{plan_id}/dependencies",
    response_model=DependencyResponse,
    status_code=201,
)
def add_dependency(
    payload: DependencyCreate,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    return plan_service.add_dependency(db, plan=access.plan, actor=access.user, payload=payload)


@router.delete("/document-plans/{plan_id}/dependencies/{dependency_id}", status_code=204)
def delete_dependency(
    dependency_id: uuid.UUID,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    plan_service.delete_dependency(db, plan=access.plan, actor=access.user, dependency_id=dependency_id)
    return None


# --- Validation ---


@router.post("/document-plans/{plan_id}/validate", response_model=PlanValidationResponse)
def validate_plan(
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_read),
):
    """Run the deterministic plan validation and return structured
    findings (spec 6). Any member may run it; it never mutates the plan.
    The result is persisted as a new validation run (history is never
    overwritten) and its ID is returned as ``run_id``."""
    summary = plan_service.run_validation(db, plan=access.plan, actor=access.user)
    return PlanValidationResponse(**summary)


def _run_response(run, *, include_findings: bool = False) -> PlanValidationRunResponse:
    resp = PlanValidationRunResponse.model_validate(run)
    resp.finding_count = len(run.findings)
    # model_validate eagerly fills ``findings`` from the relationship;
    # the list endpoint returns counts only, the detail endpoint the
    # full per-node findings.
    resp.findings = (
        [PlanValidationFindingResponse.model_validate(f) for f in run.findings]
        if include_findings
        else None
    )
    return resp


@router.get("/document-plans/{plan_id}/validations", response_model=list[PlanValidationRunResponse])
def list_plan_validations(
    limit: int = 20,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_read),
):
    """Stored validation runs for this plan, newest first (Item B).
    Read back without recomputing — the runs survive plan edits and
    process restarts. Each run carries its plan version, status and
    finding counts; use the detail endpoint for the per-node findings."""
    return [
        _run_response(run)
        for run in plan_service.list_validation_runs(db, plan=access.plan, limit=limit)
    ]


@router.get(
    "/document-plans/{plan_id}/validations/{run_id}",
    response_model=PlanValidationRunResponse,
)
def get_plan_validation(
    run_id: uuid.UUID,
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_read),
):
    """One stored validation run with its full per-node findings."""
    run = plan_service.get_validation_run(db, plan=access.plan, run_id=run_id)
    return _run_response(run, include_findings=True)


# --- Approval / revision / impact ---


@router.post("/document-plans/{plan_id}/approve", response_model=PlanResponse)
def approve_plan(
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_approve),
):
    """Approve a DRAFT plan (OWNER/ADMIN only). The plan must pass
    validation; on success it is frozen (immutable) and the project
    moves to PLAN_APPROVED."""
    plan = plan_service.approve_plan(db, plan=access.plan, actor=access.user, role=access.role)
    return _to_response(plan, include_validation=True)


@router.post(
    "/document-plans/{plan_id}/revise",
    response_model=PlanResponse,
    status_code=201,
)
def revise_plan(
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_write),
):
    """Create a new DRAFT revision (version+1) from an APPROVED plan,
    copying its nodes and dependencies. The approved plan stays the
    frozen reference until the new revision is approved."""
    plan = plan_service.revise_plan(db, plan=access.plan, actor=access.user)
    return _to_response(plan, include_validation=True)


@router.get("/document-plans/{plan_id}/impact", response_model=ImpactReportResponse)
def plan_impact(
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_read),
):
    """Impact report: what changed vs the previous plan version, and
    which dependent documents are affected (spec 6 step 9, 10)."""
    return ImpactReportResponse(**plan_service.compute_impact(db, plan=access.plan))


@router.get("/document-plans/{plan_id}/history", response_model=list[PlanChangeLogResponse])
def plan_history(
    db: Session = Depends(get_db),
    access: PlanAccess = Depends(require_plan_read),
):
    """Minimal change history of DRAFT edits (plus propose/approve/
    revise entries) for this plan version."""
    return plan_service.list_change_log(db, plan=access.plan)


# Re-export for tests that import the router module directly.
__all__ = ["router"]
