"""R4.4 control-plane driver: unit tests over a scripted fake client
plus integration tests over the real in-memory FastMCP session.

The driver never touches the service layer or the database — the fake
client proves the stage machine, the allowlist, the bounds and the
fail-closed terminals; the integration tests prove the same machine
against the real MCP tools (template engine only, no provider).

Failure injection for the integration tests reuses the monkeypatched
``_generate_one`` from ``tests/test_mcp_r2_5_wiring.py``: N002 raises
while the flag is set, N001/N003 generate for real.
"""

from __future__ import annotations

import uuid

import pytest

from app.control_plane.driver import (
    ALLOWED_TOOLS,
    FORBIDDEN_TOOLS,
    ControlPlaneDriver,
    DriverConfig,
    DriverStatus,
    ForbiddenToolError,
    run_driver,
)
from app.schemas.auth import RegisterRequest
from app.services import auth_service, generation_service, template_service
from app.services.template_service import GENERAL_REPORT_TEMPLATE
from app.domain.enums import TemplateScope
from app.models.template import Template
from app.models.user import User
from sqlalchemy import select
from tests.conftest import TestSessionLocal
from tests.test_mcp_r1_2_r1_3_wiring import (
    _add_reviewer,
    _call_tool,
    _clean_queue_clients,
)
from tests.test_mcp_r2_5_wiring import _fail_node
from tests.test_phase3_generation import BRIEF3
from tests.test_worker_redelivery import fake_redis, zero_backoff

__all__ = ["fake_redis", "zero_backoff", "_clean_queue_clients"]

NODES = ["N001", "N002", "N003"]
OWNER_EMAIL = "driver-owner@example.com"
REVIEWER_EMAIL = "reviewer-r12r13@example.com"

# BRIEF3 with the open questions answered AND the free text enriched
# to name every draft section topic (overview, background, findings,
# risks, limitations, recommendations, purpose, scope, audience).
# That second half is load-bearing, not decoration: the template
# draft's coverage heuristic (`_section_is_covered`, local_draft.py)
# only looks at the free_text / purpose / scope VALUES, so a brief
# that never names a section topic honestly drafts that section
# NEEDS_INPUT and validation FAILs VAL-PLACEHOLDER (MAJOR) — the
# escalation path, covered by test_open_questions_escalate... below.
# BRIEF3's own free text names none of the topics, so {**BRIEF3,
# "open_questions": []} alone still drafts 8 NEEDS_INPUT markers
# (verified 2 Des 2026: all 3 docs NEEDS_HUMAN_REVISION). The
# enrichment below mirrors the live smoke BRIEF
# (gde-r4-4-live-smoke.py), which names the same topics.
BRIEF_COMPLETE = {
    **BRIEF3,
    "open_questions": [],
    "free_text": BRIEF3["free_text"] + (
        " The overview states the purpose, the background explains the "
        "context, the findings present results, risks and limitations "
        "are listed, recommendations follow, the content covers the "
        "widget API, the scope is the public API surface, the audience "
        "is software integrators, and the summary restates the key "
        "points for integrators."),
}


# ---------------------------------------------------------------------------
# Fake client (unit tests)
# ---------------------------------------------------------------------------

