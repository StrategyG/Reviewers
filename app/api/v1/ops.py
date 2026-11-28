"""Operations / monitoring endpoint (Fase 5, spec section 14).

GET /api/v1/ops/status — minimal health + load snapshot for an
operator: database connectivity, job counts by status (queue depth
= QUEUED + RUNNING + RETRY_QUEUED + PAUSED), project/document/export
counts, local storage usage, and the application version. Also
reports the batch worker mode (``queue_mode``: ``redis`` when a
Redis queue is reachable, ``in-process`` otherwise) and the Redis
list depth (``redis_queue_depth``, None without Redis).

No document content, source text, or secrets are ever included in
this response or logged by it.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_current_user
from app.core.config import settings
from app.infra.db.session import check_db_connection, get_db
from app.models.document import Document
from app.models.export import ExportPackage
from app.models.job import GenerationJob
from app.models.project import Project
from app.schemas.export import OpsStatusResponse
from app.services import job_queue

router = APIRouter(tags=["ops"])

_QUEUE_STATUSES = ("QUEUED", "RUNNING", "RETRY_QUEUED", "PAUSED")


def _storage_usage() -> dict:
    root = Path(settings.storage_dir)
    total_bytes = 0
    total_files = 0
    if root.exists():
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                try:
                    total_bytes += (Path(dirpath) / name).stat().st_size
                    total_files += 1
                except OSError:
                    continue
    return {
        "root": str(root),
        "bytes_used": total_bytes,
        "files": total_files,
    }


@router.get("/ops/status", response_model=OpsStatusResponse)
def ops_status(db: Session = Depends(get_db), _user=Depends(get_current_user)):
    job_counts = {
        row[0]: row[1]
        for row in db.execute(
            select(GenerationJob.status, func.count())
            .group_by(GenerationJob.status)
        ).all()
    }
    jobs = {status.value: int(job_counts.get(status, 0))
            for status in GenerationJob.__table__.c.status.type.enum_class}
    queue_depth = sum(jobs.get(s, 0) for s in _QUEUE_STATUSES)
    redis_depth = job_queue.queue_depth()
    return OpsStatusResponse(
        app_version=settings.app_version,
        database="ok" if check_db_connection() else "error",
        projects=int(db.execute(select(func.count()).select_from(Project)).scalar() or 0),
        documents=int(db.execute(select(func.count()).select_from(Document)).scalar() or 0),
        exports=int(db.execute(select(func.count()).select_from(ExportPackage)).scalar() or 0),
        jobs=jobs,
        queue_depth=queue_depth,
        queue_mode="redis" if redis_depth is not None else "in-process",
        redis_queue_depth=redis_depth,
        storage=_storage_usage(),
    )
