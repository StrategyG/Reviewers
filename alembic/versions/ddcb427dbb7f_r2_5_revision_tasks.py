"""R2.5: revision tasks table + audit events.

Revision identifiers, used by Alembic.
"""
revision: str = 'ddcb427dbb7f'
down_revision = '59eec2d58166'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    # Audit event values are the enum member NAMES (SQLAlchemy's
    # Enum(AuditEventType) binds the name, e.g. 'REVISION_TASK_CREATED'
    # — NOT the dotted value 'revision_task.created'). Precedent:
    # 59eec2d58166 adds 'TEMPLATE_DEPRECATED' / 'TEMPLATE_RETIRED'.
    # (A first version of this migration added the dotted values;
    # the live smoke caught it: the worker's INSERT failed with
    # "invalid input value for enum audit_event_type" and the run
    # went RETRY_QUEUED. Fixed 1 Des 2026 before the PR.)
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'REVISION_TASK_CREATED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'REVISION_TASK_RESOLVED'"
    )
    op.create_table(
        'revision_tasks',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('plan_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('node_id', sa.String(length=50), nullable=False),
        sa.Column('document_id', sa.String(length=50), nullable=True),
        sa.Column('job_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('error_code', sa.String(length=100), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column(
            'status',
            postgresql.ENUM(
                'OPEN', 'RESOLVED',
                name='revision_task_status', create_type=True,
            ),
            nullable=False,
        ),
        sa.Column('resolution', sa.String(length=50), nullable=True),
        sa.Column('resolution_note', sa.Text(), nullable=True),
        sa.Column('resolved_by_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('resolved_job_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
        sa.ForeignKeyConstraint(['plan_id'], ['document_plans.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['job_id'], ['generation_jobs.id']),
        sa.ForeignKeyConstraint(['resolved_by_id'], ['users.id']),
        sa.ForeignKeyConstraint(['resolved_job_id'], ['generation_jobs.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    # One outstanding task per plan node (partial unique index).
    # Declared exactly as the model declares it (app/models/
    # revision_task.py): `alembic check` fails if the model and the
    # migration disagree on this index.
    op.create_index(
        'uq_revision_task_open_plan_node', 'revision_tasks',
        ['plan_id', 'node_id'], unique=True,
        postgresql_where=sa.text("status = 'OPEN'"),
    )
    op.create_index('ix_revision_tasks_project', 'revision_tasks', ['project_id'])
    op.create_index('ix_revision_tasks_plan', 'revision_tasks', ['plan_id'])


def downgrade() -> None:
    op.drop_index('ix_revision_tasks_plan', table_name='revision_tasks')
    op.drop_index('ix_revision_tasks_project', table_name='revision_tasks')
    op.drop_index('uq_revision_task_open_plan_node', table_name='revision_tasks')
    op.drop_table('revision_tasks')
    op.execute("DROP TYPE revision_task_status")
    # NOTE: pg enum values cannot be dropped while the type exists;
    # the two REVISION_TASK_* values are left in audit_event_type.
    # (A superseded version of this migration also added the dotted
    # values 'revision_task.created' / 'revision_task.resolved'; they
    # stay as harmless extra labels in any DB that ran it.)
