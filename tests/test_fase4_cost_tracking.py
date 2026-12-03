"""Fase 4 (R3.3): per-call cost accounting, per-provider budgets,
80%/100% alerts, and the cost-report MCP tools.

Cost figures use the bundled price table (version 2026-12-02):
gpt-4o-mini $0.15/$0.60 and gemini-2.5-flash $0.30/$2.50 per 1M
input/output tokens. The provider stub reports a fixed 6 prompt +
4 completion tokens per call (``UsageStubAdapterTestOnly``), so a
per-provider budget of 10 tokens or $0.014 trips deterministically
(custom pricing file: test-provider/test-model at $1000/$2000 per
1M -> 6*0.001 + 4*0.002 = $0.014 per call).
"""
from __future__ import annotations

import json
import re
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.domain.enums import AuditEventType
from app.domain.errors import DomainError
from app.infra.providers import pricing as pricing_table
from app.infra.providers.registry import register_adapter
from app.models.audit import AuditEvent
from app.models.cost_alert import CostAlert
from app.models.provider_usage import ProviderUsage
from app.services import cost_service, provider_usage
from app.worker import process_next
from tests.conftest import TestSessionLocal, make_project, make_user
from tests.test_mcp_batch import _as_mcp_user, _owner_email
from tests.test_mcp_rate_limits import (
    UsageStubAdapterTestOnly,
    _create_doc,
    _job_row,
    _rate_limited_events,
    _usage_rows,
)
from tests.test_mcp_r1_2_r1_3_wiring import _call_tool, _call_tool_err
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redelivery import fake_redis

__all__ = ["fake_redis"]

CUSTOM_PRICING = {
    "version": "test-1",
    "currency": "USD",
    "prices": {
        "test-provider": {
            "test-model": {"input_usd_per_1m": 1000.0, "output_usd_per_1m": 2000.0},
        },
        "test-only-usage": {
            "test-only-usage-model-1": {"input_usd_per_1m": 1000.0, "output_usd_per_1m": 2000.0},
        },
    },
}


@pytest.fixture()
def custom_pricing_file(tmp_path, monkeypatch):
    """A pricing file that prices the test providers; resets caches."""
    path = tmp_path / "pricing.json"
    path.write_text(json.dumps(CUSTOM_PRICING), encoding="utf-8")
    monkeypatch.setattr(settings, "provider_pricing_file", str(path))
    pricing_table.reset_pricing_table()
    cost_service.reset_provider_budgets()
    yield str(path)
    pricing_table.reset_pricing_table()
    cost_service.reset_provider_budgets()


@pytest.fixture()
def project_ids(client):
    """Two projects with distinct owners (isolation checks)."""
    _, headers_a = make_user(client)
    project_a = make_project(client, headers_a, name="Cost A")
    _, headers_b = make_user(client)
    project_b = make_project(client, headers_b, name="Cost B")
    return project_a["id"], project_b["id"]


def _record(project_id, *, provider="test-provider", model="test-model",
            prompt=0, completion=0, total=None):
    return provider_usage.record_provider_usage(
        project_id=uuid.UUID(project_id), user_id=None, job_id=None,
        provider_name=provider, model_name=model,
        usage={"prompt_tokens": prompt, "completion_tokens": completion,
               "total_tokens": total if total is not None else prompt + completion},
    )


def _alerts(project_id=None, scope=None):
    with TestSessionLocal() as db:
        query = select(CostAlert)
        if project_id is not None:
            query = query.where(CostAlert.project_id == uuid.UUID(project_id))
        if scope is not None:
            query = query.where(CostAlert.scope == scope)
        return list(db.execute(query).scalars().all())


def _cost_alert_events():
    with TestSessionLocal() as db:
        return list(db.execute(
            select(AuditEvent).where(
                AuditEvent.event_type == AuditEventType.COST_ALERT)
        ).scalars().all())


# --- price table -----------------------------------------------------------

def test_price_call_known_model():
    cost, version = pricing_table.price_call(
        "openai_compatible", "gpt-4o-mini", 1_000_000, 1_000_000)
    assert cost == Decimal("0.750000")
    assert version == "2026-12-02"


