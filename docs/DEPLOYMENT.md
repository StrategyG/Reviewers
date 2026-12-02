# Deployment Targets — Generative Document Engine (R3.5, Fase 5)

Three targets, one stack: the same `docker-compose.yml` (api,
worker, postgres:16, redis:7; frontend behind the `frontend`
profile — a Phase 0 placeholder, not the production UI) runs on
all three. What changes per target is the environment, the
networking, and the operations around it — never the application
code. Configuration is env-based in every case (`.env`, see
`.env.example`); no secret is ever baked into an image or
committed to git.

The runbook (`docs/RUNBOOK.md`) is the step-by-step for bringing
a machine up; this file is the per-target checklist of what must
be true before the machine counts as deployed. The release
checklist (`docs/RELEASE_CHECKLIST.md`) gates every release
across all targets.

## Target 1 — Local Docker (development / this VM)

The reference path. One command from a fresh checkout:

```bash
cp .env.example .env   # fill in APP_SECRET_KEY (openssl rand -hex 32)
docker compose config -q
docker compose up -d --build    # api + worker + postgres + redis
docker compose ps               # all four (healthy)
curl -fsS localhost:8000/health # {"status": "ok", "database": "ok", ...}
```

Checklist:

- [ ] Docker Engine + Compose v2 installed.
- [ ] `.env` filled in (APP_SECRET_KEY real; POSTGRES_PASSWORD /
      GDE_APP_PASSWORD changed from the Compose defaults if the
      ports are reachable beyond localhost).
- [ ] `docker compose ps` shows postgres + redis + api healthy and
      worker healthy (heartbeat age — R3.1; the worker has no HTTP
      server, so its healthcheck reads the liveness file the
      worker thread writes, not `/health`).
- [ ] Admin + templates seeded once (`docker compose exec api
      python -m app.scripts.seed_admin` /
      `... seed_templates`).
- [ ] Scheduled backup installed (`scripts/schedule_backup.sh`;
      verify with `systemctl list-timers gde-backup.timer`).
- [ ] Restore drill passes before first use
      (`scripts/backup_db.sh --test-restore`).

### Sandboxed VM (this dev VM) — verified limitation

`docker compose up` **cannot run on this VM**, verified
2 Des 2026 (4 pull attempts, 2 images). Two independent blocks:

1. **No bridge networking.** The sandbox denies the syscalls
   `dockerd` needs: default start fails with `iptables: Failed
   to initialize nft: Operation not permitted`, and even
   `--iptables=false` fails with `Failed to create bridge docker0
   via netlink: operation not permitted`. The daemon only starts
   with `--iptables=false --bridge=none` — which leaves no
   inter-container network for the Compose stack.
2. **No registry blob downloads.** With the daemon up and the
   runtime egress proxy configured, the registry API answers
   (`registry-1.docker.io/v2/` → 401, as expected unauthenticated)
   but every layer-blob download from
   `production.cloudfront.docker.com` fails with `TLS handshake
   timeout` (hello-world and alpine:3.20, repeated). No image can
   be pulled, so `docker build` and `docker compose up` cannot run
   here — regardless of the network flags.

Consequence: on this VM, R3.1 is verified only up to
`docker compose config -q` (passes) plus the config-level tests
(`tests/test_fase5_ops.py`). The full `docker compose up` must be verified on a normal host (a VPS or a cloud VM, Target 2/3) and its result recorded in the release notes. Do not claim the stack "runs in Docker" from this VM's evidence alone.
The stack's RAM appetite is likewise unmeasured here (RUNBOOK's
"~1 GB free" is P8's estimate, not a measurement).

## Target 2 — Single VPS (supported production path)

Same Compose file on one Ubuntu 24.04 host. This is the
supported production path: everything the app needs (Postgres,
Redis, api, worker) lives on the one machine, and the VPS is
just a normal host — no sandbox limits apply.

Checklist (in order):

- [ ] Host: Ubuntu 24.04, Docker Engine + Compose v2 installed
      from Docker's own apt repo (not the distro's stale package),
      daemon running (`docker info` answers).
