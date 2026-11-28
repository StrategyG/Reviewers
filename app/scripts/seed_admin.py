"""Seed admin CLI (Fase 1).

Usage:
    GDE_ADMIN_EMAIL=admin@example.com GDE_ADMIN_PASSWORD='...' \\
        python -m app.scripts.seed_admin

Reads credentials ONLY from the environment (or .env). Never hard-codes
them. If no password is set:
  - in production (APP_ENV=production) the command FAILS and requires
    GDE_ADMIN_PASSWORD to be set (m6, PR #1) — a production admin
    must never be created with a password the operator did not choose;
  - otherwise a random password is generated and written to a file
    with mode 0600 (default ``admin-password.txt`` in the current
    directory, or ``$GDE_ADMIN_PASSWORD_FILE``); only the file
    LOCATION is printed, never the password itself (m6, PR #1).
Change the password after first login. The command is idempotent: if
the admin user already exists it exits successfully without changing
the password.
"""

from __future__ import annotations

import os
import secrets
import stat
from pathlib import Path

from app.core.config import settings
from app.infra.db.session import SessionLocal
from app.services.auth_service import get_or_create_user

DEFAULT_ADMIN_EMAIL = "admin@example.com"
DEFAULT_PASSWORD_FILE = "admin-password.txt"


def _write_generated_password(password: str, path: Path) -> Path:
    """Write a generated password to ``path`` with mode 0600 and
    return the path. The password itself is never printed."""
    path.write_text(password + "\n", encoding="utf-8")
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return path


def main() -> int:
    email = settings.gde_admin_email or DEFAULT_ADMIN_EMAIL
    password = settings.gde_admin_password
    generated = False
    password_file: Path | None = None
    if password is None:
        if (settings.app_env or "").strip().lower() == "production":
            print(
                "ERROR: refusing to create the admin user in production "
                "without GDE_ADMIN_PASSWORD set — set it explicitly and "
                "re-run.",
            )
            return 1
        password = secrets.token_urlsafe(16)
        generated = True
        password_file = Path(
            os.environ.get("GDE_ADMIN_PASSWORD_FILE") or DEFAULT_PASSWORD_FILE
        )
        _write_generated_password(password, password_file)
    db = SessionLocal()
    try:
        user, created = get_or_create_user(
            db, email=email, password=password, display_name="Administrator"
        )
    finally:
        db.close()
    if created:
        print(f"admin user created: {email}")
        if generated and password_file is not None:
            print(
                f"generated admin password written to: {password_file} "
                "(mode 0600 — read it from there, then delete the file)"
            )
            print("Change this password after first login.")
    else:
        print(f"admin user already exists: {email} (password unchanged)")
        if generated and password_file is not None:
            # No new user was created, so the generated password is
            # useless — remove the file rather than leaving a stale
            # credential lying around.
            try:
                password_file.unlink()
            except FileNotFoundError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
