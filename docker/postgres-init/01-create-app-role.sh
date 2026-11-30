#!/usr/bin/env bash
# Postgres first-boot init (P8, Compose only).
#
# Runs once, as the `postgres` superuser, when the data volume is
# empty (postgres:16 docker-entrypoint-initdb.d convention). Creates
# the application role + databases the API/worker expect. Idempotent
# within this script (CREATE ... IF NOT EXISTS style checks) so a
# re-run after a manual reset does not fail.
#
# Variables (from Compose environment, defaults are LOCAL-DEV ONLY):
#   GDE_APP_USER       (default gde_app)
#   GDE_APP_PASSWORD   (default gde_app — override via .env!)
#   POSTGRES_DB        (default gde; also creates gde_test)
set -eu

APP_USER="${GDE_APP_USER:-gde_app}"
APP_PASSWORD="${GDE_APP_PASSWORD:-gde_app}"
APP_DB="${POSTGRES_DB:-gde}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
DO \$\$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '$APP_USER') THEN
        CREATE ROLE $APP_USER LOGIN PASSWORD '$APP_PASSWORD';
    ELSE
        ALTER ROLE $APP_USER WITH LOGIN PASSWORD '$APP_PASSWORD';
    END IF;
END
\$\$;
SELECT 'CREATE DATABASE $APP_DB OWNER $APP_USER'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = '$APP_DB')\gexec
SELECT 'CREATE DATABASE gde_test OWNER $APP_USER'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'gde_test')\gexec
EOSQL

echo "postgres-init: role $APP_USER + databases $APP_DB / gde_test ready."
