# GDE Runbook — deployment + recovery (P8)

How to bring up, verify, back up, restore, and debug the Generative
Document Engine on a fresh machine, from this file alone. If a step
here fails on a fresh machine, the runbook is wrong — fix the
runbook in the same PR as the code change.

## 0. What runs where

| Piece | Process | Port | State |
|---|---|---|---|
| API + MCP-over-HTTP | `uvicorn app.main:app` | 8000 | PostgreSQL |
| Batch worker | `python -m app.worker` | — | PostgreSQL (checkpoint) + Redis (wake-up) |
| MCP stdio (local dev) | `python -m app.mcp_server` | stdio | PostgreSQL |
| PostgreSQL 16 | `postgres` | 5432 | `gde` database (source of truth) |
| Redis 7 | `redis-server` | 6379 | queue only — losing Redis loses no jobs |
| Frontend (placeholder, Phase 0) | `npm start` | 3000 | none (opt-in Compose profile) |

MCP endpoint (production path): `http://<host>:8000/mcp`
(streamable HTTP, JWT or `gde_` agent-token auth — see
`docs/MCP.md`). The stdio entrypoint is for local development and
for the `custom.gde` connector only.

Secrets: `APP_SECRET_KEY`, `DATABASE_URL`, `GEMINI_API_KEY` (if a
live provider is used) live in `.env` — never in git, never in an
image layer. In production (`APP_ENV=production`) the app refuses
to start with the default secret (fail-fast, PR #1).

## 1. Fresh machine — Path A: Docker Compose (recommended)

Prerequisites: Docker Engine + Compose v2, git, ~2 GB free disk.

```bash
git clone <repo-url> generative-document-engine
cd generative-document-engine
cp .env.example .env   # then fill in APP_SECRET_KEY (openssl rand -hex 32)
                        # and GDE_APP_PASSWORD / POSTGRES_PASSWORD
docker compose config -q        # validates the Compose file
docker compose up -d --build    # api + worker + postgres + redis
docker compose ps               # all four (healthy)
curl -fsS localhost:8000/health # {"status": "ok", "database": "ok", ...}
```

First boot: the postgres container creates the `gde_app` role +
`gde`/`gde_test` databases (`docker/postgres-init/`); the api and
worker containers run `alembic upgrade head` before starting, so a
fresh volume self-migrates. Seed the admin + templates once:

```bash
docker compose exec api python -m app.scripts.seed_admin
docker compose exec api python -m app.scripts.seed_templates
```

Verify the MCP endpoint answers (needs a JWT — log in first — or
an agent token; see `docs/MCP.md` § "Agent tokens (P6)"):

```bash
curl -fsS localhost:8000/health
docker compose exec api python -m app.mcp_server --help  # stdio entrypoint exists
```

Frontend (placeholder, opt-in only):

```bash
docker compose --profile frontend up -d --build
curl -fsS localhost:3000/
```

## 2. Fresh machine — Path B: bare metal (local VM)

This is the path proven on 30 Nov 2026 after a VM replacement
wiped PostgreSQL/Redis. Use it when Docker is unavailable.

```bash
# 0. If apt is slow/broken, point sources at archive.ubuntu.com only:
#    /etc/apt/sources.list.d/ubuntu.sources -> URIs: http://archive.ubuntu.com/ubuntu
sudo apt-get update -o Acquire::Languages=none
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y postgresql redis-server
# 1. Start Postgres; the fresh install has no password for postgres:
sudo service postgresql start
sudo -u postgres psql -c "ALTER USER postgres PASSWORD 'postgres';"
# 2. Repo + env:
git clone <repo-url> generative-document-engine
cd generative-document-engine
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in APP_SECRET_KEY + DATABASE_URL (see .env.example)
# 3. Role + databases (idempotent):
scripts/setup_db.sh
# 4. Migrate + seed:
.venv/bin/alembic upgrade head
.venv/bin/python -m app.scripts.seed_admin
.venv/bin/python -m app.scripts.seed_templates
# 5. Redis + services:
redis-server --daemonize yes --port 6379
REDIS_URL=redis://127.0.0.1:6379/0 .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 &
REDIS_URL=redis://127.0.0.1:6379/0 .venv/bin/python -m app.worker &
# 6. Verify:
curl -fsS localhost:8000/health
GDE_MCP_USER_EMAIL=admin@example.com \
  ~/workspace/custom-connectors/custom.gde/bin/client.py list-tools | head -5
```

Known gotchas (all bitten before, all in this file so they stay
fixed): `.env` does NOT carry `REDIS_URL` — pass it explicitly to
uvicorn/worker/stdio or generation runs synchronously in-process;
`pgserver` (pip) is a fallback only if apt PostgreSQL is
unavailable; the test suite uses a separate `gde_test` database.

## 3. Backup & restore

```bash
scripts/backup_db.sh                 # pg_dump + storage tarball, both
                                     # backups/gde-<ts>.sql.gz +
                                     # backups/storage-<ts>.tar.gz
                                     # (+ .sha256 each; keeps last 7)
scripts/backup_db.sh --test-restore  # restore drill (see §4)
```

Real restore (data loss in `gde` — read twice, run once):

```bash
# 1. Stop api + worker (Compose: docker compose stop api worker)
# 2. Restore the database (as the postgres superuser):
gunzip -c backups/gde-<ts>.sql.gz | sudo -u postgres psql -d gde -v ON_ERROR_STOP=1 -q
# 3. Restore file storage (overwrites storage/ — that is the point):
rm -rf storage && mkdir storage && tar -xzf backups/storage-<ts>.tar.gz
# 4. Restart api + worker; verify with §5.
```

## 4. Restore drill (release checklist — P8 acceptance)

Run before every release, and after any backup-script change.
The drill must pass on a scratch database; it never touches the
live `gde` database or live `storage/`.

```bash
scripts/backup_db.sh                 # fresh backup pair
scripts/backup_db.sh --test-restore  # expect: "Restore test PASSED"
```

Expected output: checksum verifies for both files, scratch DB
`gde_restore_test` restores, table counts + `alembic_version`
print, storage snapshot file count matches live storage, scratch
DB is dropped, `Restore test PASSED` prints. Any failure blocks
the release — do not ship with a failing drill.

Fresh-checkout drill (proves the runbook, not just the backup):
clone the repo to `/tmp`, follow §1 or §2 from the runbook alone
(no notes from memory), and reach a working MCP endpoint
(`list-tools` returns the tool list). If a step is missing from
the runbook, the drill found a runbook bug — fix the runbook.

## 5. First-run verification (smoke)

```bash
curl -fsS localhost:8000/health            # status ok, database ok
curl -fsS localhost:8000/metrics -H "Authorization: Bearer <operator-token>" | head
# MCP (stdio, local): list-tools shows the tool list incl. get_tool_versions
# MCP (HTTP): POST /mcp with a valid token, list_tools -> the tool list
```

## 6. Common failures — what to check first

| Symptom | Check first |
|---|---|
| API exits / 500 on every call | `DATABASE_URL` in `.env`; `pg_isready`; `alembic upgrade head` ran (see `alembic_version`) |
| `password authentication failed for user "postgres"` | Fresh VM: `ALTER USER postgres PASSWORD 'postgres'` (§2 step 1) |
| Jobs stuck QUEUED | Redis up? (`redis-cli ping`); worker running? (`ps aux \| grep app.worker`); `REDIS_URL` set on BOTH api and worker |
| MCP server exits code 2 | `GDE_MCP_USER_EMAIL` unset or user not seeded — `seed_admin` |
| MCP tool call `[forbidden]` | Project role (READ/WRITE/OWNER) or agent-token scope (`read` vs `write`) |
| MCP HTTP 401 | Missing/expired JWT or `gde_` token; token revoked? (`list_agent_tokens`) |
| Generation `provider_not_configured` | No provider key configured — by design; set `AI_PROVIDER` + key, never mock content |
| Generation `rate_limited` | P4 budget exhausted (per-project daily token budget or hourly tool-call limit); check `provider_usage` / audit `RATE_LIMITED` |
| Drive upload `failed`/`disabled` | Service-account JSON + folder ID unset, or folder not shared with the service account (export ZIP itself is unaffected) |
| `docker compose up` fails: port in use | Another api/worker on :8000 — `docker compose ps`, `ss -ltnp \| grep 8000` |
| OOM / container killed | Host RAM: the stack wants ~1 GB free; run `docker stats`; drop the `frontend` profile first |

## 7. Rollback

- Code: `git revert <merge-commit>` on main, or re-deploy the
  previous image tag. Migrations are forward-only by policy —
  `alembic downgrade -1` exists but is a manual, reviewed action,
  never automatic, and must be rehearsed against a scratch DB
  first (the drill in §4).
- Data: restore from the newest backup pair (§3). A rollback never
  deletes backups.

## 8. What this runbook does NOT cover

- Live provider keys (Gemini): obtain from the user, store in
  `.env` / the vault, never in git or chat. Provider-live
  verification is a separate gate (NOT_VERIFIED until observed).
- Cloud/VPS deployment beyond Compose: R3.5 — see
  `docs/DEPLOYMENT.md` (single VPS + cloud checklists; the
  Compose file is the same on every target).
- Frontend production hardening: the frontend is a Phase 0
  placeholder; do not present it as the production UI.