def test_price_call_gemini_flash():
    cost, version = pricing_table.price_call(
        "gemini", "gemini-2.5-flash", 1_000_000, 1_000_000)
    assert cost == Decimal("2.800000")
    assert version == "2026-12-02"


def test_price_call_unknown_model_returns_none():
    # The adapter's default model has no verified public rate: the
    # call is recorded unpriced (NULL), never an invented price.
    cost, version = pricing_table.price_call("gemini", "gemini-3.6-flash", 100, 100)
    assert cost is None
    assert version is None


def test_price_call_unknown_provider_returns_none():
    cost, version = pricing_table.price_call("no-such-provider", "m", 100, 100)
    assert (cost, version) == (None, None)


def test_pricing_table_malformed(tmp_path):
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        pricing_table.load_pricing_table(str(bad_json))
    negative = tmp_path / "neg.json"
    negative.write_text(json.dumps({
        "version": "x", "prices": {"p": {"m": {"input_usd_per_1m": -1, "output_usd_per_1m": 1}}},
    }), encoding="utf-8")
    with pytest.raises(ValueError):
        pricing_table.load_pricing_table(str(negative))
    no_version = tmp_path / "nov.json"
    no_version.write_text(json.dumps({"prices": {}}), encoding="utf-8")
    with pytest.raises(ValueError):
        pricing_table.load_pricing_table(str(no_version))


def test_price_call_custom_file_override(custom_pricing_file):
    cost, version = pricing_table.price_call(
        "test-provider", "test-model", 1000, 1000)
    assert cost == Decimal("3.000000")
    assert version == "test-1"


# --- ledger: cost stored on the row ----------------------------------------

def test_record_provider_usage_stores_cost(project_ids):
    project_a, _ = project_ids
    assert _record(project_a, provider="openai_compatible",
                   model="gpt-4o-mini", prompt=1000, completion=1000) is True
    with TestSessionLocal() as db:
        row = db.execute(
            select(ProviderUsage).where(
                ProviderUsage.project_id == uuid.UUID(project_a))
        ).scalars().one()
    assert row.cost_usd == Decimal("0.000750")
    assert row.pricing_version == "2026-12-02"


def test_record_provider_usage_unpriced_model_cost_null(project_ids):
    project_a, _ = project_ids
    assert _record(project_a, provider="gemini",
                   model="gemini-3.6-flash", prompt=100, completion=100) is True
    with TestSessionLocal() as db:
        row = db.execute(
            select(ProviderUsage).where(
                ProviderUsage.project_id == uuid.UUID(project_a))
        ).scalars().one()
    assert row.cost_usd is None
    assert row.pricing_version is None


def test_record_provider_usage_never_raises_on_bad_project():
    assert _record(str(uuid.uuid4()), prompt=10) is False


# --- per-provider budgets: parse -------------------------------------------

def test_get_provider_budgets_empty(monkeypatch):
    monkeypatch.setattr(settings, "mcp_provider_daily_budgets_json", "")
    cost_service.reset_provider_budgets()
    assert cost_service.get_provider_budgets() == {}


def test_get_provider_budgets_valid(monkeypatch):
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"gemini": {"tokens": 1000, "cost_usd": 2.5}}')
    cost_service.reset_provider_budgets()
    budgets = cost_service.get_provider_budgets()
    assert budgets["gemini"]["tokens"] == 1000
    assert budgets["gemini"]["cost_usd"] == Decimal("2.5")


def test_get_provider_budgets_malformed(monkeypatch):
    for bad in ('{oops', '[]', '{"g": {"tokens": 0}}',
                '{"g": {"tokens": -5}}', '{"g": {"cost_usd": 0}}',
                '{"g": {"surprise": 1}}', '{"g": "nope"}'):
        monkeypatch.setattr(settings, "mcp_provider_daily_budgets_json", bad)
        cost_service.reset_provider_budgets()
        with pytest.raises(ValueError):
            cost_service.get_provider_budgets()


# --- per-provider budgets: enforcement -------------------------------------

