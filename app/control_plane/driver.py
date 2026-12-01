"""Reference control-plane driver (R4.4) for the Generative Document Engine.

An *external* autonomous executor that holds its project / brief / plan /
approval records in GDE while executing the stages itself — the documented
R4.4 pattern (``docs/CONTROL_PLANE.md``). The driver talks to GDE
**only through MCP tools**: it never imports the service layer, never
touches the database, and never calls the HTTP API. The production
transport is the stdio MCP client (``app.control_plane.stdio_client``);
tests inject a fake client or an in-process adapter over the same tool
surface, so the stage machine under test is the one that runs live.

Pipeline (each stage maps explicitly to GDE plan nodes; the mapping is
recorded in the run result)::

    BRIEF -> PLAN -> [HUMAN GATE: approve_plan] -> GENERATE -> REVISE
    -> VALIDATE -> REVIEW -> AWAITING_HUMAN_REVIEW

Hard bounds (G-3, user decision 2 Dec 2026 — the autonomy ceiling is
DRAFT valid + ready for review, forever):

* The driver NEVER calls ``approve_plan``, ``decide_review``,
  ``create_waiver``, ``mark_ready_for_export``, ``create_export``,
  ``upload_export_to_drive``, ``resolve_revision_task``,
  ``requeue_dead_letter`` or any other approval / release / manual
  override tool. An allowlist enforces this: any other tool name
  raises :class:`ForbiddenToolError` before a call is made.
* The driver stops at the plan gate (a DRAFT plan) and at the review
  gate (submitted reviews awaiting a human decision). It is resumable:
  re-running it with the same ``--plan-id`` (or ``--state-file``)
  continues after the human clears the gate.
* Revision rounds are bounded (``max_revision_rounds``, default 3)
  and generation calls are bounded (``max_generation_calls``, default
  25). Exceeding either fails closed: the run stops with a terminal
  status and the exact open revision tasks / blocking findings, and
  nothing is submitted for review that is not valid.
* Every step is appended to ``result.audit`` (stage, tool, outcome);
  GDE audits every tool call server-side as well.

The revision loop is driven by the R2.5 per-node outcomes: after a
batch settles, ``get_job_dag`` gives the per-node status plus the
``revision_task`` key, and ``list_revision_tasks`` lists the OPEN
tasks. A round revises each failed node (``revise_document`` with an
instruction built from the task error + latest findings, best effort)
and re-runs the failed nodes — plus nodes that were BLOCKED by them —
with ``generate_batch(node_ids=[...])``. A node that succeeds in a
later run auto-resolves its task (R2.5); the driver never resolves a
task manually. After the rounds are exhausted with OPEN tasks left,
the run ends ``NEEDS_HUMAN_REVISION`` with the exact task list.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Protocol

__all__ = [
    "ALLOWED_TOOLS",
    "FORBIDDEN_TOOLS",
    "BLOCKING_SEVERITIES",
    "ControlPlaneClient",
    "ControlPlaneDriver",
    "ControlPlaneToolError",
    "DriverBudgetError",
    "DriverConfig",
    "DriverResult",
    "DriverStatus",
    "ForbiddenToolError",
    "Stage",
    "run_driver",
]

# Tools the driver may call. Everything else — in particular every
# approval / release / manual-override tool — is forbidden by
# construction (see FORBIDDEN_TOOLS).
ALLOWED_TOOLS = frozenset({
    "create_project",
    "get_project",
    "update_brief",
    "propose_plan",
    "get_plan",
    "list_project_members",
    "list_documents",
    "get_document",
    "generate_batch",
    "get_job",
    "get_job_dag",
    "list_revision_tasks",
    "list_findings",
    "run_validation",
    "run_self_validation",
    "revise_document",
    "submit_review",
})

# The tools the driver must never call, named explicitly so a review
# can check the allowlist against this list. approve_plan /
# decide_review are human gates; create_waiver / mark_ready_for_export
# / create_export / upload_export_to_drive are release steps;
# resolve_revision_task is a human decision about a failed node;
# requeue_dead_letter / resume_job / bulk_job_action /
# reconcile_stale_running are operator recovery actions.
FORBIDDEN_TOOLS = frozenset({
    "approve_plan",
    "decide_review",
    "create_waiver",
    "mark_ready_for_export",
    "create_export",
    "upload_export_to_drive",
    "resolve_revision_task",
    "requeue_dead_letter",
    "resume_job",
    "bulk_job_action",
    "reconcile_stale_running",
    "request_cancel",
    "add_project_member",
    "remove_project_member",
    "create_document",
    "generate_document",
    "generate_long_document",
    "revise_with_provider_feedback",
    "revalidate_template_documents",
})

# One generation call each (run_self_validation counts once: its own
# iterations are bounded by the tool, max 3).
GENERATION_CALL_TOOLS = frozenset({
    "generate_batch", "revise_document", "run_self_validation",
})

# A validation finding at these severities blocks submission.
BLOCKING_SEVERITIES = frozenset({"CRITICAL", "MAJOR"})

TERMINAL_JOB_STATUSES = frozenset({
    "SUCCEEDED", "FAILED", "PAUSED", "CANCELLED",
})

# Brief fields accepted by the update_brief tool.
BRIEF_FIELDS = (
    "free_text", "project_name", "purpose", "background", "audience",
    "scope", "exclusions", "constraints", "required_deliverables",
    "formats", "acceptance_criteria", "open_questions", "assumptions",
    "language", "tone",
)


class DriverStatus(str, Enum):
    """Terminal status of a driver run.

    AWAITING_* are clean stops at a human gate; NEEDS_HUMAN_REVISION
    is a fail-closed escalation; BLOCKED / FAILED need operator
    attention before any resume.
    """

    AWAITING_PLAN_APPROVAL = "AWAITING_PLAN_APPROVAL"
    AWAITING_HUMAN_REVIEW = "AWAITING_HUMAN_REVIEW"
    NEEDS_HUMAN_REVISION = "NEEDS_HUMAN_REVISION"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


class Stage(str, Enum):
    BRIEF = "BRIEF"
    PLAN = "PLAN"
    GENERATE = "GENERATE"
    REVISE = "REVISE"
    VALIDATE = "VALIDATE"
    REVIEW = "REVIEW"


class ControlPlaneToolError(RuntimeError):
    """A tool call failed (transport or tool error)."""


class ForbiddenToolError(RuntimeError):
    """The driver tried to call a tool outside its allowlist."""


class DriverBudgetError(RuntimeError):
    """A hard driver bound was exceeded (fail-closed)."""


class ControlPlaneClient(Protocol):
    """The only thing the driver needs: one MCP tool call."""

    def call_tool(self, name: str, arguments: dict) -> dict:
        ...


@dataclass
class DriverConfig:
    """Run configuration. ``project_id`` or ``project_name`` selects /
    creates the project; ``plan_id`` resumes after the plan gate."""

    project_id: str | None = None
    project_name: str = "Control-plane run"
    brief: dict | None = None
    plan_id: str | None = None
    reviewer_email: str | None = None
    engine: str = "template"
    max_revision_rounds: int = 3
    max_generation_calls: int = 25
    poll_interval_seconds: float = 1.0
    poll_timeout_seconds: float = 300.0
    state_file: str | None = None
    # Test / embedding seam: called once per QUEUED job id to execute
    # it (in production the external worker does this; None means the
    # driver only polls). Never used to approve, release, or revise.
    job_executor: Callable[[str], None] | None = None


@dataclass
class DriverResult:
    status: DriverStatus
    message: str
    project_id: str | None = None
    plan_id: str | None = None
    job_ids: list[str] = field(default_factory=list)
    # Explicit executor-stage -> GDE plan-node mapping (R4.4).
    stage_node_map: dict[str, list[str]] = field(default_factory=dict)
    documents: list[dict] = field(default_factory=list)
    reviews: list[dict] = field(default_factory=list)
    open_tasks: list[dict] = field(default_factory=list)
    blocking_findings: list[dict] = field(default_factory=list)
    calls_made: int = 0
    generation_calls: int = 0
    audit: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        out = asdict(self)
        out["status"] = self.status.value
        return out

    def state(self) -> dict:
        """Resumable state (written to the state file)."""
        return {
            "version": 1,
            "project_id": self.project_id,
            "plan_id": self.plan_id,
            "status": self.status.value,
            "job_ids": list(self.job_ids),
        }


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class ControlPlaneDriver:
    """Runs brief -> plan -> generate -> revise -> validate -> review
    through MCP tools only, stopping at the human gates."""

    def __init__(self, client: ControlPlaneClient, config: DriverConfig):
        self.client = client
        self.config = config
        self.calls_made = 0
        self.generation_calls = 0
        self.audit: list[dict] = []
        self._executed_jobs: set[str] = set()
        # Run progress, kept on the instance so even a fail-closed
        # terminal return (error path) carries the full context for
        # the operator and for the resumable state file.
        self.project_id: str | None = None
        self.plan_id: str | None = None
        self.job_ids: list[str] = []
        self.stage_node_map: dict[str, list[str]] = {}
        self.documents: list[dict] = []
        self.reviews: list[dict] = []
        self.open_tasks: list[dict] = []
        self.blocking_findings: list[dict] = []

    # -- plumbing ---------------------------------------------------

    def _step(self, stage: Stage | str, tool: str, outcome: str,
              detail: str = "") -> None:
        self.audit.append({
            "at": _utcnow(),
            "stage": stage.value if isinstance(stage, Stage) else str(stage),
            "tool": tool,
            "outcome": outcome,
            "detail": detail,
        })

    def _call(self, stage: Stage, tool: str, arguments: dict) -> dict:
        if tool not in ALLOWED_TOOLS:
            raise ForbiddenToolError(
                f"tool {tool!r} is outside the control-plane allowlist "
                f"(forbidden: {sorted(FORBIDDEN_TOOLS & {tool}) or tool!r}); "
                "the driver never approves, releases, or overrides")
        if tool in GENERATION_CALL_TOOLS:
            if self.generation_calls >= self.config.max_generation_calls:
                raise DriverBudgetError(
                    f"generation-call budget exhausted: "
                    f"{self.generation_calls} of "
                    f"{self.config.max_generation_calls} calls used; "
                    "refusing to generate more (fail-closed)")
            self.generation_calls += 1
        self.calls_made += 1
        try:
            result = self.client.call_tool(tool, arguments)
        except Exception as exc:  # noqa: BLE001 - fail-closed below
            self._step(stage, tool, "error", str(exc)[:300])
            raise ControlPlaneToolError(f"{tool} failed: {exc}") from exc
        self._step(stage, tool, "ok", _summarize(tool, result))
        return result

    def _save_state(self, result: DriverResult) -> None:
        if not self.config.state_file:
            return
        path = Path(self.config.state_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result.state(), indent=2), encoding="utf-8")
        tmp.replace(path)

    def _finish(self, status: DriverStatus, message: str, **kw: Any) -> DriverResult:
        fields = {
            "project_id": self.project_id,
            "plan_id": self.plan_id,
            "job_ids": list(self.job_ids),
            "stage_node_map": dict(self.stage_node_map),
            "documents": list(self.documents),
            "reviews": list(self.reviews),
            "open_tasks": list(self.open_tasks),
            "blocking_findings": list(self.blocking_findings),
        }
        fields.update(kw)
        result = DriverResult(
            status=status, message=message,
            calls_made=self.calls_made,
            generation_calls=self.generation_calls,
            audit=list(self.audit), **fields)
        self._save_state(result)
        return result

    # -- job polling -------------------------------------------------

    def _wait_for_job(self, stage: Stage, job_id: str) -> dict:
        """Poll get_job until the job settles or the deadline hits."""
        deadline = time.monotonic() + self.config.poll_timeout_seconds
        while True:
            job = self._call(stage, "get_job", {"job_id": job_id})["job"]
            status = job["status"]
            if status == "QUEUED" and self.config.job_executor is not None \
                    and job_id not in self._executed_jobs:
                self._executed_jobs.add(job_id)
                self._step(stage, "job_executor", "run", f"job {job_id}")
                self.config.job_executor(job_id)
                continue
            if status in TERMINAL_JOB_STATUSES:
                return job
            if time.monotonic() >= deadline:
                raise DriverBudgetError(
                    f"job {job_id} did not settle within "
                    f"{self.config.poll_timeout_seconds}s "
                    f"(last status {status}); refusing to proceed "
                    "(fail-closed — resume later, the job keeps running)")
            time.sleep(self.config.poll_interval_seconds)

    # -- stages ------------------------------------------------------

    def run(self) -> DriverResult:
        try:
            return self._run()
        except (ForbiddenToolError, DriverBudgetError,
                ControlPlaneToolError) as exc:
            status = (DriverStatus.BLOCKED if isinstance(exc, DriverBudgetError)
                      else DriverStatus.FAILED)
            return self._finish(status, str(exc))
        except Exception as exc:  # noqa: BLE001 - fail-closed
            return self._finish(DriverStatus.FAILED,
                                f"unexpected driver error: {exc}")

    def _run(self) -> DriverResult:
        cfg = self.config
        project_id = cfg.project_id
        plan_id = cfg.plan_id

        # Resume from a state file when no explicit ids were given.
        if cfg.state_file and (project_id is None or plan_id is None):
            state = _load_state(cfg.state_file)
            project_id = project_id or state.get("project_id")
            plan_id = plan_id or state.get("plan_id")

        if project_id is None:
            out = self._call(Stage.BRIEF, "create_project",
                             {"name": cfg.project_name})
            project_id = out["project"]["id"]
        else:
            self._call(Stage.BRIEF, "get_project",
                       {"project_id": project_id})
        self.project_id = project_id

        if cfg.brief:
            args = {"project_id": project_id}
            args.update({k: v for k, v in cfg.brief.items()
                         if k in BRIEF_FIELDS and v is not None})
            self._call(Stage.BRIEF, "update_brief", args)

        if plan_id is None:
            out = self._call(Stage.PLAN, "propose_plan",
                             {"project_id": project_id})
            plan = out["plan"]
            plan_id = plan["id"]
        else:
            plan = self._call(Stage.PLAN, "get_plan",
                              {"plan_id": plan_id})["plan"]
        self.plan_id = plan_id
        nodes = [n["node_id"] for n in plan.get("nodes", [])]
        self.stage_node_map = {"PLAN": list(nodes)}

        # HUMAN GATE 1 — plan approval. The driver never approves.
        if plan.get("status") != "APPROVED":
            return self._finish(
                DriverStatus.AWAITING_PLAN_APPROVAL,
                f"plan {plan_id} is {plan.get('status')}: awaiting human "
                f"approval (approve_plan), then re-run with "
                f"--plan-id {plan_id}")

        # GENERATE — whole plan as one batch job.
        out = self._call(Stage.GENERATE, "generate_batch",
                         {"plan_id": plan_id, "engine": cfg.engine})
        job = out["job"]
        job_id = job["id"]
        self.job_ids = [job_id]
        self.stage_node_map["GENERATE"] = list(nodes)
        job = self._wait_for_job(Stage.GENERATE, job_id)
        if job["status"] in ("PAUSED", "CANCELLED"):
            return self._finish(
                DriverStatus.BLOCKED,
                f"batch job {job_id} is {job['status']}: resume / requeue "
                "is an operator action the driver does not take")
        dag = self._call(Stage.GENERATE, "get_job_dag",
                         {"job_id": job_id})["dag"]
        # Job items and revision tasks carry the stable document CODE
        # ("DOC-001"); the document tools need the Document row UUID.
        # list_documents resolves code -> UUID (and node -> UUID).
        doc_uuid = self._refresh_doc_map(Stage.GENERATE, project_id, plan_id)
        self.documents = self._documents_from_dag(dag, doc_uuid)

        # REVISE — R2.5 loop over OPEN revision tasks.
        for round_no in range(1, cfg.max_revision_rounds + 1):
            tasks = self._call(
                Stage.REVISE, "list_revision_tasks",
                {"project_id": project_id, "plan_id": plan_id,
                 "status": "OPEN"})["tasks"]
            if not tasks:
                break
            failed_nodes = [t["node_id"] for t in tasks]
            blocked_nodes = self._blocked_nodes(dag)
            rerun_nodes = _in_plan_order(
                nodes, sorted(set(failed_nodes) | set(blocked_nodes)))
            self.stage_node_map.setdefault("REVISE", [])
            for n in rerun_nodes:
                if n not in self.stage_node_map["REVISE"]:
                    self.stage_node_map["REVISE"].append(n)
            self._step(Stage.REVISE, "revision_round", "start",
                       f"round {round_no}/{cfg.max_revision_rounds}: "
                       f"OPEN tasks for {failed_nodes}; "
                       f"re-running {rerun_nodes}")
            for task in tasks:
                self._revise_one(task, doc_uuid)
            out = self._call(Stage.REVISE, "generate_batch",
                             {"plan_id": plan_id, "node_ids": rerun_nodes,
                              "engine": cfg.engine})
            round_job_id = out["job"]["id"]
            self.job_ids.append(round_job_id)
            job = self._wait_for_job(Stage.REVISE, round_job_id)
            if job["status"] in ("PAUSED", "CANCELLED"):
                return self._finish(
                    DriverStatus.BLOCKED,
                    f"revision job {round_job_id} is {job['status']}: "
                    "operator action required")
            dag = self._call(Stage.REVISE, "get_job_dag",
                             {"job_id": round_job_id})["dag"]
            doc_uuid = self._refresh_doc_map(Stage.REVISE, project_id, plan_id)
            self.documents = self._documents_from_dag(
                dag, doc_uuid, self.documents)

        self.open_tasks = self._call(
            Stage.REVISE, "list_revision_tasks",
            {"project_id": project_id, "plan_id": plan_id,
             "status": "OPEN"})["tasks"]

        # VALIDATE — final revisions of every succeeded node.
        valid_docs, blocked_docs, findings = self._validate(self.documents)
        self.blocking_findings = findings
        self.stage_node_map["VALIDATE"] = [d["node_id"] for d in valid_docs]
        self.stage_node_map["VALIDATE_BLOCKED"] = [
            d["node_id"] for d in blocked_docs]

        # REVIEW — submit every valid document; never decide.
        if valid_docs:
            reviewer_id = self._resolve_reviewer(project_id)
            if reviewer_id is None:
                return self._finish(
                    DriverStatus.BLOCKED,
                    "no reviewer member (REVIEWER / OWNER / ADMIN) found "
                    "in the project: assign one before the driver can "
                    "submit for review")
            self.stage_node_map["REVIEW"] = [d["node_id"] for d in valid_docs]
            for doc in valid_docs:
                self._submit_one(doc, reviewer_id)

        if self.open_tasks or blocked_docs:
            return self._finish(
                DriverStatus.NEEDS_HUMAN_REVISION,
                "driver stopped fail-closed: "
                f"{len(self.open_tasks)} OPEN revision task(s) and "
                f"{len(blocked_docs)} document(s) with blocking findings "
                "remain; valid documents were submitted for review, "
                "nothing was approved or released")

        return self._finish(
            DriverStatus.AWAITING_HUMAN_REVIEW,
            f"all {len(valid_docs)} document(s) are DRAFT-valid and "
            f"submitted for review ({len(self.reviews)} review(s)); awaiting a "
            "human decision (decide_review). The driver approved and "
            "released nothing.")

    # -- helpers -----------------------------------------------------

    def _refresh_doc_map(self, stage: Stage, project_id: str, plan_id: str
                         ) -> dict[str, str]:
        """Plan-node id -> Document row UUID for this plan.

        The batch DAG and the revision tasks name documents by their
        stable code (``DOC-001``); the document tools take the row
        UUID. ``list_documents`` is the only MCP read that carries
        both, keyed by node.
        """
        docs = self._call(stage, "list_documents",
                          {"project_id": project_id}).get("documents", [])
        return {d["node_id"]: d["id"] for d in docs
                if d.get("plan_id") == plan_id and d.get("node_id")}

    def _documents_from_dag(self, dag: dict, doc_uuid: dict,
                            previous: list[dict] | None = None) -> list[dict]:
        """Merge a DAG report into the document list (latest wins).

        ``document_id`` is the Document row UUID the tools need;
        ``document_code`` is the stable ``DOC-`` code from the DAG.
        """
        merged: dict[str, dict] = {}
        for doc in (previous or []):
            merged[doc["node_id"]] = dict(doc)
        for node_id, res in (dag.get("results") or {}).items():
            task = res.get("revision_task") or {}
            merged[node_id] = {
                "node_id": node_id,
                "document_id": doc_uuid.get(node_id),
                "document_code": task.get("document_id")
                or (res.get("output") or {}).get("document_id"),
                "status": res.get("status"),
                "error": res.get("error"),
                "revision_task": res.get("revision_task"),
            }
        order = {n: i for i, n in enumerate(
            [d["node_id"] for d in (previous or [])]
            + [n for n in dag.get("results", {})])}
        return [merged[k] for k in sorted(merged, key=lambda k: order.get(k, 99))]

    def _blocked_nodes(self, dag: dict) -> list[str]:
        """Nodes BLOCKED by a failed upstream in the latest DAG."""
        return [nid for nid, res in (dag.get("results") or {}).items()
                if res.get("status") == "BLOCKED"]

    def _revise_one(self, task: dict, doc_uuid: dict) -> None:
        """Best-effort single-document revision for one OPEN task.

        The instruction is built from the task error + latest
        findings. The task names its document by stable code; the
        revision needs the row UUID (``doc_uuid``, keyed by node).
        When the document has no current revision there is nothing
        to revise — the batch re-run below regenerates it. A failed
        revise never aborts the round: the re-run is the repair, and
        the round bound is the fail-closed guard.
        """
        doc_id = doc_uuid.get(task["node_id"])
        if not doc_id:
            self._step(Stage.REVISE, "revise_document", "skipped",
                       f"node {task['node_id']}: no document yet")
            return
        try:
            doc = self._call(Stage.REVISE, "get_document",
                             {"document_id": doc_id})["document"]
        except ControlPlaneToolError:
            self._step(Stage.REVISE, "revise_document", "skipped",
                       f"node {task['node_id']}: document unreadable")
            return
        if not doc.get("current_revision_id"):
            self._step(Stage.REVISE, "revise_document", "skipped",
                       f"node {task['node_id']}: no revision to revise")
            return
        findings = self._call(Stage.REVISE, "list_findings",
                              {"document_id": doc_id}).get("findings", [])
        failing = "; ".join(
            f"{f.get('rule_id')}: {f.get('message')}" for f in findings
            if f.get("severity") in BLOCKING_SEVERITIES) or "none listed"
        instruction = (
            f"Revision task {task['id']} for node {task['node_id']}: "
            f"{task.get('error') or task.get('error_code') or 'failed node'}. "
            f"Blocking findings: {failing}. "
            "Address each finding; keep all other content unchanged.")
        try:
            self._call(Stage.REVISE, "revise_document",
                       {"document_id": doc_id, "instruction": instruction,
                        "engine": self.config.engine})
        except ControlPlaneToolError as exc:
            self._step(Stage.REVISE, "revise_document", "failed-continue",
                       f"node {task['node_id']}: {exc}")

    def _submit_one(self, doc: dict, reviewer_id: str) -> None:
        """Submit one valid document for review.

        A ConflictError saying the revision already has a pending
        review means the goal is already achieved (a previous run,
        or a human, submitted this exact revision) — record it as
        already-pending and continue. Any other failure aborts the
        run fail-closed (``_finish`` keeps the reviews so far).
        """
        try:
            out = self._call(
                Stage.REVIEW, "submit_review",
                {"document_id": doc["document_id"],
                 "reviewer_id": reviewer_id,
                 "comment": "Submitted by the R4.4 control-plane "
                            "driver; awaiting a human decision."})
        except ControlPlaneToolError as exc:
            if "already has a pending review" in str(exc):
                self._step(Stage.REVIEW, "submit_review",
                           "already-pending",
                           f"node {doc['node_id']}: {exc}"[:200])
                self.reviews.append({
                    "document_id": doc["document_id"],
                    "status": "ALREADY_PENDING",
                    "note": str(exc)[:300]})
                return
            raise
        self.reviews.append(out["review"])

    def _validate(self, documents: list[dict]
                  ) -> tuple[list[dict], list[dict], list[dict]]:
        """Validate the final revision of every SUCCEEDED node.

        A document is valid when run_validation reports no blocking
        finding (CRITICAL/MAJOR, or a FAIL run). Otherwise the M4
        self-validation loop gets one bounded repair attempt; a
        document that still has blocking findings afterwards is
        reported, never submitted. A SUCCEEDED node whose document
        UUID cannot be resolved is blocked, never silently skipped:
        an unvalidated document must not reach review.
        """
        valid: list[dict] = []
        blocked_docs: list[dict] = []
        all_findings: list[dict] = []
        for doc in documents:
            if doc.get("status") != "SUCCEEDED":
                continue
            doc_id = doc.get("document_id")
            if not doc_id:
                all_findings.append({
                    "rule_id": "DRIVER_DOC_UNRESOLVED", "status": "FAIL",
                    "severity": "MAJOR", "node_id": doc["node_id"],
                    "message": "SUCCEEDED node has no resolvable document "
                               "UUID (list_documents did not return it)"})
                blocked_docs.append({**doc, "self_validation_outcome": None})
                self._step(Stage.VALIDATE, "run_validation", "blocked",
                           f"node {doc['node_id']}: no document UUID")
                continue
            run = self._call(Stage.VALIDATE, "run_validation",
                             {"document_id": doc_id})["run"]
            findings = run.get("findings", [])
            blocking = [f for f in findings
                        if f.get("severity") in BLOCKING_SEVERITIES]
            if run.get("status") == "FAIL" and not blocking:
                # A FAIL run with no CRITICAL/MAJOR finding still
                # blocks: never treat a failing run as valid.
                blocking = findings or [{
                    "rule_id": "VALIDATION_FAIL", "status": "FAIL",
                    "severity": "MAJOR",
                    "message": "validation run FAILED with no findings listed"}]
            if not blocking:
                valid.append(doc)
                continue
            self._step(Stage.VALIDATE, "run_self_validation", "repair",
                       f"node {doc['node_id']}: "
                       f"{len(blocking)} blocking finding(s)")
            out = self._call(Stage.VALIDATE, "run_self_validation",
                             {"document_id": doc_id,
                              "engine": self.config.engine,
                              "max_iterations": 3})["self_validation"]
            if out.get("outcome") == "CONVERGED":
                valid.append(doc)
                continue
            all_findings.extend(
                {**f, "node_id": doc["node_id"],
                 "document_id": doc_id} for f in blocking)
            blocked_docs.append({**doc, "self_validation_outcome":
                                 out.get("outcome")})
            self._step(Stage.VALIDATE, "run_self_validation", "escalated",
                       f"node {doc['node_id']}: outcome "
                       f"{out.get('outcome')}")
        return valid, blocked_docs, all_findings

    def _resolve_reviewer(self, project_id: str) -> str | None:
        """Reviewer user id: the configured email, else the project
        OWNER, else any REVIEWER/ADMIN member. None when the project
        has no eligible member."""
        members = self._call(Stage.REVIEW, "list_project_members",
                             {"project_id": project_id}).get("members", [])
        if self.config.reviewer_email:
            for m in members:
                if (m.get("email") or "").lower() == \
                        self.config.reviewer_email.lower():
                    if m.get("role") in ("REVIEWER", "OWNER", "ADMIN"):
                        return m["user_id"]
            return None
        for role in ("OWNER", "REVIEWER", "ADMIN"):
            for m in members:
                if m.get("role") == role:
                    return m["user_id"]
        return None


def _summarize(tool: str, result: dict) -> str:
    if tool == "generate_batch":
        job = result.get("job", {})
        return f"job {job.get('id')} {job.get('status')}"
    if tool == "get_job":
        job = result.get("job", {})
        return f"job {job.get('id')} {job.get('status')}"
    if tool == "get_job_dag":
        dag = result.get("dag", {})
        results = dag.get("results", {})
        counts: dict[str, int] = {}
        for res in results.values():
            counts[res.get("status", "?")] = \
                counts.get(res.get("status", "?"), 0) + 1
        return f"job {result.get('job_id')} {result.get('status')}: {counts}"
    if tool == "list_revision_tasks":
        return f"summary {result.get('summary')}"
    if tool == "propose_plan":
        plan = result.get("plan", {})
        return f"plan {plan.get('id')} {plan.get('status')}"
    if tool == "get_plan":
        plan = result.get("plan", {})
        return f"plan {plan.get('id')} {plan.get('status')}"
    if tool == "submit_review":
        review = result.get("review", {})
        return f"review {review.get('id')} {review.get('status')}"
    if tool == "run_self_validation":
        sv = result.get("self_validation", {})
        return f"outcome {sv.get('outcome')}"
    return ""


def _in_plan_order(plan_nodes: list[str], subset: list[str]) -> list[str]:
    order = {n: i for i, n in enumerate(plan_nodes)}
    return sorted(subset, key=lambda n: order.get(n, len(order)))


def _load_state(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def run_driver(client: ControlPlaneClient,
               config: DriverConfig) -> DriverResult:
    """One-shot entry point (used by the CLI and by tests)."""
    return ControlPlaneDriver(client, config).run()
