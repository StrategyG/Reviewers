"""P6: Scoped MCP agent credentials (least-privilege scopes, rotation, revocation)."""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any, Iterable

import jwt

from app.core.config import settings
from app.domain.errors import ForbiddenError, UnauthorizedError
from app.services import job_queue

DEFAULT_AGENT_TOKEN_TTL_MINUTES = 24 * 60
_TEST_CLIENT: Any = None


class AgentScope(str, Enum):
    READ = "mcp:read"
    WRITE = "mcp:write"
    ADMIN = "mcp:admin"


_SCOPE_RANK: dict[AgentScope, int] = {
    AgentScope.READ: 1,
    AgentScope.WRITE: 2,
    AgentScope.ADMIN: 3,
}

_READ_TOOL_PREFIXES = ("list_", "get_", "check_")


@dataclass(frozen=True)
class AgentTokenClaims:
    jti: str
    user_id: str
    agent_id: str
    scopes: tuple[AgentScope, ...]
    allowed_tools: tuple[str, ...] | None
    issued_at: int
    expires_at: int


@dataclass(frozen=True)
class IssuedAgentToken:
    token: str
    claims: AgentTokenClaims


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


def classify_tool_scope(tool_name: str) -> AgentScope:
    """Classify an MCP tool's minimum required scope (fails closed to WRITE)."""
    name = (tool_name or "").strip().lower()
    if any(name.startswith(prefix) for prefix in _READ_TOOL_PREFIXES):
        return AgentScope.READ
    if name in {"add_project_member", "remove_project_member", "create_waiver", "decide_review"}:
        return AgentScope.ADMIN
    return AgentScope.WRITE


def _normalize_scopes(scopes: Iterable[AgentScope | str]) -> tuple[AgentScope, ...]:
    resolved: list[AgentScope] = []
    for raw in scopes:
        sc = raw if isinstance(raw, AgentScope) else AgentScope(str(raw).strip().lower())
        if sc not in resolved:
            resolved.append(sc)
    if not resolved:
        raise ValueError("at least one AgentScope is required")
    return tuple(resolved)


