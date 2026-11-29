"""P4: MCP rate limits + provider token budget (hard stop).

Covers, through the real in-memory FastMCP session (same pattern as
``tests/test_mcp_batch.py``):

- per-user hourly tool-call limit: the (N+1)-th call fails with
  ``[rate_limited]`` and the refusal is audited (``rate_limited``,
  scope ``user_tool_calls``);
- per-project hourly tool-call limit: same, scope
  ``project_tool_calls``, counted once per project per call even
  when a tool resolves the project twice;
- fail-open without Redis: with no Redis client the limits do not
  apply and calls succeed;
- provider token budget: a generation that would exceed the daily
  per-project budget fails with ``rate_limited`` and the provider
  adapter is NOT called again (stub call count proves it); the
  spend of the first call is recorded in ``provider_usage``;
- the budget check runs BEFORE the adapter is resolved: an
  over-budget project gets ``rate_limited`` even with no provider
  configured (never ``provider_not_configured``);
- the same breach over REST returns HTTP 429 with code
  ``rate_limited``.
"""

from __future__ import annotations

import re
import uuid

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import AuditEventType, GenerationJobStatus
from app.infra.providers.registry import register_adapter
from app.models.audit import AuditEvent
from app.models.provider_usage import ProviderUsage
from app.services import job_queue
from app.worker import process_next
from tests.conftest import TestSessionLocal
from tests.test_mcp_batch import (
    _as_mcp_user,
    _call,
    _call_err,
    _owner_email,
    _run,
    _session_body,
)
from tests.test_mcp_long_document import WholeDocStubAdapterTestOnly
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redelivery import _job_row, fake_redis

__all__ = ["fake_redis"]


class UsageStubAdapterTestOnly(WholeDocStubAdapterTestOnly):
    """TEST-ONLY stub reporting fixed token usage per call (10 total
    tokens), so the daily budget can be tripped deterministically.
    Registered under the test-only name ``test-only-usage``."""

    @property
    def provider_name(self) -> str:
        return "test-only-usage"

    @property
    def model_name(self) -> str:
        return "test-only-usage-model-1"

    def generate(self, prompt: str, *, parameters: dict | None = None):
        response = super().generate(prompt, parameters=parameters)
        response.usage = {
            "prompt_tokens": 6, "completion_tokens": 4, "total_tokens": 10,
        }
        return response


def _rate_limited_events(scope: str | None = None) -> list:
    with TestSessionLocal() as db:
        rows = list(db.execute(
            select(AuditEvent).where(
                AuditEvent.event_type == AuditEventType.RATE_LIMITED)
        ).scalars().all())
    if scope is None:
        return rows
    return [r for r in rows if (r.detail or {}).get("scope") == scope]


def _usage_rows(project_id: str) -> list:
    with TestSessionLocal() as db:
        return list(db.execute(
            select(ProviderUsage).where(
                ProviderUsage.project_id == uuid.UUID(project_id))
        ).scalars().all())


def _insert_usage(project_id: str, total_tokens: int) -> None:
    with TestSessionLocal() as db:
        db.add(ProviderUsage(
            project_id=uuid.UUID(project_id), user_id=None, job_id=None,
            provider_name="test-only-usage", model_name="test-only-usage-model-1",
            prompt_tokens=total_tokens, completion_tokens=0,
            total_tokens=total_tokens,
        ))
        db.commit()


async def _create_doc(session, plan_id: str, node_id: str) -> str:
    out = await _call(
        session, "create_document", {"plan_id": plan_id, "node_id": node_id})
    return out["document"]["id"]


# --- per-user / per-project tool-call limits ---------------------------------

