"""M4/M5: plan glossary terms + self-validation audit events.

Revision identifiers, used by Alembic.
"""
revision: str = 'f4a5b6c7d8e9'
down_revision = 'e3f4a5b6c7d8'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'SELF_VALIDATION_CONVERGED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'SELF_VALIDATION_ESCALATED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'GLOSSARY_TERM_ADDED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'GLOSSARY_TERM_UPDATED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'GLOSSARY_TERM_REMOVED'"
    )
    op.create_table(
        'glossary_terms',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('plan_id', sa.UUID(), nullable=False),
        sa.Column('term', sa.String(length=255), nullable=False),
        sa.Column('term_norm', sa.String(length=255), nullable=False),
        sa.Column('definition', sa.Text(), nullable=False),
        sa.Column('canonical_value', sa.String(length=255), nullable=True),
        sa.Column('created_by_id', sa.UUID(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['plan_id'], ['document_plans.id'], ),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('plan_id', 'term_norm', name='uq_glossary_term_plan_norm'),
    )
    op.create_index(
        'ix_glossary_terms_plan', 'glossary_terms',
        ['plan_id'], unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_glossary_terms_plan', table_name='glossary_terms')
    op.drop_table('glossary_terms')
    # The new enum values are intentionally not removed:
    # Postgres cannot drop an enum value that rows may reference,
    # and audit rows are append-only.
