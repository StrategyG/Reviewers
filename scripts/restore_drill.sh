#!/usr/bin/env bash
# P8 / R3.4: Automated PostgreSQL backup & restore drill for GDE + MCP state.
set -euo pipefail

PGHOST="${PGHOST:-localhost}"
PGPORT="${PGPORT:-5432}"
PGUSER="${PGUSER:-gde_app}"
SOURCE_DB="${SOURCE_DB:-gde}"
BACKUP_DIR="${BACKUP_DIR:-/tmp/gde_restore_drill}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DRILL_DB="gde_restore_drill_${TIMESTAMP}"
DUMP_FILE="${BACKUP_DIR}/${SOURCE_DB}_${TIMESTAMP}.dump"
SHA_FILE="${DUMP_FILE}.sha256"

mkdir -p "${BACKUP_DIR}"

cleanup() {
  echo "[restore-drill] Cleaning up temporary database ${DRILL_DB}..."
  dropdb --if-exists -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" "${DRILL_DB}" || true
}
trap cleanup EXIT

echo "[restore-drill] 1/5 Dumping source database '${SOURCE_DB}' -> ${DUMP_FILE}"
pg_dump -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" --format=custom --file="${DUMP_FILE}" "${SOURCE_DB}"

echo "[restore-drill] 2/5 Recording & verifying SHA-256 checksum"
sha256sum "${DUMP_FILE}" > "${SHA_FILE}"
sha256sum -c "${SHA_FILE}"

echo "[restore-drill] 3/5 Creating scratch database '${DRILL_DB}'"
createdb -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" "${DRILL_DB}"

echo "[restore-drill] 4/5 Restoring dump into '${DRILL_DB}'"
pg_restore -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" --dbname="${DRILL_DB}" --no-owner --exit-on-error "${DUMP_FILE}"

echo "[restore-drill] 5/5 Verifying Alembic revision and core MCP/GDE tables"
ALEMBIC_REV="$(psql -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" -d "${DRILL_DB}" -tAc 'SELECT version_num FROM alembic_version LIMIT 1;')"
if [[ -z "${ALEMBIC_REV}" ]]; then
  echo "[restore-drill] FAIL: alembic_version is empty in restored database" >&2
  exit 1
fi

for tbl in users projects documents document_revisions generation_jobs audit_events; do
  COUNT="$(psql -h "${PGHOST}" -p "${PGPORT}" -U "${PGUSER}" -d "${DRILL_DB}" -tAc "SELECT count(*) FROM ${tbl};")"
  echo "[restore-drill]   table=${tbl} rows=${COUNT}"
done

echo "[restore-drill] RESTORE DRILL PASS (alembic_version=${ALEMBIC_REV}, dump=${DUMP_FILE})"
