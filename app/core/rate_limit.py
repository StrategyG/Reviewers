"""In-memory rate limiting for the auth endpoints (m7, PR #1).

Simple, process-local, no external dependency — appropriate for the
single-process MVP. Limits (documented in the README):

- ``/auth/login``: 5 failed attempts in a row (per IP + account)
  lock that account+IP out for 15 minutes. A successful login
  clears the failure count. During a lockout even the correct
  password returns 429.
- ``/auth/register``: 20 registrations per hour per IP.

State lives only in this process and is lost on restart; a
multi-process deployment would need a shared store (Redis) — see
the README. ``reset()`` exists for tests (called from
tests/conftest.py between tests) and must not be used in production
code.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque

LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 15 * 60
REGISTER_MAX_PER_HOUR = 20
REGISTER_WINDOW_SECONDS = 60 * 60


class _LoginState:
    __slots__ = ("failures", "locked_until")

    def __init__(self) -> None:
        self.failures = 0
        self.locked_until = 0.0


class AuthRateLimiter:
    """Thread-safe in-memory limiter for login failures + registrations."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._logins: dict[str, _LoginState] = {}
        self._registers: dict[str, deque[float]] = {}

    def reset(self) -> None:
        with self._lock:
            self._logins.clear()
            self._registers.clear()

    # --- login ---------------------------------------------------------

    def login_locked(self, *, ip: str, email: str) -> bool:
        key = f"{ip}|{email.strip().lower()}"
        with self._lock:
            state = self._logins.get(key)
            return state is not None and time.monotonic() < state.locked_until

    def record_login_failure(self, *, ip: str, email: str) -> bool:
        """Record a failed login; returns True when this failure
        triggers a lockout."""
        key = f"{ip}|{email.strip().lower()}"
        with self._lock:
            state = self._logins.setdefault(key, _LoginState())
            state.failures += 1
            if state.failures >= LOGIN_MAX_FAILURES:
                state.locked_until = time.monotonic() + LOGIN_LOCKOUT_SECONDS
                return True
            return False

    def record_login_success(self, *, ip: str, email: str) -> None:
        key = f"{ip}|{email.strip().lower()}"
        with self._lock:
            self._logins.pop(key, None)

    # --- register ------------------------------------------------------

    def check_register(self, *, ip: str) -> bool:
        """True when another registration from this IP is allowed
        within the hourly budget; records the attempt when allowed."""
        now = time.monotonic()
        with self._lock:
            attempts = self._registers.setdefault(ip, deque())
            while attempts and attempts[0] <= now - REGISTER_WINDOW_SECONDS:
                attempts.popleft()
            if len(attempts) >= REGISTER_MAX_PER_HOUR:
                return False
            attempts.append(now)
            return True


limiter = AuthRateLimiter()


# ---------------------------------------------------------------------------
# Shared MCP rate limiting (P4; minimal slice of ROADMAP R1.7)
# ---------------------------------------------------------------------------

logger = logging.getLogger(__name__)

# One warning per process when limits cannot be enforced because no
# Redis client is available (unconfigured or unreachable): limits
# are then OFF, not silently half-on. The warning is rate-limited
# to once per process so a hot tool path does not spam the log.
_warned_no_redis = False


class RedisFixedWindowLimiter:
    """Fixed-window counter on a shared Redis, for MCP tool calls.

    One counter per ``(scope, key, window bucket)``. The window is
    the UTC hour for tool calls (``window_seconds=3600``); the Redis
    key carries the bucket (``YYYYMMDDHH``) so windows roll without
    a sweeper. The counter is created with ``SET NX EX`` (atomic:
    exactly one caller creates the key and its TTL) and then
    ``INCR`` — no Lua script, and fakeredis-compatible for tests.

    ``limit <= 0`` disables the check (unlimited). A missing Redis
    client — or any Redis error — fails OPEN: the call is allowed
    and a warning is logged. A limiter that fails closed would turn
    a Redis outage into a total MCP outage; the budget that must
    never fail open is the provider-token budget (P4), which lives
    in Postgres (``provider_usage``), not here.
    """

    def __init__(self, *, key_prefix: str = "gde:mcp:ratelimit") -> None:
        self.key_prefix = key_prefix

    def check(
        self, client, *, scope: str, key: str, limit: int,
        window_seconds: int = 3600,
    ) -> tuple[bool, int]:
        """Count one event against the limit.

        Returns ``(allowed, count)`` where ``count`` is the caller's
        position in the window (1-based). ``allowed`` is False only
        when the limit is configured (``> 0``), Redis answered, and
        the count exceeds it.
        """
        if limit <= 0:
            return True, 0
        if client is None:
            global _warned_no_redis
            if not _warned_no_redis:
                _warned_no_redis = True
                logger.warning(
                    "mcp rate limiting disabled: no Redis client "
                    "(REDIS_URL unset or unreachable); tool calls are "
                    "not counted"
                )
            return True, 0
        bucket = time.strftime("%Y%m%d%H", time.gmtime())
        redis_key = f"{self.key_prefix}:{scope}:{key}:{bucket}"
        try:
            client.set(redis_key, 0, nx=True, ex=window_seconds + 60)
            count = int(client.incr(redis_key))
        except Exception:
            logger.warning(
                "mcp rate limiting fail-open: Redis error while "
                "counting %s %s",
                scope, key, exc_info=True,
            )
            return True, 0
        return count <= limit, count


mcp_limiter = RedisFixedWindowLimiter()
