#!/usr/bin/env bash
# Restore a GDE backup pair created by scripts/backup_db.sh.
#
# Usage:
#   scripts/restore_db.sh backups/gde-<ts>.sql.gz [--yes]
#
# This OVERWRITES the database named in DATABASE_URL (.env) and the
# storage/ directory with the matching storage-<ts>.tar.gz snapshot.
# It refuses to run without an interactive confirmation, or --yes for
# scripted drills against a scratch database. For a non-destructive
# verification use `scripts/backup_db.sh --test-restore` instead.
# Credentials come from .env and are never printed or passed as
# command-line arguments (PGPASSWORD only, same as backup_db.sh).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

BACKUP_FILE="${1:-}"
ASSUME_YES="${2:-}"
if [ -z "$BACKUP_FILE" ] || [ ! -f "$BACKUP_FILE" ]; then
    echo "usage: scripts/restore_db.sh backups/gde-<ts>.sql.gz [--yes]" >&2
    exit 2
fi
case "$BACKUP_FILE" in
    *.sql.gz) ;;
    *) echo "refusing: backup file must end in .sql.gz" >&2; exit 2 ;;
esac

# Verify checksum when present.
if [ -f "$BACKUP_FILE.sha256" ]; then
    (cd "$(dirname "$BACKUP_FILE")" && sha256sum -c "$(basename "$BACKUP_FILE").sha256")
fi
gzip -t "$BACKUP_FILE"

STORAGE_FILE="$(dirname "$BACKUP_FILE")/storage-$(basename "$BACKUP_FILE" | sed -E 's/^gde-//; s/\.sql\.gz$//').tar.gz"
if [ -f "$STORAGE_FILE" ]; then
    if [ -f "$STORAGE_FILE.sha256" ]; then
        (cd "$(dirname "$STORAGE_FILE")" && sha256sum -c "$(basename "$STORAGE_FILE").sha256")
    fi
    gzip -t "$STORAGE_FILE"
else
    echo "warning: no matching storage snapshot ($STORAGE_FILE); database only" >&2
    STORAGE_FILE=""
fi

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
    (u.path or '/').lstrip('/'),
]))
")"

if [ "$ASSUME_YES" != "--yes" ]; then
    echo "This OVERWRITES database '$DB_NAME' on $DB_HOST:$DB_PORT and storage/."
    printf "Type the database name to continue: "
    read -r CONFIRM
    if [ "$CONFIRM" != "$DB_NAME" ]; then
        echo "aborted" >&2
        exit 1
    fi
fi

export PGPASSWORD="$DB_PASSWORD"
# The dump is plain pg_dump SQL without --clean, so replaying it into
# a populated database fails on existing objects. Drop and recreate
# the target database first (stop api/worker before restoring — see
# docs/RUNBOOK.md §3; WITH (FORCE) terminates leftover connections).
# Requires a role allowed to drop/create the database; if the app
# role cannot, run as the postgres superuser instead.
psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d postgres \
    -v ON_ERROR_STOP=1 \
    -c "DROP DATABASE IF EXISTS \"$DB_NAME\" WITH (FORCE)" \
    -c "CREATE DATABASE \"$DB_NAME\" OWNER \"$DB_USER\""
gunzip -c "$BACKUP_FILE" | psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" \
    -d "$DB_NAME" -v ON_ERROR_STOP=1 -q
unset PGPASSWORD

if [ -n "$STORAGE_FILE" ]; then
    # backup_db.sh archives the top-level storage/ directory itself.
    rm -rf storage
    tar -xzf "$STORAGE_FILE"
fi

echo "Restore complete. Verify: curl -fsS localhost:8000/health"
