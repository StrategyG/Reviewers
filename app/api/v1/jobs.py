"""Generation job routes (Fase 3, spec sections 7, 13, 14).

Jobs are pollable: GET /jobs/{id} returns the full checkpoint state
(per-document items, attempts, context log, error). Pause/resume/
cancel act on the persisted job row; a batch run checks the row
between documents, so a paused batch resumes without repeating
completed documents.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    JobAccess,
    ProjectAccess,
    require_job_read,
    require_job_write,
    require_project_read,
)
from app.infra.db.session import get_db
from app.schemas.document import GenerationJobResponse
from app.services import generation_service

router = APIRouter(tags=["jobs"])


def _response(job) -> GenerationJobResponse:
    return GenerationJobResponse.model_validate(job)


@router.get("/jobs/{job_id}", response_model=GenerationJobResponse)
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db),
            access: JobAccess = Depends(require_job_read)):
    return _response(access.job)


@router.get("/projects/{project_id}/jobs", response_model=list[GenerationJobResponse])
def list_jobs(project_id: uuid.UUID, db: Session = Depends(get_db),
              access: ProjectAccess = Depends(require_project_read)):
    return [_response(j) for j in generation_service.list_jobs(db, project_id=project_id)]


@router.post("/jobs/{job_id}/pause", response_model=GenerationJobResponse)
def pause_job(job_id: uuid.UUID, db: Session = Depends(get_db),
              access: JobAccess = Depends(require_job_write)):
    return _response(generation_service.pause_job(db, job=access.job, actor=access.user))


@router.post("/jobs/{job_id}/resume", response_model=GenerationJobResponse)
def resume_job(job_id: uuid.UUID, db: Session = Depends(get_db),
               access: JobAccess = Depends(require_job_write)):
    return _response(generation_service.resume_job(db, job=access.job, actor=access.user))


@router.post("/jobs/{job_id}/cancel", response_model=GenerationJobResponse)
def cancel_job(job_id: uuid.UUID, db: Session = Depends(get_db),
               access: JobAccess = Depends(require_job_write)):
    return _response(generation_service.cancel_job(db, job=access.job, actor=access.user))