class AgentCredentialStore:
    """Manages scoped MCP agent tokens, rotation, and Redis-backed revocation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._revoked: dict[str, str] = {}
        self._issued: dict[str, AgentTokenClaims] = {}

    def reset(self) -> None:
        with self._lock:
            self._revoked.clear()
            self._issued.clear()

    def issue_agent_token(
        self,
        *,
        user_id: str,
        agent_id: str,
        scopes: Iterable[AgentScope | str],
        allowed_tools: Iterable[str] | None = None,
        expires_minutes: int = DEFAULT_AGENT_TOKEN_TTL_MINUTES,
    ) -> IssuedAgentToken:
        if not str(agent_id).strip():
            raise ValueError("agent_id must not be empty")
        norm_scopes = _normalize_scopes(scopes)
        norm_tools = (
            tuple(sorted({t.strip() for t in allowed_tools if t and t.strip()}))
            if allowed_tools is not None
            else None
        )
        now = datetime.now(timezone.utc)
        exp = now + timedelta(minutes=max(1, int(expires_minutes)))
        jti = str(uuid.uuid4())
        payload: dict[str, Any] = {
            "token_type": "mcp_agent",
            "jti": jti,
            "sub": str(user_id),
            "agent_id": str(agent_id).strip(),
            "scopes": [s.value for s in norm_scopes],
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
        }
        if norm_tools is not None:
            payload["allowed_tools"] = list(norm_tools)

        token = jwt.encode(payload, settings.jwt_key, algorithm=settings.jwt_algorithm)
        claims = AgentTokenClaims(
            jti=jti,
            user_id=str(user_id),
            agent_id=payload["agent_id"],
            scopes=norm_scopes,
            allowed_tools=norm_tools,
            issued_at=payload["iat"],
            expires_at=payload["exp"],
        )
        with self._lock:
            self._issued[jti] = claims
        return IssuedAgentToken(token=token, claims=claims)

    def revoke_token(
        self,
        jti: str,
        *,
        reason: str = "revoked",
        ttl_seconds: int = 7 * 24 * 3600,
    ) -> bool:
        key = str(jti).strip()
        if not key:
            return False
        client = _get_redis()
        if client is not None:
            client.set(f"gde:mcp:revoked:{key}", reason, ex=ttl_seconds)
        with self._lock:
            self._revoked[key] = reason
        return True

    def is_revoked(self, jti: str) -> bool:
        key = str(jti).strip()
        if not key:
            return True
        client = _get_redis()
        if client is not None:
            if client.get(f"gde:mcp:revoked:{key}") is not None:
                return True
        with self._lock:
            return key in self._revoked

    def rotate_agent_token(
        self,
        old_jti: str,
        *,
        user_id: str,
        agent_id: str,
        scopes: Iterable[AgentScope | str] | None = None,
        allowed_tools: Iterable[str] | None = None,
        expires_minutes: int = DEFAULT_AGENT_TOKEN_TTL_MINUTES,
    ) -> IssuedAgentToken:
        """Issue a fresh token for an agent and immediately revoke the previous token."""
        with self._lock:
            prev = self._issued.get(old_jti)
        next_scopes = scopes if scopes is not None else (prev.scopes if prev else (AgentScope.READ,))
        next_tools = (
            allowed_tools
            if allowed_tools is not None
            else (prev.allowed_tools if prev else None)
        )
        issued = self.issue_agent_token(
            user_id=user_id,
            agent_id=agent_id,
            scopes=next_scopes,
            allowed_tools=next_tools,
            expires_minutes=expires_minutes,
        )
        self.revoke_token(old_jti, reason="rotated")
        return issued

    def verify_agent_token(self, token: str) -> AgentTokenClaims:
        """Decode and validate an MCP agent token; revoked/invalid tokens raise UnauthorizedError (401)."""
        try:
            payload = jwt.decode(
                token, settings.jwt_key, algorithms=[settings.jwt_algorithm]
            )
        except jwt.ExpiredSignatureError as exc:
            raise UnauthorizedError("agent token has expired") from exc
        except jwt.InvalidTokenError as exc:
            raise UnauthorizedError("invalid agent token") from exc

        if payload.get("token_type") != "mcp_agent":
            raise UnauthorizedError("invalid agent token type")

        jti = str(payload.get("jti") or "").strip()
        sub = str(payload.get("sub") or "").strip()
        agent_id = str(payload.get("agent_id") or "").strip()
        if not jti or not sub or not agent_id:
            raise UnauthorizedError("malformed agent token claims")

        if self.is_revoked(jti):
            raise UnauthorizedError("agent token has been revoked")

        try:
            scopes = _normalize_scopes(payload.get("scopes") or [])
        except ValueError as exc:
            raise UnauthorizedError("invalid agent token scopes") from exc

        raw_tools = payload.get("allowed_tools")
        allowed_tools = (
            tuple(str(t) for t in raw_tools) if isinstance(raw_tools, list) else None
        )
        return AgentTokenClaims(
            jti=jti,
            user_id=sub,
            agent_id=agent_id,
            scopes=scopes,
            allowed_tools=allowed_tools,
            issued_at=int(payload.get("iat") or 0),
            expires_at=int(payload.get("exp") or 0),
        )


def require_tool_scope(claims: AgentTokenClaims, tool_name: str) -> None:
    """Enforce least-privilege tool scopes; denies out-of-scope tools with ForbiddenError."""
    if claims.allowed_tools is not None and tool_name not in claims.allowed_tools:
        raise ForbiddenError(
            f"agent '{claims.agent_id}' token is not allowed to call tool '{tool_name}'"
        )
    required = classify_tool_scope(tool_name)
    max_granted = max(_SCOPE_RANK[s] for s in claims.scopes)
    if max_granted < _SCOPE_RANK[required]:
        raise ForbiddenError(
            f"agent '{claims.agent_id}' token lacks scope '{required.value}' for tool '{tool_name}'"
        )


credential_store = AgentCredentialStore()