def test_check_provider_budgets_token_breach(project_ids, monkeypatch):
    project_a, _ = project_ids
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"test-provider": {"tokens": 10}}')
    cost_service.reset_provider_budgets()
    assert _record(project_a, prompt=9, completion=0)
    with TestSessionLocal() as db:
        cost_service.check_provider_budgets(
            db, provider_name="test-provider",
            project_id=uuid.UUID(project_a), actor_id=None)
    assert _record(project_a, prompt=1, completion=0)
    with TestSessionLocal() as db:
        with pytest.raises(DomainError) as excinfo:
            cost_service.check_provider_budgets(
                db, provider_name="test-provider",
                project_id=uuid.UUID(project_a), actor_id=None)
    assert excinfo.value.code == "rate_limited"
    assert excinfo.value.status_code == 429
    events = _rate_limited_events("provider_tokens")
    assert len(events) == 1
    assert events[0].detail["provider"] == "test-provider"
    assert events[0].detail["limit"] == "10"


def test_check_provider_budgets_cost_breach(project_ids, monkeypatch, custom_pricing_file):
    project_a, _ = project_ids
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"test-provider": {"cost_usd": 0.014}}')
    cost_service.reset_provider_budgets()
    assert _record(project_a, prompt=1000, completion=1000)
    with TestSessionLocal() as db:
        with pytest.raises(DomainError) as excinfo:
            cost_service.check_provider_budgets(
                db, provider_name="test-provider",
                project_id=uuid.UUID(project_a), actor_id=None)
    assert excinfo.value.code == "rate_limited"
    events = _rate_limited_events("provider_cost")
    assert len(events) == 1
    assert events[0].detail["provider"] == "test-provider"


def test_check_provider_budgets_no_config_passes(project_ids):
    project_a, _ = project_ids
    with TestSessionLocal() as db:
        cost_service.check_provider_budgets(
            db, provider_name="test-provider",
            project_id=uuid.UUID(project_a), actor_id=None)
        cost_service.check_provider_budgets(
            db, provider_name=None,
            project_id=uuid.UUID(project_a), actor_id=None)


# --- alerts ------------------------------------------------------------------

def test_project_token_budget_alerts_fire_once(project_ids, monkeypatch):
    project_a, _ = project_ids
    monkeypatch.setattr(settings, "mcp_provider_tokens_per_day_per_project", 100)
    assert _record(project_a, prompt=79)
    assert _alerts(project_a) == []
    assert _record(project_a, prompt=1)
    rows = _alerts(project_a, "project_tokens")
    assert [(r.threshold_percent, r.used_tokens, r.limit_tokens) for r in rows] == [(80, 80, 100)]
    assert _record(project_a, prompt=20)
    rows = _alerts(project_a, "project_tokens")
    assert sorted(r.threshold_percent for r in rows) == [80, 100]
    assert _record(project_a, prompt=1)
    assert len(_alerts(project_a, "project_tokens")) == 2
    events = _cost_alert_events()
    assert len(events) == 2
    assert events[0].detail["scope"] == "project_tokens"
    assert events[0].detail["threshold_percent"] == 80


def test_provider_token_alert_fires_both_thresholds_on_one_jump(project_ids, monkeypatch):
    project_a, _ = project_ids
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"test-provider": {"tokens": 10}}')
    cost_service.reset_provider_budgets()
    assert _record(project_a, prompt=10)
    rows = _alerts(scope="provider_tokens")
    assert sorted(r.threshold_percent for r in rows) == [80, 100]
    assert rows[0].provider_name == "test-provider"
    assert rows[0].project_id is None
    assert _record(project_a, prompt=10)
    assert len(_alerts(scope="provider_tokens")) == 2