- [ ] Firewall: only the ports you intend to serve are open
      (e.g. `ufw allow 22/tcp` + `80/tcp` + `443/tcp`); 8000/3000
      are NOT exposed directly — the API sits behind a reverse proxy
      (Caddy or nginx) that terminates TLS. If the API must
      be reached directly, bind it to localhost and use an SSH
      tunnel instead.
- [ ] Reverse proxy + TLS: Caddy (`reverse_proxy localhost:8000`,
      automatic HTTPS) or nginx + certbot; `/health` answers
      through the proxy.
- [ ] Repo + env: clone, `cp .env.example .env`, set real values
      (`APP_SECRET_KEY` ≥ 32 chars, `POSTGRES_PASSWORD`,
      `GDE_APP_PASSWORD`, provider key if a live provider is used).
      `APP_ENV=production` so the app fail-fasts on a default
      secret (PR #1).
- [ ] `docker compose up -d --build`; `docker compose ps` all
      healthy; seed admin + templates; `curl` the public `/health`.
- [ ] Scheduled backup installed on the host
      (`scripts/schedule_backup.sh` — systemd timer, daily) and a
      manual run + `--test-restore` drill pass on the VPS before
      first real use. Backups live in `backups/` on the host disk;
      copy them off-host (e.g. `rsync` to another machine) — a
      backup on the same disk as the database is not a disaster
      recovery plan.
- [ ] Log rotation for the containers (`docker compose logs` grows
      unboundedly without it — set a `logging` `max-size`/`max-file`
      in an override file, or a host logrotate rule).
- [ ] Updates: a written cadence for `apt upgrade` + image rebuilds
      (`docker compose pull && docker compose up -d --build`),
      each followed by the release checklist (suite + drill).

## Target 3 — Cloud (Compose on a cloud VM + managed services)

Cloud here means the same stack on rented infrastructure, not a
redesign: there are no Terraform/Kubernetes manifests in this
repo, and none are claimed. Two shapes are supported:

### 3a. Compose on a cloud VM

Identical to Target 2, on any provider's VM (the VPS checklist
above applies verbatim). The only cloud-specific items:

- [ ] Security group / firewall rules mirror the VPS firewall
      (only 22/80/443 in; 8000/3000 not public).
- [ ] Persistent disk for the Docker volumes (the named volumes
      `gde-postgres`, `gde-redis`, `gde-storage`, `gde-backups`
      must survive a VM stop/start — verify with a stop/start
      cycle before first real use).
- [ ] Backups copied off the VM (object storage or another region)
      on a schedule, not just on the VM's own disk.

### 3b. Managed Postgres / Redis + Compose for app services

Same `docker-compose.yml`, but `postgres`/`redis` are replaced by
managed services and the app containers point at them:

- [ ] `DATABASE_URL` points at the managed Postgres (SSL required;
      the managed instance must allow the app host). The
      `docker/postgres-init/` step is skipped — create the `gde_app`
      role + `gde`/`gde_test` databases in the managed console
      (same SQL as `01-create-app-role.sh`).
- [ ] `REDIS_URL` points at the managed Redis (TLS + auth if the
      provider requires it; the app reads `REDIS_URL` verbatim).
- [ ] In `docker-compose.yml`, the `postgres`/`redis` services are
      removed (or left stopped) and the `depends_on: service_healthy`
      conditions on them are dropped — an override file
      (`docker-compose.override.yml`, gitignored) is the place for
      that, never an edit to the shipped file.
- [ ] Backups: the managed service's own snapshots PLUS
      `scripts/backup_db.sh` against the managed DB (it only needs
      `DATABASE_URL` + `pg_dump` on the host) — the script's
      storage tarball still covers `storage/`, which stays local to
      the app host.
- [ ] The restore drill (`--test-restore`) still runs against the
      managed DB's backup pair; the scratch DB is created in the
      managed instance (the script needs a superuser connection —
      use the managed instance's admin role for the drill, not the
      app role).

### What cloud does NOT mean (scope)

- No multi-host / multi-region topology, no Kubernetes, no
  auto-scaling: the app is a single api + worker pair and the
  roadmap does not ask for more. If that changes, it is a new
  roadmap item, not a quiet extension of this file.
- No hosted MCP endpoint run by this project: whoever operates a
  target operates its `/mcp` endpoint and its agent tokens (P6).
