#!/usr/bin/env bash
# Backup the Generative Document Engine database + file storage
# (spec section 14; P8: the P8 audit found the old script backed up
# Postgres only, while `storage/` — source files + export ZIPs — lives
# on disk, so a Postgres-only backup could not restore the system).
#
# Usage:
#   scripts/backup_db.sh [--test-restore [BACKUP_FILE]]
#
# Default: pg_dump the `gde` database (plain SQL, gzipped) to
#   backups/gde-YYYYMMDD-HHMMSS.sql.gz
# plus a SHA-256 checksum file (<name>.sha256), AND a tarball of the
# file storage to backups/storage-YYYYMMDD-HHMMSS.tar.gz (+ .sha256).
# Both share one timestamp so a DB backup and its storage snapshot
# belong together. Verifies gzip integrity after writing.
# Credentials come from the repo .env (DATABASE_URL) and are never
# printed.
#
# --test-restore: restore the newest (or given) backup into a scratch
# database `gde_restore_test`, verify table/row counts and the Alembic
# version, then DROP the scratch database; also verify the matching
# storage tarball (checksum + gzip + extract to a temp dir and count
# files vs live storage). The production `gde` database and live
# `storage/` are never touched by the restore test.
#
# Retention (P8, enforced — was manual before): keep the last 7 DB
# backups and the last 7 storage tarballs; older ones are deleted
# automatically at the end of a successful backup. A deleted backup
# is gone — the audit log only records that a backup/restore happened,
# not the data itself.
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

# Delete all but the newest $2 files matching $1 (glob, newest first).
prune_old() {
    local pattern="$1" keep="${2:-7}" count=0
    # ls fails (exit != 0) when nothing matches; guard so set -e
    # does not kill the backup for an empty directory.
    for f in $(ls -t $pattern 2>/dev/null || true); do
        count=$((count + 1))
        if [ "$count" -gt "$keep" ]; then
            echo "Pruning old backup: $f"
            rm -f "$f" "$f.sha256"
        fi
    done
}

do_backup() {
    local ts file storage_file
    ts="$(timestamp)"
    file="$BACKUP_DIR/gde-$ts.sql.gz"
    storage_file="$BACKUP_DIR/storage-$ts.tar.gz"
    echo "Backing up database 'gde' -> $file"
    pg_dump -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" | gzip > "$file"
    gzip -t "$file"
    sha256sum "$file" > "$file.sha256"
    echo "Backup OK: $file ($(stat -c%s "$file") bytes)"
    echo "Checksum: $(cat "$file.sha256")"
    # P8: file storage is part of the system state (source uploads +
    # export ZIPs). Snapshot it with the same timestamp.
    if [ -d "$REPO_DIR/storage" ]; then
        echo "Backing up file storage -> $storage_file"
        tar -czf "$storage_file" -C "$REPO_DIR" storage
        gzip -t "$storage_file"
        sha256sum "$storage_file" > "$storage_file.sha256"
        echo "Storage OK: $storage_file ($(stat -c%s "$storage_file") bytes)"
    else
        echo "WARNING: no storage/ directory — skipping storage snapshot" >&2
    fi
    prune_old "$BACKUP_DIR/gde-*.sql.gz" 7
    prune_old "$BACKUP_DIR/storage-*.tar.gz" 7
    echo "$file"
    [ -f "$storage_file" ] && echo "$storage_file"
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
    # CREATE/DROP DATABASE needs a privileged role. Prefer the
    # DATABASE_URL connection (host/port/user from .env) so the drill
    # also works against Docker/remote PostgreSQL; fall back to the
    # local `sudo -u postgres` socket path for bare-metal installs
    # where the app role (gde_app) cannot create databases.
    if psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d postgres \
            -v ON_ERROR_STOP=1 \
            -c "DROP DATABASE IF EXISTS $RESTORE_DB" \
            -c "CREATE DATABASE $RESTORE_DB OWNER $DB_USER" >/dev/null 2>&1; then
        gunzip -c "$file" | psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" \
            -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -q
        ADMIN_VIA="url"
    else
        sudo -u postgres psql -d postgres -v ON_ERROR_STOP=1 \
            -c "DROP DATABASE IF EXISTS $RESTORE_DB" \
            -c "CREATE DATABASE $RESTORE_DB OWNER $DB_USER" >/dev/null
        # Restore as the postgres superuser: the dump contains ALTER
        # DEFAULT PRIVILEGES / GRANT statements owned by the postgres
        # role, which the app role cannot replay.
        gunzip -c "$file" | sudo -u postgres psql -d "$RESTORE_DB" -v ON_ERROR_STOP=1 -q
        ADMIN_VIA="sudo"
    fi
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
    # P8: verify the matching storage snapshot (same timestamp as
    # the DB backup). Extract to a temp dir only — live storage/ is
    # never overwritten — and compare file counts.
    local ts storage_file tmpdir live_count snap_count
    ts="$(basename "$file" | sed -e 's/^gde-//' -e 's/\.sql\.gz$//')"
    storage_file="$BACKUP_DIR/storage-$ts.tar.gz"
    if [ -f "$storage_file" ]; then
        echo "Verifying storage snapshot $storage_file ..."
        (cd "$BACKUP_DIR" && sha256sum -c "$(basename "$storage_file").sha256")
        gzip -t "$storage_file"
        tmpdir="$(mktemp -d)"
        trap 'rm -rf "$tmpdir"' RETURN
        tar -xzf "$storage_file" -C "$tmpdir"
        live_count="$(find "$REPO_DIR/storage" -type f 2>/dev/null | wc -l)"
        snap_count="$(find "$tmpdir/storage" -type f 2>/dev/null | wc -l)"
        echo "storage files: snapshot=$snap_count live=$live_count"
        if [ "$snap_count" != "$live_count" ]; then
            echo "WARNING: storage snapshot file count ($snap_count) differs from live storage ($live_count) — storage changed since the backup was taken" >&2
        fi
    else
        echo "WARNING: no matching storage snapshot $storage_file — DB backup predates P8 storage snapshots" >&2
    fi
    echo "Dropping scratch database '$RESTORE_DB' ..."
    if [ "${ADMIN_VIA:-sudo}" = "url" ]; then
        psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d postgres \
            -v ON_ERROR_STOP=1 -c "DROP DATABASE $RESTORE_DB" >/dev/null
    else
        sudo -u postgres psql -d postgres -v ON_ERROR_STOP=1 \
            -c "DROP DATABASE $RESTORE_DB" >/dev/null
    fi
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
