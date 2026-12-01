"""R1.6: Worker watchdog detecting abandoned RUNNING jobs and promoting due retries."""
from __future__ import annotations

import logging
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.services import job_queue, redelivery

logger = logging.getLogger("app.services.watchdog")


@dataclass(frozen=True)
class WatchdogSweepReport:
    swept_at: str
    stale_threshold_minutes: int
    apply: bool
    reconciled_count: int
    retried_job_ids: tuple[str, ...]
    dead_lettered_job_ids: tuple[str, ...]
    promoted_retries: int
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["retried_job_ids"] = list(self.retried_job_ids)
        data["dead_lettered_job_ids"] = list(self.dead_lettered_job_ids)
        return data


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_watchdog_sweep(
    *,
    older_than_minutes: int | None = None,
    apply: bool = True,
    client: Any = None,
) -> WatchdogSweepReport:
    """Run one watchdog sweep: reconcile abandoned RUNNING jobs and promote due retries."""
    threshold = (
        int(older_than_minutes)
        if older_than_minutes is not None
        else int(settings.worker_stale_running_minutes)
    )
    try:
        actions = redelivery.reconcile_stale_running(
            older_than_minutes=threshold,
            apply=apply,
            client=client,
        )
        retried: list[str] = []
        dead_lettered: list[str] = []
        for item in actions:
            jid = str(item.get("job_id") or "")
            outcome = str(item.get("action") or item.get("outcome") or "")
            if outcome in ("retry", "would_retry"):
                retried.append(jid)
            elif outcome in ("dead_letter", "would_dead_letter"):
                dead_lettered.append(jid)

        promoted = 0
        if apply:
            r = client if client is not None else job_queue.get_redis_client()
            if r is not None:
                promoted = int(job_queue.promote_due_retries(
                    r, resolve_priority=redelivery.resolve_job_priority))

        return WatchdogSweepReport(
            swept_at=_now_iso(),
            stale_threshold_minutes=threshold,
            apply=apply,
            reconciled_count=len(actions),
            retried_job_ids=tuple(retried),
            dead_lettered_job_ids=tuple(dead_lettered),
            promoted_retries=promoted,
            error=None,
        )
    except Exception as exc:
        logger.warning("Watchdog sweep failed: %s", exc)
        return WatchdogSweepReport(
            swept_at=_now_iso(),
            stale_threshold_minutes=threshold,
            apply=apply,
            reconciled_count=0,
            retried_job_ids=(),
            dead_lettered_job_ids=(),
            promoted_retries=0,
            error=str(exc),
        )


class WatchdogLoop:
    """Periodic watchdog runner with graceful shutdown and sweep history."""

    def __init__(
        self,
        *,
        interval_seconds: float = 60.0,
        older_than_minutes: int | None = None,
        client: Any = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be > 0")
        self.interval_seconds = float(interval_seconds)
        self.older_than_minutes = older_than_minutes
        self.client = client
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._sweeps: list[WatchdogSweepReport] = []

    def run_once(self) -> WatchdogSweepReport:
        report = run_watchdog_sweep(
            older_than_minutes=self.older_than_minutes,
            apply=True,
            client=self.client,
        )
        with self._lock:
            self._sweeps.append(report)
        return report

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                self.run_once()
                self._stop_event.wait(self.interval_seconds)

        self._thread = threading.Thread(target=_loop, name="gde-watchdog", daemon=True)
        self._thread.start()

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def history(self) -> list[WatchdogSweepReport]:
        with self._lock:
            return list(self._sweeps)
