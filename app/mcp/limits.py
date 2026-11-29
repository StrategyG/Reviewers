"""P4: Per-user & per-project MCP rate limiting and provider token/cost budgets with hard stop."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from app.mcp.observability import get_current_request_id, log_mcp_event, metrics
from app.services import job_queue

logger = logging.getLogger("app.mcp.limits")

DEFAULT_USER_CALLS_PER_MINUTE = 120
DEFAULT_PROJECT_CALLS_PER_MINUTE = 300
DEFAULT_WINDOW_SECONDS = 60
DEFAULT_PROJECT_TOKEN_BUDGET = 500_000
DEFAULT_PROJECT_COST_BUDGET_USD = 25.0

_TEST_CLIENT: Any = None


@dataclass(frozen=True)
class QuotaDecision:
    allowed: bool
    scope: str
    key: str
    limit: float
    used: float
    remaining: float
    error_code: str | None
    reason: str


class McpRateLimitError(RuntimeError):
    """Raised when a user or project exceeds its MCP rate limit or provider budget."""

    def __init__(self, decision: QuotaDecision) -> None:
        self.code = decision.error_code or "rate_limited"
        self.decision = decision
        super().__init__(f"[{self.code}] {decision.reason}")


def set_test_client(client: Any) -> None:
    """Inject a fake Redis client (e.g. ``fakeredis.FakeRedis``) for tests."""
    global _TEST_CLIENT
    _TEST_CLIENT = client


def clear_test_client() -> None:
    global _TEST_CLIENT
    _TEST_CLIENT = None


def _get_redis() -> Any | None:
    if _TEST_CLIENT is not None:
        return _TEST_CLIENT
    return job_queue.get_redis_client()


class McpQuotaStore:
    """Shared Redis rate-limit & budget store with thread-safe in-memory fallback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[str, tuple[int, float]] = {}
        self._tokens_used: dict[str, int] = {}
        self._cost_used_usd: dict[str, float] = {}
        self._project_budgets: dict[str, tuple[int, float]] = {}
        self._audit_events: list[dict[str, Any]] = []

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()
            self._tokens_used.clear()
            self._cost_used_usd.clear()
            self._project_budgets.clear()
            self._audit_events.clear()

    def set_project_budget(
        self,
        project_id: str,
        *,
        token_budget: int = DEFAULT_PROJECT_TOKEN_BUDGET,
        cost_budget_usd: float = DEFAULT_PROJECT_COST_BUDGET_USD,
    ) -> None:
        with self._lock:
            self._project_budgets[str(project_id)] = (int(token_budget), float(cost_budget_usd))

    def get_project_budget(self, project_id: str) -> tuple[int, float]:
        with self._lock:
            return self._project_budgets.get(
                str(project_id),
                (DEFAULT_PROJECT_TOKEN_BUDGET, DEFAULT_PROJECT_COST_BUDGET_USD),
            )

    def recent_audit_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_events)

    def _record_audit(
        self,
        decision: QuotaDecision,
        *,
        user_id: str | None = None,
        project_id: str | None = None,
        tool_name: str | None = None,
    ) -> dict[str, Any]:
        payload = log_mcp_event(
            "mcp.rate_limited",
            level=logging.WARNING,
            request_id=get_current_request_id(),
            user_id=user_id,
            project_id=project_id,
            tool_name=tool_name,
            status="rate_limited",
            extra={
                "error_code": decision.error_code,
                "scope": decision.scope,
                "key": decision.key,
                "limit": decision.limit,
                "used": decision.used,
                "reason": decision.reason,
            },
        )
        with self._lock:
            self._audit_events.append(payload)
        metrics.record_rate_limited(decision.scope)
        if tool_name:
            metrics.record_tool_call(tool_name, status="rate_limited", error_code="rate_limited")
        return payload

    def _increment_window(self, key: str, window_seconds: int) -> int:
        client = _get_redis()
        if client is not None:
            redis_key = f"gde:mcp:rl:{key}"
            count = int(client.incr(redis_key))
            if count == 1:
                client.expire(redis_key, window_seconds)
            return count

        now = time.monotonic()
        with self._lock:
            count, expires_at = self._windows.get(key, (0, 0.0))
            if now >= expires_at:
                count = 0
                expires_at = now + window_seconds
            count += 1
            self._windows[key] = (count, expires_at)
            return count

    def check_tool_call_limit(
        self,
        *,
        scope: str,
        identifier: str,
        limit: int | None = None,
        window_seconds: int = DEFAULT_WINDOW_SECONDS,
        user_id: str | None = None,
        project_id: str | None = None,
        tool_name: str | None = None,
    ) -> QuotaDecision:
        """Check and consume 1 unit from a per-user or per-project sliding tool-call quota."""
        effective_limit = (
            int(limit)
            if limit is not None
            else (
                DEFAULT_USER_CALLS_PER_MINUTE
                if scope == "user"
                else DEFAULT_PROJECT_CALLS_PER_MINUTE
            )
        )
        bucket_key = f"{scope}:{identifier}"
        used = self._increment_window(bucket_key, window_seconds)
        if used > effective_limit:
            decision = QuotaDecision(
                allowed=False,
                scope=scope,
                key=bucket_key,
                limit=effective_limit,
                used=used,
                remaining=0,
                error_code="rate_limited",
                reason=f"{scope} rate limit exceeded ({used}/{effective_limit} calls per {window_seconds}s)",
            )
            self._record_audit(
                decision,
                user_id=user_id,
                project_id=project_id,
                tool_name=tool_name,
            )
            return decision

        return QuotaDecision(
            allowed=True,
            scope=scope,
            key=bucket_key,
            limit=effective_limit,
            used=used,
            remaining=max(0, effective_limit - used),
            error_code=None,
            reason="ok",
        )

    def _get_usage(self, project_id: str) -> tuple[int, float]:
        client = _get_redis()
        pid = str(project_id)
        if client is not None:
            raw_tok = client.get(f"gde:mcp:budget:tokens:{pid}")
            raw_cost = client.get(f"gde:mcp:budget:cost:{pid}")
            tok = int(raw_tok) if raw_tok is not None else 0
            cost = float(raw_cost) if raw_cost is not None else 0.0
            return tok, cost
        with self._lock:
            return self._tokens_used.get(pid, 0), self._cost_used_usd.get(pid, 0.0)

    def check_provider_budget(
        self,
        project_id: str,
        *,
        estimated_tokens: int = 0,
        estimated_cost_usd: float = 0.0,
        user_id: str | None = None,
        tool_name: str | None = None,
    ) -> QuotaDecision:
        """Enforce hard stop on project provider token/cost budget BEFORE calling a provider."""
        token_budget, cost_budget = self.get_project_budget(project_id)
        tokens_used, cost_used = self._get_usage(project_id)

        if tokens_used + max(0, int(estimated_tokens)) > token_budget:
            decision = QuotaDecision(
                allowed=False,
                scope="budget",
                key=f"project:{project_id}:tokens",
                limit=token_budget,
                used=tokens_used,
                remaining=max(0, token_budget - tokens_used),
                error_code="rate_limited",
                reason=(
                    f"Project token budget exhausted (hard stop): "
                    f"used={tokens_used}, estimated={estimated_tokens}, budget={token_budget}"
                ),
            )
            self._record_audit(
                decision,
                user_id=user_id,
                project_id=str(project_id),
                tool_name=tool_name,
            )
            return decision

        if cost_used + max(0.0, float(estimated_cost_usd)) > cost_budget:
            decision = QuotaDecision(
                allowed=False,
                scope="budget",
                key=f"project:{project_id}:cost_usd",
                limit=cost_budget,
                used=round(cost_used, 6),
                remaining=round(max(0.0, cost_budget - cost_used), 6),
                error_code="rate_limited",
                reason=(
                    f"Project cost budget exhausted (hard stop): "
                    f"used=${cost_used:.4f}, estimated=${estimated_cost_usd:.4f}, budget=${cost_budget:.4f}"
                ),
            )
            self._record_audit(
                decision,
                user_id=user_id,
                project_id=str(project_id),
                tool_name=tool_name,
            )
            return decision

        return QuotaDecision(
            allowed=True,
            scope="budget",
            key=f"project:{project_id}",
            limit=token_budget,
            used=tokens_used,
            remaining=max(0, token_budget - tokens_used),
            error_code=None,
            reason="ok",
        )

    def record_provider_usage(
        self,
        project_id: str,
        *,
        provider: str = "gemini",
        tokens: int = 0,
        cost_usd: float = 0.0,
        status: str = "ok",
    ) -> tuple[int, float]:
        """Atomically record provider token and cost usage and update Prometheus metrics."""
        pid = str(project_id)
        tok_inc = max(0, int(tokens))
        cost_inc = max(0.0, float(cost_usd))
        client = _get_redis()
        if client is not None:
            new_tok = int(client.incrby(f"gde:mcp:budget:tokens:{pid}", tok_inc))
            new_cost = float(client.incrbyfloat(f"gde:mcp:budget:cost:{pid}", cost_inc))
        else:
            with self._lock:
                new_tok = self._tokens_used.get(pid, 0) + tok_inc
                new_cost = self._cost_used_usd.get(pid, 0.0) + cost_inc
                self._tokens_used[pid] = new_tok
                self._cost_used_usd[pid] = new_cost

        metrics.record_provider_call(
            provider, status=status, tokens=tok_inc, cost_usd=cost_inc
        )
        return new_tok, new_cost


quota_store = McpQuotaStore()
