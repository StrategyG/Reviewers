"""phase3b deferred foreign keys

Revision ID: 9fb6eba96bdc
Revises: 8b4937776eef

The ``use_alter=True`` foreign keys from the Fase 3 tables are not
emitted by ``create_table`` (same pattern as the Fase 1 follow-up
migration ``4a1d73271c45``): they are added here, after all tables
exist. The generation_jobs -> document_revisions reference is
circular with document_revisions -> generation_jobs, so it is also
deferred to this migration.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9fb6eba96bdc'
down_revision: Union[str, None] = '8b4937776eef'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_documents_current_revision", "documents", "document_revisions",
        ["current_revision_id"], ["id"],
    )
    op.create_foreign_key(
        "fk_templates_current_revision", "templates", "template_revisions",
        ["current_revision_id"], ["id"],
    )
    op.create_foreign_key(
        "fk_schemas_current_revision", "schemas", "schema_revisions",
        ["current_revision_id"], ["id"],
    )
    op.create_foreign_key(
        "fk_generation_jobs_result_revision", "generation_jobs", "document_revisions",
        ["result_revision_id"], ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_generation_jobs_result_revision", "generation_jobs", type_="foreignkey")
    op.drop_constraint("fk_schemas_current_revision", "schemas", type_="foreignkey")
    op.drop_constraint("fk_templates_current_revision", "templates", type_="foreignkey")
    op.drop_constraint("fk_documents_current_revision", "documents", type_="foreignkey")
