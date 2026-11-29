"""P4: provider token accounting + daily budget (minimal R3.3).

Revision identifiers, used by Alembic.
"""
revision: str = 'e3f4a5b6c7d8'
down_revision = 'd2e3f4a5b6c7'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'RATE_LIMITED'"
    )
    op.create_table(
        'provider_usage',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=True),
        sa.Column('job_id', sa.UUID(), nullable=True),
        sa.Column('provider_name', sa.String(length=100), nullable=False),
        sa.Column('model_name', sa.String(length=100), nullable=False),
        sa.Column('prompt_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('completion_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('total_tokens', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['job_id'], ['generation_jobs.id'], ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_provider_usage_project_created', 'provider_usage',
        ['project_id', 'created_at'], unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_provider_usage_project_created', table_name='provider_usage')
    op.drop_table('provider_usage')
    # The RATE_LIMITED enum value is intentionally not removed:
    # Postgres cannot drop an enum value that rows may reference,
    # and audit rows are append-only.
