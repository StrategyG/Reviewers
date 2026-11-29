# GDE & MCP Service — Production Deployment and Recovery Runbook (P8)

This runbook takes a fresh Linux VM (with Docker Engine and Docker Compose v2) to a verified, working Generative Document Engine (GDE) API + MCP streamable-HTTP endpoint and covers backup/restore drills and failure triage.

## 1. Fresh VM Deployment (Step-by-Step)

1. Clone the repository and enter the directory:
   ```bash
   git clone <your-repo-url> gde && cd gde
   ```
2. Create `.env` with a strong production secret (>= 32 random characters):
   ```bash
   cat <<'EOF' > .env
   APP_ENV=production
   APP_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')
   POSTGRES_USER=gde_app
   POSTGRES_PASSWORD=replace-with-strong-db-password
   POSTGRES_DB=gde
   GDE_PORT=8000
   MCP_ALLOWED_HOSTS=["localhost","localhost:*","127.0.0.1","127.0.0.1:*"]
   EOF
   ```
   > Replace `MCP_ALLOWED_HOSTS` with your public hostname (and port if non-standard) before exposing behind a reverse proxy.
3. Start the full stack (`postgres`, `redis`, `api` with `/mcp`, and `worker`):
   ```bash
   docker compose up -d --build
   ```
4. Verify health and MCP reachability:
   ```bash
   curl -fsS 127.0.0.1:8000/health
   curl -fsS 127.0.0.1:8000/metrics | head -n 20
   # Expect HTTP 401 {"detail":"missing bearer token"} on unauthenticated /mcp
   curl -i -X POST 127.0.0.1:8000/mcp
   ```
5. Register an operator user and verify authenticated MCP `initialize`:
   - Register via `POST /api/v1/auth/register`, log in via `POST /api/v1/auth/login` to obtain a JWT Bearer token, then call `POST /mcp` with `Authorization: Bearer <token>` and `Accept: application/json, text/event-stream`.

## 2. Backup and Restore Drill (R3.4)

All MCP-relevant persistent state (users, projects, plans, documents, revisions, approvals, jobs, dead-letter records, and audit events) lives in PostgreSQL.

- **Scheduled backup:** Run `scripts/backup_db.sh` (or `pg_dump --format=custom`) and snapshot the `/app/storage` volume.
- **Release restore drill (required before every production release):**
  ```bash
  PGHOST=127.0.0.1 PGPORT=5432 PGUSER=gde_app SOURCE_DB=gde bash scripts/restore_drill.sh
  ```
  The drill dumps the live database, verifies the SHA-256 checksum, restores into a temporary scratch database, confirms `alembic_version` and core table row counts (`users`, `projects`, `documents`, `document_revisions`, `generation_jobs`, `audit_events`), drops the scratch database, and exits `0` with `RESTORE DRILL PASS`.

## 3. Common Failures — What to Check First

| Symptom | First Check | Resolution |
|---|---|---|
| `401 Unauthorized` on `/mcp` | Confirm `Authorization: Bearer <JWT>` header and check whether token expired or was revoked. | Re-authenticate via `/api/v1/auth/login` or rotate agent token. |
| `421 Misdirected Request` on `/mcp` | Inspect incoming `Host` header vs `MCP_ALLOWED_HOSTS` env var. | Add the exact hostname (and `host:*` if port varies) to `MCP_ALLOWED_HOSTS` and restart `api`. |
| `/health` returns `degraded` (`database: error`) | Check `docker compose logs postgres` and `DATABASE_URL`. | Verify Postgres healthcheck and run `docker compose exec api alembic upgrade head`. |
| Batch jobs run synchronously instead of queued | Check `REDIS_URL` and `docker compose logs redis`. | Ensure `redis` service is healthy and `worker` container is running (`docker compose ps`). |
| Jobs piling up in dead-letter queue | Inspect dead-letter records via MCP `list_dead_letters` or worker CLI. | Fix root cause (e.g., provider error), then manually requeue; never auto-retry dead-letter jobs. |
| `rate_limited` / budget hard stop | Check `/metrics` and project token/cost usage. | Review budget ceiling with project owner before raising limits. |

## 4. Release Checklist

- [ ] `APP_ENV=production` and `APP_SECRET_KEY` >= 32 random chars
- [ ] `docker compose ps` shows `postgres`, `redis`, `api`, `worker` all healthy/running
- [ ] `/health` returns `{"status":"ok","database":"ok"}`
- [ ] `scripts/restore_drill.sh` exits `0` with `RESTORE DRILL PASS`
- [ ] All hard invariants verified: generated outputs stay `DRAFT`, no auto-approval, no auto-release, no auto-merge