def test_provider_cost_alert_fires_both_thresholds_on_one_jump(
        project_ids, monkeypatch, custom_pricing_file):
    project_a, _ = project_ids
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"test-provider": {"cost_usd": 0.014}}')
    cost_service.reset_provider_budgets()
    # 6 prompt + 4 completion at $1000/$2000 per 1M = $0.014 exactly.
    assert _record(project_a, prompt=6, completion=4)
    rows = _alerts(scope="provider_cost")
    assert sorted(r.threshold_percent for r in rows) == [80, 100]
    assert rows[0].used_cost_usd == Decimal("0.014000")
    assert rows[0].limit_cost_usd == Decimal("0.014000")
    assert _record(project_a, prompt=6, completion=4)
    assert len(_alerts(scope="provider_cost")) == 2


# --- provider budget end-to-end (stub never called twice) -------------------

def test_provider_token_budget_hard_stop_no_second_call(
    client, fake_redis, monkeypatch
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    stub = UsageStubAdapterTestOnly()
    register_adapter("test-only-usage", stub)
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"test-only-usage": {"tokens": 10}}')
    cost_service.reset_provider_budgets()
    node_id = plan["nodes"][0]["node_id"]
    from tests.test_mcp_batch import _call, _call_err, _run, _session_body

    async def _gen(session):
        document_id = await _create_doc(session, plan["id"], node_id)
        out = await _call(session, "generate_document", {
            "document_id": document_id, "engine": "provider",
            "provider_name": "test-only-usage",
        })
        assert out["job"]["status"] == "QUEUED", out["job"]
        return document_id, out["job"]["id"]

    document_id, job_id = _run(_session_body(_gen))
    assert process_next(fake_redis, timeout=1) is True
    from app.domain.enums import GenerationJobStatus
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED

    err = _run(_session_body(lambda s: _call_err(s, "generate_document", {
        "document_id": document_id, "engine": "provider",
        "provider_name": "test-only-usage",
    })))
    assert "[rate_limited]" in err, err
    assert stub.calls == 1, "second generation must not call the provider"
    rows = _usage_rows(project["id"])
    assert len(rows) == 1
    assert rows[0].total_tokens == 10
    events = _rate_limited_events("provider_tokens")
    assert len(events) == 1
    assert events[0].detail["provider"] == "test-only-usage"
    job_id = re.search(r"job_id=([0-9a-f-]{36})", err).group(1)
    assert _job_row(job_id).status.value == "FAILED"
    assert _job_row(job_id).error_code == "rate_limited"


def test_provider_cost_budget_hard_stop_no_second_call(
    client, fake_redis, monkeypatch, custom_pricing_file
):
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    stub = UsageStubAdapterTestOnly()
    register_adapter("test-only-usage", stub)
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"test-only-usage": {"cost_usd": 0.014}}')
    cost_service.reset_provider_budgets()
    node_id = plan["nodes"][0]["node_id"]
    from tests.test_mcp_batch import _call, _call_err, _run, _session_body

    async def _gen(session):
        document_id = await _create_doc(session, plan["id"], node_id)
        out = await _call(session, "generate_document", {
            "document_id": document_id, "engine": "provider",
            "provider_name": "test-only-usage",
        })
        assert out["job"]["status"] == "QUEUED", out["job"]
        return document_id, out["job"]["id"]

    document_id, job_id = _run(_session_body(_gen))
    assert process_next(fake_redis, timeout=1) is True
    from app.domain.enums import GenerationJobStatus
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED
    rows = _usage_rows(project["id"])
    assert len(rows) == 1
    assert rows[0].cost_usd == Decimal("0.014000")
    err = _run(_session_body(lambda s: _call_err(s, "generate_document", {
        "document_id": document_id, "engine": "provider",
        "provider_name": "test-only-usage",
    })))
    assert "[rate_limited]" in err, err
    assert stub.calls == 1
    events = _rate_limited_events("provider_cost")
    assert len(events) == 1
    assert _alerts(scope="provider_cost")


# --- MCP tools: get_cost_report / list_cost_alerts ---------------------------

