# Changelog — Generative Document Engine

Tool-version history (P7). Every tool-version bump gets one entry
here, in the same PR as the change. See
`docs/MCP_TOOL_VERSIONS.md` for the policy.

## Unreleased

- **R1.6/R1.8 — worker watchdog + bulk job operations (PR #23, wired).**
  One new tool at `1.0.0` (`stable`): `bulk_job_action` (write,
  `WRITE_TOOLS` 34 → 35; 53 tools total). The worker starts a
  `WatchdogLoop` (sweep every `WORKER_WATCHDOG_INTERVAL_SECONDS`,
  default 60s; stale threshold `worker_stale_running_minutes`,
  default 15 min) that reconciles orphaned RUNNING jobs and promotes
  due retries. `bulk_job_action` pauses/resumes/cancels a project's
  jobs in one audited action (terminal jobs never mutated, resume
  re-enqueues on the project queue, cancel sets `cancel_requested`
  so an in-flight batch stops at the next checkpoint). No breaking
  changes — every other tool keeps its name and signature.

- **M8 — progress + cancellation (PR #18, wired).** Two new tools
  at `1.0.0` (`stable`): `get_progress` (read) and `request_cancel`
  (write, `WRITE_TOOLS` 33 → 34). Worker reports progress per
  document / per section; `request_cancel` stops a running batch at
  the next checkpoint; unfinished documents of a cancelled job are
  excluded from exports. No breaking changes — every other tool
  keeps its name and signature.

## 1.0.0 — P7/P8 (PR #25, 30 Nov 2026)

- **P7 — tool versioning (baseline).** All 47 MCP tools stamped
  `1.0.0` (`stable`) in their `meta.tool_version`; new read-only
  tool `get_tool_versions` returns the version manifest. Client
  pinning is a client-side check (`is_compatible`: same MAJOR,
  actual >= pinned). No breaking changes in this release — every
  tool keeps its pre-P7 name and signature.
- **P8 — deployment + recovery.** Production `Dockerfile` +
  `docker-compose.yml` (api, worker, postgres:16, redis:7; MCP
  endpoint `http://localhost:8000/mcp`; frontend as opt-in profile
  — Phase 0 placeholder only). `scripts/backup_db.sh` now backs up
  `storage/` alongside the database (same timestamp, retention 7)
  and the restore drill verifies the storage snapshot too.
  New `scripts/setup_db.sh` (idempotent role/database setup) and
  `docs/RUNBOOK.md` (fresh-machine setup, backup/restore, restore
  drill, common failures). CI `docker` job
  (`docker compose config` + image builds) — staged in
  `.github/workflows/ci.yml`, lands via GitHub web UI (the PAT
  lacks the `workflow` scope needed to push workflow files).
