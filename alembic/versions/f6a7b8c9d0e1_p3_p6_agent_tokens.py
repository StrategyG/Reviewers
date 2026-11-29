"""P3+P6: agent tokens table + audit events.

Revision identifiers, used by Alembic.
"""
revision: str = 'f6a7b8c9d0e1'
down_revision = 'e5f6a7b8c9d0'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'AGENT_TOKEN_CREATED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'AGENT_TOKEN_REVOKED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'AGENT_TOKEN_ROTATED'"
    )
    op.create_table(
        'agent_tokens',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(length=255), nullable=False),
        sa.Column('scopes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('token_prefix', sa.String(length=12), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index('ix_agent_tokens_user', 'agent_tokens', ['user_id'])
    op.create_index('ix_agent_tokens_hash', 'agent_tokens', ['token_hash'])


def downgrade() -> None:
    op.drop_index('ix_agent_tokens_hash', table_name='agent_tokens')
    op.drop_index('ix_agent_tokens_user', table_name='agent_tokens')
    op.drop_table('agent_tokens')
    # NOTE: pg enum values cannot be dropped while the type exists;
    # the three AGENT_TOKEN_* values are left in audit_event_type.
