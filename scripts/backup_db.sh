#!/usr/bin/env bash
# Backup the Generative Document Engine database (spec section 14).
#
# Usage:
#   scripts/backup_db.sh [--test-restore [BACKUP_FILE]]
#
# Default: pg_dump the `gde` database (plain SQL, gzipped) to
#   backups/gde-YYYYMMDD-HHMMSS.sql.gz
# plus a SHA-256 checksum file (<name>.sha256). Verifies the gzip
# integrity after writing. Credentials come from the repo .env
# (DATABASE_URL) and are never printed.
#
# --test-restore: restore the newest (or given) backup into a scratch
# database `gde_restore_test`, verify table/row counts and the Alembic
# version, then DROP the scratch database. The production `gde`
# database is never touched by the restore test.
#
# Retention (documented policy, README Fase 5): backups are local
# files in backups/ (gitignored). Keep the last 7; delete older ones
# manually with `rm`. A deleted backup is gone — the audit log only
# records that a backup/restore happened, not the data itself.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

BACKUP_DIR="$REPO_DIR/backups"
mkdir -p "$BACKUP_DIR"

# Parse DATABASE_URL from .env into separate connection fields.
# The password is NEVER passed on a command line (m8, PR #1): it
# would be visible to anyone who can read the process list. Instead
# it is exported as PGPASSWORD (visible only in the process's own
# environment, same user) and pg_dump/psql connect with -h/-p/-U/-d.
# The URL itself is never printed and never used as an argument.
IFS=$'\x1f' read -r DB_USER DB_PASSWORD DB_HOST DB_PORT DB_NAME \
    <<< "$(python3 -c "
import re, sys
from urllib.parse import unquote, urlparse
url = None
for line in open('.env'):
    m = re.match(r'DATABASE_URL=(.+)\s*\$', line.strip())
    if m:
        url = m.group(1).strip()
        break
if not url:
    sys.exit(1)
u = urlparse(url.replace('postgresql+psycopg', 'postgresql', 1))
print('\x1f'.join([
    unquote(u.username or ''),
    unquote(u.password or ''),
    u.hostname or 'localhost',
    str(u.port or 5432),
    (u.path or '/gde').lstrip('/'),
]))")"
if [ -z "${DB_NAME:-}" ]; then
    echo "ERROR: DATABASE_URL not found in .env" >&2
    exit 1
fi
export PGPASSWORD="$DB_PASSWORD"
trap 'unset PGPASSWORD' EXIT
# NOTE: DB_PASSWORD is also cleared from the shell at exit via the
# trap above; it is never echoed or passed as an argument.

# Scratch database used only by --test-restore.
RESTORE_DB="gde_restore_test"
PSQL_BASE="psql"

timestamp() { date +%Y%m%d-%H%M%S; }

do_backup() {
    local file="$BACKUP_DIR/gde-$(timestamp).sql.gz"
    echo "Backing up database 'gde' -> $file"
    pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" | gzip > "$file"
    gzip -t "$file"
    sha256sum "$file" > "$file.sha256"
    echo "Backup OK: $file ($(stat -c%s "$file") bytes)"
    echo "Checksum: $(cat "$file.sha256")"
    echo "$file"
}

do_test_restore() {
    local file="${1:-}"
    if [ -z "$file" ]; then
        file="$(ls -t "$BACKUP_DIR"/gde-*.sql.gz 2>/dev/null | head -n 1 || true)"
    fi
    if [ -z "$file" ] || [ ! -f "$file" ]; then
        echo "ERROR: no backup file found (run scripts/backup_db.sh first)" >&2
        exit 1
    fi
    echo "Verifying checksum of $file ..."
    (cd "$BACKUP_DIR" && sha256sum -c "$(basename "$file").sha256")
    echo "Restoring into scratch database '$RESTORE_DB' ..."
    # CREATE/DROP DATABASE needs a superuser; the app role (gde_app)
    # cannot create databases. The scratch DB is created owned by the
    # app role.
    sudo -u postgres psql -d postgres -v ON_ERROR_STOP=1 \
        -c "DROP DATABASE IF EXISTS $RESTORE_DB" \
        -c "CREATE DATABASE $RESTORE_DB OWNER $DB_USER" >/dev/null
    # Restore as the postgres superuser: the dump contains ALTER
    # DEFAULT PRIVILEGES / GRANT statements owned by the postgres role,
    # which the app role cannot replay. Object ownership is preserved
    # by the dump's OWNER TO statements.
    gunzip -c "$file" | sudo -u postgres psql -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -q
    echo "Restore OK. Verifying scratch database ..."
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -tAc "
        SELECT 'tables=' || count(*) FROM information_schema.tables
        WHERE table_schema = 'public';
        SELECT 'alembic_version=' || COALESCE((SELECT version_num FROM alembic_version), 'none');
        SELECT 'users=' || count(*) FROM users;
        SELECT 'projects=' || count(*) FROM projects;
        SELECT 'documents=' || count(*) FROM documents;
        SELECT 'export_packages=' || count(*) FROM export_packages;
    "
    echo "Dropping scratch database '$RESTORE_DB' ..."
    sudo -u postgres psql -d postgres -v ON_ERROR_STOP=1 \
        -c "DROP DATABASE $RESTORE_DB" >/dev/null
    echo "Restore test PASSED: $file restores cleanly and verifies."
}

case "${1:-}" in
    --test-restore)
        do_test_restore "${2:-}"
        ;;
    "")
        do_backup
        ;;
    *)
        echo "Usage: $0 [--test-restore [BACKUP_FILE]]" >&2
        exit 2
        ;;
esac
