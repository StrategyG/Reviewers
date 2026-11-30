# GDE production image (P8, docs/MCP_ROADMAP.md Track B).
#
# Build:  docker build -t gde:test .
# Run:    docker compose up -d          (see docker-compose.yml)
#
# Notes:
# - Python 3.12-slim, single stage (the app has no build step); the
#   frontend has its own image (frontend/Dockerfile, profile
#   `frontend` in Compose — Phase 0 placeholder, opt-in only).
# - Runs as non-root user `gde`; storage/backups live on volumes,
#   never inside the image layer.
# - No secrets are baked in: DATABASE_URL / APP_SECRET_KEY /
#   REDIS_URL come from the environment (Compose reads .env).
#   The app fail-fasts in production (APP_ENV=production) with the
#   default secret — set a real one before deploying.
# - HEALTHCHECK hits /health (P5): "ok" only when PostgreSQL
#   answers SELECT 1. The entrypoint runs `alembic upgrade head`
#   before starting the API/worker, so a fresh volume self-migrates.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd -r gde && useradd -r -g gde -d /app gde \
    && apt-get update -o Acquire::Languages=none \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY alembic/ ./alembic/
COPY alembic.ini ./
COPY scripts/ ./scripts/
COPY CHANGELOG.md README.md ./

RUN mkdir -p /app/storage /app/backups \
    && chown -R gde:gde /app

USER gde

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

ENTRYPOINT ["scripts/docker-entrypoint.sh"]
CMD ["api"]
