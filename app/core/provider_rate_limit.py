"""Shared provider rate limiting (Fase 4 / R1.7).

A Redis token bucket shared across processes, enforcing one pace
per provider plus one pace per project (fairness: no single project
may drain the provider bucket). This is the worker-side counterpart
to the P4 MCP tool-call limiter (``RedisFixedWindowLimiter`` in
``app/core/rate_limit.py``): P4 limits *tool calls* at the MCP
door; this limits *provider calls* where the spend happens.

Design decisions (all deliberate):

- Token bucket via an optimistic transaction (``WATCH`` + ``MULTI``
  / ``EXEC``), NOT a Lua script: the test fake (fakeredis) does not
  implement ``EVAL`` (verified 2 Des 2026), and a Lua script would
  make the bucket untestable in the unit suite. The transaction
  retries on ``WatchError`` (bounded); a lost race just retries.
- One Redis HASH per bucket (``tokens`` + ``updated_at`` epoch
  seconds); refill is computed from the wall clock at read time.
  Buckets are created lazily at full capacity.
- Fail-OPEN on missing/unreachable Redis (warn once per process),
  exactly like the P4 limiter: a Redis outage must not become a
  total generation outage. The hard stop that never fails open is
  the Postgres token/cost budget (``provider_usage`` /
  ``cost_service``) — a bucket is a pace, a budget is a wall.
- ``acquire_provider_slot`` blocks (sleeping in small increments)
  up to ``provider_rate_limit_max_wait_seconds`` and then gives up
  with ``False``; the caller turns that into a transient
  ``provider_rate_limited`` error so the job retries with backoff
  instead of failing loudly on a momentary burst.
- A provider with no entry in ``MCP_PROVIDER_RATE_LIMITS_JSON`` is
  unthrottled (opt-in per provider, documented in
  ``docs/COST_AND_RATE_LIMITS.md``). A malformed config fails loudly
  at first use.
"""

from __future__ import annotations

import json
import logging
import time

from app.core.config import settings

logger = logging.getLogger(__name__)

# Backoff after a transient provider error (R1.7 "429 handling with
# backoff"): honour the provider's Retry-After when present (capped),
# else exponential backoff from this base, capped. These bound the
# sleep *between* attempts inside _call_provider_with_retry; the
# job-level retry (worker_backoff_seconds) applies on top.
BACKOFF_BASE_SECONDS = 0.5
BACKOFF_CAP_SECONDS = 30.0
MAX_RETRY_AFTER_SECONDS = 60.0

# Optimistic-transaction retries per acquire attempt before the
# caller treats the bucket as contended and waits a tick.
BUCKET_MAX_ATTEMPTS = 5

_warned_no_redis = False
_rate_limit_config_cache: dict | None = None


def reset_rate_limit_config() -> None:
    """Drop the cached rate-limit parse (tests)."""
    global _rate_limit_config_cache
    _rate_limit_config_cache = None


