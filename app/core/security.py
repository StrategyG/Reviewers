"""Authentication and authorization helpers (Fase 1).

Decision (recorded in IMPLEMENTATION_PLAN.md as D9): JWT Bearer access
tokens signed with PyJWT (HS256), passwords hashed with bcrypt 4.x
directly (no passlib — passlib's bcrypt backend is unmaintained and
raises spurious errors with bcrypt >= 4.1). bcrypt truncates passwords
at 72 bytes by design; passwords longer than 72 bytes are rejected
up-front instead of silently truncated.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.core.config import settings
from app.domain.errors import UnauthorizedError

MAX_PASSWORD_BYTES = 72


def hash_password(password: str) -> str:
    """Hash a plaintext password with bcrypt. Raises ValueError on bad input."""
    raw = password.encode("utf-8")
    if len(raw) == 0:
        raise ValueError("password must not be empty")
    if len(raw) > MAX_PASSWORD_BYTES:
        raise ValueError("password must be at most 72 bytes")
    return bcrypt.hashpw(raw, bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Return True when the password matches the stored bcrypt hash."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(*, user_id: str, email: str) -> str:
    """Create a signed JWT access token for a user."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    """Decode and validate a JWT access token. Raises UnauthorizedError."""
    try:
        payload = jwt.decode(
            token, settings.jwt_key, algorithms=[settings.jwt_algorithm]
        )
    except jwt.ExpiredSignatureError:
        raise UnauthorizedError("access token has expired") from None
    except jwt.InvalidTokenError:
        raise UnauthorizedError("invalid access token") from None
    if not payload.get("sub"):
        raise UnauthorizedError("invalid access token")
    return payload
