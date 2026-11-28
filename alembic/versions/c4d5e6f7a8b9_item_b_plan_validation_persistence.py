"""Item B — plan validation persistence (closes D16)

Revision ID: c4d5e6f7a8b9
Revises: a1b2c3d4e5f6
Create Date: 2026-11-29

Adds ``plan_validation_runs`` + ``plan_validation_findings`` so a
plan validation result (per-node findings included) is stored in
PostgreSQL and can be read back without recomputing it. Previously
(``plan_service.validate_plan_rows`` / ``validation_summary``) the
result was computed live from the plan's current rows on every call
and ``run_validation`` only wrote an audit event with counts — after
a plan edit or a process restart the previous result was gone.

The ``validation_status`` / ``validation_severity`` enum types
already exist (document validation); they are referenced with
``postgresql.ENUM(..., create_type=False)`` so this migration never
tries to recreate them. NOTE: the generic ``sa.Enum(...,
create_type=False)`` does NOT work here — verified empirically on
SQLAlchemy 2.0.36: ``Table.create()`` / Alembic ``op.create_table``
still emits CREATE TYPE for it and fails with DuplicateObject on a
database where the type already exists (i.e. any incremental
``alembic upgrade head``). Only the PostgreSQL-specific ENUM honours
``create_type=False`` in that path.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ENUM, JSONB


# revision identifiers, used by Alembic.
revision: str = 'c4d5e6f7a8b9'
down_revision: Union[str, None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'plan_validation_runs',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=False),
        sa.Column('plan_id', sa.UUID(), nullable=False),
        sa.Column('plan_version', sa.Integer(), nullable=False),
        sa.Column('ruleset_version', sa.String(length=50), nullable=False),
        sa.Column('status', ENUM('PASS', 'FAIL', 'BLOCKED', 'NOT_VERIFIED',
                                 name='validation_status', create_type=False),
                  nullable=False),
        sa.Column('summary', JSONB(), nullable=False),
        sa.Column('evidence', JSONB(), nullable=False),
        sa.Column('created_by_id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
        sa.ForeignKeyConstraint(['plan_id'], ['document_plans.id']),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'plan_validation_findings',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('run_id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=False),
        sa.Column('plan_id', sa.UUID(), nullable=False),
        sa.Column('plan_version', sa.Integer(), nullable=False),
        sa.Column('target', sa.String(length=200), nullable=True),
        sa.Column('rule_id', sa.String(length=100), nullable=False),
        sa.Column('severity', ENUM('CRITICAL', 'MAJOR', 'MODERATE', 'MINOR', 'INFO',
                                   name='validation_severity', create_type=False),
                  nullable=False),
        sa.Column('status', ENUM('PASS', 'FAIL', 'BLOCKED', 'NOT_VERIFIED',
                                 name='validation_status', create_type=False),
                  nullable=False),
        sa.Column('level', sa.String(length=20), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('evidence', JSONB(), nullable=False),
        sa.Column('expected', sa.Text(), nullable=False),
        sa.Column('recommended_action', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['plan_validation_runs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
        sa.ForeignKeyConstraint(['plan_id'], ['document_plans.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_plan_validation_runs_plan_id', 'plan_validation_runs', ['plan_id'])
    op.create_index('ix_plan_validation_findings_run_id', 'plan_validation_findings', ['run_id'])


def downgrade() -> None:
    op.drop_index('ix_plan_validation_findings_run_id', table_name='plan_validation_findings')
    op.drop_index('ix_plan_validation_runs_plan_id', table_name='plan_validation_runs')
    op.drop_table('plan_validation_findings')
    op.drop_table('plan_validation_runs')
