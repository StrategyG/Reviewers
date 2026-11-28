"""Workspaces routes (Fase 1 — minimal: list own workspaces)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_current_user
from app.infra.db.session import get_db
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.project import WorkspaceResponse

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = db.execute(
        select(Workspace).where(Workspace.owner_id == user.id).order_by(Workspace.created_at)
    ).scalars().all()
    return list(rows)
