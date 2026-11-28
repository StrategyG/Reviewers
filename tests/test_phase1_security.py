"""Unit tests for core security helpers (Fase 1): password hashing and
JWT round-trip / expiry.
"""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.domain.errors import UnauthorizedError


def test_password_hash_and_verify():
    hashed = hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert verify_password("correct horse battery staple", hashed) is True
    assert verify_password("wrong password", hashed) is False


def test_password_over_72_bytes_rejected():
    with pytest.raises(ValueError):
        hash_password("x" * 73)


def test_jwt_round_trip_and_tamper_rejected():
    token = create_access_token(user_id="00000000-0000-0000-0000-000000000001", email="a@example.com")
    payload = decode_access_token(token)
    assert payload["sub"] == "00000000-0000-0000-0000-000000000001"
    assert payload["email"] == "a@example.com"
    with pytest.raises(UnauthorizedError):
        decode_access_token(token + "tampered")


def test_expired_jwt_rejected():
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {"sub": "00000000-0000-0000-0000-000000000001", "iat": now - timedelta(hours=2),
         "exp": now - timedelta(hours=1)},
        settings.jwt_key, algorithm=settings.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(expired)
