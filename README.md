# Generative Document Engine

Domain-neutral workspace that turns project briefs and source material
into structured, validated, versioned text-document packages for
downstream human or generative workflows.

> Spec: `~/workspace/user/files/GENERATIVE_DOCUMENT_ENGINE_MASTER_BUILD_PROMPT_1_v8dq.md`
> (single source of truth, §0–§18). This repo implements it in phases
> (§15). **Phase 0, Fase 1, Fase 2, Fase 3, Fase 4, and Fase 5 are complete** — see
> `IMPLEMENTATION_PLAN.md` and `REQUIREMENTS_TRACEABILITY.md`. The MVP is
> usable end-to-end (§17): project → brief → sources → approved plan →
> ≥3 generated documents → validation → revision → human approval →
> immutable ZIP readable outside the application.
>
> Future work: [`ROADMAP.md`](ROADMAP.md) — the autonomous-engine roadmap
> (R1–R5), with hard invariants, sequencing, and non-goals.

**Scope boundary (spec §2):** text documents only. No image/audio/video/
3D generation, no downstream production execution, no automatic approval.

## Deployment status (honest)

- **Stack:** FastAPI + PostgreSQL 16 + Redis 7 (queue wake-up only) +
  batch worker; MCP over streamable HTTP (`/mcp`) and stdio. Frontend
  is a Phase 0 placeholder (opt-in Compose profile), not a production UI.
- **Deploy path:** `docker compose up -d --build` (api + worker +
  postgres + redis, healthchecks, self-migrating entrypoint) or the
  bare-metal path — both in `docs/RUNBOOK.md`, including backup,
  restore drill, and rollback (§3–§4, §7).
- **Secrets:** production (`APP_ENV=production`) fail-fasts on the
  shipped default signing secret or one shorter than 32 characters.
  Compose database/dev-secret defaults are loopback-dev only; set real
  values before any non-loopback deployment (see `SECURITY.md`).
- **MCP tool versioning (P7):** implemented — every tool carries
  `meta.tool_version`/`status`, registry in `app/mcp/tool_versions.py`,
  policy in `docs/MCP_TOOL_VERSIONS.md`. Pinning is client-side; the
  MCP protocol has no server-side version negotiation.
- **Scheduled backup:** `scripts/backup_db.sh` (DB + storage, checksums,
  keeps last 7 pairs) plus ready-to-install units in `deploy/`
  (systemd timer or cron example). Scheduling is an operator install
  step, not active by default.
- **Live AI provider: NOT VERIFIED.** Adapters for Gemini and
  OpenAI-compatible providers exist; without a configured key,
  generation fails with `provider_not_configured` (never mock content).
  A live provider run requires the operator's own key and is a
  separate verification gate.

## Stack

| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3.12 + FastAPI | Spec §4 baseline; typed, async-ready, OpenAPI built in |
| Validation | Pydantic v2 | Spec §4; request/response + domain validation |
| ORM / migrations | SQLAlchemy 2.0 + Alembic | Spec §4; versioned schema, autogenerate |
| Database | PostgreSQL 16 (`gde`; tests use `gde_test`) | Spec §4; full-text search later, JSONB, integrity |
| Auth | JWT Bearer (PyJWT, HS256) + bcrypt | Fase 1 decision D9; server-side role checks on every project-scoped route |
| Storage | Local filesystem adapter (`storage/`, gitignored) | Spec §4 dev adapter (D3); S3-compatible interface later |
| Frontend | React / Next.js + TypeScript | Spec §4; install attempted in Fase 2 (see below) |
| Jobs | Redis LIST queue (`redis-py`, no RQ/Celery) + `python -m app.worker`; in-process fallback when Redis is unset/unreachable | PostgreSQL job row is the checkpoint store; Redis only carries the wake-up signal (Item A roadmap) |

## Fase 2 — Document architecture (complete)

Deterministic, rule-based plan proposal (no AI provider — Fase 3 adds
adapters), editable tree, validation, approval + freeze, revision with
impact report. See `IMPLEMENTATION_PLAN.md` §11.

| Group | Endpoints |
|---|---|
| Plans | `POST /projects/{id}/document-plans/propose` (deterministic, from active brief revision), `GET /projects/{id}/document-plans`, `GET/PATCH /document-plans/{id}`, `POST/DELETE /document-plans/{id}/nodes`, `PATCH /document-plans/{id}/nodes/{node_id}`, `POST /document-plans/{id}/nodes/{node_id}/move`, `POST/DELETE /document-plans/{id}/dependencies`, `POST /document-plans/{id}/validate` (persists a new validation run every time; returns `run_id`), `GET /document-plans/{id}/validations` (stored runs, newest first), `GET /document-plans/{id}/validations/{run_id}` (run + full per-node findings), `POST /document-plans/{id}/approve` (OWNER/ADMIN only; persists the justifying validation run as approval evidence), `POST /document-plans/{id}/revise` (new DRAFT v+1), `GET /document-plans/{id}/impact`, `GET /document-plans/{id}/history` |

