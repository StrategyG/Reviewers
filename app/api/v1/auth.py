"""Auth routes — register / login / me (Fase 1).

Rate limits (m7, PR #1; see app/core/rate_limit.py): login locks
an IP+account out for 15 minutes after 5 consecutive failures
(429 during lockout); register is capped at 20/hour per IP.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.api.v1.deps import get_current_user
from app.core.rate_limit import limiter
from app.domain.errors import UnauthorizedError
from app.infra.db.session import get_db
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse, UserResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


@router.post("/register", response_model=UserResponse, status_code=201)
def register(request: Request, payload: RegisterRequest, db: Session = Depends(get_db)):
    if not limiter.check_register(ip=_client_ip(request)):
        raise HTTPException(
            status_code=429,
            detail="too many registrations from this address; try again later",
        )
    return auth_service.register(db, payload)


@router.post("/login", response_model=TokenResponse)
def login(request: Request, payload: LoginRequest, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    if limiter.login_locked(ip=ip, email=payload.email):
        raise HTTPException(
            status_code=429,
            detail="account temporarily locked after too many failed logins; try again later",
        )
    try:
        token = auth_service.login(db, email=payload.email, password=payload.password)
    except UnauthorizedError:
        limiter.record_login_failure(ip=ip, email=payload.email)
        raise
    limiter.record_login_success(ip=ip, email=payload.email)
    return TokenResponse(access_token=token)


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)):
    return user
