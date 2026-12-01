"""R2.6 prompt engine: node clause columns, prompt_variants table,
audit events.

Revision identifiers, used by Alembic.
"""
revision: str = 'a083b7a1438b'
down_revision = 'ddcb427dbb7f'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


def upgrade() -> None:
    # Audit event values are the enum member NAMES (SQLAlchemy's
    # Enum(AuditEventType) binds the name, e.g. 'PROMPT_RENDERED' —
    # NOT the dotted value 'prompt.rendered'). Precedent: ddcb427dbb7f
    # (R2.5) — a first version of that migration used the dotted
    # values and only the live smoke caught it.
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'PROMPT_RENDERED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'PROMPT_QC_SUBMITTED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'PROMPT_QC_ESCALATED'"
    )
    # Node clause contract (mirrors required_sections): exact clauses
    # the generated output must contain verbatim / must not contain.
    op.add_column(
        'document_nodes',
        sa.Column('required_clauses', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.add_column(
        'document_nodes',
        sa.Column('forbidden_clauses', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.create_table(
        'prompt_variants',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('project_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('plan_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('node_id', sa.String(length=50), nullable=False),
        sa.Column('document_id', sa.String(length=50), nullable=False),
        sa.Column('variant_key', sa.String(length=64), nullable=False),
        sa.Column('renderer_version', sa.String(length=20), nullable=False),
        sa.Column('prompt_sha256', sa.String(length=64), nullable=False),
        sa.Column('prompt_text', sa.Text(), nullable=False),
        sa.Column('parent_variant_key', sa.String(length=64), nullable=True),
        sa.Column('attempt', sa.Integer(), nullable=False),
        sa.Column('required_clauses', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('forbidden_clauses', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('character_tags', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('media_refs', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('qc_feedback', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('uses', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('tokens_total', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('cost_amount_usd', sa.Numeric(12, 6), nullable=True),
        sa.Column('cost_currency', sa.String(length=3), nullable=True),
        sa.Column('qc_passed', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('qc_failed', sa.Integer(), nullable=False, server_default=sa.text('0')),
        sa.Column('last_qc_verdict', sa.String(length=10), nullable=True),
        sa.Column('last_qc_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('qc_history', postgresql.JSONB(astext_type=sa.Text()),
                  nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id']),
        sa.ForeignKeyConstraint(['plan_id'], ['document_plans.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    # Declared exactly as the model declares them
    # (app/models/prompt_variant.py): `alembic check` fails if the
    # model and the migration disagree on these indexes.
    op.create_index(
        'uq_prompt_variant_project_key', 'prompt_variants',
        ['project_id', 'variant_key'], unique=True,
    )
    op.create_index('ix_prompt_variants_project_node', 'prompt_variants', ['project_id', 'node_id'])
    op.create_index('ix_prompt_variants_prompt_sha', 'prompt_variants', ['prompt_sha256'])


def downgrade() -> None:
    op.drop_index('ix_prompt_variants_prompt_sha', table_name='prompt_variants')
    op.drop_index('ix_prompt_variants_project_node', table_name='prompt_variants')
    op.drop_index('uq_prompt_variant_project_key', table_name='prompt_variants')
    op.drop_table('prompt_variants')
    op.drop_column('document_nodes', 'forbidden_clauses')
    op.drop_column('document_nodes', 'required_clauses')
    # NOTE: pg enum values cannot be dropped while the type exists;
    # the three PROMPT_* values are left in audit_event_type.
