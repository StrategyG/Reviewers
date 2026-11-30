#!/usr/bin/env bash
# Create the GDE database role + databases (P8, runbook step).
#
# Usage: scripts/setup_db.sh
#
# Idempotent: safe to re-run — an existing role gets its password
# refreshed from .env, existing databases are left alone. Reads
# DATABASE_URL from the repo .env (same parsing as backup_db.sh) and
# derives the app role/user, password, host, port and database name
# from it; also creates the `gde_test` database the test suite uses.
# The password is NEVER passed on a command line or printed; it is
# exported as PGPASSWORD (same-user environment only).
#
# Requires a PostgreSQL superuser via `sudo -u postgres` (local VM
# path — see docs/RUNBOOK.md). In Compose this step is done by
# docker/postgres-init/01-create-app-role.sh at first boot instead.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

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
if [ -z "${DB_NAME:-}" ] || [ -z "${DB_USER:-}" ]; then
    echo "ERROR: DATABASE_URL not found (or missing user/db) in .env" >&2
    exit 1
fi
export PGPASSWORD="$DB_PASSWORD"
trap 'unset PGPASSWORD' EXIT

# Escape single quotes for safe interpolation into SQL literals.
esc() { printf '%s' "$1" | sed "s/'/''/g"; }
USER_ESC="$(esc "$DB_USER")"
PASS_ESC="$(esc "$DB_PASSWORD")"

sudo -u postgres psql -d postgres -v ON_ERROR_STOP=1 <<EOSQL
DO \$\$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$USER_ESC') THEN
        CREATE ROLE "$USER_ESC" LOGIN PASSWORD '$PASS_ESC';
        RAISE NOTICE 'created role $USER_ESC';
    ELSE
        ALTER ROLE "$USER_ESC" WITH LOGIN PASSWORD '$PASS_ESC';
        RAISE NOTICE 'role $USER_ESC already exists (password refreshed)';
    END IF;
END
\$\$;
SELECT 'CREATE DATABASE $DB_NAME OWNER "$USER_ESC"'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '$DB_NAME')\gexec
SELECT 'CREATE DATABASE gde_test OWNER "$USER_ESC"'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'gde_test')\gexec
EOSQL

echo "setup_db: role $DB_USER + databases $DB_NAME / gde_test ready."
echo "Next: alembic upgrade head && python -m app.scripts.seed_admin && python -m app.scripts.seed_templates"
