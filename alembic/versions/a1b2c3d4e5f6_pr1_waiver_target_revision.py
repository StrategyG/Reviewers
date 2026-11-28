"""PR #1 review fix (m4): waiver bound to one revision

Revision ID: a1b2c3d4e5f6
Revises: 7de0ce8906cd
Create Date: 2026-11-28

Adds ``waivers.target_revision_id`` (nullable FK to
document_revisions): a waiver granted against one exact revision
only waives findings on that revision. Existing waivers keep NULL
(unbound, legacy scope-only behaviour).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, None] = '7de0ce8906cd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('waivers', sa.Column('target_revision_id', sa.UUID(), nullable=True))
    op.create_foreign_key(
        'fk_waivers_target_revision_id', 'waivers', 'document_revisions',
        ['target_revision_id'], ['id'],
    )


def downgrade() -> None:
    op.drop_constraint('fk_waivers_target_revision_id', 'waivers', type_='foreignkey')
    op.drop_column('waivers', 'target_revision_id')