def get_rate_limit_config() -> dict[str, dict]:
    """Parse ``MCP_PROVIDER_RATE_LIMITS_JSON``.

    Shape: ``{"<provider>": {"capacity": <positive number>,
    "refill_per_second": <positive number>,
    "per_project_capacity": <positive number, optional>,
    "per_project_refill_per_second": <positive number, optional>}}``.
    The per-project pair is both-or-neither. ``""`` (default) = no
    buckets. Raises ``ValueError`` on malformed JSON or a
    non-positive / half-specified entry.
    """
    global _rate_limit_config_cache
    if _rate_limit_config_cache is not None:
        return _rate_limit_config_cache
    raw = (settings.mcp_provider_rate_limits_json or "").strip()
    if not raw:
        _rate_limit_config_cache = {}
        return _rate_limit_config_cache
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "MCP_PROVIDER_RATE_LIMITS_JSON is not valid JSON: "
            f"{exc.msg} (line {exc.lineno}, column {exc.colno})"
        ) from exc
    if not isinstance(parsed, dict):
        raise ValueError(
            "MCP_PROVIDER_RATE_LIMITS_JSON must be a JSON object "
            "mapping provider name to a bucket config"
        )
    config: dict[str, dict] = {}
    for provider, entry in parsed.items():
        if not isinstance(provider, str) or not provider:
            raise ValueError(
                "MCP_PROVIDER_RATE_LIMITS_JSON: provider names must be "
                "non-empty strings"
            )
        if not isinstance(entry, dict):
            raise ValueError(
                f"MCP_PROVIDER_RATE_LIMITS_JSON[{provider!r}]: value must "
                "be an object"
            )
        clean: dict = {}
        for key in ("capacity", "refill_per_second"):
            value = entry.get(key)
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or value <= 0
            ):
                raise ValueError(
                    f"MCP_PROVIDER_RATE_LIMITS_JSON[{provider!r}][{key!r}] "
                    "must be a positive number"
                )
            clean[key] = float(value)
        project_keys = ("per_project_capacity", "per_project_refill_per_second")
        present = [k for k in project_keys if entry.get(k) is not None]
        if present and len(present) != 2:
            raise ValueError(
                f"MCP_PROVIDER_RATE_LIMITS_JSON[{provider!r}]: "
                "per_project_capacity and per_project_refill_per_second "
                "are both-or-neither"
            )
        for key in project_keys:
            value = entry.get(key)
            if value is not None:
                if (
                    not isinstance(value, (int, float))
                    or isinstance(value, bool)
                    or value <= 0
                ):
                    raise ValueError(
                        f"MCP_PROVIDER_RATE_LIMITS_JSON[{provider!r}][{key!r}] "
                        "must be a positive number"
                    )
                clean[key] = float(value)
        if entry.keys() - {
            "capacity", "refill_per_second",
            "per_project_capacity", "per_project_refill_per_second",
        }:
            raise ValueError(
                f"MCP_PROVIDER_RATE_LIMITS_JSON[{provider!r}]: unknown "
                f"keys {sorted(entry.keys() - {'capacity', 'refill_per_second', 'per_project_capacity', 'per_project_refill_per_second'})!r}"
            )
        config[provider] = clean
    _rate_limit_config_cache = config
    return config


def provider_retry_delay(
    *, attempt: int, retry_after_seconds: float | None = None,
) -> float:
    """Sleep before the next attempt after a transient provider error.

    ``attempt`` is 1-based. A provider-supplied Retry-After wins
    (capped at ``MAX_RETRY_AFTER_SECONDS``); otherwise exponential
    backoff from ``BACKOFF_BASE_SECONDS``, capped at
    ``BACKOFF_CAP_SECONDS``.
    """
    if retry_after_seconds is not None:
        return min(max(float(retry_after_seconds), 0.0), MAX_RETRY_AFTER_SECONDS)
    return min(BACKOFF_BASE_SECONDS * (2 ** max(attempt - 1, 0)), BACKOFF_CAP_SECONDS)


