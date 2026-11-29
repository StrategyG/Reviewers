"""Tests for P4 (rate limiting + quotas with hard stop) and P5 (MCP health, metrics, JSON logs)."""
from __future__ import annotations

import json
import logging

import fakeredis
import pytest

from app.mcp.limits import (
    McpRateLimitError,
    clear_test_client,
    quota_store,
    set_test_client,
)
from app.mcp.observability import (
    log_mcp_event,
    mcp_request_context,
    metrics,
)


@pytest.fixture(autouse=True)
def _clean_p4_p5_state():
    quota_store.reset()
    metrics.reset()
    clear_test_client()
    yield
    quota_store.reset()
    metrics.reset()
    clear_test_client()


def test_mcp_health_endpoint_returns_ok_and_metrics_snapshot(client):
    resp = client.get("/mcp/health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["service"] == "mcp"
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert "metrics" in body
    assert body["metrics"]["tool_calls_total"] == 0


def test_mcp_metrics_endpoint_renders_prometheus_format(client):
    metrics.record_tool_call("generate_batch", status="ok", duration_seconds=0.125)
    metrics.record_tool_call(
        "generate_document", status="error", duration_seconds=0.05, error_code="validation_error"
    )
    metrics.record_provider_call("gemini", status="ok", tokens=1500, cost_usd=0.012)
    metrics.record_rate_limited("user")

    resp = client.get("/mcp/metrics")
    assert resp.status_code == 200, resp.text
    assert "text/plain" in resp.headers.get("content-type", "")
    text = resp.text
    assert 'gde_mcp_tool_calls_total{tool="generate_batch",status="ok"} 1' in text
    assert 'gde_mcp_tool_duration_seconds_count{tool="generate_batch"} 1' in text
    assert 'gde_mcp_errors_total{tool="generate_document",code="validation_error"} 1' in text
    assert 'gde_mcp_provider_calls_total{provider="gemini",status="ok"} 1' in text
    assert 'gde_mcp_provider_tokens_total{provider="gemini"} 1500' in text
    assert 'gde_mcp_provider_cost_usd_total{provider="gemini"} 0.012000' in text
    assert 'gde_mcp_rate_limited_total{scope="user"} 1' in text


def test_per_user_and_per_project_rate_limits_with_shared_redis():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    with mcp_request_context("req-rl-001"):
        d1 = quota_store.check_tool_call_limit(
            scope="user", identifier="u-1", limit=2, user_id="u-1", tool_name="list_projects"
        )
        d2 = quota_store.check_tool_call_limit(
            scope="user", identifier="u-1", limit=2, user_id="u-1", tool_name="list_projects"
        )
        d3 = quota_store.check_tool_call_limit(
            scope="user", identifier="u-1", limit=2, user_id="u-1", tool_name="list_projects"
        )

    assert d1.allowed is True
    assert d2.allowed is True
    assert d3.allowed is False
    assert d3.error_code == "rate_limited"
    assert metrics.snapshot()["rate_limited_total"] == 1

    audits = quota_store.recent_audit_events()
    assert len(audits) == 1
    assert audits[0]["request_id"] == "req-rl-001"
    assert audits[0]["extra"]["error_code"] == "rate_limited"


def test_provider_budget_hard_stop_blocks_provider_call_and_audits():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    quota_store.set_project_budget("proj-1", token_budget=1000, cost_budget_usd=0.05)
    quota_store.record_provider_usage("proj-1", provider="gemini", tokens=800, cost_usd=0.02)

    provider_calls = 0

    def guarded_provider_call(estimated_tokens: int, estimated_cost: float):
        nonlocal provider_calls
        decision = quota_store.check_provider_budget(
            "proj-1",
            estimated_tokens=estimated_tokens,
            estimated_cost_usd=estimated_cost,
            user_id="u-1",
            tool_name="generate_document",
        )
        if not decision.allowed:
            raise McpRateLimitError(decision)
        provider_calls += 1

    with mcp_request_context("req-budget-001"):
        with pytest.raises(McpRateLimitError) as exc_info:
            guarded_provider_call(estimated_tokens=300, estimated_cost=0.01)

    assert exc_info.value.code == "rate_limited"
    assert provider_calls == 0
    audits = quota_store.recent_audit_events()
    assert len(audits) == 1
    assert audits[0]["request_id"] == "req-budget-001"
    assert audits[0]["project_id"] == "proj-1"
    assert audits[0]["extra"]["scope"] == "budget"


def test_cost_budget_hard_stop_with_fakeredis():
    fake = fakeredis.FakeRedis(decode_responses=True)
    set_test_client(fake)

    quota_store.set_project_budget("proj-cost", token_budget=100_000, cost_budget_usd=0.05)
    quota_store.record_provider_usage("proj-cost", provider="gemini", tokens=500, cost_usd=0.04)

    decision = quota_store.check_provider_budget(
        "proj-cost", estimated_tokens=100, estimated_cost_usd=0.02, user_id="u-2"
    )
    assert decision.allowed is False
    assert decision.error_code == "rate_limited"
    assert "cost budget exhausted" in decision.reason


def test_structured_json_log_carries_request_id(caplog):
    with caplog.at_level(logging.INFO, logger="app.mcp.observability"):
        with mcp_request_context("req-p5-trace-42"):
            payload = log_mcp_event(
                "mcp.tool.completed",
                user_id="u-42",
                project_id="proj-42",
                tool_name="generate_batch",
                status="ok",
                latency_ms=42.5,
            )

    assert payload["request_id"] == "req-p5-trace-42"
    parsed = json.loads(caplog.records[-1].message)
    assert parsed["request_id"] == "req-p5-trace-42"
    assert parsed["tool_name"] == "generate_batch"
    assert parsed["latency_ms"] == 42.5
  
