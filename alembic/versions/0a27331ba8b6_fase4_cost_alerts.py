"""Fase 4 (R3.3): cost columns on provider_usage + cost_alerts table.

Cost alert identifiers, used by Alembic.
"""
revision: str = '0a27331ba8b6'
down_revision = 'ddcb427dbb7f'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    # Audit event values are the enum member NAMES (SQLAlchemy's
    # Enum(AuditEventType) binds the name, e.g. 'REVISION_TASK_CREATED'
    # — NOT the dotted value 'cost.alert'). Precedent: ddcb427dbb7f
    # added 'REVISION_TASK_CREATED' / 'REVISION_TASK_RESOLVED' the
    # same way (a first version of that migration used the dotted
    # values and the live smoke caught it).
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'COST_ALERT'"
    )
    # Per-call cost on the spend ledger (NULL = model unpriced: the
    # price table had no entry for this provider/model, never an
    # invented price).
    op.add_column(
        'provider_usage',
        sa.Column('cost_usd', sa.Numeric(12, 6), nullable=True),
    )
    op.add_column(
        'provider_usage',
        sa.Column('pricing_version', sa.String(length=50), nullable=True),
    )
    # Provider-scope daily sums (per-provider budgets + alerts) read
    # this shape; the existing index only serves project-scope sums.
    op.create_index(
        'ix_provider_usage_provider_created',
        'provider_usage', ['provider_name', 'created_at'],
    )
    op.create_table(
        'cost_alerts',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('scope', sa.String(length=40), nullable=False),
        sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('provider_name', sa.String(length=100), nullable=True),
        sa.Column('threshold_percent', sa.Integer(), nullable=False),
        sa.Column('window_date', sa.Date(), nullable=False),
        sa.Column('used_tokens', sa.Integer(), nullable=True),
        sa.Column('used_cost_usd', sa.Numeric(12, 6), nullable=True),
        sa.Column('limit_tokens', sa.Integer(), nullable=True),
        sa.Column('limit_cost_usd', sa.Numeric(12, 6), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True),
                  server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
    )
    # One firing per (scope, project, provider, threshold, UTC day).
    # NULLS NOT DISTINCT (Postgres 15+): provider-scope rows carry a
    # NULL project_id and must still collide with each other, or two
    # workers could fire the same alert twice.
    op.create_index(
        'uq_cost_alerts_scope_window',
        'cost_alerts',
        ['scope', 'project_id', 'provider_name', 'threshold_percent', 'window_date'],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        'ix_cost_alerts_project_created',
        'cost_alerts', ['project_id', 'created_at'],
    )


def downgrade() -> None:
    op.drop_index('ix_cost_alerts_project_created', table_name='cost_alerts')
    op.drop_index('uq_cost_alerts_scope_window', table_name='cost_alerts')
    op.drop_table('cost_alerts')
    op.drop_index('ix_provider_usage_provider_created', table_name='provider_usage')
    op.drop_column('provider_usage', 'pricing_version')
    op.drop_column('provider_usage', 'cost_usd')
    # Audit enum values cannot be dropped while the type is in use;
    # COST_ALERT stays (harmless: an unused enum label).