class RedisTokenBucket:
    """Token bucket on a shared Redis (one HASH per bucket).

    State per bucket: ``tokens`` (float) + ``updated_at`` (epoch
    seconds, float). Refill is lazy: on every attempt the stored
    tokens are topped up by ``(now - updated_at) * refill`` up to
    ``capacity``. Consumption is one optimistic transaction over
    every bucket the call needs (provider bucket, then the
    per-project bucket when configured): either all buckets lose
    their token or none does.
    """

    def __init__(self, *, key_prefix: str = "gde:provider:bucket") -> None:
        self.key_prefix = key_prefix

    def _bucket_key(self, provider: str, project_id) -> str:
        key = f"{self.key_prefix}:{provider}"
        if project_id is not None:
            key += f":project:{project_id}"
        return key

    def try_acquire(
        self, client, *, provider: str, project_id=None,
        capacity: float, refill_per_second: float,
        per_project_capacity: float | None = None,
        per_project_refill_per_second: float | None = None,
        tokens: float = 1.0,
    ) -> tuple[bool, float | None]:
        """One non-blocking acquire attempt.

        Returns ``(acquired, wait_seconds)``: ``wait_seconds`` is how
        long until a token refills (``None`` = retry soon, e.g. a lost
        optimistic-transaction race). With no Redis client, or on any
        Redis error, fails OPEN — ``(True, 0.0)`` — and warns once
        per process (the Postgres budget is the fail-closed backstop).
        """
        if client is None:
            global _warned_no_redis
            if not _warned_no_redis:
                _warned_no_redis = True
                logger.warning(
                    "provider rate limiting disabled: no Redis client "
                    "(REDIS_URL unset or unreachable); provider calls "
                    "are not paced"
                )
            return True, 0.0
        buckets = [(self._bucket_key(provider, None), capacity, refill_per_second)]
        if per_project_capacity is not None:
            buckets.append((
                self._bucket_key(provider, project_id),
                per_project_capacity, per_project_refill_per_second,
            ))
        import redis as redis_lib

        for _ in range(BUCKET_MAX_ATTEMPTS):
            now = time.time()
            try:
                with client.pipeline() as pipe:
                    pipe.watch(*[key for key, _, _ in buckets])
                    states = []
                    for key, cap, refill in buckets:
                        raw = pipe.hgetall(key)
                        stored = float(raw.get("tokens", cap))
                        updated = float(raw.get("updated_at", now))
                        available = min(cap, stored + max(now - updated, 0.0) * refill)
                        states.append((key, cap, available))
                    deficient = [
                        (cap, available, refill)
                        for (key, cap, available), (_, _, refill)
                        in zip(states, buckets)
                        if available < tokens
                    ]
                    if deficient:
                        # A bucket with no refill never recovers:
                        # report "retry soon" (None) and let the
                        # caller wait out its own deadline instead of
                        # dividing by zero.
                        waits = [
                            (tokens - available) / refill
                            for _, available, refill in deficient
                            if refill > 0
                        ]
                        return False, (max(waits) if waits else None)
                    pipe.multi()
                    for key, cap, available in states:
                        pipe.hset(key, mapping={
                            "tokens": available - tokens,
                            "updated_at": now,
                        })
                    pipe.execute()
                    return True, 0.0
            except redis_lib.exceptions.WatchError:
                continue
            except Exception:
                logger.warning(
                    "provider rate limiting fail-open: Redis error "
                    "while acquiring a token for provider %s",
                    provider, exc_info=True,
                )
                return True, 0.0
        return False, 0.05


def acquire_provider_slot(
    *, provider_name: str, project_id, client=None,
    max_wait_seconds: float | None = None,
    sleep=time.sleep,
) -> bool:
    """Wait for a provider-bucket token, bounded.

    Returns ``True`` when a token was acquired (or the provider is
    unthrottled / Redis is unavailable — fail-open, see the module
    docstring). Returns ``False`` when ``max_wait_seconds`` elapsed
    without a token; the caller turns that into a transient
    ``provider_rate_limited`` error so the job retries with backoff.
    ``sleep`` is injectable for tests.
    """
    config = get_rate_limit_config().get(provider_name)
    if not config:
        return True
    if max_wait_seconds is None:
        max_wait_seconds = settings.provider_rate_limit_max_wait_seconds
    if max_wait_seconds <= 0:
        bucket = RedisTokenBucket()
        acquired, _ = bucket.try_acquire(
            client, provider=provider_name, project_id=project_id,
            capacity=config["capacity"],
            refill_per_second=config["refill_per_second"],
            per_project_capacity=config.get("per_project_capacity"),
            per_project_refill_per_second=config.get(
                "per_project_refill_per_second"),
        )
        return acquired
    bucket = RedisTokenBucket()
    deadline = time.monotonic() + max_wait_seconds
    while True:
        acquired, wait = bucket.try_acquire(
            client, provider=provider_name, project_id=project_id,
            capacity=config["capacity"],
            refill_per_second=config["refill_per_second"],
            per_project_capacity=config.get("per_project_capacity"),
            per_project_refill_per_second=config.get(
                "per_project_refill_per_second"),
        )
        if acquired:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        delay = min(wait if wait is not None else 0.1, remaining)
        sleep(max(delay, 0.0))
