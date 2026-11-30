"""AgentToken model (P6; MCP_ROADMAP P6 / ROADMAP R4).

One row per scoped MCP credential of a user: a bearer token for the
streamable-HTTP transport (``Authorization: Bearer gde_...``), with
least-privilege tool scopes (``read`` / ``write`` — ``write`` implies
``read``), optional expiry, and revocation. The stdio transport never
uses tokens (single configured user, local only).

Only the SHA-256 hash of the secret is stored (``token_hash``,
unique); the secret itself is shown exactly once, at creation /
rotation, and is never persisted, logged, or returned again.
``token_prefix`` (the first 12 characters of the secret) identifies
the token in lists and logs without revealing it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infra.db.session import Base


class AgentToken(Base):
    __tablename__ = "agent_tokens"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Tool scopes: subset of {"read", "write"}; "write" implies "read"
    # (both are stored when write is granted).
    scopes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    token_prefix: Mapped[str] = mapped_column(String(12), nullable=False)
    expires_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        Index("ix_agent_tokens_user", "user_id"),
        Index("ix_agent_tokens_hash", "token_hash"),
    )

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def is_expired(self) -> bool:
        return (self.expires_at is not None
                and self.expires_at <= datetime.now(timezone.utc))
