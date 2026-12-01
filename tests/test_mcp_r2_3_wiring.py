"""R2.3 wiring: the two MCP tools for template-change impact.

- ``revalidate_template_documents`` (WRITE): re-validates every
  document whose CURRENT revision pins the template, fanning out
  one BATCH impact job per affected project; zero affected
  documents returns an empty job list. Argument errors, unknown
  templates, and the provider-mode-without-provider case fail with
  clear codes before any job is created.
- ``get_template_impact`` (READ): the per-document report of an
  impact job — status, failing rules, validation run, checked
  template version. A non-impact job (or an unknown job) is
  refused with a clear error.
- ``get_job_dag`` refuses an impact job (it has no plan DAG) and
  points at ``get_template_impact`` instead.
- Inventory: the live server exposes 68 tools (66 + 2 with Fase 4),
  both R2.3 tools at 1.0.0/stable, ``revalidate_template_documents`` write,
  ``get_template_impact`` read.
"""
from __future__ import annotations

import uuid

import pytest

from app.domain.enums import TemplateScope
from app.services import generation_service, template_service
from app.services.template_service import GENERAL_REPORT_TEMPLATE
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import _owner_email
from tests.test_mcp_r1_2_r1_3_wiring import _add_reviewer, _call_tool, _call_tool_err
from tests.test_phase3_generation import _setup_approved
from tests.test_r2_3_template_impact import (
    _make_revision,
    _owner,
    _setup_generated,
)
from tests.test_worker_redelivery import _job_row, fake_redis

__all__ = ["fake_redis"]


def _setup_v2(client, monkeypatch, *, extra_fm_field="reviewer"):
    """Two generated docs on general-report v1 + a v2 revision
    (auto-enqueue fires, jobs stay QUEUED on fake_redis).
    Returns (headers, project, docs, template_id)."""
    headers, project, _plan, docs, template_id = _setup_generated(client)
    owner = _owner(project["id"])
    _make_revision(template_id, owner, extra_fm_field=extra_fm_field)
    return headers, project, docs, template_id


def test_revalidate_tool_creates_jobs_and_reports_affected(
    client, fake_redis, monkeypatch
):
    headers, project, docs, template_id = _setup_v2(client, monkeypatch)
    owner_email = _owner_email(project["id"])
    out = _call_tool(monkeypatch, owner_email, "revalidate_template_documents",
                     {"template_id": str(template_id), "template_version": 2})
    assert out["template_id"] == str(template_id)
    assert out["template_version"] == 2
    assert out["semantic_mode"] == "advisory"
    assert out["total_affected"] == 2
    assert {k: sorted(v) for k, v in out["affected_by_project"].items()} == {
        project["id"]: sorted(d["id"] for d in docs.values())}
    assert len(out["job_ids"]) == 1
    job_id = out["job_ids"][0]
    assert out["jobs"][0]["job_id"] == job_id
    assert out["jobs"][0]["status"] == "QUEUED"

    generation_service._run_batch_job_thread(uuid.UUID(job_id))
    report = _call_tool(monkeypatch, owner_email, "get_template_impact",
                        {"job_id": job_id})
    assert report["job_id"] == job_id
    assert report["status"] == "SUCCEEDED"
    assert report["template_version"] == 2
    assert report["summary"] == {"SUCCEEDED": 2}
    assert sorted(report["regressed_document_ids"]) == sorted(
        d["id"] for d in docs.values())
    for item in report["items"]:
        assert item["status"] == "SUCCEEDED"
        assert item["validation_status"] == "FAIL"
        assert "VAL-FRONT-MATTER" in item["failing_rules"]
        assert item["checked_template_version"] == 2
        assert item["validation_run_id"] is not None

    # REVIEWER (read role) can read the same report.
    reviewer = _add_reviewer(project["id"])
    report2 = _call_tool(monkeypatch, reviewer, "get_template_impact",
                         {"job_id": job_id})
    assert report2["summary"] == {"SUCCEEDED": 2}


