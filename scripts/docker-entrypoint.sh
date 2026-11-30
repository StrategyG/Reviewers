#!/usr/bin/env sh
# GDE container entrypoint (P8).
#
# Usage: scripts/docker-entrypoint.sh {api|worker|migrate}
#   api     — alembic upgrade head, then uvicorn (default)
#   worker  — alembic upgrade head, then python -m app.worker
#   migrate — alembic upgrade head only, then exit
#
# Runs as the `gde` user inside the image. Migrations are idempotent
# (Alembic tracks applied revisions), so restarting a container is
# safe. The database must be reachable (Compose waits for the
# postgres healthcheck before starting api/worker).
set -eu

MODE="${1:-api}"

case "$MODE" in
    api|worker|migrate)
        ;;
    *)
        echo "Usage: $0 {api|worker|migrate}" >&2
        exit 2
        ;;
esac

echo "gde-entrypoint: running migrations (alembic upgrade head) ..."
alembic upgrade head

case "$MODE" in
    migrate)
        echo "gde-entrypoint: migrations done."
        ;;
    api)
        echo "gde-entrypoint: starting API on :8000 ..."
        exec uvicorn app.main:app --host 0.0.0.0 --port 8000
        ;;
    worker)
        echo "gde-entrypoint: starting batch worker ..."
        exec python -m app.worker
        ;;
esac