Plan rules (`app/domain/rules.py`, ruleset `plan-ruleset-1.0`):
unique node/document IDs and paths; purpose, reader, format, required
sections, and acceptance criteria mandatory; mandatory dependencies
must resolve (dangling = FAIL); dependency cycles = FAIL unless every
edge is explicitly `ITERATIVE`; the plan must cover every explicitly
requested deliverable; fragmentation (>20 nodes) and orphan nodes are
warnings, not failures. Approved plans are immutable — any mutation
returns **409** and points at `/revise`; approving a revision marks the
previous approved version **SUPERSEDED**. Dependencies reference nodes
by stable `node_id` string (not FK) so a dangling reference can be
stored and reported by the validator (decision D13).

## Fase 3 — Generation (complete)

Two honest, separate engines (no AI provider is configured for the
MVP, and none is faked):

- **Template engine (default, `engine=TEMPLATE`)** — the deterministic
  `LocalDraftGenerator` (`app/services/local_draft.py`) assembles
  Markdown from the pinned template, plan node, active brief revision,
  quoted source passages (with exact locators), and already-generated
  upstream revisions. Every output is labelled `TEMPLATE_DRAFT` in its
  front matter, body, and job record. Missing information is marked
  `NEEDS_INPUT` / `NOT_VERIFIED` / `ASSUMPTION` / `UNRESOLVED_REFERENCE`
  — never invented. Claims are tagged `[SOURCE_FACT]`,
  `[USER_REQUIREMENT]`, `[INFERENCE]`, `[RECOMMENDATION]`, or
  `[GENERATED_PROPOSAL]`.
- **Provider engine (`engine=PROVIDER`)** — provider-neutral adapter
  interface (`app/infra/providers/base.py` + registry). With no
  provider configured it fails with a clear **503
  `provider_not_configured`** error and creates no content and no
  revision. Adapters expose identity, capabilities, limits, usage,
  request ID, and normalized errors; transient errors are retried
  (bounded, max 3 attempts), deterministic/config errors are not.
  The first real adapter is **Gemini** (`app/infra/providers/gemini.py`,
  REST `generateContent`, default model `gemini-3.6-flash`):
  `AI_PROVIDER=gemini`, `AI_MODEL`, `GEMINI_API_KEY` (preferred) or
  `GOOGLE_API_KEY` — key sent only as the `x-goog-api-key` header,
  never in a URL or log. `GEMINI_API_BASE_URL` overrides the endpoint
  only for local stub smoke tests. Provider-backed semantic review
  (`semantic_mode="provider"`) returns advisory layer-E findings
  (`E-PROVIDER-*`, always `NOT_VERIFIED`). Live calls to real Gemini
  are NOT yet verified (no key available); the adapter is tested
  against a local stub + `httpx.MockTransport`. See
  `IMPLEMENTATION_REPORT.md` (Roadmap addendum, 29 Nov 2026).

| Group | Endpoints |
|---|---|
| Templates | `POST/GET /templates`, `GET /templates/{id}`, `POST/GET /templates/{id}/revisions`, `GET .../revisions/{version}` |
| Schemas | `POST/GET /schemas`, `GET /schemas/{id}`, `POST/GET /schemas/{id}/revisions` |
| Documents | `POST /document-plans/{id}/nodes/{node_id}/documents`, `GET /projects/{id}/documents`, `GET /documents/{id}`, `GET /documents/{id}/revisions`, `GET .../revisions/{version}` |
| Generation | `POST /documents/{id}/generate` (modes CREATE/REVISE/EXPAND/SUMMARIZE/TRANSFORM/RECONCILE/REGENERATE_SECTION), `POST /documents/{id}/revise`, `POST /document-plans/{id}/generate-batch` |
| Jobs | `GET /jobs/{id}`, `GET /projects/{id}/jobs`, `POST /jobs/{id}/pause`, `POST /jobs/{id}/resume`, `POST /jobs/{id}/cancel` |
| Brief | `POST /projects/{id}/brief/complete` (explicit COMPLETE; saving a brief also auto-sets COMPLETE when purpose + audience + scope + ≥1 deliverable + name/free-text are present — D19) |

Rules that matter:

- Generation requires an **APPROVED plan** (409 otherwise), unless the
  caller explicitly passes `allow_unapproved_plan=true`, which is
  recorded on the job.
- Every generate creates a **new immutable `DocumentRevision`
  (version+1, always DRAFT)** with full provenance (brief/plan/template/
  schema versions, source refs + locators, upstream revision IDs, job
  ID, instruction, markers). A failed job creates **no revision** and
  never touches an existing (possibly approved) revision. The generator
  **never creates an Approval** — new revisions are always unapproved.
- **Batch** runs in topological dependency order, checkpoints to the DB
  after every document, supports pause/resume/cancel between documents
  (`stop_after` pauses after N documents), skips dependents of a failed
  document, and resumes/reruns only failed items without repeating
  successes. With `REDIS_URL` set and reachable, a new batch job is
  created `QUEUED` and processed by a separate worker process (see
  "Batch worker (Redis)" below); without Redis — unset URL or
  unreachable server — the job runs synchronously in-process exactly
  as before (fallback, no behaviour change).
- **Templates/schemas are versioned** (project override > workspace >
  global, D20 generic fallback to `general-report`); updating a
  template never rewrites an existing document — documents pin the
  template/schema version they were generated with. **Scope isolation
  (PR #1):** PROJECT templates are readable only by members of that
  project, WORKSPACE templates only by the workspace owner / members
  of its projects, GLOBAL templates by everyone; cross-project access
  is 404. Creating a GLOBAL template/schema via the API is **disabled**
  in the MVP (403, "GLOBAL templates disabled until global-admin role
  exists") — the built-in GLOBAL templates are seeded by
  `seed_templates.py` only.
- **Post-generation pipeline**: front-matter parse → required-section +
  front-matter checks → duplicate-heading check → reference resolution
  → save draft revision + provenance + job record. A deterministic
  validation failure fails the job with no revision and no retry.
- Seeded built-ins (via `alembic upgrade head` + `python -m
  app.scripts.seed_templates`, idempotent): templates `general-report`
  and `technical-specification`, schema `document-schema`.
- Frontend (minimal, real API calls only): `/` login, `/projects`,
  `/projects/[id]` (brief editor, plan tree + approve, document list
  with Generate/Revise + content view, batch generate, job status with
  pause/resume/cancel). `next build` passes; `tsc --noEmit` clean.
  A real generated example is in `examples/sample-generated-user-guide-v1.md`.

## Fase 4 — Validation, revision, approval (complete)

Deterministic validation first, persisted as `ValidationRun` +
`ValidationFinding` (ruleset `validation-ruleset-1.0`, D21); semantic
review is a labelled heuristic advisory layer (ruleset
`semantic-advisory-1.0`, D22) — advisory findings are always
`NOT_VERIFIED`, never a deterministic PASS, and the provider-backed
path returns a clear **503 `provider_not_configured`** when no provider
is configured instead of a fake review.

| Group | Endpoints |
|---|---|
| Validation | `POST /documents/{id}/validate` (persists a new run every time; `semantic_mode=advisory` default, `provider` = 503 without a provider), `GET /documents/{id}/validations`, `GET /documents/{id}/validations/{run_id}` (filter findings by severity / status / rule / target), `GET /projects/{id}/validations`, `GET /projects/{id}/readiness` |
| Reviews | `POST /documents/{id}/submit-review` (assigns a reviewer to the exact revision; document → IN_REVIEW), `POST /reviews/{id}/decision` (`APPROVE` / `REQUEST_CHANGES` / `COMMENT` — assigned reviewer or OWNER/ADMIN only), `GET /reviews/{id}`, `GET /documents/{id}/reviews`, `GET /projects/{id}/reviews?pending_only=true`, `GET /projects/{id}/approvals` (with computed `is_current`) |
| Waivers | `POST /projects/{id}/waivers` (OWNER/ADMIN only; reason mandatory; scope FINDING / RULE / DOCUMENT — D23), `GET /projects/{id}/waivers` |
| Revisions | `GET /documents/{id}/revisions/{v1}/diff/{v2}` (unified line diff + per-section material-change summary), `GET /documents/{id}/impact` (dependents that may need review after an upstream change — D26) |
| Release gate | `POST /documents/{id}/ready-for-export` — sets READY_FOR_EXPORT only when the threshold passes (D25), otherwise **409** with the explicit blocker list |

Rules that matter:

- **Validation layers (§9):** A file/package (safe + unique paths,
  allowed extensions, UTF-8, Markdown parse sanity, JSON parse +
  schema, CSV header/row); B structure (required sections + order,
  required front matter, unresolved `[NEEDS_INPUT]` /
  `[UNRESOLVED_REFERENCE]` placeholders, required tables and length
  limits when configured); C cross-document (`DOC-xxx` and internal
  link resolution, glossary terminology conflicts, labelled-date
  conflicts, duplicate IDs/paths, mandatory dependencies, stale
  upstream pins); D source/provenance (source required when the node
  requires it, cited sources exist and are not UNTRUSTED, unsupported
  assertions and unlabeled inferences are NOT_VERIFIED, never passed);
  E semantic advisory (long sentences, near-empty sections, undefined
  terms, vague language — heuristic only, labelled).
- **Release threshold (§9):** READY_FOR_EXPORT requires a current
  revision, a validation run on that exact revision with no unwaived
  CRITICAL/MAJOR FAIL, mandatory dependencies resolved, and a valid
  Approval on the exact current revision of every approval-required
  document. Waived findings are excluded from blockers but stay listed.
- **Approvals bind to the exact revision (§10, §16-16):** approving
  creates an `Approval` on that revision; any later revision resets
  the document to DRAFT and the old approval becomes stale
  (`is_current=false`) until a human approves again. Generation never
  creates approvals.
- **Review assignment (D24):** submit-review is OWNER/ADMIN/EDITOR;
  the decision is restricted to the assigned reviewer or OWNER/ADMIN
  (unassigned reviewers and EDITORs get 403); a decided review cannot
  be decided again (409); a second pending review on the same revision
  is rejected (409).
- Frontend: `/projects/[id]/validation` (run validation, readiness
  blockers, runs + filterable findings with evidence/expected/
  explanation/recommended action) and `/projects/[id]/reviews`
  (pending reviews with decisions, approval history, waivers).
  `next build` passes (6 routes); `tsc --noEmit` clean.

## Fase 5 — Export and operations (complete)

Immutable, versioned ZIP export of the release candidate plus backup /
restore and a minimal monitoring endpoint.

| Group | Endpoints |
|---|---|
| Exports | `POST /projects/{id}/exports` (201; idempotency key repeats the original package with 200), `GET /projects/{id}/exports`, `GET /exports/{id}` (metadata + live integrity status + manifest + tree), `GET /exports/{id}/download` (ZIP + `X-Package-SHA256` header), `DELETE /exports/{id}` |
| Operations | `GET /api/v1/ops/status` (DB ok, job counts by status, queue depth, project/document/export counts, storage usage, app version) |

Rules that matter:

- **Only approved revisions export (D28):** a document exports only when
  its current revision is `APPROVED` / `READY_FOR_EXPORT` / `EXPORTED`,
  a valid approval exists on that exact revision, and the release
  threshold (`evaluate_document_readiness`) has no blockers. Required
  documents that are not ready block the export (**409** with the
  explicit blocker list); optional documents that are not ready are
  excluded and listed as excluded — never silently included. A `DRAFT`
  or unapproved revision is never exported.
- **Dynamic tree (D29, §11):** the tree follows the approved plan's node
  paths — only folders/files the plan actually needs are emitted, no
  empty placeholders. `PROJECT_OVERVIEW.md` is the overview document
  itself when the plan has an OVERVIEW node (otherwise it is not
  created). `PACKAGE_SETTINGS.json` is NOT emitted — no project-level
  export settings are stored in this version — and the omission is
  recorded in the manifest (`omitted_control_files`).
- **Real hashes (§11, §16-18, 20):** every SHA-256 in
  `PACKAGE_MANIFEST.json` is computed from the actual file bytes in the
  ZIP; `integrity.manifest_sha256` is the SHA-256 of the canonical
  manifest JSON without the `integrity` block, so anyone can recompute
  it. The ZIP is re-opened and verified (hashes, completeness, CRCs, no
  path traversal) before the package row is committed. A tampered byte
  is detected by verification.
- **Immutability (§10):** a package is never updated or overwritten. A
  re-export after a new revision is a new package version (per-project
  counter, `version+1`); the old package stays verifiable. Creating
  with the same idempotency key returns the original package (200).
- **Path safety (§11, §14, §16-19):** every ZIP entry name and document
  path is validated — absolute paths, `..` segments, drive letters,
  NUL/backslash tricks are rejected with 422, never silently rewritten.
  ZIP verification also rejects traversal entries and unlisted files.
- **Roles (D27):** create/delete need `EXPORTER`, `OWNER`, or `ADMIN`;
  any member may read/list/download. Non-members get 404, insufficient
  roles get 403.
- **Synchronous export (D27):** building a local text-only ZIP is fast,
  so `POST .../exports` returns 201 directly with the package — no job
  ID is returned. The project state becomes `EXPORTED` on success.
- **Warnings + waivers are preserved:** the manifest, the package
  snapshot, and `VALIDATION_REPORT.md` carry the warning/advisory
  findings and the waivers that applied at export time (approver,
  reason, scope, timestamp).
- **Deletion + retention policy:** `DELETE /exports/{id}` removes the
  ZIP file and the package row; the `export.deleted` audit event
  (package id, version, SHA-256, size) is retained. Audit events are
  append-only; a deleted backup file is gone — the audit log records
  only that a backup/restore happened, not the data.
- **Backup / restore (§14):** `scripts/backup_db.sh` dumps the `gde`
  database with `pg_dump` to `backups/gde-<timestamp>.sql.gz` + a
  `.sha256` checksum file (verified with `gzip -t` + `sha256sum -c`).
  `scripts/backup_db.sh --test-restore [file]` restores into a scratch
  database `gde_restore_test` (created/dropped via the `postgres`
  superuser — the app role cannot `CREATE DATABASE` — and restored as
  superuser because the dump contains `ALTER DEFAULT PRIVILEGES`
  statements owned by `postgres`), verifies table count + Alembic
  version + key row counts, then drops the scratch database. The DB
  password is passed via `PGPASSWORD`, never on a command line
  (PR #1, m8) — it never appears in the process list. Restore
  test verified 2026-11-28: 27 tables, Alembic `7de0ce8906cd`, users=1,
  projects/documents/exports=0 (dev DB held only the seeded admin).
  Retention: backups are local files in `backups/` (gitignored); keep
  the last 7, delete older ones manually.
- **Monitoring (§14):** `GET /api/v1/ops/status` reports database
  connectivity, job counts by status, queue depth
  (`QUEUED`+`RUNNING`+`RETRY_QUEUED`+`PAUSED`), counts, storage usage,
  and app version. It never includes document content, source text, or
  secrets. Authenticated users only (401 without a token).
- **Frontend:** `/projects/[id]/exports` (release-candidate list with
  readiness blockers, format choice — ZIP only in this version —,
  create immutable ZIP, package list, tree preview, blockers/warnings/
  waivers detail, download, delete). `next build` passes (7 routes);
  `tsc --noEmit` clean; `npm run dev` not run (one server at a time —
  RAM).

## Quick start

```bash
# 1. Database (PostgreSQL 16 cluster "main", port 5432, already online)
#    Database `gde`, role `gde_app` — created in Phase 0.
#    Test database `gde_test` (same cluster/role) — created in Fase 1.
#    If recreating: sudo -u postgres psql -c "CREATE ROLE gde_app LOGIN PASSWORD '<pw>';"
#                   sudo -u postgres createdb -O gde_app gde
#                   sudo -u postgres createdb -O gde_app gde_test

# 2. Environment
cp .env.example .env        # fill in the real password / secret key

# 3. Backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head

# 4. Seed the admin user (reads GDE_ADMIN_EMAIL / GDE_ADMIN_PASSWORD
#    from the environment/.env; if unset, email admin@example.com and a
#    randomly generated password written to `admin-password.txt`
#    (mode 0600) in the current directory — only the file location is
#    printed, never the password. In production
#    (APP_ENV=production) GDE_ADMIN_PASSWORD is REQUIRED.)
GDE_ADMIN_EMAIL=admin@example.com GDE_ADMIN_PASSWORD='<strong-password>' \
  .venv/bin/python -m app.scripts.seed_admin

# 5. Run (one server at a time — VM RAM is tight, ~8 GB total)
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 6. Verify
curl http://127.0.0.1:8000/health   # {"status":"ok","database":"ok"}
# OpenAPI docs: http://127.0.0.1:8000/docs
```

## Batch worker (Redis)

Batch generation is asynchronous when Redis is available, synchronous
otherwise — the same code path (`_run_batch_items`) runs the job in
both modes, so pause/resume/cancel, checkpoints, and skip-on-failure
behave identically.

```bash
# 1. Redis (local dev): sudo apt-get install -y redis-server, then start it:
redis-server --daemonize yes --port 6379 --save '' --appendonly no
redis-cli ping   # PONG

# 2. Point the app at Redis (same .env for the API server AND the worker):
#    REDIS_URL=redis://127.0.0.1:6379/0
#    REDIS_QUEUE_KEY=gde:jobs:queue        # optional, this is the default

# 3. Run the worker as a separate process (same DATABASE_URL as the API):
REDIS_URL=redis://127.0.0.1:6379/0 .venv/bin/python -m app.worker
#    --once        process a single queued job, then exit (smoke tests)
#    --timeout     BLPOP poll timeout in seconds (default 5)
#    --concurrency N jobs at once in this process (default
#                  WORKER_CONCURRENCY=1); run several worker processes
#                  for more — all of them are safe (see below).
#    SIGINT/SIGTERM stop cleanly after the in-flight jobs finish.
```

Behaviour notes:

- `POST /document-plans/{id}/generate-batch` returns **201** with the
  job `QUEUED` (worker mode) — poll `GET /jobs/{id}` for progress —
  or `SUCCEEDED`/`FAILED`/`PAUSED` (in-process mode, as before).
  Validation errors (unapproved plan, unknown node, dependency cycle)
  still fail the request immediately in both modes.
- `POST /jobs/{id}/resume` re-enqueues a `PAUSED`/`FAILED` batch job
  in worker mode (status `QUEUED`); the original run's `stop_after`
  limit is consumed on resume, so a resumed job runs to completion.
- Pause/cancel keep working while a job is queued: a worker that
  dequeues a `PAUSED`/`CANCELLED` job leaves it untouched.
- **Multi-worker (R1.1):** queues are per-project
  (`{queue_key}:{project_id}`) and popped round-robin with `BLMPOP`,
  so no project starves another; within a project the queue is strict
  FIFO. A worker claims its job atomically in PostgreSQL (one
  `UPDATE ... WHERE status IN (QUEUED, RETRY_QUEUED) RETURNING`), so
  two workers racing for the same job id run it exactly once — run as
  many worker processes, or as high a `--concurrency`, as you like.
  A payload in the pre-R1.1 single queue still drains (last).
- `GET /api/v1/ops/status` reports `queue_mode` (`redis` /
  `in-process`) and `redis_queue_depth` (total payloads waiting
  across the per-project queues plus the legacy queue, `null`
  without Redis).
- If Redis dies between the availability check and the enqueue, the
  batch falls back to the synchronous run — a request never fails
  because Redis is down. Without a worker running, `QUEUED` jobs wait
  on the list (visible via `GET /jobs/{id}` and ops status) until a
  worker starts, or resume them to run synchronously by stopping
  Redis / unsetting `REDIS_URL` first.
- Crash note: an item left `RUNNING` by a worker that died
  mid-document is retried on requeue and may produce a second `DRAFT`
  revision for that document (both unapproved; a human approves one).
  Completed documents are checkpointed and never repeated.

### Redelivery + dead-letter queue

A job whose worker run raises an unexpected exception is retried at
the job level (this is separate from the bounded provider-call retry
inside one delivery): each delivery is counted in PostgreSQL
(`worker_attempts`), and while attempts remain (`worker_max_attempts`,
default 3) the job is parked as `RETRY_QUEUED` with a delayed entry
in the Redis retry sorted set (`gde:jobs:retry`; backoff
`worker_backoff_seconds`, default `5,15,45` — 5s after the 1st
failure, 15s after the 2nd). The worker promotes due retries on
every loop pass and, on startup, reconciles `RETRY_QUEUED` rows back
into the sorted set, so a job survives a Redis loss or a worker
restart — PostgreSQL is the source of truth, Redis only the timer.

After the last attempt the job goes to the dead-letter table
(`dead_letter_jobs`) with a payload snapshot, and the job row ends
`FAILED` with `error_code=worker_attempts_exhausted`. There is no
automatic retry from dead-letter — only a human requeues it:

```bash
.venv/bin/python -m app.worker list-dead            # list dead-lettered jobs
.venv/bin/python -m app.worker requeue <job-id>     # manual requeue (QUEUED, fresh attempt count)
.venv/bin/python -m app.worker reconcile            # dry run: list RUNNING jobs orphaned by a dead worker
.venv/bin/python -m app.worker reconcile --apply    # retry/dead-letter those stale jobs
```

A dead-lettered job cannot come back through the normal resume API
(`POST /jobs/{id}/resume` returns 409) — requeue is the only way
back, so the dead-letter row never claims `DEAD` while the job runs
again. Requeued jobs resume from their checkpoints; generated
revisions stay `DRAFT` until a human approves them.

## Auth (Fase 1)

```bash
# Register
curl -X POST http://127.0.0.1:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"Password123!"}'
# Login -> {"access_token": "...", "token_type": "bearer"}
curl -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"Password123!"}'
# Use the token on every call:
curl http://127.0.0.1:8000/api/v1/projects -H "Authorization: Bearer <token>"
```

Roles (spec §1): `OWNER` / `ADMIN` / `EDITOR` / `REVIEWER` / `VIEWER` /
`EXPORTER`. The project creator becomes `OWNER`. Writes (brief, sources,
archive) require `OWNER`/`ADMIN`/`EDITOR`; member management requires
`OWNER`/`ADMIN`; every member may read. A user who is not a member gets
**404** (project existence is not leaked); a member with an insufficient
role gets **403**. Demoting the last `OWNER` is rejected (409), same as
removing them. **Rate limits (PR #1, in-memory, per process):**
`POST /auth/login` locks an IP+account for 15 minutes after 5
consecutive failed logins (429 during lockout, even with the right
password); `POST /auth/register` is capped at 20/hour per IP (429).
A multi-process deployment needs a shared store (Redis) for these
limits — follow-up, not in the MVP.

## Secret-key rotation (PR #1)

`APP_SECRET_KEY` (JWT signing key; override independently with
`JWT_SECRET_KEY`) must be a random secret of at least 32 characters.
Generate one with `openssl rand -hex 32` and set it in `.env`. In
**production** (`APP_ENV=production`) the app refuses to start when
the effective key is still the shipped default `change-me-in-env`
or shorter than 32 characters (fail-fast at settings validation and
again in the app lifespan). To rotate: generate a new key, set
`APP_SECRET_KEY` (and `JWT_SECRET_KEY` if used), restart the app —
existing JWTs signed with the old key stop working immediately, so
users must log in again. Development keeps the default so local work
boots without a key.

## API (Fase 1, all under `/api/v1/`)

| Group | Endpoints |
|---|---|
| Auth | `POST /auth/register`, `POST /auth/login`, `GET /auth/me` |
| Workspaces | `GET /workspaces` (own workspaces) |
| Projects | `POST/GET /projects`, `GET/PATCH /projects/{id}`, `POST /projects/{id}/archive`, `POST /projects/{id}/restore` |
| Members | `GET/POST /projects/{id}/members`, `PATCH/DELETE /projects/{id}/members/{member_id}` |
| Brief | `POST /projects/{id}/brief` (new immutable revision each save), `GET /projects/{id}/brief`, `GET .../brief/revisions`, `GET .../brief/revisions/{version}` |
| Sources | `POST /projects/{id}/sources/upload` (multipart, max 10 MB, authority mandatory), `POST /projects/{id}/sources` (URL reference), `GET /projects/{id}/sources`, `GET/PATCH/DELETE /projects/{id}/sources/{source_id}`, `GET .../sources/{source_id}/chunks` |
| Audit | `GET /projects/{id}/audit` (append-only, member-gated) |

Source authority (spec §3, mandatory): `PRIMARY` / `REFERENCE` /
`EXAMPLE_ONLY` / `CONSTRAINT` / `UNTRUSTED`. Uploaded files get SHA-256,
size, MIME, extraction status (`EXTRACTED` for text formats,
`UNSUPPORTED` for binary formats) and 1,000-character chunks with
locators. Executable file types are rejected. Source content is stored
as data and never executed — prompt-like text in a source cannot change
roles, policy, or configuration (tested, §16 scenario 3).

## Tests

```bash
.venv/bin/python -m pytest tests/ -q
# 171 passed (117 baseline Fase 1–5 + MCP + PR #1, + 47 roadmap tests:
# Gemini provider adapter + provider semantic review, MCP streamable-HTTP
# transport, MCP member tools, + 7 Item A Redis worker tests;
# spec §16 scenarios 1–23 all covered;
# the provider mock adapter lives ONLY in
# tests/test_phase3_generation.py as MockProviderAdapterTestOnly).
# Defect seeding in Fase 4/5 tests inserts crafted revisions through
# the test DB session; validation/export itself always runs through
# the real API against real PostgreSQL rows.
# Tests run against the separate `gde_test` database, never `gde`.
# CI: .github/workflows/ci.yml (push + PR, Python 3.12, PostgreSQL 16
# service, pytest).
```

## MCP server (stdio + streamable-HTTP)

The full workflow is also exposed over the Model Context Protocol
as a stdio server (official Python MCP SDK, FastMCP). 28 tools,
4 resource templates, 2 prompts — thin adapters over the same
service layer, same roles, same invariants (DRAFT until human
approval; approvals bind to exact revisions; `provider_not_configured`
when no AI provider is set, never mock content).

```bash
GDE_MCP_USER_EMAIL=you@example.com .venv/bin/python -m app.mcp_server
```

The server acts as one configured user (`GDE_MCP_USER_EMAIL`, must
exist in the DB) and enforces that user's project roles on every
call. **Streamable-HTTP transport** is also available: the same
server is mounted at `POST /mcp` on the FastAPI app, with
**per-request auth** — each request carries its own Bearer JWT and
is resolved against the same auth/roles as the REST API (no token →
401; a non-member gets 404). The transport is stateless (POSTs are
answered as plain JSON; `DELETE /mcp` → 405) with DNS-rebinding
protection (allowlist `MCP_ALLOWED_HOSTS`, JSON list; default
loopback + `testserver`). See `docs/MCP.md` for the full
tool/resource/prompt list, client config JSON (Claude Desktop),
auth model, and limitations (single-process, no Redis; live Gemini
calls not yet verified).

## Frontend

See `frontend/README.md`. Dependencies were **installed in Fase 2**
(`npm install --prefer-offline --no-audit --no-fund`, 35 packages,
`node_modules/next` + `react` present; `package-lock.json` generated).
Two fixes were needed first: the pinned `typescript@5.7.0` was never
published as a stable release (only beta/dev builds exist), so the pin
was corrected to `5.7.2` — the actual 5.7 stable release. The install
ran with `NODE_OPTIONS=--max-old-space-size=256` and completed in 27 s
without OOM (RAM available ~800 MB at the time). **Minimal UI built in
Fase 3**: login (`/`), project list (`/projects`), project detail
(`/projects/[id]` — brief editor, plan tree + approve, documents with
Generate/Revise + content view, batch generate, job status with
pause/resume/cancel). **Fase 4 adds** `/projects/[id]/validation`
(run validation, readiness blockers, filterable findings) and
`/projects/[id]/reviews` (pending reviews + decisions, approvals,
waivers). **Fase 5 adds** `/projects/[id]/exports` (release candidate,
tree preview, immutable ZIP create/download/delete). `next build`
passes (7 routes) and `tsc --noEmit`
is clean; `npm run dev` has not been run (one server at a time — RAM).

## Repo layout

```text
app/
  main.py            # FastAPI entrypoint, /health, /api/v1 routers
  core/config.py     # settings from .env (pydantic-settings)
  core/security.py   # JWT + bcrypt helpers (Fase 1)
  core/errors.py     # consistent error envelope {"error": {"code", "message"}}
  api/v1/            # REST routers + deps.py (authn/authz, project isolation)
  services/          # application services (§4 boundaries): auth, project,
                     #   brief, source, audit (Fase 1), plan (Fase 2),
                     #   template, context, generation, local_draft (Fase 3),
                     #   validation, review, revision (Fase 4),
                     #   export, ops (Fase 5)
  domain/            # enums (spec §5 states, roles, authority), errors,
                     #   rules.py (deterministic plan validation + proposal, Fase 2)
  models/            # SQLAlchemy ORM: user, workspace, project, brief, source, audit,
                     #   plan (DocumentPlan/DocumentNode/Dependency/PlanChangeLog, Fase 2),
                     #   template, document, job (Fase 3),
                     #   validation (ValidationRun/ValidationFinding),
                     #   review (Review/Approval/Waiver) (Fase 4),
                     #   export (ExportPackage) (Fase 5)
  schemas/           # Pydantic v2 request/response schemas
  scripts/seed_admin.py  # seed admin CLI (Fase 1)
  scripts/seed_templates.py  # seed built-in templates + schema (Fase 3)
  scripts/backup_db.sh  # pg_dump backup + restore test (Fase 5)
  infra/db/          # engine, session, Base
  infra/storage.py   # local storage adapter (Fase 1)
  infra/providers/   # provider adapter interface + null adapter + registry (Fase 3)
alembic/             # migrations (head: 7de0ce8906cd, Fase 5)
storage/             # uploaded source files + export ZIPs (gitignored, NOT committed)
backups/             # pg_dump backups + checksums (gitignored, NOT committed)
tests/               # pytest (unit/service/API/integration, §16)
frontend/            # Next.js (Fase 2: install; Fase 3: minimal UI; Fase 4: validation + reviews pages; Fase 5: exports page)
examples/            # real generated sample document (Fase 3 live check)
IMPLEMENTATION_PLAN.md
REQUIREMENTS_TRACEABILITY.md
```

## Rules that always apply (spec §0)

- Modular monolith first — no microservices, vector DB, or event streaming
  unless a real requirement justifies it.
- No mock content as a feature; AI-dependent actions without a configured
  provider return a clear configuration error.
- Never invent facts, IDs, citations, approvals, timestamps, or hashes.
- Generated content is a draft until a human approves the exact revision;
  the generator never approves its own output.
- Approved revisions are immutable; edits create new revisions.
