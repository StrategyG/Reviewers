"""Operational HTTP endpoints: /live, /ready, /health/dependencies, /metrics, and Trusted Approval UI API."""

from __future__ import annotations

from typing import Any

from app.cloud_browser_mcp.contracts import ControlPlaneError, HealthStatus, PrincipalContext
from app.cloud_browser_mcp.engine import CloudBrowserControlPlane


def render_prometheus_metrics(cp: CloudBrowserControlPlane) -> str:
    """Export PRD Section 16.4 metrics without sensitive labels or PII."""
    active_sessions = sum(1 for s in cp.sessions.values() if s.state.value == "ACTIVE")
    total_jobs = len(cp.jobs)
    unknown_outcomes = sum(1 for j in cp.jobs.values() if j.state.value == "UNKNOWN_OUTCOME")
    audit_events = len(cp.audit._events)
    audit_dlq = len(cp.audit._dlq)
    lines = [
        "# HELP browser_session_active Currently active isolated browser sessions",
        "# TYPE browser_session_active gauge",
        f"browser_session_active {active_sessions}",
        "# HELP browser_jobs_total Total tracked browser jobs",
        "# TYPE browser_jobs_total counter",
        f"browser_jobs_total {total_jobs}",
        "# HELP unknown_outcome_total Total external write jobs with UNKNOWN_OUTCOME requiring reconciliation",
        "# TYPE unknown_outcome_total counter",
        f"unknown_outcome_total {unknown_outcomes}",
        "# HELP audit_events_total Total append-only audit events recorded",
        "# TYPE audit_events_total counter",
        f"audit_events_total {audit_events}",
        "# HELP audit_outbox_dlq_total Total audit outbox events in DLQ",
        "# TYPE audit_outbox_dlq_total gauge",
        f"audit_outbox_dlq_total {audit_dlq}",
    ]
    return "\n".join(lines) + "\n"


def build_cloud_browser_router(cp: CloudBrowserControlPlane) -> Any:
    """Create a FastAPI APIRouter for StrategyG/Reviewers (/api/v1/cloud-browser/*)."""
    try:
        from fastapi import APIRouter, HTTPException, Response
    except ImportError as exc:
        raise RuntimeError("FastAPI is required to mount the HTTP router.") from exc

    router = APIRouter(prefix="/api/v1/cloud-browser", tags=["cloud-browser-mcp"])

    @router.get("/live")
    def get_live() -> dict[str, Any]:
        return cp.health_live()

    @router.get("/ready")
    def get_ready(response: Response) -> dict[str, Any]:
        payload = cp.health_ready()
        if not payload["ready"]:
            response.status_code = 503
        return payload

    @router.get("/health/dependencies")
    def get_dependencies(response: Response) -> dict[str, Any]:
        payload = cp.health_dependencies()
        if payload["status"] != HealthStatus.HEALTHY.value:
            response.status_code = 503
        return payload

    @router.get("/metrics")
    def get_metrics() -> Response:
        return Response(content=render_prometheus_metrics(cp), media_type="text/plain; version=0.0.4")

    @router.post("/approvals/{approval_id}/decide")
    def decide_approval(approval_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            approver = PrincipalContext(
                tenant_id=str(body["tenant_id"]),
                principal_id=str(body["approver_id"]),
                issuer=str(body.get("issuer", "trusted-approval-ui")),
                audience=str(body.get("audience", "apex-cloud-browser-mcp")),
                roles=tuple(body.get("roles", ("approver",))),
                scopes=tuple(body.get("scopes", ("browser:approval:review",))),
            )
            rec = cp.approval_broker.decide_approval(
                approver=approver,
                approval_id=approval_id,
                approve=bool(body["approve"]),
                trusted_ui_origin=str(body["trusted_ui_origin"]),
                target_page_origin=str(body["target_page_origin"]),
            )
            return {"approval_id": rec.approval_id, "decision": rec.decision, "approver_id": rec.approver_id}
        except (KeyError, ControlPlaneError) as exc:
            status = exc.http_status if isinstance(exc, ControlPlaneError) else 400
            detail = exc.message if isinstance(exc, ControlPlaneError) else f"Missing field: {exc}"
            raise HTTPException(status_code=status, detail=detail) from exc

    return router
