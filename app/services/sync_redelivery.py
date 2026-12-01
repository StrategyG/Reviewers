"""R1.4: Sync-path (in-process fallback) redelivery with retry/backoff/dead-letter semantics.

Matches the Redis worker redelivery contract (max 3 deliveries, 5/15/45s backoff,
explicit dead-letter outcome after exhaustion, never silently dropping failures).
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Sequence

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_SECONDS: tuple[float, ...] = (5.0, 15.0, 45.0)


@dataclass(frozen=True)
class SyncAttemptRecord:
    attempt: int
    succeeded: bool
    error: str | None = None
    delay_before_next_seconds: float = 0.0


@dataclass(frozen=True)
class SyncRedeliveryResult:
    job_id: str
    status: str
    attempts: int
    max_attempts: int
    dead_lettered: bool
    result: Any = None
    last_error: str | None = None
    history: tuple[SyncAttemptRecord, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["history"] = [asdict(h) for h in self.history]
        return data


def execute_sync_with_redelivery(
    fn: Callable[[], Any],
    *,
    job_id: str,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_seconds: Sequence[float] = DEFAULT_BACKOFF_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, float, Exception], None] | None = None,
    on_dead_letter: Callable[[str, int, Exception], None] | None = None,
) -> SyncRedeliveryResult:
    """Execute an in-process job with the same retry/backoff/dead-letter rules as Redis."""
    if max_attempts < 1:
        raise ValueError("max_attempts must be >= 1")
    schedule = tuple(float(s) for s in backoff_seconds) or DEFAULT_BACKOFF_SECONDS
    history: list[SyncAttemptRecord] = []
    last_exc: Exception | None = None

    for attempt in range(1, max_attempts + 1):
        try:
            value = fn()
            history.append(SyncAttemptRecord(attempt=attempt, succeeded=True))
            return SyncRedeliveryResult(
                job_id=str(job_id),
                status="SUCCEEDED",
                attempts=attempt,
                max_attempts=max_attempts,
                dead_lettered=False,
                result=value,
                last_error=None,
                history=tuple(history),
            )
        except Exception as exc:
            last_exc = exc
            if attempt < max_attempts:
                delay = schedule[min(attempt - 1, len(schedule) - 1)]
                history.append(
                    SyncAttemptRecord(
                        attempt=attempt,
                        succeeded=False,
                        error=str(exc),
                        delay_before_next_seconds=delay,
                    )
                )
                if callable(on_retry):
                    on_retry(attempt, delay, exc)
                if delay > 0:
                    sleep_fn(delay)
            else:
                history.append(
                    SyncAttemptRecord(
                        attempt=attempt,
                        succeeded=False,
                        error=str(exc),
                        delay_before_next_seconds=0.0,
                    )
                )

    assert last_exc is not None
    if callable(on_dead_letter):
        on_dead_letter(str(job_id), max_attempts, last_exc)

    return SyncRedeliveryResult(
        job_id=str(job_id),
        status="DEAD_LETTERED",
        attempts=max_attempts,
        max_attempts=max_attempts,
        dead_lettered=True,
        result=None,
        last_error=str(last_exc),
        history=tuple(history),
    )