def test_revalidate_tool_zero_affected_creates_nothing(
    client, fake_redis, monkeypatch
):
    _headers, project, _plan, _docs, _tid = _setup_generated(
        client, node_ids=("N001",))
    owner = _owner(project["id"])
    with TestSessionLocal() as db:
        template = template_service.create_template(
            db, actor=owner, scope=TemplateScope.GLOBAL, name="unused-report",
            document_type="REPORT", content=dict(GENERAL_REPORT_TEMPLATE))
        template_id = str(template.id)
    out = _call_tool(monkeypatch, _owner_email(project["id"]), "revalidate_template_documents",
                     {"template_id": template_id})
    assert out["total_affected"] == 0
    assert out["job_ids"] == []
    assert out["affected_by_project"] == {}


def test_revalidate_tool_argument_and_provider_errors(
    client, fake_redis, monkeypatch
):
    _headers, project, docs, template_id = _setup_v2(client, monkeypatch)
    owner_email = _owner_email(project["id"])
    # Unknown template: 404 before anything is created.
    err = _call_tool_err(monkeypatch, owner_email, "revalidate_template_documents",
                         {"template_id": "00000000-0000-0000-0000-000000000000"})
    assert "not found" in err
    # Bad semantic_mode: validation error, no jobs created.
    err = _call_tool_err(monkeypatch, owner_email, "revalidate_template_documents",
                         {"template_id": str(template_id), "semantic_mode": "bogus"})
    assert "semantic_mode" in err
    # Provider mode without any provider configured.
    err = _call_tool_err(monkeypatch, owner_email, "revalidate_template_documents",
                         {"template_id": str(template_id), "semantic_mode": "provider"})
    assert "provider_not_configured" in err


def test_get_template_impact_rejects_non_impact_and_unknown_jobs(
    client, fake_redis, monkeypatch
):
    headers, project, docs, template_id = _setup_v2(client, monkeypatch)
    owner_email = _owner_email(project["id"])
    # A plain generation job (SINGLE, from _generate) is not an impact job.
    with TestSessionLocal() as db:
        from sqlalchemy import select

        from app.models.job import GenerationJob

        single = db.execute(
            select(GenerationJob).where(GenerationJob.kind == "SINGLE")
        ).scalars().first()
        single_id = str(single.id)
    err = _call_tool_err(monkeypatch, owner_email, "get_template_impact",
                         {"job_id": single_id})
    assert "not a template-impact job" in err
    # Unknown job: 404.
    err = _call_tool_err(monkeypatch, owner_email, "get_template_impact",
                         {"job_id": "00000000-0000-0000-0000-000000000000"})
    assert "not found" in err


def test_get_job_dag_rejects_impact_job(client, fake_redis, monkeypatch):
    _headers, project, docs, template_id = _setup_v2(client, monkeypatch)
    out = _call_tool(monkeypatch, _owner_email(project["id"]), "revalidate_template_documents",
                     {"template_id": str(template_id), "template_version": 2})
    job_id = out["job_ids"][0]
    err = _call_tool_err(monkeypatch, _owner_email(project["id"]), "get_job_dag",
                         {"job_id": job_id})
    assert "no plan DAG" in err
    assert "get_template_impact" in err


def test_tool_inventory_is_68_with_r2_3_r2_5_and_fase_4_tools(client, monkeypatch):
    _headers, project, _plan = _setup_approved(client)
    manifest = _call_tool(monkeypatch, _owner_email(project["id"]), "get_tool_versions", {})
    assert manifest["tool_count"] == 68
    by_name = {t["name"]: t for t in manifest["tools"]}
    for name in ("revalidate_template_documents", "get_template_impact"):
        assert by_name[name]["version"] == "1.0.0"
        assert by_name[name]["status"] == "stable"
    # Fase 4 cost tools are registered the same way.
    for name in ("get_cost_report", "list_cost_alerts"):
        assert by_name[name]["version"] == "1.0.0"
        assert by_name[name]["status"] == "stable"
    # Write/read split: revalidate is a write tool, get_template_impact
    # is a read tool.
    from app.mcp.server import WRITE_TOOLS

    assert "revalidate_template_documents" in WRITE_TOOLS
    assert "get_template_impact" not in WRITE_TOOLS
