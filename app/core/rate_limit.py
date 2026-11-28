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
