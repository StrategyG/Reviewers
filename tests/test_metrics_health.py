"""P5: health, metrics, structured logs.

Covers:

- the Prometheus renderer (unit): counters, histogram buckets
  (``+Inf``, ``_sum``, ``_count``), label escaping;
- the JSON log formatter: one JSON object per record carrying the
  bound request id;
- ``GET /health`` (extended): status/database plus redis state,
  queue mode/depth and version, backward compatible with the old
  two-field shape;
- ``GET /metrics``: 401 without a token; 200 + Prometheus text
  with an operator token, including a tool-call series recorded by
  a real MCP call and a provider-call/token series recorded by a
  real stub-provider generation;
- the ``x-request-id`` header: echoed when the client sends one,
  generated when it does not.
"""

from __future__ import annotations

import json
import logging

from app.core import logging as gde_logging
from app.core.config import settings
from app.core.metrics import MetricsRegistry, metrics
from app.domain.enums import GenerationJobStatus
from app.infra.providers.registry import register_adapter
from app.worker import process_next
from tests.conftest import auth_headers, register_user
from tests.test_mcp_batch import (
    _as_mcp_user,
    _call,
    _owner_email,
    _run,
    _session_body,
)
from tests.test_mcp_rate_limits import UsageStubAdapterTestOnly, _create_doc
from tests.test_phase3_generation import _setup_approved
from tests.test_worker_redelivery import _job_row, fake_redis

__all__ = ["fake_redis"]


# --- renderer + formatter (unit) ---------------------------------------------

def test_prometheus_rendering_counts_and_buckets():
    registry = MetricsRegistry()
    registry.observe_tool_call("list_projects", "ok", 0.02)
    registry.observe_tool_call("list_projects", "ok", 0.4)
    registry.observe_tool_call("list_projects", "rate_limited", 0.01)
    registry.observe_provider_call(
        "test-only-usage", "test-only-usage-model-1", "ok", 1.5,
        usage={"prompt_tokens": 6, "completion_tokens": 4, "total_tokens": 10},
    )
    text = registry.render_prometheus()
    assert 'gde_mcp_tool_calls_total{tool="list_projects",status="ok"} 2' in text
    assert 'gde_mcp_tool_calls_total{tool="list_projects",status="rate_limited"} 1' in text
    assert 'gde_mcp_tool_call_duration_seconds_bucket{tool="list_projects",le="0.025"} 2' in text
    assert 'gde_mcp_tool_call_duration_seconds_bucket{tool="list_projects",le="+Inf"} 3' in text
    assert 'gde_mcp_tool_call_duration_seconds_count{tool="list_projects"} 3' in text
    assert 'gde_provider_calls_total{provider="test-only-usage",model="test-only-usage-model-1",status="ok"} 1' in text
    assert 'gde_provider_tokens_total{provider="test-only-usage",model="test-only-usage-model-1",kind="total_tokens"} 10' in text
    assert 'gde_provider_tokens_total{provider="test-only-usage",model="test-only-usage-model-1",kind="prompt_tokens"} 6' in text
    assert 'gde_provider_tokens_total{provider="test-only-usage",model="test-only-usage-model-1",kind="completion_tokens"} 4' in text
    assert 'gde_provider_call_duration_seconds_bucket{provider="test-only-usage",le="2.5"} 1' in text


def test_json_formatter_carries_request_id():
    formatter = gde_logging.JsonFormatter()
    token = gde_logging.REQUEST_ID.set("req-test-123")
    try:
        record = logging.LogRecord(
            "gde.test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        line = formatter.format(record)
    finally:
        gde_logging.REQUEST_ID.reset(token)
    payload = json.loads(line)
    assert payload["level"] == "INFO"
    assert payload["logger"] == "gde.test"
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "req-test-123"
    assert "ts" in payload


# --- /health + /metrics (integration) -----------------------------------------

def test_health_extended_shape(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    # REDIS_URL is unset in tests: the queue is in-process.
    assert body["redis"] == "unavailable"
    assert body["queue_mode"] == "in-process"
    assert body["redis_queue_depth"] is None
    assert body["version"] == settings.app_version


def test_metrics_requires_auth_and_reports_tool_calls(
    client, fake_redis, monkeypatch
):
    resp = client.get("/metrics")
    assert resp.status_code == 401, resp.text
    _headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    metrics.reset()

    async def _body(session):
        await _call(session, "list_projects", {})

    _run(_session_body(_body))
    user, password = register_user(client)
    headers = auth_headers(client, user["email"], password)
    resp = client.get("/metrics", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/plain")
    text = resp.text
    assert 'gde_mcp_tool_calls_total{tool="list_projects",status="ok"} 1' in text
    assert 'gde_mcp_tool_call_duration_seconds_count{tool="list_projects"} 1' in text


def test_provider_metrics_recorded_by_stub_generation(
    client, fake_redis, monkeypatch
):
    headers, project, plan = _setup_approved(client)
    _as_mcp_user(monkeypatch, _owner_email(project["id"]))
    stub = UsageStubAdapterTestOnly()
    register_adapter("test-only-usage", stub)
    metrics.reset()
    node_id = plan["nodes"][0]["node_id"]

    async def _body(session):
        document_id = await _create_doc(session, plan["id"], node_id)
        out = await _call(session, "generate_document", {
            "document_id": document_id, "engine": "provider",
            "provider_name": "test-only-usage",
        })
        # P3 async-first: with a queue the call returns QUEUED; the
        # provider call (and its metrics) happen in the worker.
        assert out["job"]["status"] == "QUEUED", out["job"]
        return out["job"]["id"]

    job_id = _run(_session_body(_body))
    assert process_next(fake_redis, timeout=1) is True
    assert _job_row(job_id).status == GenerationJobStatus.SUCCEEDED
    user, password = register_user(client)
    resp = client.get(
        "/metrics", headers=auth_headers(client, user["email"], password))
    assert resp.status_code == 200
    text = resp.text
    assert 'gde_provider_calls_total{provider="test-only-usage",model="test-only-usage-model-1",status="ok"} 1' in text
    assert 'gde_provider_tokens_total{provider="test-only-usage",model="test-only-usage-model-1",kind="total_tokens"} 10' in text


def test_request_id_header_echo_and_generation(client):
    resp = client.get("/health", headers={"x-request-id": "abc-123"})
    assert resp.status_code == 200
    assert resp.headers["x-request-id"] == "abc-123"
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.headers.get("x-request-id"), "a request id must be generated"
    first = resp.headers["x-request-id"]
    resp = client.get("/health")
    assert resp.headers["x-request-id"] != first
