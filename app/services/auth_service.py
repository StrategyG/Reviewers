"""AuthService — registration, login, seed admin (Fase 1).

Registration creates the user plus one personal workspace. Login
verifies the bcrypt hash and returns a JWT; it never reveals whether
the email or the password was wrong. Source content can never affect
authentication: credentials are checked only here, against the users
table, and no source text is ever consulted by this service.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_password, verify_password
from app.domain.enums import AuditEventType
from app.domain.errors import ConflictError, UnauthorizedError, ValidationError
from app.models.user import User
from app.models.workspace import Workspace
from app.schemas.auth import RegisterRequest
from app.services import audit_service


def register(db: Session, payload: RegisterRequest) -> User:
    email = payload.email.strip().lower()
    existing = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(f"email {email} is already registered")
    try:
        password_hash = hash_password(payload.password)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    user = User(email=email, password_hash=password_hash, display_name=payload.display_name)
    db.add(user)
    db.flush()  # assign user.id before creating the workspace
    workspace = Workspace(name=f"{email} workspace", owner_id=user.id)
    db.add(workspace)
    db.flush()
    audit_service.record_event(
        db, event_type=AuditEventType.USER_REGISTERED, user_id=user.id,
        entity_type="user", entity_id=user.id, detail={"email": email},
    )
    db.commit()
    db.refresh(user)
    return user


def login(db: Session, *, email: str, password: str) -> str:
    """Return a JWT access token. Raises UnauthorizedError on any failure."""
    user = db.execute(
        select(User).where(User.email == email.strip().lower())
    ).scalar_one_or_none()
    if user is None or not verify_password(password, user.password_hash):
        raise UnauthorizedError("invalid email or password")
    audit_service.record_event(
        db, event_type=AuditEventType.USER_LOGIN, user_id=user.id,
        entity_type="user", entity_id=user.id, detail={},
    )
    db.commit()
    return create_access_token(user_id=str(user.id), email=user.email)


def get_or_create_user(
    db: Session, *, email: str, password: str, display_name: str | None = None
) -> tuple[User, bool]:
    """Idempotent seed helper: returns (user, created?)."""
    email = email.strip().lower()
    existing = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
    if existing is not None:
        return existing, False
    user = register(
        db, RegisterRequest(email=email, password=password, display_name=display_name)
    )
    return user, True


def get_personal_workspace(db: Session, *, user_id: uuid.UUID) -> Workspace | None:
    return db.execute(
        select(Workspace).where(Workspace.owner_id == user_id).order_by(Workspace.created_at)
    ).scalars().first()