def test_user_tool_call_limit_blocks_and_audits(
    client, fake_redis, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    monkeypatch.setattr(settings, "mcp_tool_calls_per_hour_per_user", 2)

    async def _body(session):
        await _call(session, "list_projects", {})
        await _call(session, "list_projects", {})
        err = await _call_err(session, "list_projects", {})
        assert "[rate_limited]" in err, err
        return err

    _run(_session_body(_body))
    rows = _rate_limited_events("user_tool_calls")
    assert len(rows) == 1, [r.detail for r in rows]
    assert rows[0].detail["limit"] == 2
    assert rows[0].detail["count"] == 3
    assert rows[0].detail["tool"] == "list_projects"
    assert rows[0].detail["request_id"]
    assert rows[0].user_id is not None
    assert rows[0].project_id is None


def test_project_tool_call_limit_blocks_once_per_call(
    client, fake_redis, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    monkeypatch.setattr(settings, "mcp_tool_calls_per_hour_per_project", 1)

    async def _body(session):
        await _call(session, "get_project", {"project_id": project["id"]})
        err = await _call_err(
            session, "get_project", {"project_id": project["id"]})
        assert "[rate_limited]" in err, err

    _run(_session_body(_body))
    rows = _rate_limited_events("project_tool_calls")
    assert len(rows) == 1, [r.detail for r in rows]
    assert rows[0].detail["limit"] == 1
    assert rows[0].detail["count"] == 2
    assert str(rows[0].project_id) == project["id"]


def test_rate_limit_fail_open_without_redis(client, monkeypatch):
    # No fake_redis fixture: get_redis_client() returns None
    # (REDIS_URL is unset in tests) — limits do not apply.
    assert job_queue.get_redis_client() is None
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    monkeypatch.setattr(settings, "mcp_tool_calls_per_hour_per_user", 1)

    async def _body(session):
        await _call(session, "list_projects", {})
        await _call(session, "list_projects", {})
        await _call(session, "list_projects", {})

    _run(_session_body(_body))
    assert _rate_limited_events() == []


def test_zero_limit_disables_the_check(client, fake_redis, monkeypatch):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    monkeypatch.setattr(settings, "mcp_tool_calls_per_hour_per_user", 0)
    monkeypatch.setattr(settings, "mcp_tool_calls_per_hour_per_project", 0)

    async def _body(session):
        for _ in range(3):
            await _call(session, "list_projects", {})
            await _call(
                session, "get_project", {"project_id": project["id"]})

    _run(_session_body(_body))
    assert _rate_limited_events() == []


# --- provider token budget ---------------------------------------------------

def test_token_budget_hard_stop_no_second_provider_call(
    client, fake_redis, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    stub = UsageStubAdapterTestOnly()
    register_adapter("test-only-usage", stub)
    monkeypatch.setattr(settings, "mcp_provider_tokens_per_day_per_project", 10)
    node_id = plan["nodes"][0]["node_id"]

    async def _first(session):
        document_id = await _create_doc(session, plan["id"], node_id)
        out = await _call(session, "generate_document", {
            "document_id": document_id, "engine": "provider",
            "provider_name": "test-only-usage",
        })
        # P3 async-first: with a queue the call returns QUEUED; the
        # real worker completes it (budget check passes: used 0/10).
        assert out["job"]["status"] == "QUEUED", out["job"]
        return document_id, out["job"]["id"]

    document_id, job_id = _run(_session_body(_first))
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED

    async def _second(session):
        err = await _call_err(session, "generate_document", {
            "document_id": document_id, "engine": "provider",
            "provider_name": "test-only-usage",
        })
        assert "[rate_limited]" in err, err
        return err

    # P3/P4 pre-flight: the budget is already spent (used 10/10),
    # so the second call is refused synchronously — never queued,
    # provider never called again.
    err = _run(_session_body(_second))
    assert stub.calls == 1, "second generation must not call the provider"
    rows = _usage_rows(project["id"])
    assert len(rows) == 1
    assert rows[0].total_tokens == 10
    assert rows[0].prompt_tokens == 6
    assert rows[0].completion_tokens == 4
    assert rows[0].provider_name == "test-only-usage"
    events = _rate_limited_events("project_tokens")
    assert len(events) == 1, [e.detail for e in events]
    assert events[0].detail["limit"] == 10
    assert events[0].detail["used"] == 10
    assert str(events[0].project_id) == project["id"]
    # The refused generation is recorded as a FAILED job, not lost.
    job_id = re.search(r"job_id=([0-9a-f-]{36})", err).group(1)
    row = _job_row(job_id)
    assert row.status.value == "FAILED"
    assert row.error_code == "rate_limited"


def test_token_budget_off_by_default_allows_repeated_provider_calls(
    client, fake_redis, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    stub = UsageStubAdapterTestOnly()
    register_adapter("test-only-usage", stub)
    assert settings.mcp_provider_tokens_per_day_per_project == 0
    node_id = plan["nodes"][0]["node_id"]

    async def _body(session):
        document_id = await _create_doc(session, plan["id"], node_id)
        job_ids = []
        for _ in range(2):
            out = await _call(session, "generate_document", {
                "document_id": document_id, "engine": "provider",
                "provider_name": "test-only-usage",
            })
            # P3 async-first: with a queue each call returns QUEUED;
            # the worker completes both (no budget is configured).
            assert out["job"]["status"] == "QUEUED", out["job"]
            job_ids.append(out["job"]["id"])
        return job_ids

    job_ids = _run(_session_body(_body))
    for _ in job_ids:
        assert process_next(fake_redis, timeout=1) is True
    for job_id in job_ids:
        assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED
    assert stub.calls == 2
    rows = _usage_rows(project["id"])
    assert len(rows) == 2
    assert sum(r.total_tokens for r in rows) == 20


def test_budget_checked_before_provider_resolution(
    client, fake_redis, monkeypatch
):
    # Project already spent its whole budget (row inserted directly);
    # no provider is registered and none is configured — the refusal
    # must still be rate_limited, never provider_not_configured.
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    _insert_usage(project["id"], 5)
    monkeypatch.setattr(settings, "mcp_provider_tokens_per_day_per_project", 5)
    node_id = plan["nodes"][0]["node_id"]

    async def _body(session):
        document_id = await _create_doc(session, plan["id"], node_id)
        err = await _call_err(session, "generate_document", {
            "document_id": document_id, "engine": "provider",
        })
        assert "[rate_limited]" in err, err
        assert "provider_not_configured" not in err

    _run(_session_body(_body))


def test_rest_generation_budget_breach_returns_429(client, monkeypatch):
    headers, project, plan = _setup_approved(client)
    _insert_usage(project["id"], 5)
    monkeypatch.setattr(settings, "mcp_provider_tokens_per_day_per_project", 5)
    node_id = plan["nodes"][0]["node_id"]
    resp = client.post(
        f"/api/v1/document-plans/{plan['id']}/nodes/{node_id}/documents",
        json={}, headers=headers)
    assert resp.status_code in (200, 201), resp.text
    document_id = resp.json()["id"]
    resp = client.post(
        f"/api/v1/documents/{document_id}/generate",
        json={"mode": "CREATE", "engine": "PROVIDER"},
        headers=headers)
    assert resp.status_code == 429, resp.text
    assert resp.json()["error"]["code"] == "rate_limited"
    assert resp.json()["job_id"]
