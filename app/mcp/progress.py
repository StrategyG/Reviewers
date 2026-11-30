"""M8: Progress reporting (per document / per section) and mid-batch cancellation.

Hard invariants:
- Cancelling a running generation marks the job CANCELLED and persists the
  cancellation flag in shared Redis (when configured) so workers stop promptly.
- Finished revisions remain DRAFT and are never auto-released.
- Unfinished documents from a cancelled job are excluded from exports.
"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from app.services import job_queue

_TEST_CLIENT: Any = None


@dataclass(frozen=True)
class ProgressSnapshot:
    job_id: str
    status: str
    total_units: int
    completed_units: int
    percent: float
    current_document_id: str | None
    current_section: str | None
    completed_document_ids: tuple[str, ...]
    completed_revision_ids: tuple[str, ...]
    unfinished_document_ids: tuple[str, ...]
    cancelled: bool
    cancelled_by: str | None
    cancel_reason: str | None
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["completed_document_ids"] = list(self.completed_document_ids)
        data["completed_revision_ids"] = list(self.completed_revision_ids)
        data["unfinished_document_ids"] = list(self.unfinished_document_ids)
        return data


def set_test_client(client: Any) -> None:
    global _TEST_CLIENT
    _TEST_CLIENT = client


def clear_test_client() -> None:
    global _TEST_CLIENT
    _TEST_CLIENT = None


def _get_redis() -> Any | None:
    if _TEST_CLIENT is not None:
        return _TEST_CLIENT
    return job_queue.get_redis_client()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobProgressTracker:
    """Tracks per-document/section progress and fail-closed cancellation state."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, ProgressSnapshot] = {}

    def reset(self) -> None:
        with self._lock:
            self._jobs.clear()

    def _persist(self, snap: ProgressSnapshot) -> None:
        client = _get_redis()
        if client is not None:
            client.set(f"gde:mcp:progress:{snap.job_id}", json.dumps(snap.to_dict()), ex=86400)
            if snap.cancelled:
                client.set(f"gde:mcp:cancel:{snap.job_id}", snap.cancel_reason or "cancelled", ex=86400)

    def _load(self, job_id: str) -> ProgressSnapshot | None:
        jid = str(job_id)
        with self._lock:
            snap = self._jobs.get(jid)
        if snap is not None:
            return snap
        client = _get_redis()
        if client is None:
            return None
        raw = client.get(f"gde:mcp:progress:{jid}")
        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
        snap = ProgressSnapshot(
            job_id=data["job_id"],
            status=data["status"],
            total_units=int(data["total_units"]),
            completed_units=int(data["completed_units"]),
            percent=float(data["percent"]),
            current_document_id=data.get("current_document_id"),
            current_section=data.get("current_section"),
            completed_document_ids=tuple(data.get("completed_document_ids") or ()),
            completed_revision_ids=tuple(data.get("completed_revision_ids") or ()),
            unfinished_document_ids=tuple(data.get("unfinished_document_ids") or ()),
            cancelled=bool(data.get("cancelled")),
            cancelled_by=data.get("cancelled_by"),
            cancel_reason=data.get("cancel_reason"),
            updated_at=data["updated_at"],
        )
        with self._lock:
            self._jobs[jid] = snap
        return snap

    def start_job(
        self,
        job_id: str,
        *,
        document_ids: Iterable[str],
        total_units: int | None = None,
    ) -> ProgressSnapshot:
        docs = tuple(str(d) for d in document_ids)
        total = max(1, int(total_units)) if total_units is not None else max(1, len(docs))
        snap = ProgressSnapshot(
            job_id=str(job_id),
            status="RUNNING",
            total_units=total,
            completed_units=0,
            percent=0.0,
            current_document_id=docs[0] if docs else None,
            current_section=None,
            completed_document_ids=(),
            completed_revision_ids=(),
            unfinished_document_ids=docs,
            cancelled=False,
            cancelled_by=None,
            cancel_reason=None,
            updated_at=_now_iso(),
        )
        with self._lock:
            self._jobs[snap.job_id] = snap
        self._persist(snap)
        return snap

    def report_progress(
        self,
        job_id: str,
        *,
        completed_units: int,
        current_document_id: str | None = None,
        current_section: str | None = None,
        finished_document_id: str | None = None,
        finished_revision_id: str | None = None,
    ) -> ProgressSnapshot:
        existing = self._load(job_id)
        if existing is None:
            raise KeyError(f"unknown job_id: {job_id}")
        # Late progress updates never overwrite CANCELLED status.
        if existing.cancelled or existing.status == "CANCELLED":
            return existing

        comp_docs = list(existing.completed_document_ids)
        unfinished = list(existing.unfinished_document_ids)
        if finished_document_id is not None:
            fd = str(finished_document_id)
            if fd not in comp_docs:
                comp_docs.append(fd)
            if fd in unfinished:
                unfinished.remove(fd)

        comp_revs = list(existing.completed_revision_ids)
        if finished_revision_id is not None:
            fr = str(finished_revision_id)
            if fr not in comp_revs:
                comp_revs.append(fr)

        done = min(existing.total_units, max(0, int(completed_units)))
        pct = round((done / existing.total_units) * 100.0, 2)
        next_status = "SUCCEEDED" if done >= existing.total_units and not unfinished else "RUNNING"

        snap = ProgressSnapshot(
            job_id=existing.job_id,
            status=next_status,
            total_units=existing.total_units,
            completed_units=done,
            percent=pct,
            current_document_id=current_document_id,
            current_section=current_section,
            completed_document_ids=tuple(comp_docs),
            completed_revision_ids=tuple(comp_revs),
            unfinished_document_ids=tuple(unfinished),
            cancelled=False,
            cancelled_by=None,
            cancel_reason=None,
            updated_at=_now_iso(),
        )
        with self._lock:
            self._jobs[snap.job_id] = snap
        self._persist(snap)
        return snap

    def request_cancel(
        self,
        job_id: str,
        *,
        actor_id: str,
        reason: str = "cancelled by operator",
    ) -> ProgressSnapshot:
        existing = self._load(job_id)
        if existing is None:
            raise KeyError(f"unknown job_id: {job_id}")

        snap = ProgressSnapshot(
            job_id=existing.job_id,
            status="CANCELLED",
            total_units=existing.total_units,
            completed_units=existing.completed_units,
            percent=existing.percent,
            current_document_id=None,
            current_section=None,
            completed_document_ids=existing.completed_document_ids,
            completed_revision_ids=existing.completed_revision_ids,
            unfinished_document_ids=existing.unfinished_document_ids,
            cancelled=True,
            cancelled_by=str(actor_id),
            cancel_reason=reason,
            updated_at=_now_iso(),
        )
        with self._lock:
            self._jobs[snap.job_id] = snap
        self._persist(snap)
        return snap

    def is_cancelled(self, job_id: str) -> bool:
        client = _get_redis()
        if client is not None and client.get(f"gde:mcp:cancel:{job_id}") is not None:
            return True
        snap = self._load(job_id)
        return bool(snap and (snap.cancelled or snap.status == "CANCELLED"))

    def get_progress(self, job_id: str) -> ProgressSnapshot | None:
        return self._load(job_id)

    def filter_exportable_documents(
        self,
        job_id: str,
        candidate_document_ids: Iterable[str],
    ) -> list[str]:
        """Exclude unfinished documents from exports when a job was cancelled mid-batch.

        Only a CANCELLED snapshot filters: a RUNNING job's unfinished
        documents are simply not finished yet, not excluded.
        """
        candidates = [str(d) for d in candidate_document_ids]
        snap = self._load(job_id)
        if snap is None or not snap.cancelled or not snap.unfinished_document_ids:
            return candidates
        unfinished_set = set(snap.unfinished_document_ids)
        return [d for d in candidates if d not in unfinished_set]

    def cancelled_unfinished_ids(self) -> dict[str, set[str]]:
        """job_id -> unfinished document ids for every CANCELLED snapshot
        visible to this process (in-process state plus shared Redis).

        Used by the export guard: a document left unfinished by a
        cancelled batch never ships in an export. Never raises — a
        Redis failure returns only the in-process snapshots, so an
        export is never blocked by tracker unavailability (the
        readiness gate still applies).
        """
        out: dict[str, set[str]] = {}
        with self._lock:
            local = list(self._jobs.values())
        for snap in local:
            if snap.cancelled and snap.unfinished_document_ids:
                out.setdefault(snap.job_id, set()).update(snap.unfinished_document_ids)
        client = _get_redis()
        if client is not None:
            try:
                keys = list(client.scan_iter(match="gde:mcp:progress:*"))
            except Exception:
                keys = []
            for key in keys:
                if isinstance(key, bytes):
                    key = key.decode("utf-8")
                job_id = str(key).removeprefix("gde:mcp:progress:")
                if not job_id or job_id in out:
                    continue
                try:
                    snap = self._load(job_id)
                except Exception:
                    continue
                if snap is not None and snap.cancelled and snap.unfinished_document_ids:
                    out.setdefault(snap.job_id, set()).update(snap.unfinished_document_ids)
        return out

    def mark_failed(self, job_id: str) -> ProgressSnapshot:
        """Mark a tracked job FAILED (keeps its counts and percent).

        The worker calls this when a batch ends FAILED so
        ``get_progress`` stays truthful instead of reporting RUNNING
        forever. Raises KeyError for an untracked job.
        """
        existing = self._load(job_id)
        if existing is None:
            raise KeyError(f"unknown job_id: {job_id}")
        if existing.cancelled or existing.status == "CANCELLED":
            return existing
        snap = ProgressSnapshot(
            job_id=existing.job_id,
            status="FAILED",
            total_units=existing.total_units,
            completed_units=existing.completed_units,
            percent=existing.percent,
            current_document_id=None,
            current_section=None,
            completed_document_ids=existing.completed_document_ids,
            completed_revision_ids=existing.completed_revision_ids,
            unfinished_document_ids=existing.unfinished_document_ids,
            cancelled=False,
            cancelled_by=None,
            cancel_reason=None,
            updated_at=_now_iso(),
        )
        with self._lock:
            self._jobs[snap.job_id] = snap
        self._persist(snap)
        return snap


progress_tracker = JobProgressTracker()
