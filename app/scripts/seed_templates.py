"""Seed the built-in global templates + schema (Fase 3, spec section 8).

Idempotent: existing templates/schemas with the same name are left
alone. Run after ``alembic upgrade head``:

    python -m app.scripts.seed_templates

The seed author is the admin user (``GDE_ADMIN_EMAIL`` or
``admin@example.com``); run ``seed_admin`` first if no admin exists.
"""

from __future__ import annotations

import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.enums import TemplateScope
from app.infra.db.session import SessionLocal
from app.models.template import SchemaDefinition, Template
from app.models.user import User
from app.services.template_service import (
    GENERAL_REPORT_TEMPLATE,
    GENERAL_SCHEMA_FIELDS,
    TECHNICAL_SPEC_TEMPLATE,
    create_schema,
    create_template,
)


def seed(db: Session, author: User) -> dict:
    created: dict = {"templates": [], "schemas": []}
    specs = [
        ("general-report", "REPORT", "General-purpose report template (overview, background, findings, risks, recommendations).",
         GENERAL_REPORT_TEMPLATE),
        ("technical-specification", "SPECIFICATION", "Technical specification template (requirements, design, interfaces, acceptance criteria).",
         TECHNICAL_SPEC_TEMPLATE),
    ]
    for name, doc_type, desc, content in specs:
        existing = db.execute(select(Template).where(
            Template.scope == TemplateScope.GLOBAL, Template.name == name
        )).scalar_one_or_none()
        if existing is None:
            template = create_template(
                db, actor=author, scope=TemplateScope.GLOBAL, name=name,
                document_type=doc_type, content=content, description=desc,
            )
            created["templates"].append(str(template.id))
    existing_schema = db.execute(select(SchemaDefinition).where(
        SchemaDefinition.scope == TemplateScope.GLOBAL, SchemaDefinition.name == "document-schema"
    )).scalar_one_or_none()
    if existing_schema is None:
        schema = create_schema(
            db, actor=author, scope=TemplateScope.GLOBAL, name="document-schema",
            fields=GENERAL_SCHEMA_FIELDS,
            description="Example document metadata schema (title, audience, language, status, version).",
        )
        created["schemas"].append(str(schema.id))
    return created


def main() -> int:
    email = os.environ.get("GDE_ADMIN_EMAIL") or "admin@example.com"
    db = SessionLocal()
    try:
        author = db.execute(select(User).where(User.email == email)).scalar_one_or_none()
        if author is None:
            print(f"admin user not found: {email} — run `python -m app.scripts.seed_admin` first")
            return 1
        created = seed(db, author)
        print(f"seeded templates: {created['templates'] or 'none (already present)'}")
        print(f"seeded schemas: {created['schemas'] or 'none (already present)'}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
