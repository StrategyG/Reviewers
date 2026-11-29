"""Worker redelivery + dead-letter queue

Revision ID: d2e3f4a5b6c7
Revises: c4d5e6f7a8b9
Create Date: 2026-11-29

Worker-level redelivery for batch jobs that fail with an unexpected
exception (the provider-call retry in ``_call_provider_with_retry``
only covers transient provider errors inside one delivery; a job
whose worker run itself raises — DB error, worker crash, bug — was
marked FAILED immediately with no retry and no trace beyond the job
row):

* ``generation_jobs.worker_attempts`` / ``next_retry_at`` — delivery
  attempt count and when a RETRY_QUEUED job becomes eligible again.
  PostgreSQL is the source of truth; the Redis retry sorted set
  (``gde:jobs:retry``) is only the wake-up timer, so a job is never
  lost when Redis or the worker restarts.
* ``dead_letter_jobs`` — one row per job that exhausted
  ``worker_max_attempts`` (default 3), with a payload snapshot for a
  manual human requeue. No automatic retry out of this table.
* Audit event values ``job.retried`` / ``job.dead_lettered``
  (added the same way as the Fase 5 export values: autogenerate does
  not emit new PostgreSQL enum values).

Downgrade drops the table and columns. Enum values added to
``audit_event_type`` cannot be removed in PostgreSQL; they stay.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd2e3f4a5b6c7'
down_revision: Union[str, None] = 'c4d5e6f7a8b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for value in ("JOB_RETRIED", "JOB_DEAD_LETTERED"):
        op.execute(
            f"ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS '{value}'"
        )
    op.add_column('generation_jobs',
                  sa.Column('worker_attempts', sa.Integer(), server_default='0', nullable=False))
    op.add_column('generation_jobs',
                  sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table('dead_letter_jobs',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('job_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('last_error_code', sa.String(length=100), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('state', sa.Enum('DEAD', 'REQUEUED', name='dead_letter_state'), nullable=False),
    sa.Column('failed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('requeued_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_dead_letter_jobs_job_id', 'dead_letter_jobs', ['job_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_dead_letter_jobs_job_id', table_name='dead_letter_jobs')
    op.drop_table('dead_letter_jobs')
    op.execute("DROP TYPE IF EXISTS dead_letter_state")
    op.drop_column('generation_jobs', 'next_retry_at')
    op.drop_column('generation_jobs', 'worker_attempts')