def test_get_cost_report_totals_and_budgets(client, monkeypatch, project_ids):
    project_a, project_b = project_ids
    assert _record(project_a, provider="openai_compatible",
                   model="gpt-4o-mini", prompt=1000, completion=1000)
    assert _record(project_a, provider="gemini",
                   model="gemini-2.5-flash", prompt=2000, completion=500)
    assert _record(project_b, provider="openai_compatible",
                   model="gpt-4o-mini", prompt=500, completion=500)
    monkeypatch.setattr(settings, "mcp_provider_tokens_per_day_per_project", 10000)
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"openai_compatible": {"cost_usd": 1.0}, "gemini": {"tokens": 5000}}')
    cost_service.reset_provider_budgets()
    out = _call_tool(
        monkeypatch, _owner_email(project_a), "get_cost_report",
        {"project_id": project_a})
    assert out["totals"]["calls"] == 2
    assert out["totals"]["total_tokens"] == 4500
    # 1000*0.15/1e6 + 1000*0.60/1e6 = 0.00075; 2000*0.30/1e6 +
    # 500*2.50/1e6 = 0.00185; total 0.0026.
    assert out["totals"]["cost_usd"] == pytest.approx(0.0026)
    assert out["totals"]["unpriced_calls"] == 0
    providers = {p["provider"]: p for p in out["by_provider"]}
    assert providers["openai_compatible"]["total_tokens"] == 2000
    assert providers["gemini"]["models"][0]["model"] == "gemini-2.5-flash"
    assert out["budgets"]["project_tokens"]["limit"] == 10000
    assert out["budgets"]["project_tokens"]["used"] == 4500
    assert out["budgets"]["project_tokens"]["percent"] == 45.0
    # Provider budgets nest per provider under "providers"
    # (provider_day_totals are global, across all projects — so the
    # openai_compatible cost also includes project B's 500+500 call).
    assert out["budgets"]["providers"]["openai_compatible"]["cost_usd"] == {
        "limit": 1.0, "used": 0.001125, "percent": 0.11}
    assert out["budgets"]["providers"]["gemini"]["tokens"] == {
        "limit": 5000, "used": 2500, "percent": 50.0}
    assert out["alerts"] == []


def test_get_cost_report_isolates_projects(client, monkeypatch, project_ids):
    project_a, project_b = project_ids
    assert _record(project_b, provider="openai_compatible",
                   model="gpt-4o-mini", prompt=100, completion=100)
    out = _call_tool(
        monkeypatch, _owner_email(project_a), "get_cost_report",
        {"project_id": project_a})
    assert out["totals"]["calls"] == 0
    assert out["totals"]["total_tokens"] == 0


def test_get_cost_report_non_member_denied(client, monkeypatch, project_ids):
    project_a, _ = project_ids
    user_b, _ = make_user(client)
    err = _call_tool_err(
        monkeypatch, user_b["email"], "get_cost_report",
        {"project_id": project_a})
    assert "[not_found]" in err, err


def test_get_cost_report_bad_day(client, monkeypatch, project_ids):
    project_a, _ = project_ids
    err = _call_tool_err(
        monkeypatch, _owner_email(project_a), "get_cost_report",
        {"project_id": project_a, "day": "2026-13-40"})
    assert "YYYY-MM-DD" in err, err


def test_list_cost_alerts_filters(client, monkeypatch, project_ids):
    project_a, _ = project_ids
    monkeypatch.setattr(
        settings, "mcp_provider_daily_budgets_json",
        '{"test-provider": {"tokens": 10, "cost_usd": 0.014}}')
    cost_service.reset_provider_budgets()
    assert _record(project_a, prompt=10, completion=0)
    out = _call_tool(
        monkeypatch, _owner_email(project_a), "list_cost_alerts",
        {"project_id": project_a})
    assert out["alerts"] == []  # project_id set -> project-scope only
    out = _call_tool(monkeypatch, _owner_email(project_a), "list_cost_alerts", {})
    assert len(out["alerts"]) == 2  # 80% + 100% provider_tokens
    assert out["summary"] == {"provider_tokens:80%": 1, "provider_tokens:100%": 1}
    out = _call_tool(
        monkeypatch, _owner_email(project_a), "list_cost_alerts",
        {"scope": "provider_cost"})
    assert out["alerts"] == []
    err = _call_tool_err(
        monkeypatch, _owner_email(project_a), "list_cost_alerts",
        {"limit": 0})
    assert "limit" in err, err
