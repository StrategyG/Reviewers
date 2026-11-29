"""Google Drive export sync: Drive fields on export_packages + audit events.

Revision identifiers, used by Alembic.
"""
revision: str = 'e5f6a7b8c9d0'
down_revision = 'f4a5b6c7d8e9'
branch_labels = None
depends_on = None


from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


def upgrade() -> None:
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'EXPORT_DRIVE_UPLOADED'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'EXPORT_DRIVE_UPLOAD_FAILED'"
    )
    op.add_column(
        'export_packages',
        sa.Column('drive_file_id', sa.String(length=255), nullable=True),
    )
    op.add_column(
        'export_packages',
        sa.Column('drive_web_link', sa.String(length=500), nullable=True),
    )
    op.add_column(
        'export_packages',
        sa.Column('drive_uploaded_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('export_packages', 'drive_uploaded_at')
    op.drop_column('export_packages', 'drive_web_link')
    op.drop_column('export_packages', 'drive_file_id')
    # NOTE: pg enum values cannot be dropped while the type exists;
    # the two EXPORT_DRIVE_* values are left in audit_event_type.
