"""R1.4+R5: template lifecycle states table + audit events.

Revision identifiers, used by Alembic.
"""
revision: str = '59eec2d58166'
down_revision = 'f6a7b8c9d0e1'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'TEMPLATE_DEPRECATED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'TEMPLATE_RETIRED'"
    )
    op.create_table(
        'template_lifecycle',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('template_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column(
            'state',
            postgresql.ENUM(
                'ACTIVE', 'DEPRECATED', 'RETIRED',
                name='template_lifecycle_state', create_type=True,
            ),
            nullable=False,
        ),
        sa.Column('replaced_by_version', sa.Integer(), nullable=True),
        sa.Column('migration_guide', sa.Text(), nullable=True),
        sa.Column('updated_by_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['template_id'], ['templates.id']),
        sa.ForeignKeyConstraint(['updated_by_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('template_id', 'version', name='uq_template_lifecycle_template_version'),
    )
    op.create_index('ix_template_lifecycle_template', 'template_lifecycle', ['template_id'])


def downgrade() -> None:
    op.drop_index('ix_template_lifecycle_template', table_name='template_lifecycle')
    op.drop_table('template_lifecycle')
    op.execute("DROP TYPE template_lifecycle_state")
    # NOTE: pg enum values cannot be dropped while the type exists;
    # the two TEMPLATE_* values are left in audit_event_type.