class FakeClient:
    """Scripted MCP surface. Knobs drive one scenario at a time."""

    def __init__(self, *, plan_status="APPROVED", nodes=None,
                 job_status="SUCCEEDED", dag_results=None,
                 tasks_responses=None, validation_status="PASS",
                 validation_findings=None, self_validation_outcome="CONVERGED",
                 submit_conflict_nodes=None):
        self.plan_status = plan_status
        self.nodes = list(nodes or NODES)
        self.job_status = job_status
        self.dag_results = dag_results if dag_results is not None else {
            n: {"node_id": n, "status": "SUCCEEDED", "output": None,
                "error": None, "blocked_by": [], "reason": "",
                "revision_task": None}
            for n in self.nodes}
        self.tasks_responses = list(tasks_responses or [])
        self.tasks_default = []
        self.validation_status = validation_status
        self.validation_findings = validation_findings or []
        self.self_validation_outcome = self_validation_outcome
        self.submit_conflict_nodes = set(submit_conflict_nodes or [])
        self.calls: list[tuple[str, dict]] = []
        self._job_no = 0
        self._review_no = 0

    def _task(self, node_id):
        return {"id": f"task-{node_id}", "project_id": "p1",
                "plan_id": "plan1", "node_id": node_id,
                "document_id": f"doc-{node_id}", "job_id": "job-1",
                "status": "OPEN", "error": "provider_error: simulated failure",
                "error_code": "provider_error", "attempts": 1,
                "resolution": None, "resolution_note": None,
                "resolved_by_id": None, "resolved_job_id": None,
                "created_at": None, "updated_at": None, "resolved_at": None}

    def call_tool(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        if name == "create_project":
            return {"project": {"id": "p1", "name": arguments.get("name")}}
        if name == "get_project":
            return {"project": {"id": arguments["project_id"]}}
        if name == "update_brief":
            return {"brief": {"id": "b1"}}
        if name in ("propose_plan", "get_plan"):
            return {"plan": {"id": "plan1", "status": self.plan_status,
                             "nodes": [{"node_id": n} for n in self.nodes]}}
        if name == "generate_batch":
            self._job_no += 1
            return {"job": {"id": f"job-{self._job_no}",
                            "status": "QUEUED",
                            "items": [{"node_id": n,
                                       "document_id": f"doc-{n}",
                                       "status": "PENDING"}
                                      for n in (arguments.get("node_ids")
                                                or self.nodes)]}}
        if name == "get_job":
            node_ids = [n for n in self.nodes]
            return {"job": {"id": arguments["job_id"],
                            "status": self.job_status,
                            "items": [{"node_id": n, "document_id": f"doc-{n}",
                                       "status": self.dag_results[n]["status"]}
                                      for n in node_ids]}}
        if name == "get_job_dag":
            return {"job_id": arguments["job_id"], "status": self.job_status,
                    "dag": {"results": self.dag_results}}
        if name == "list_revision_tasks":
            if self.tasks_responses:
                tasks = self.tasks_responses.pop(0)
            else:
                tasks = self.tasks_default
            return {"project_id": "p1", "plan_id": "plan1", "status": "OPEN",
                    "summary": {"OPEN": len(tasks), "RESOLVED": 0},
                    "tasks": tasks}
        if name == "list_findings":
            return {"document_id": arguments["document_id"], "run_id": None,
                    "findings": []}
        if name == "run_validation":
            return {"run": {"status": self.validation_status,
                            "findings": self.validation_findings}}
        if name == "run_self_validation":
            return {"self_validation":
                    {"outcome": self.self_validation_outcome}}
        if name == "revise_document":
            return {"revision": {"id": "rev-2"},
                    "job": {"id": "job-rev", "status": "SUCCEEDED"}}
        if name == "list_documents":
            return {"documents": [
                {"id": f"doc-{n}", "project_id": "p1", "plan_id": "plan1",
                 "node_id": n, "document_id": f"DOC-{n}",
                 "status": "DRAFT", "current_revision_id": "rev-1"}
                for n in self.nodes]}
        if name == "get_document":
            return {"document": {"id": arguments["document_id"],
                                 "current_revision_id": "rev-1"}}
        if name == "list_project_members":
            return {"members": [{"user_id": "u-owner",
                                 "email": OWNER_EMAIL, "role": "OWNER"},
                                {"user_id": "u-rev",
                                 "email": REVIEWER_EMAIL, "role": "REVIEWER"}]}
        if name == "submit_review":
            node = arguments["document_id"].removeprefix("doc-")
            if node in self.submit_conflict_nodes:
                raise RuntimeError(
                    "revision v1 already has a pending review "
                    "(review r-old); decide it before submitting another")
            self._review_no += 1
            return {"review": {"id": f"review-{self._review_no}",
                               "status": "PENDING"}}
        raise AssertionError(f"fake has no handler for {name}")

    def called(self, name):
        return [args for n, args in self.calls if n == name]


def _driver(fake, **cfg):
    kwargs = {"project_name": "Driver test",
              "brief": dict(BRIEF_COMPLETE),
              "reviewer_email": REVIEWER_EMAIL,
              "poll_interval_seconds": 0.001,
              "poll_timeout_seconds": 5.0}
    kwargs.update(cfg)  # overrides win; no duplicate kwargs
    config = DriverConfig(**kwargs)
    return run_driver(fake, config)


# --- unit: gates + allowlist ---------------------------------------------

def test_draft_plan_stops_at_gate_and_never_generates():
    fake = FakeClient(plan_status="DRAFT")
    result = _driver(fake)
    assert result.status == DriverStatus.AWAITING_PLAN_APPROVAL
    assert result.plan_id == "plan1"
    assert result.stage_node_map["PLAN"] == NODES
    assert fake.called("generate_batch") == []
    assert fake.called("approve_plan") == []
    assert "approve_plan" in result.message


def test_allowlist_and_forbidden_set_are_disjoint():
    assert ALLOWED_TOOLS.isdisjoint(FORBIDDEN_TOOLS)
    assert "approve_plan" in FORBIDDEN_TOOLS
    assert "decide_review" in FORBIDDEN_TOOLS
    assert "create_export" in FORBIDDEN_TOOLS
    assert "resolve_revision_task" in FORBIDDEN_TOOLS


def test_calling_a_forbidden_tool_raises_before_any_call():
    fake = FakeClient()
    driver = ControlPlaneDriver(fake, DriverConfig())
    with pytest.raises(ForbiddenToolError):
        driver._call("PLAN", "approve_plan", {"plan_id": "plan1"})
    assert fake.calls == []


def test_happy_path_submits_every_valid_document():
    fake = FakeClient()
    result = _driver(fake)
    assert result.status == DriverStatus.AWAITING_HUMAN_REVIEW
    assert len(result.reviews) == 3
    assert result.stage_node_map["GENERATE"] == NODES
    assert result.stage_node_map["REVIEW"] == NODES
    assert result.open_tasks == []
    assert result.blocking_findings == []
    forbidden = {n for n, _ in fake.calls} & FORBIDDEN_TOOLS
    assert forbidden == set()


# --- unit: revision loop + bounds ----------------------------------------

def test_revision_rounds_bounded_then_escalates():
    dag_failed = {
        "N001": {"node_id": "N001", "status": "SUCCEEDED", "output": None,
                 "error": None, "blocked_by": [], "reason": "",
                 "revision_task": None},
        "N002": {"node_id": "N002", "status": "FAILED", "output": None,
                 "error": "provider_error: simulated failure",
                 "blocked_by": [], "reason": "provider_error",
                 "revision_task": {"id": "task-N002", "status": "OPEN"}},
        "N003": {"node_id": "N003", "status": "SUCCEEDED", "output": None,
                 "error": None, "blocked_by": [], "reason": "",
                 "revision_task": None},
    }
    fake = FakeClient(job_status="FAILED", dag_results=dag_failed)
    fake.tasks_default = [fake._task("N002")]
    result = _driver(fake, max_revision_rounds=2)
    assert result.status == DriverStatus.NEEDS_HUMAN_REVISION
    assert len(result.open_tasks) == 1
    assert result.open_tasks[0]["node_id"] == "N002"
    # 1 initial batch + 2 revision rounds.
    assert len(fake.called("generate_batch")) == 3
    assert len(fake.called("revise_document")) == 2
    # The two valid documents were still submitted for review.
    assert len(result.reviews) == 2
    assert {n for n, _ in fake.calls} & FORBIDDEN_TOOLS == set()


def test_blocked_nodes_join_the_rerun():
    dag_failed = {
        "N001": {"node_id": "N001", "status": "FAILED", "output": None,
                 "error": "provider_error: simulated failure",
                 "blocked_by": [], "reason": "provider_error",
                 "revision_task": {"id": "task-N001", "status": "OPEN"}},
        "N002": {"node_id": "N002", "status": "BLOCKED", "output": None,
                 "error": None, "blocked_by": ["N001"],
                 "reason": "Blocked by upstream dependency failure: N001",
                 "revision_task": None},
        "N003": {"node_id": "N003", "status": "SUCCEEDED", "output": None,
                 "error": None, "blocked_by": [], "reason": "",
                 "revision_task": None},
    }
    fake = FakeClient(job_status="FAILED", dag_results=dag_failed)
    fake.tasks_responses = [[fake._task("N001")], []]
    result = _driver(fake, max_revision_rounds=3)
    batches = fake.called("generate_batch")
    assert len(batches) == 2
    assert batches[1]["node_ids"] == ["N001", "N002"]
    assert result.status == DriverStatus.AWAITING_HUMAN_REVIEW
    assert len(result.reviews) == 1  # only N003 validated + submitted


def test_generation_budget_fails_closed():
    fake = FakeClient(job_status="FAILED", dag_results={
        "N001": {"node_id": "N001", "status": "FAILED", "output": None,
                 "error": "provider_error: x", "blocked_by": [],
                 "reason": "provider_error", "revision_task": {}},
        "N002": {"node_id": "N002", "status": "SUCCEEDED", "output": None,
                 "error": None, "blocked_by": [], "reason": "",
                 "revision_task": None},
        "N003": {"node_id": "N003", "status": "SUCCEEDED", "output": None,
                 "error": None, "blocked_by": [], "reason": "",
                 "revision_task": None},
    })
    fake.tasks_default = [fake._task("N001")]
    result = _driver(fake, max_revision_rounds=3, max_generation_calls=2)
    assert result.status == DriverStatus.BLOCKED
    assert "budget" in result.message


def test_poll_timeout_blocks_without_approving_anything():
    fake = FakeClient(job_status="QUEUED")
    result = _driver(fake, poll_timeout_seconds=0.05,
                     poll_interval_seconds=0.01)
    assert result.status == DriverStatus.BLOCKED
    assert "did not settle" in result.message
    assert fake.called("submit_review") == []


def test_resume_from_state_file(tmp_path):
    state_file = str(tmp_path / "driver-state.json")
    fake = FakeClient(plan_status="DRAFT")
    first = _driver(fake, state_file=state_file)
    assert first.status == DriverStatus.AWAITING_PLAN_APPROVAL
    assert "plan1" in open(state_file).read()
    # Human approves the plan; the driver resumes from the state file.
    fake.plan_status = "APPROVED"
    config = DriverConfig(state_file=state_file,
                          reviewer_email=REVIEWER_EMAIL,
                          poll_interval_seconds=0.001,
                          poll_timeout_seconds=5.0)
    second = run_driver(fake, config)
    assert second.status == DriverStatus.AWAITING_HUMAN_REVIEW
    assert second.plan_id == "plan1"


def test_submit_conflict_already_pending_continues():
    """A revision that already has a pending review (submitted by a
    previous run or a human) is recorded ALREADY_PENDING; the run
    still ends AWAITING_HUMAN_REVIEW instead of failing."""
    fake = FakeClient(submit_conflict_nodes={"N002"})
    result = _driver(fake)
    assert result.status == DriverStatus.AWAITING_HUMAN_REVIEW
    assert len(result.reviews) == 3
    pending = [r for r in result.reviews if r["status"] == "ALREADY_PENDING"]
    assert len(pending) == 1
    assert pending[0]["document_id"] == "doc-N002"


def test_blocking_validation_escalates_without_submit():
    fake = FakeClient(
        validation_status="FAIL",
        validation_findings=[{
            "rule_id": "VAL-PLACEHOLDER", "status": "FAIL",
            "severity": "MAJOR", "message": "unresolved placeholders"}],
        self_validation_outcome="ESCALATED")
    result = _driver(fake)
    assert result.status == DriverStatus.NEEDS_HUMAN_REVISION
    assert len(result.blocking_findings) == 3
    assert result.reviews == []
    assert all(f["rule_id"] == "VAL-PLACEHOLDER"
               for f in result.blocking_findings)


# ---------------------------------------------------------------------------
# Integration: real in-memory FastMCP session
# ---------------------------------------------------------------------------

class McpSessionClient:
    """ControlPlaneClient over the real in-memory FastMCP session."""

    def __init__(self, monkeypatch, email):
        self.monkeypatch = monkeypatch
        self.email = email
        self.calls: list[str] = []

    def call_tool(self, name, arguments):
        self.calls.append(name)
        return _call_tool(self.monkeypatch, self.email, name, arguments)


def _seed_templates(owner_email):
    with TestSessionLocal() as db:
        existing = db.execute(select(Template).where(
            Template.scope == TemplateScope.GLOBAL,
            Template.name == "general-report")).scalar_one_or_none()
        if existing is not None:
            return
        author = db.execute(select(User).where(
            User.email == owner_email)).scalar_one()
        template_service.create_template(
            db, actor=author, scope=TemplateScope.GLOBAL,
            name="general-report", document_type="REPORT",
            content=GENERAL_REPORT_TEMPLATE)


def _make_owner():
    """Register the driver owner the supported way.

    ``auth_service.register`` creates the caller's personal workspace,
    which the MCP ``create_project`` tool requires (``project_service``
    raises "no workspace found for the caller" otherwise). A bare
    ``User`` row has no workspace — the first driver call then failed
    at BRIEF, so all three integration tests failed before generating.
    """
    with TestSessionLocal() as db:
        user = auth_service.register(
            db, RegisterRequest(email=OWNER_EMAIL,
                                password="test-password"))
        return user.email


def _job_executor(job_id):
    generation_service._run_batch_job_thread(uuid.UUID(job_id))


def _integration_config(**overrides):
    cfg = {"reviewer_email": REVIEWER_EMAIL,
           "poll_interval_seconds": 0.05,
           "poll_timeout_seconds": 60.0,
           "job_executor": _job_executor}
    cfg.update(overrides)
    return cfg


def test_full_run_complete_brief_reaches_human_review(monkeypatch, fake_redis):
    _make_owner()
    _seed_templates(OWNER_EMAIL)
    client = McpSessionClient(monkeypatch, OWNER_EMAIL)
    config = DriverConfig(project_name="Driver integration",
                          brief=dict(BRIEF_COMPLETE),
                          **_integration_config())
    result = run_driver(client, config)
    assert result.status == DriverStatus.AWAITING_PLAN_APPROVAL, result.to_dict()
    plan_id = result.plan_id
    _call_tool(monkeypatch, OWNER_EMAIL, "approve_plan", {"plan_id": plan_id})
    _add_reviewer(result.project_id)
    config2 = DriverConfig(project_id=result.project_id, plan_id=plan_id,
                           **_integration_config())
    result2 = run_driver(client, config2)
    assert result2.status == DriverStatus.AWAITING_HUMAN_REVIEW, result2.to_dict()
    assert len(result2.reviews) == 3
    assert result2.open_tasks == []
    assert result2.blocking_findings == []
    docs = _call_tool(monkeypatch, OWNER_EMAIL, "list_documents",
                      {"project_id": result.project_id})["documents"]
    assert len(docs) == 3
    assert all(d["status"] == "IN_REVIEW" for d in docs)
    assert all(d["current_revision_id"] is not None for d in docs)
    assert set(client.calls).isdisjoint(FORBIDDEN_TOOLS)


def test_open_questions_escalate_with_placeholder_finding(monkeypatch, fake_redis):
    _make_owner()
    _seed_templates(OWNER_EMAIL)
    client = McpSessionClient(monkeypatch, OWNER_EMAIL)
    config = DriverConfig(project_name="Driver escalation",
                          brief=dict(BRIEF3),
                          **_integration_config())
    result = run_driver(client, config)
    assert result.status == DriverStatus.AWAITING_PLAN_APPROVAL
    _call_tool(monkeypatch, OWNER_EMAIL, "approve_plan",
               {"plan_id": result.plan_id})
    _add_reviewer(result.project_id)
    config2 = DriverConfig(project_id=result.project_id,
                           plan_id=result.plan_id,
                           **_integration_config())
    result2 = run_driver(client, config2)
    assert result2.status == DriverStatus.NEEDS_HUMAN_REVISION, result2.to_dict()
    assert result2.reviews == []
    assert result2.blocking_findings, "placeholder finding must be reported"
    assert all(f["rule_id"] == "VAL-PLACEHOLDER"
               for f in result2.blocking_findings)
    assert all(f["severity"] == "MAJOR"
               for f in result2.blocking_findings)


def test_failed_node_revision_loop_then_recovers(monkeypatch, fake_redis):
    _make_owner()
    _seed_templates(OWNER_EMAIL)
    client = McpSessionClient(monkeypatch, OWNER_EMAIL)
    config = DriverConfig(project_name="Driver recovery",
                          brief=dict(BRIEF_COMPLETE),
                          **_integration_config())
    result = run_driver(client, config)
    assert result.status == DriverStatus.AWAITING_PLAN_APPROVAL
    _call_tool(monkeypatch, OWNER_EMAIL, "approve_plan",
               {"plan_id": result.plan_id})
    _add_reviewer(result.project_id)
    flag = {"fail": True}
    _fail_node(monkeypatch, "N002", flag)
    config2 = DriverConfig(project_id=result.project_id,
                           plan_id=result.plan_id,
                           max_revision_rounds=2,
                           **_integration_config())
    failed = run_driver(client, config2)
    assert failed.status == DriverStatus.NEEDS_HUMAN_REVISION, failed.to_dict()
    assert len(failed.open_tasks) == 1
    assert failed.open_tasks[0]["node_id"] == "N002"
    assert failed.open_tasks[0]["error_code"] == "provider_error"
    # The two valid documents were still submitted for review.
    assert len(failed.reviews) == 2
    # The cause is fixed (flag off); resume recovers the node and its
    # task auto-resolves (R2.5) without any manual resolution.
    flag["fail"] = False
    recovered = run_driver(client, config2)
    assert recovered.status == DriverStatus.AWAITING_HUMAN_REVIEW, \
        recovered.to_dict()
    tasks = _call_tool(monkeypatch, OWNER_EMAIL, "list_revision_tasks",
                       {"project_id": result.project_id,
                        "plan_id": result.plan_id})["tasks"]
    assert all(t["status"] == "RESOLVED" for t in tasks)
    assert all(t["resolution"] == "auto_resolved_on_success" for t in tasks)
    # The driver never touched a forbidden tool on any of the runs.
    assert set(client.calls).isdisjoint(FORBIDDEN_TOOLS)
    assert "approve_plan" not in client.calls
    assert "decide_review" not in client.calls
