"""phase4 validation runs findings reviews approvals waivers

Revision ID: bf749e18157c
Revises: 9fb6eba96bdc
Create Date: 2026-11-28 11:54:27.149246

Fase 4 (spec sections 5, 9, 10): ValidationRun + ValidationFinding,
Review + Approval + Waiver.

Table order matters: validation_findings references waivers
(waived_by_waiver_id) AND waivers references validation_findings
(scope_finding_id) — a circular pair. The waivers table is created
first WITHOUT the scope_finding_id FK; that FK is added after
validation_findings exists (same pattern as the deferred-FK
follow-ups in Fase 1/3).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'bf749e18157c'
down_revision: Union[str, None] = '9fb6eba96bdc'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # New AuditEventType values for validation/review/approval/waiver
    # events (spec 10). PostgreSQL 12+ allows ADD VALUE inside a
    # transaction block.
    for value in (
        "VALIDATION_COMPLETED", "REVIEW_SUBMITTED", "REVIEW_DECISION",
        "APPROVAL_GRANTED", "WAIVER_CREATED", "DOCUMENT_READY_FOR_EXPORT",
    ):
        op.execute(
            f"ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS '{value}'"
        )
    op.create_table('reviews',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('document_id', sa.UUID(), nullable=False),
    sa.Column('revision_id', sa.UUID(), nullable=False),
    sa.Column('revision_version', sa.Integer(), nullable=False),
    sa.Column('reviewer_id', sa.UUID(), nullable=False),
    sa.Column('assigned_by_id', sa.UUID(), nullable=False),
    sa.Column('status', sa.Enum('PENDING', 'DECIDED', name='review_status'), nullable=False),
    sa.Column('decision', sa.Enum('APPROVE', 'REQUEST_CHANGES', 'COMMENT', name='review_decision'), nullable=True),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('decided_by_id', sa.UUID(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['assigned_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['reviewer_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('validation_runs',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('document_id', sa.UUID(), nullable=False),
    sa.Column('target_revision_id', sa.UUID(), nullable=False),
    sa.Column('target_revision_version', sa.Integer(), nullable=False),
    sa.Column('ruleset_version', sa.String(length=50), nullable=False),
    sa.Column('semantic_mode', sa.String(length=20), nullable=False),
    sa.Column('status', sa.Enum('PASS', 'FAIL', 'BLOCKED', 'NOT_VERIFIED', name='validation_status'), nullable=False),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('limitations', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_by_id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['target_revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    # Waivers first WITHOUT the scope_finding_id FK (deferred below).
    op.create_table('waivers',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('scope_type', sa.Enum('FINDING', 'RULE', 'DOCUMENT', name='waiver_scope_type'), nullable=False),
    sa.Column('scope_finding_id', sa.UUID(), nullable=True),
    sa.Column('scope_rule_id', sa.String(length=100), nullable=True),
    sa.Column('scope_document_id', sa.UUID(), nullable=True),
    sa.Column('scope', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('approver_id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['approver_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['scope_document_id'], ['documents.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('validation_findings',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('run_id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('document_id', sa.UUID(), nullable=False),
    sa.Column('target_revision_id', sa.UUID(), nullable=False),
    sa.Column('section', sa.String(length=500), nullable=True),
    sa.Column('locator', sa.String(length=500), nullable=True),
    sa.Column('layer', sa.String(length=20), nullable=False),
    sa.Column('rule_id', sa.String(length=100), nullable=False),
    sa.Column('ruleset_version', sa.String(length=50), nullable=False),
    sa.Column('severity', sa.Enum('CRITICAL', 'MAJOR', 'MODERATE', 'MINOR', 'INFO', name='validation_severity'), nullable=False),
    sa.Column('status', sa.Enum('PASS', 'FAIL', 'BLOCKED', 'NOT_VERIFIED', name='validation_status'), nullable=False),
    sa.Column('level', sa.String(length=20), nullable=False),
    sa.Column('advisory', sa.Boolean(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('evidence', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('expected', sa.Text(), nullable=False),
    sa.Column('explanation', sa.Text(), nullable=False),
    sa.Column('recommended_action', sa.Text(), nullable=False),
    sa.Column('disposition', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('waived_by_waiver_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['run_id'], ['validation_runs.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['target_revision_id'], ['document_revisions.id'], ),
    sa.ForeignKeyConstraint(['waived_by_waiver_id'], ['waivers.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    # Deferred FK: waivers.scope_finding_id -> validation_findings.id.
    op.create_foreign_key('fk_waivers_scope_finding', 'waivers', 'validation_findings',
                          ['scope_finding_id'], ['id'])
    op.create_table('approvals',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('project_id', sa.UUID(), nullable=False),
    sa.Column('target_type', sa.String(length=30), nullable=False),
    sa.Column('document_id', sa.UUID(), nullable=True),
    sa.Column('revision_id', sa.UUID(), nullable=True),
    sa.Column('revision_version', sa.Integer(), nullable=True),
    sa.Column('plan_id', sa.UUID(), nullable=True),
    sa.Column('plan_version', sa.Integer(), nullable=True),
    sa.Column('approver_id', sa.UUID(), nullable=False),
    sa.Column('review_id', sa.UUID(), nullable=True),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['approver_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
    sa.ForeignKeyConstraint(['plan_id'], ['document_plans.id'], ),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ),
    sa.ForeignKeyConstraint(['review_id'], ['reviews.id'], ),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    op.drop_table('approvals')
    op.drop_constraint('fk_waivers_scope_finding', 'waivers', type_='foreignkey')
    op.drop_table('validation_findings')
    op.drop_table('waivers')
    op.drop_table('validation_runs')
    op.drop_table('reviews')
    # Enum values added to audit_event_type cannot be removed in
    # PostgreSQL; the new enum types are dropped with the tables.
    # (New types validation_status / validation_severity /
    # review_status / review_decision / waiver_scope_type are dropped
    # automatically with their tables in PostgreSQL.)
