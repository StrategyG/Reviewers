"""P5: MCP observability — request IDs, structured JSON logs, Prometheus metrics, health probe."""
from __future__ import annotations

import json
import logging
import threading
import uuid
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator

from app.infra.db.session import check_db_connection
from app.services import job_queue

logger = logging.getLogger("app.mcp.observability")

current_mcp_request_id: ContextVar[str | None] = ContextVar(
    "current_mcp_request_id", default=None
)


def get_current_request_id() -> str | None:
    """Return the active MCP request_id for correlation into logs and audit events."""
    return current_mcp_request_id.get()


@contextmanager
def mcp_request_context(request_id: str | None = None) -> Iterator[str]:
    """Bind a request_id to the current async/thread context and reset on exit."""
    rid = (request_id or "").strip() or str(uuid.uuid4())
    token = current_mcp_request_id.set(rid)
    try:
        yield rid
    finally:
        current_mcp_request_id.reset(token)


def log_mcp_event(
    event: str,
    *,
    level: int = logging.INFO,
    request_id: str | None = None,
    user_id: str | None = None,
    project_id: str | None = None,
    tool_name: str | None = None,
    status: str | None = None,
    latency_ms: float | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit a structured JSON log record for an MCP operation and return the payload."""
    payload: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": logging.getLevelName(level),
        "service": "gde-mcp",
        "event": event,
        "request_id": request_id or get_current_request_id(),
        "user_id": user_id,
        "project_id": project_id,
        "tool_name": tool_name,
        "status": status,
        "latency_ms": round(latency_ms, 3) if latency_ms is not None else None,
    }
    if extra:
        payload["extra"] = dict(extra)
    logger.log(level, json.dumps(payload, default=str))
    return payload


def _prom_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class McpMetricsRegistry:
    """Thread-safe Prometheus metrics registry for the MCP service (no external deps)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tool_calls: dict[tuple[str, str], int] = defaultdict(int)
        self._tool_duration_sum: dict[str, float] = defaultdict(float)
        self._tool_duration_count: dict[str, int] = defaultdict(int)
        self._errors: dict[tuple[str, str], int] = defaultdict(int)
        self._provider_calls: dict[tuple[str, str], int] = defaultdict(int)
        self._provider_tokens: dict[str, int] = defaultdict(int)
        self._provider_cost_usd: dict[str, float] = defaultdict(float)
        self._rate_limited: dict[str, int] = defaultdict(int)

    def reset(self) -> None:
        with self._lock:
            self._tool_calls.clear()
            self._tool_duration_sum.clear()
            self._tool_duration_count.clear()
            self._errors.clear()
            self._provider_calls.clear()
            self._provider_tokens.clear()
            self._provider_cost_usd.clear()
            self._rate_limited.clear()

    def record_tool_call(
        self,
        tool: str,
        *,
        status: str = "ok",
        duration_seconds: float = 0.0,
        error_code: str | None = None,
    ) -> None:
        with self._lock:
            self._tool_calls[(tool, status)] += 1
            self._tool_duration_sum[tool] += max(0.0, float(duration_seconds))
            self._tool_duration_count[tool] += 1
            if error_code:
                self._errors[(tool, error_code)] += 1

    def record_provider_call(
        self,
        provider: str,
        *,
        status: str = "ok",
        tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> None:
        with self._lock:
            self._provider_calls[(provider, status)] += 1
            if tokens > 0:
                self._provider_tokens[provider] += int(tokens)
            if cost_usd > 0:
                self._provider_cost_usd[provider] += float(cost_usd)

    def record_rate_limited(self, scope: str) -> None:
        with self._lock:
            self._rate_limited[scope] += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "tool_calls_total": sum(self._tool_calls.values()),
                "errors_total": sum(self._errors.values()),
                "rate_limited_total": sum(self._rate_limited.values()),
                "provider_calls_total": sum(self._provider_calls.values()),
                "provider_tokens_total": sum(self._provider_tokens.values()),
                "provider_cost_usd_total": round(sum(self._provider_cost_usd.values()), 6),
            }

    def render_prometheus(self) -> str:
        lines: list[str] = []
        with self._lock:
            lines.append("# HELP gde_mcp_tool_calls_total Total MCP tool calls by tool and status.")
            lines.append("# TYPE gde_mcp_tool_calls_total counter")
            for (tool, status), count in sorted(self._tool_calls.items()):
                lines.append(
                    f'gde_mcp_tool_calls_total{{tool="{_prom_escape(tool)}",status="{_prom_escape(status)}"}} {count}'
                )

            lines.append("# HELP gde_mcp_tool_duration_seconds_sum Total MCP tool execution time in seconds.")
            lines.append("# TYPE gde_mcp_tool_duration_seconds_sum counter")
            for tool, total in sorted(self._tool_duration_sum.items()):
                lines.append(
                    f'gde_mcp_tool_duration_seconds_sum{{tool="{_prom_escape(tool)}"}} {total:.6f}'
                )

            lines.append("# HELP gde_mcp_tool_duration_seconds_count Total timed MCP tool invocations.")
            lines.append("# TYPE gde_mcp_tool_duration_seconds_count counter")
            for tool, count in sorted(self._tool_duration_count.items()):
                lines.append(
                    f'gde_mcp_tool_duration_seconds_count{{tool="{_prom_escape(tool)}"}} {count}'
                )

            lines.append("# HELP gde_mcp_errors_total Total MCP errors by tool and error code.")
            lines.append("# TYPE gde_mcp_errors_total counter")
            for (tool, code), count in sorted(self._errors.items()):
                lines.append(
                    f'gde_mcp_errors_total{{tool="{_prom_escape(tool)}",code="{_prom_escape(code)}"}} {count}'
                )

            lines.append("# HELP gde_mcp_provider_calls_total Total provider calls triggered via MCP.")
            lines.append("# TYPE gde_mcp_provider_calls_total counter")
            for (provider, status), count in sorted(self._provider_calls.items()):
                lines.append(
                    f'gde_mcp_provider_calls_total{{provider="{_prom_escape(provider)}",status="{_prom_escape(status)}"}} {count}'
                )

            lines.append("# HELP gde_mcp_provider_tokens_total Total provider tokens consumed via MCP.")
            lines.append("# TYPE gde_mcp_provider_tokens_total counter")
            for provider, tokens in sorted(self._provider_tokens.items()):
                lines.append(
                    f'gde_mcp_provider_tokens_total{{provider="{_prom_escape(provider)}"}} {tokens}'
                )

            lines.append("# HELP gde_mcp_provider_cost_usd_total Total provider cost in USD via MCP.")
            lines.append("# TYPE gde_mcp_provider_cost_usd_total counter")
            for provider, cost in sorted(self._provider_cost_usd.items()):
                lines.append(
                    f'gde_mcp_provider_cost_usd_total{{provider="{_prom_escape(provider)}"}} {cost:.6f}'
                )

            lines.append("# HELP gde_mcp_rate_limited_total Total MCP requests blocked by rate limits or budgets.")
            lines.append("# TYPE gde_mcp_rate_limited_total counter")
            for scope, count in sorted(self._rate_limited.items()):
                lines.append(
                    f'gde_mcp_rate_limited_total{{scope="{_prom_escape(scope)}"}} {count}'
                )

        return "\n".join(lines) + "\n"


metrics = McpMetricsRegistry()


def mcp_health_status() -> dict[str, Any]:
    """Return MCP service liveness, database/Redis status, and key metric counters."""
    db_ok = check_db_connection()
    redis_ok = job_queue.queue_available()
    snap = metrics.snapshot()
    return {
        "service": "mcp",
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "unconfigured",
        "metrics": snap,
    }
