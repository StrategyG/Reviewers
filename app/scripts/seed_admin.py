"""Seed admin CLI (Fase 1).

Usage:
    GDE_ADMIN_EMAIL=admin@example.com GDE_ADMIN_PASSWORD='...' \
        python -m app.scripts.seed_admin

Reads credentials ONLY from the environment (or .env). Never hard-codes
them. If the variables are not set, a safe default is used and printed
ONCE to stdout so the operator can record it:
  - email: admin@gde.local
  - password: a randomly generated 20-character token (never written to
    any file)
Change the password after first login. The command is idempotent: if
the admin user already exists it exits successfully without changing
the password.
"""

from __future__ import annotations

import secrets

from app.core.config import settings
from app.infra.db.session import SessionLocal
from app.services.auth_service import get_or_create_user

DEFAULT_ADMIN_EMAIL = "admin@example.com"


def main() -> int:
    email = settings.gde_admin_email or DEFAULT_ADMIN_EMAIL
    password = settings.gde_admin_password
    generated = False
    if password is None:
        password = secrets.token_urlsafe(16)
        generated = True
    db = SessionLocal()
    try:
        user, created = get_or_create_user(
            db, email=email, password=password, display_name="Administrator"
        )
    finally:
        db.close()
    if created:
        print(f"admin user created: {email}")
        if generated:
            print("generated admin password (record it now, it will not be shown again):")
            print(password)
            print("Change this password after first login.")
    else:
        print(f"admin user already exists: {email} (password unchanged)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
