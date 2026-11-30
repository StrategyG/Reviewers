"""Agent tokens (P6; MCP_ROADMAP P6).

Scoped MCP credentials for the streamable-HTTP transport: one token
per agent, least-privilege tool scopes, rotation and revocation.
The stdio transport never uses tokens (single configured user,
local only).

Rules enforced here (not in routes):
- The secret is ``gde_`` + 32 url-safe random bytes. Only its
  SHA-256 hash is stored; the secret itself is shown exactly once,
  at creation / rotation, and is never persisted, logged, or
  returned again.
- Scopes are ``read`` / ``write`` (``write`` implies ``read`` — both
  are stored when write is granted). A token's scopes gate MCP
  tools in ``app/mcp/server.py`` (``WRITE_TOOLS``); project roles
  still gate every action exactly like the REST API — a scope is an
  additional gate, never a replacement for membership.
- A token belongs to exactly one user and every management call
  operates on the actor's own tokens only (no ``user_id`` parameter
  anywhere): one user can never list, revoke, or rotate another
  user's token.
- Revocation is final (no un-revoke); rotation revokes the old token
  and creates a new one with the same name / scopes / expiry.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import AuditEventType
from app.domain.errors import ConflictError, NotFoundError, ValidationError
from app.models.agent_token import AgentToken
from app.models.user import User
from app.services import audit_service

TOKEN_PREFIX = "gde_"
VALID_SCOPES = frozenset({"read", "write"})


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def _normalize_scopes(scopes) -> list[str]:
    """Validate a scope list; ``write`` implies ``read`` (both stored)."""
    if scopes is None or not isinstance(scopes, (list, tuple, set, frozenset)):
        raise ValidationError("scopes must be a non-empty list, e.g. [\"read\"]")
    normalized = {str(s).strip().lower() for s in scopes}
    if not normalized:
        raise ValidationError("scopes must be a non-empty list, e.g. [\"read\"]")
    unknown = normalized - VALID_SCOPES
    if unknown:
        raise ValidationError(
            f"unknown token scope(s): {', '.join(sorted(unknown))} "
            f"(allowed: {', '.join(sorted(VALID_SCOPES))})"
        )
    if "write" in normalized:
        normalized.add("read")
    return sorted(normalized)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def create_token(
    db: Session, *, user: User, name: str,
    scopes, expires_in_days: int | None = None,
) -> tuple[AgentToken, str]:
    """Create one token for ``user``. Returns (token, secret) — the
    secret is shown exactly once, here; store it or lose it."""
    name = (name or "").strip()
    if not name:
        raise ValidationError("token name must not be empty")
    if len(name) > 255:
        raise ValidationError("token name is too long (max 255 characters)")
    normalized_scopes = _normalize_scopes(scopes)
    expires_at = None
    if expires_in_days is not None:
        if not isinstance(expires_in_days, int) or isinstance(expires_in_days, bool) \
                or expires_in_days < 1:
            raise ValidationError("'expires_in_days' must be an integer >= 1")
        expires_at = _utcnow() + timedelta(days=expires_in_days)
    secret = TOKEN_PREFIX + secrets.token_urlsafe(32)
    row = AgentToken(
        user_id=user.id, name=name, scopes=normalized_scopes,
        token_hash=_hash_secret(secret), token_prefix=secret[:12],
        expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    audit_service.record_event(
        db, event_type=AuditEventType.AGENT_TOKEN_CREATED, user_id=user.id,
        entity_type="agent_token", entity_id=row.id,
        detail={"name": name, "scopes": normalized_scopes,
                "token_prefix": row.token_prefix,
                "expires_at": expires_at.isoformat() if expires_at else None},
    )
    return row, secret


def list_tokens(db: Session, *, user: User) -> list[AgentToken]:
    """The actor's own tokens, newest first (metadata only — the
    secret and its hash are never returned)."""
    return list(db.execute(
        select(AgentToken).where(AgentToken.user_id == user.id)
        .order_by(AgentToken.created_at.desc())
    ).scalars().all())


def get_token(db: Session, *, user: User, token_id: uuid.UUID) -> AgentToken:
    """The actor's own token by id, or 404 (another user's token is
    indistinguishable from a missing one)."""
    row = db.get(AgentToken, token_id)
    if row is None or row.user_id != user.id:
        raise NotFoundError("agent token not found")
    return row


def revoke_token(db: Session, *, user: User, token_id: uuid.UUID) -> AgentToken:
    """Revoke the actor's own token. Final: a revoked token never
    authenticates again, and cannot be un-revoked (rotate instead)."""
    row = get_token(db, user=user, token_id=token_id)
    if row.revoked_at is not None:
        raise ConflictError(f"agent token '{row.name}' is already revoked")
    row.revoked_at = _utcnow()
    db.flush()
    audit_service.record_event(
        db, event_type=AuditEventType.AGENT_TOKEN_REVOKED, user_id=user.id,
        entity_type="agent_token", entity_id=row.id,
        detail={"name": row.name, "token_prefix": row.token_prefix},
    )
    return row


def rotate_token(db: Session, *, user: User, token_id: uuid.UUID) -> tuple[AgentToken, str]:
    """Rotate the actor's own token: revoke the old one and create a
    new one with the same name / scopes / expiry. Returns
    (new_token, new_secret) — the new secret is shown exactly once."""
    old = get_token(db, user=user, token_id=token_id)
    if old.revoked_at is not None:
        raise ConflictError(
            f"agent token '{old.name}' is already revoked; create a new token instead"
        )
    old.revoked_at = _utcnow()
    db.flush()
    secret = TOKEN_PREFIX + secrets.token_urlsafe(32)
    new = AgentToken(
        user_id=user.id, name=old.name, scopes=list(old.scopes or []),
        token_hash=_hash_secret(secret), token_prefix=secret[:12],
        expires_at=old.expires_at,
    )
    db.add(new)
    db.flush()
    audit_service.record_event(
        db, event_type=AuditEventType.AGENT_TOKEN_ROTATED, user_id=user.id,
        entity_type="agent_token", entity_id=old.id,
        detail={"name": old.name, "token_prefix": old.token_prefix,
                "new_token_id": str(new.id), "new_token_prefix": new.token_prefix},
    )
    audit_service.record_event(
        db, event_type=AuditEventType.AGENT_TOKEN_CREATED, user_id=user.id,
        entity_type="agent_token", entity_id=new.id,
        detail={"name": new.name, "scopes": list(new.scopes or []),
                "token_prefix": new.token_prefix,
                "expires_at": new.expires_at.isoformat() if new.expires_at else None,
                "rotated_from_token_id": str(old.id)},
    )
    return new, secret


def authenticate_token(db: Session, *, secret: str) -> AgentToken | None:
    """Authenticate a bearer secret: returns the token row, or None
    when unknown, revoked, expired, or its owner no longer exists.
    Never raises for a bad secret — the caller maps None to 401."""
    if not secret or not isinstance(secret, str) or not secret.startswith(TOKEN_PREFIX):
        return None
    row = db.execute(
        select(AgentToken).where(AgentToken.token_hash == _hash_secret(secret))
    ).scalar_one_or_none()
    if row is None:
        return None
    if row.revoked_at is not None:
        return None
    if row.expires_at is not None and row.expires_at <= _utcnow():
        return None
    if db.get(User, row.user_id) is None:
        return None
    return row


def touch_token(db: Session, *, token: AgentToken) -> None:
    """Record a successful authentication (best-effort: the caller
    commits in its own short transaction and never lets a failure
    here break the request)."""
    token.last_used_at = _utcnow()
    db.flush()
