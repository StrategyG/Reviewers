# IMPLEMENTATION PLAN — Generative Document Engine

> Spec (single source of truth):
> `~/workspace/user/files/GENERATIVE_DOCUMENT_ENGINE_MASTER_BUILD_PROMPT_1_v8dq.md`
> (§0–§18). Phase 0 deliverable per spec §15 Phase 0 + §0 working sequence
> A–B. Status: **Phase 0 COMPLETE + Fase 1 COMPLETE + Fase 2 COMPLETE +
> Fase 3 COMPLETE + Fase 4 COMPLETE + Fase 5 COMPLETE** (2026-11-28).
> All 23 spec §16 scenarios are now covered by passing tests. Fase 5 report:
> §14 below.

## 0. Fase 5 — status

| # | Criterion (spec §15 Fase 5) | Status | Evidence |
|---|---|---|---|
| F5-1 | Dynamic ZIP package tree following the approved plan; control files; no empty placeholders (§16-17) | PASS | `export_service` + `tests/test_phase5_export.py::test_dynamic_package_tree_follows_approved_plan`; live check: 10 files, no 03–07 folders, no PACKAGE_SETTINGS.json |
| F5-2 | Manifest + SHA-256 computed from actual file bytes; tamper detected (§16-18) | PASS | `verify_zip_bytes` + tamper test (1 flipped byte → SHA-256 mismatch); manifest_sha256 recomputation test |
| F5-3 | Path traversal / ZIP Slip rejected on entry names, document paths, and ZIP contents (§16-19) | PASS | `validate_zip_entry_name` / `sanitize_document_path` + crafted-ZIP test + hostile node path blocks export with 422 |
| F5-4 | ZIP integrity + manifest completeness verified before commit and on download (§16-20) | PASS | `verify_zip_bytes` (hashes, completeness, CRC, duplicate/traversal checks) + missing-file / extra-file tests; download re-verifies, 409 on CORRUPT/MISSING |
| F5-5 | Export only from exact approved revisions; re-export = new package version, never overwrite | PASS | `check_document_exportable` (D28) + version-2 test (v1 row untouched, old revision id preserved) |
| F5-6 | Role checks: EXPORTER/OWNER/ADMIN create/delete; VIEWER 403; non-member 404 (D27) | PASS | `EXPORT_ROLES` + `require_export_write/delete`; role test |
| F5-7 | Warnings + waivers preserved in manifest + validation report | PASS | `_collect_warnings_and_waivers`; warnings/waivers test (SEM-LONG-SENTENCE advisory + RULE waiver in manifest and report) |
| F5-8 | Idempotency key repeats the original package (200), no new version | PASS | Idempotency test (201 → 200, same id, 1 package listed) |
| F5-9 | Delete removes file + row; audit event retained (retention policy documented) | PASS | `delete_export` + delete test (file gone, GET 404, `export.deleted` audit with sha256 retained) |
| F5-10 | Backup script + real restore test to a scratch DB (§14) | PASS | `scripts/backup_db.sh` + `--test-restore`: 27 tables, Alembic `7de0ce8906cd`, scratch DB dropped (§14.2) |
| F5-11 | Monitoring endpoint (DB, queue depth, jobs, storage, app version) | PASS | `GET /api/v1/ops/status` + ops test (401 unauthenticated; live: queue_depth 0, exports 1) |
| F5-12 | Export workspace UI (candidate, format, tree preview, blockers/waivers, create/download/delete) | PASS | `frontend/src/app/projects/[id]/exports/page.tsx`; `next build` 7 routes, `tsc --noEmit` clean; `npm run dev` not run (RAM, same as Fase 1–4) |
| F5-13 | Automated tests vs real test DB (§16-17, 18, 19, 20, 23 + extras) | PASS | pytest: **83 passed, 0 failed** (69 Fase 1–4 + 14 Fase 5) |
| F5-14 | Live end-to-end verification via curl/server + ZIP read outside the app (§16-23) | PASS | Live check §14.2: register → brief → plan → 3 docs → validate → approve → ready → export 201 → download 42,369 bytes → stdlib-only extraction, all 9 manifest hashes match |
| F5-15 | Alembic migration + model/DB sync | PASS | Migration `7de0ce8906cd` (head); autogenerate diff-check 0 ops |

## 0. Fase 4 — status

| # | Criterion (spec §15 Fase 4) | Status | Evidence |
|---|---|---|---|
| F4-1 | Deterministic validation layers A–D persisted as ValidationRun + ValidationFinding (ruleset `validation-ruleset-1.0`); semantic advisory layer E labelled, never PASS (D21/D22) | PASS | `validation_service` + `app/models/validation.py`; migration `bf749e18157c`; §16-12, 13 tests |
| F4-2 | Release threshold: READY_FOR_EXPORT only via gate; explicit blockers; 409 while mandatory blockers remain (§16-21) | PASS | `evaluate_document_readiness` / `evaluate_project_readiness` + `POST .../ready-for-export` + `GET /projects/{id}/readiness`; §16-21 test + live check (409 → 200) |
| F4-3 | Revision diff (unified line diff + per-section material summary); prior revision byte-identical; new revision unapproved | PASS | `revision_service.diff_revisions`; §16-14 test |
| F4-4 | Reviewer assignment + review decisions restricted server-side (assigned reviewer or OWNER/ADMIN); approval binds to exact revision (§16-15, 16) | PASS | `review_service` + `app/models/review.py`; §16-15, 16 tests; live check (editor decision 403, reviewer approve 200) |
| F4-5 | Waivers with approver/reason/scope/timestamp; scope-limited coverage; waived blockers excluded from readiness but listed | PASS | `review_service.create_waiver`; waiver scope tests |
| F4-6 | Impact analysis for dependents after upstream change (live from plan Dependencies + `depends_on` pins) | PASS | `revision_service.impact_analysis`; §16-13/14 impact test |
| F4-7 | Audit events for validation/review/decision/approval/waiver/ready-for-export | PASS | `AuditEventType` additions; audit test |
| F4-8 | Validation + Reviews UI (filters, finding detail, decisions, approvals, waivers) | PASS | `frontend/src/app/projects/[id]/validation/page.tsx`, `.../reviews/page.tsx`; `next build` 6 routes, `tsc --noEmit` clean |
| F4-9 | Automated tests vs real test DB (§16-12, 13, 14, 15, 16, 21 + extras) | PASS | pytest: **69 passed, 0 failed** (52 Fase 1–3 + 17 Fase 4) |
| F4-10 | Live end-to-end verification via curl/server | PASS | Live check §13.2: batch 3/3 → validate → readiness blockers → 409 → review → approve → ready 200 → revise → approval stale → ready 409 → diff → audit |
| F4-11 | Alembic migration + model/DB sync | PASS | Migration `bf749e18157c` (head); autogenerate diff-check 0 ops |

## 0. Fase 3 — status

| # | Criterion (spec §15 Fase 3) | Status | Evidence |
|---|---|---|---|
| F3-1 | Template/schema registry + version pinning; precedence project > workspace > global; updates never rewrite approved docs; 2 built-in templates + 1 schema seeded | PASS | `template_service` + `app/models/template.py`; migrations `8b4937776eef` + `9fb6eba96bdc`; `seed_templates.py` (idempotent); precedence + no-rewrite tests |
| F3-2 | Provider adapter interface + explicit no-provider error; no mock content in production | PASS | `app/infra/providers/{base,null_provider,registry}.py`; provider-engine test → 503 `provider_not_configured`, 0 revisions; mock adapter exists ONLY in tests (`MockProviderAdapterTestOnly`) |
| F3-3 | Context assembly in spec §7 order + composition log on the job | PASS | `context_service.assemble_context`; `context_log` on every job (sources selected, upstream included/excluded with reasons) |
| F3-4 | Single-document generation → new immutable DRAFT revision + full provenance + front matter with real values | PASS | `generation_service.generate_single` + `local_draft`; §16-8 test; live check: User Guide v1, 17 NEEDS_INPUT markers; `examples/sample-generated-user-guide-v1.md` |
| F3-5 | Dependency-ordered batch with checkpoint/pause/resume/cancel/bounded retry/per-doc status/rerun-failed-only/never overwrite approved | PASS | `generation_service.generate_batch` + `_run_batch_items`; §16-9, 10, 11 tests; live batch 3/3 SUCCEEDED in order N001→N002→N003 |
| F3-6 | Modes CREATE/REVISE/EXPAND/SUMMARIZE/TRANSFORM/RECONCILE/REGENERATE_SECTION implemented deterministically; unsupported input → clear 422, no silent fallback | PASS | `local_draft.render_draft`; modes test (all 7 + bad TRANSFORM target → 422 + REVISE without revision → 422) |
| F3-7 | Generation never approves its own output (§16-22) | PASS | No approval code path in generation; batch test asserts all revisions DRAFT + no approval audit event |
| F3-8 | Brief COMPLETE setter (D19) | PASS | `brief_service.is_brief_complete` + `POST /brief/complete`; auto-set on save + explicit endpoint tests |
| F3-9 | Minimal UI (login, projects, project detail, generate single+batch, job status) calling the real API | PASS | `frontend/src/app/` (3 routes); `next build` passes (4 routes); `tsc --noEmit` clean |
| F3-10 | Automated tests vs real test DB (§16-8, 9, 10, 11, 22 + extras) | PASS | pytest: **52 passed, 0 failed** (37 Fase 1–2 + 15 Fase 3) |
| F3-11 | Live end-to-end verification via curl/server | PASS | Live check §12.2: register → brief COMPLETE → source EXTRACTED → propose → approve → provider 503 → batch SUCCEEDED → job poll → sample doc saved |
| F3-12 | Alembic migration + model/DB sync | PASS | Migrations `8b4937776eef` + `9fb6eba96bdc` (head); autogenerate diff-check 0 ops |

## 0. Fase 2 — status

| # | Criterion (spec §15 Fase 2) | Status | Evidence |
|---|---|---|---|
| F2-1 | Deterministic plan proposal from brief (no AI provider) | PASS | `plan_service.propose_plan` + `domain/rules.propose_plan_nodes`; pytest §16-4 (incl. determinism: same brief → identical tree) |
| F2-2 | Tree editor: node CRUD + move + metadata, dependency CRUD (DRAFT only) | PASS | `app/api/v1/plans.py`; `test_phase2_plans.py` edit/move tests |
| F2-3 | Plan validation: dup ID/path, missing fields, dangling deps, cycles, missing deliverables; warnings for fragmentation/orphans | PASS | `domain/rules.validate_plan` (ruleset `plan-ruleset-1.0`); §16-5, 6 tests + explicit `POST .../validate` |
| F2-4 | Approval (OWNER/ADMIN only) → APPROVED + frozen; mutation → 409; revise → new DRAFT v+1 + impact report | PASS | §16-7 test: 5 mutation attempts all 409 "immutable"; revise v2 → edit → approve → v1 SUPERSEDED |
| F2-5 | Preview tree endpoint (nodes + deps + summary + validation) | PASS | `GET /document-plans/{id}` returns full tree + `summary` + `validation` (live curl verified) |
| F2-6 | Audit events for propose/edit/approve (+ validate/revise) | PASS | `plan.proposed/plan.approved/...` in audit trail; `PlanChangeLog` per-plan history |
| F2-7 | Automated tests vs real test DB (§16-4, 5, 6, 7 + extras) | PASS | pytest: **37 passed, 0 failed** (23 Fase 1 + 14 Fase 2) |
| F2-8 | Live end-to-end verification via curl/server | PASS | Live check §11.2: propose 201 → validate 200 → approve 200 → mutate 409 → revise 201 → impact 200; dev DB cleaned afterwards |
| F2-9 | Frontend `npm install` | PASS | 35 packages installed in 27 s (see §11.3); pin fix typescript 5.7.0 → 5.7.2 (5.7.0 stable was never published) |
| F2-10 | Alembic migration + model/DB sync | PASS | Migration `9c8abf52dcf7` (head); autogenerate diff-check empty (0 ops) |

## 0b. Fase 1 — status (retained from the Fase 1 report)

| # | Criterion (spec §15 Fase 1) | Status | Evidence |
|---|---|---|---|
| F1-1 | Workspace/project CRUD, project starts SETUP | PASS | `ProjectService`, `POST/GET/PATCH /api/v1/projects`, archive/restore; pytest `test_phase1_projects_brief.py` |
| F1-2 | Auth + roles + project isolation (server-side) | PASS | JWT + bcrypt (D9); roles OWNER/ADMIN/EDITOR/REVIEWER/VIEWER/EXPORTER; non-member → 404, insufficient role → 403; §16-15 + isolation tests pass |
| F1-3 | Brief editor + immutable revisions (partial DRAFT allowed) | PASS | `BriefService.save_brief` creates version+1 each save; revision v1 preserved verbatim after v2 |
| F1-4 | Source upload/catalog/authority classification | PASS | multipart ≤10 MB, blocked executable types, SHA-256 + size + MIME + extraction status + 1,000-char chunks with locators; authority mandatory |
| F1-5 | Basic activity/audit log | PASS | `AuditEvent` append-only; `GET /api/v1/projects/{id}/audit` member-gated; events for project/brief/source/member/login |
| F1-6 | Alembic migrations + models + Pydantic schemas + service layer | PASS | Migrations `144e478fe334` + `4a1d73271c45` (head); autogenerate diff-check empty (0 ops); no business logic in route handlers |
| F1-7 | Automated tests vs real test DB (§16-1, 2, 3, 15) | PASS | pytest: **23 passed, 0 failed** (tests use separate `gde_test` DB) |
| F1-8 | Seed admin CLI | PASS | `python -m app.scripts.seed_admin`; idempotent; verified live (admin login 200) |
| F1-9 | Live end-to-end verification via curl/server | PASS | Live check script: health 200, admin login 200, project 201 SETUP, brief 201 DRAFT v1, upload 201, audit 200, non-member 404, VIEWER edit 403, archive 200 ARCHIVED |
| F1-10 | Frontend `npm install` | DEFERRED (not failed) | Only ~370–560 MB RAM available; 2 GB swap blocked (`swapon: Operation not permitted`); Next.js install would risk OOM-killing PostgreSQL. Deferred to Fase 2 per coordinator instruction. |

## 1. Success criteria (Phase 0)

| # | Criterion | Status | Evidence |
|---|---|---|---|
| P0-1 | Repo + environment audited with exact versions/status | PASS | §2 below |
| P0-2 | Requirements mapped to modules/files/endpoints/tests | PASS | `REQUIREMENTS_TRACEABILITY.md` |
| P0-3 | Plan + architecture + risks + phase order written | PASS | this file |
| P0-4 | Repo scaffolding boots for real (not a plan-only doc) | PASS | §5 verification log |
| P0-5 | `GET /health` returns `{"status":"ok"}` + live DB check | PASS | curl output §5 |
| P0-6 | Alembic baseline migration applies cleanly | PASS | `alembic upgrade head` §5 |
| P0-7 | ≥1 automated test passes | PASS | pytest: 1 passed §5 |
| P0-8 | No secrets in repo or report; no mock content as feature | PASS | `.env` gitignored, 0600; no provider code yet |

## 2. Baseline audit (verified by real commands, 2026-11-28)

### 2.1 Repository — before Phase 0

- Path: `~/workspace/generative-document-engine/`
- State: **empty directory** (verified `ls -la`: 0 files). Nothing to
  preserve; no existing work overwritten. No git repo initialized in
  Phase 0 (deferred to coordinator decision; `.gitignore` is ready).

### 2.2 Environment — exact results

| Item | Result |
|---|---|
| OS / VM | Linux, 4 vCPU, RAM 7.7 GiB total |
| Python | 3.12.3 (`python3 --version`), pip 24.0, `venv` OK |
| Node / npm | v24.22.1 / 10.9.4 |
| psql client | psql (PostgreSQL) 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1) |
| PostgreSQL server | 16, cluster `main`, port 5432, **online** (`pg_lsclusters`); server version `PostgreSQL 16.15 ... 64-bit` (`SELECT version()`) |
| Docker | **not installed** (`docker: command not found`) — no containers; run natively |
| Disk | 143 GB free on `/home/hatch` |
| RAM at audit time | ~125–190 MiB free, ~500–680 MiB available — **tight**. Consequence: run one dev server at a time, run tests then stop servers, do not install/run heavy Node tooling in parallel. Swap 1.0 GiB, ~390 MiB used. |
| User | root in this VM |

### 2.3 Database provisioned in Phase 0

- Database **`gde`**, owner/role **`gde_app`** (LOGIN, strong generated
  password — stored only in repo `.env`, mode 0600, never in this doc or
  any report; `.env` is gitignored).
- Verified: `PGPASSWORD=... psql -h localhost -U gde_app -d gde -c
  'SELECT 1'` → `1` (1 row). `GRANT ALL ON SCHEMA public` + default
  privileges granted so migrations can create tables in Fase 1.
- **Decision D1 (approved deviation / recorded choice): PostgreSQL is
  online, so NO SQLite fallback is needed.** The spec's baseline is
  PostgreSQL (§4); a fallback was only a contingency. All environments
  (dev/test) use PostgreSQL. Test DB strategy for Fase 1+: separate
  database `gde_test` (same cluster) — to be created when integration
  tests land; unit tests for the deterministic rule engine use fixtures
  and need no DB (spec §16 test discipline).

### 2.4 Dependencies installed (Phase 0)

`requirements.txt` (pinned): fastapi 0.115.6, uvicorn[standard] 0.34.0,
sqlalchemy 2.0.36, alembic 1.14.0, psycopg[binary] 3.2.3,
pydantic 2.10.4, pydantic-settings 2.7.0, python-dotenv 1.0.1,
python-multipart 0.0.20, PyYAML 6.0.2, pytest 8.3.4, httpx 0.28.1.
Install verified: `pip install -r requirements.txt` exit 0;
`import fastapi, sqlalchemy, alembic, pydantic` OK (FastAPI 0.115.6).

## 3. Architecture

### 3.1 Shape: modular monolith (spec §0.4, §4)

One FastAPI application, one PostgreSQL database, layers strictly
separated so each service is independently testable. No microservices,
no vector DB, no event streaming, no agent swarm. Background work uses
a persistent job mechanism whose contract is stable; for the local MVP
the spec (§4) explicitly allows a simpler persistent worker instead of
Redis — see Decision D2.

### 3.2 Layers and module map

```text
app/
  main.py                 # entrypoint: FastAPI app, router wiring, /health
  core/
    config.py             # Settings from .env (pydantic-settings) — DONE (Phase 0)
    security.py           # authn/authz helpers, password hashing (Fase 1)
    errors.py             # error envelope: validation/auth/provider/infra (Fase 1)
  api/v1/
    deps.py               # get_db, current_user, require_role, pagination
    projects.py           # POST/GET/PATCH /projects (Fase 1)
    briefs.py             # brief revisions + acceptance criteria (Fase 1)
    sources.py            # POST/GET /projects/{id}/sources (Fase 1)
    plans.py              # propose/approve document plans (Fase 2)
    documents.py          # generate/revise/validate/submit-review (Fase 3–4)
    reviews.py            # review decisions, approvals, waivers (Fase 4)
    exports.py            # POST /projects/{id}/exports, GET /exports/{id} (Fase 5)
    jobs.py               # GET /jobs/{id} (Fase 3)
  services/               # application layer — one class per §4 boundary:
    project_service.py    # ProjectService
    brief_service.py      # BriefService
    source_service.py     # SourceService (upload, checksum, authority, extraction)
    plan_service.py       # DocumentArchitectureService
    template_service.py   # TemplateSchemaService
    context_service.py    # ContextAssemblyService
    generation_service.py # GenerationOrchestrator (+ provider adapters)
    validation_service.py # ValidationService (deterministic rule engine)
    revision_service.py   # RevisionService (immutable revisions, diffs)
    review_service.py     # ReviewApprovalService
    export_service.py     # ExportService (ZIP, manifest, SHA-256)
    audit_service.py      # AuditService (append-only events)
  domain/                 # pure domain: enums, state machines, invariants
    enums.py              # project/doc/job/validation/severity enums (§5)
    rules.py              # plan invariants, release threshold (§6, §9)
    errors.py             # domain exceptions
  models/                 # SQLAlchemy ORM — one file per §5 entity group (Fase 1+)
    workspace.py project.py brief.py source.py plan.py template.py
    document.py job.py validation.py review.py export.py audit.py
  schemas/                # Pydantic v2 request/response per resource (Fase 1+)
  infra/
    db/session.py         # engine, SessionLocal, Base, get_db, check_db — DONE (Phase 0)
    storage.py            # local storage adapter (Fase 1); S3-compatible later
    queue.py              # persistent job queue/worker (Fase 3; DB-backed first, D2)
    providers/            # provider-neutral adapter interface + adapters (Fase 3)
      base.py             # Adapter contract (§7): identity, limits, errors, usage
      null_provider.py    # explicit "no provider configured" error (Fase 3)
alembic/                  # migrations; baseline 9cbc65b8a3ab (empty, Phase 0)
tests/
  test_health.py          # smoke test — DONE, 1 passed
  unit/ service/ api/ integration/ e2e/  # §16 scenarios (Fase 1+)
frontend/                 # Next.js + TypeScript (placeholder in Phase 0)
  src/app/                # routes: workspaces, projects, sources, plan,
                          # documents, validation, reviews, exports,
                          # templates, settings (§12)
```

### 3.3 Data model (spec §5) — to be implemented in Fase 1–5

Entities (UUID PKs): Workspace, Project, ProjectMember/RoleAssignment,
Brief + BriefRevision, Source + SourceChunk, DocumentPlan +
DocumentNode, Template + TemplateRevision, Schema + SchemaRevision,
Document, DocumentRevision, Dependency, GenerationJob, ValidationRun +
ValidationFinding, Review, Approval, Waiver, ExportPackage, AuditEvent.

Rules that shape the schema from day one: revisions immutable (new row
per change, never UPDATE of approved content); approvals bind to exact
revision IDs; exports immutable snapshots with SHA-256 hashes;
AuditEvent append-only; sources carry authority class
(PRIMARY/REFERENCE/EXAMPLE_ONLY/CONSTRAINT/UNTRUSTED) + checksum +
locator; state enums exactly as §5 (project 12 states, document 9,
job 6, validation 4, severity 5) — never collapsed into one flag.

### 3.4 Key design decisions

| # | Decision | Rationale / spec anchor |
|---|---|---|
| D1 | PostgreSQL only; no SQLite fallback | Server verified online (§2.2); spec baseline is PostgreSQL §4 |
| D2 | DB-backed persistent job queue first; Redis optional later | Spec §4: "For a small local MVP, provide a simpler persistent worker option without changing job contracts." Job contract (states, checkpoints, retry) is defined once in `domain`/`services`; transport can change without touching it. |
| D3 | Local filesystem storage adapter first; S3-compatible interface | Spec §4: "safe local storage adapter for development". Same interface, swapped by config. |
| D4 | PostgreSQL full-text search first; no vector DB in MVP | Spec §4: vector retrieval optional, must not be a hard MVP dependency |
| D5 | Frontend install deferred (deps pinned, not installed) | RAM ~500–680 MiB available; Next.js install/dev would risk OOM and is not needed until Fase 1 UI. Recorded in `frontend/README.md`. |
| D6 | Auth in Fase 1 (not Phase 0) | Spec roadmap §15 puts auth in Fase 1; Phase 0 has no user data. `core/security.py` + `api/v1/deps.py` are the planned home; server-side authorization on every project-scoped op (§1, §13, §14). |
| D7 | Provider adapter is interface-only until Fase 3; app fully usable without any provider | Spec §0.6: usable for setup/planning/editing/validation/export with no provider; AI actions return a clear configuration error, never mock content |
| D8 | Alembic `env.py` reads the DB URL from `.env` via `app.core.config` | Single source of truth for connection settings; `alembic.ini` URL is a placeholder overridden at runtime |
| D9 | **Auth (Fase 1): JWT Bearer via PyJWT (HS256) + bcrypt 4.x directly** (no passlib — its bcrypt backend is unmaintained and errors with bcrypt ≥ 4.1). Token expiry 24 h (`ACCESS_TOKEN_EXPIRE_MINUTES`, default 1440); signing key = `JWT_SECRET_KEY` or `APP_SECRET_KEY`. Passwords > 72 bytes rejected up-front (bcrypt truncation). | Coordinator decision (Fase 1 brief): JWT + bcrypt; passlib rejected on evidence. Recorded in `app/core/security.py`. |
| D10 | **Seed admin (Fase 1): `python -m app.scripts.seed_admin`** reads `GDE_ADMIN_EMAIL` / `GDE_ADMIN_PASSWORD` from env/.env, never hard-coded. If unset: email `admin@example.com`, password = `secrets.token_urlsafe(16)` printed ONCE to stdout (never written to a file). Idempotent (existing user → password unchanged). Default domain is `example.com` because `email-validator` rejects `.local` as a reserved name (verified 2026-11-28). | Coordinator decision (Fase 1 brief). |
| D11 | **Test database (Fase 1): `gde_test`** on the same cluster, same role. `tests/conftest.py` derives its URL from `.env` before importing the app and truncates all tables + wipes `/tmp/gde_test_storage` per test. Storage root is the `STORAGE_DIR` env var (pydantic-settings field name; `GDE_STORAGE_DIR` is NOT read). | Task requirement: never run destructive tests against `gde`. |
| D12 | **Fase 1 state transitions:** any state → `ARCHIVED` (archive) and `ARCHIVED` → `SETUP` (restore) only; all other project-state changes belong to Fase 2–4 workflow phases. One role per (project, user) in Fase 1. | Smallest safe implementation for an ambiguous spec point (§5 states vs §15 Fase 1 scope). |
| D13 | **Dependencies reference nodes by stable `node_id` string, not by FK** (spec §5-R4). A dangling mandatory dependency must be storable so the validator can report it (scenario 16-6); a FK would make the dangling state unrepresentable. Deleting a node removes dependencies referencing it and reparents its children to the deleted node's parent. | Smallest implementation that keeps scenario 6 testable through the real API. Documented in `app/models/plan.py`. |
| D14 | **Plan approval is OWNER/ADMIN only (Fase 2).** Spec §1 allows REVIEWER to approve "within assigned permissions", but no assignment mechanism exists yet; reviewer approval is deferred to Fase 4 (review workflow) rather than invented now. The 403 message states this explicitly. | Recorded choice for an ambiguous spec point; reviewer assignment lands with `ReviewApprovalService`. |
| D15 | **Fase 2 project-state transitions:** propose/revise → `PLAN_DRAFT`, approve → `PLAN_APPROVED` (also allowed via `PATCH /projects/{id}` state field from SETUP/SOURCE_REVIEW/PLAN_DRAFT). Approving a new revision marks the previous APPROVED version `SUPERSEDED`. | Extends D12 for the plan workflow only; other states stay closed until Fase 3–4. |
| D16 | **Plan validation findings are computed live, not persisted.** No `ValidationRun`/`ValidationFinding` model exists yet (Fase 4). `POST .../validate` returns findings + ruleset version and records a `plan.validated` audit event; the plan response embeds the live summary. | Avoids building the Fase 4 validation model early; the ruleset version (`plan-ruleset-1.0`) is stamped on every result so results stay comparable. |
| D18 | **Job state PAUSED added (Fase 3).** Spec §5 lists six job states, but §7 requires pause/resume for batch jobs; PAUSED is the checkpointed state a batch enters when paused (or when `stop_after` is reached) and from which it resumes without repeating completed documents. | Recorded deviation; no spec state removed. |
| D19 | **Brief COMPLETE rule (Fase 3):** a brief is COMPLETE when it states purpose + audience + scope + ≥1 required deliverable + (project name or free-text). Open questions/assumptions may still be outstanding — they are carried into generation as NEEDS_INPUT. Auto-set on save; explicit `POST /brief/complete` validates and lists missing fields (422). | Closes the open item from §10.4/§11.5. |
| D20 | **Template fallback (Fase 3):** when no template matches a node's document type, generation falls back to the `general-report` template (same precedence), then to any global template; only an empty registry fails with 404. The pinned template id/version is recorded on the revision either way. | Smallest safe reading: node types from the Fase 2 proposal (e.g. OTHER) have no dedicated template; failing generation for them would make most plans ungeneratable. |
| D21 | **Validation rulesets (Fase 4):** deterministic document validation uses `validation-ruleset-1.0`; heuristic semantic-advisory checks use `semantic-advisory-1.0`. Every finding stamps its ruleset version. | Keeps deterministic results comparable across runs and keeps advisory results visibly separate (spec 9.E). |
| D22 | **Semantic advisory is never PASS (Fase 4):** heuristic findings are always status NOT_VERIFIED, severity ≤ MINOR, flagged `advisory=true` with a stated limitation. `semantic_mode=provider` with no provider configured returns 503 `provider_not_configured` — never a fake AI review. | Coordinator decision (Fase 4 brief): no AI provider is configured; a heuristic must never be presented as an AI review or a deterministic PASS. |
| D23 | **Waiver scope (Fase 4):** FINDING = one finding, RULE = one rule (optionally on one document), DOCUMENT = all findings on one document. A waiver covers a finding only inside its scope; waived findings are excluded from readiness blockers but remain listed in reports. Waivers are OWNER/ADMIN only; reason is mandatory. | Smallest faithful reading of spec 9/10 (approver + reason + scope + timestamp); scope-limited so a waiver cannot silently excuse the whole package. |
| D24 | **Review assignment (Fase 4):** submit-review (OWNER/ADMIN/EDITOR) assigns a REVIEWER (or OWNER/ADMIN) to one exact revision; only the assigned reviewer or OWNER/ADMIN may decide it. Decision approve creates an Approval on the exact revision; request-changes sets REVISION_REQUIRED; comment changes no state. | Closes D14: the assignment mechanism that did not exist in Fase 2. |
| D25 | **Release threshold (Fase 4):** READY_FOR_EXPORT is set only through `POST /documents/{id}/ready-for-export` after evaluating blockers (current revision validated on that exact revision, no unwaived CRITICAL/MAJOR FAIL, mandatory dependencies resolved, valid Approval on the exact current revision). `GET /projects/{id}/readiness` lists project-level blockers. There is no direct status PATCH for documents. | Spec 9 threshold + §16-21: the gate must be enforced server-side, not by trusting a client-supplied status. |
| D26 | **Impact analysis is computed live (Fase 4):** dependents are derived from plan Dependencies plus each revision's `depends_on` pins at read time; no separate persisted flag table. A dependent needs review when its pinned upstream revision is older than the upstream's current revision. | Smallest real implementation of spec 10 impact analysis; a persisted flag would go stale the moment a new revision lands. |
| D27 | **Export roles + synchronous creation (Fase 5):** create/delete need EXPORTER, OWNER, or ADMIN (`EXPORT_ROLES`); any member may read/list/download. Export creation is synchronous and returns 201 directly (no job ID): building a local text-only ZIP is fast and checkpointed in the database, so no background job is needed. The project state becomes EXPORTED on success. | Spec §1 allows EXPORTER to export "when permitted by project policy"; the project policy in this version is that EXPORTER members may export. A job queue for a sub-second local ZIP would add failure modes without benefit (D2 allows the simpler persistent mechanism; here no queue at all is the smallest safe choice). Documented in the service docstring + README. |
| D28 | **Export eligibility (Fase 5):** a document exports only when its current revision status is APPROVED / READY_FOR_EXPORT / EXPORTED, a valid approval exists on that exact revision, and `evaluate_document_readiness` has no blockers. Required documents that are not ready BLOCK the export (409); optional documents that are not ready are excluded and listed as excluded in the manifest/response — never silently included. | Spec §9 threshold + §16-17/21: the gate must be enforced server-side. The required/optional split keeps a release candidate complete without letting one unfinished optional document block the whole package; the exclusion is recorded, not silent. |
| D29 | **Dynamic tree + omitted control files (Fase 5):** the tree follows the approved plan's node paths; only plan-required folders/files are emitted. `PROJECT_OVERVIEW.md` is the overview document itself when the plan has an OVERVIEW node, otherwise it is not created. `PACKAGE_SETTINGS.json` is NOT emitted (no project-level export settings are stored in this version); the omission is recorded in `manifest.omitted_control_files`. Folders 03–07 appear only when a plan node or control file maps to them. | Spec §11: "Emit only folders/files required by the approved plan... Do not create empty placeholder files." Inventing settings content would violate §0.7 (never invent facts). |
| D30 | **Retention / deletion policy (Fase 5):** deleting an export removes the ZIP file and the `ExportPackage` row; the `export.deleted` audit event (package id, version, SHA-256, size) is retained. Backup files in `backups/` are local, gitignored, keep-last-7 (manual deletion). The audit log records that a backup/restore happened, not the data itself. | Spec §14: "Define retention/deletion policies and communicate what is deleted versus retained for audit." Documented in README Fase 5. |

## 4. API surface (planned, spec §13)

Prefix `/api/v1/`, REST/JSON, stable IDs, pagination/filtering,
consistent error envelope, idempotency keys on create/export.
Minimum groups: projects, sources, document-plans (propose/approve),
documents (generate/revise/validate/submit-review), reviews (decision),
exports, jobs. Full endpoint → test mapping is in
`REQUIREMENTS_TRACEABILITY.md`. Phase 0 ships only `GET /health`
(+ auto OpenAPI at `/docs`).

## 5. Phase 0 verification log (exact outputs)

```text
$ pg_lsclusters
16  main  5432  online  postgres  /var/lib/postgresql/16/main

$ sudo -u postgres psql -c 'select version();'
PostgreSQL 16.15 (Ubuntu 16.15-0ubuntu0.24.04.1) ... 64-bit

$ PGPASSWORD=... psql -h localhost -U gde_app -d gde -c 'SELECT 1 AS db_connect_ok;'
 db_connect_ok
             1

$ .venv/bin/pip install -q -r requirements.txt   -> exit 0
$ .venv/bin/python -c "import fastapi, sqlalchemy, alembic, pydantic"
imports ok 0.115.6

$ .venv/bin/alembic upgrade head
INFO [alembic.runtime.migration] Running upgrade  -> 9cbc65b8a3ab, phase0 empty baseline
$ .venv/bin/alembic current
9cbc65b8a3ab (head)

$ .venv/bin/python -m pytest tests/ -q
1 passed, 1 warning in 1.17s
(warning: unrelated anyio BlockingPortal DeprecationWarning from starlette TestClient)

$ uvicorn app.main:app --host 127.0.0.1 --port 8000  (started, then stopped)
$ curl http://127.0.0.1:8000/health
{"status":"ok","database":"ok"}   HTTP 200
$ curl http://127.0.0.1:8000/docs  -> HTTP 200
Server stopped cleanly ("Application shutdown complete"); port 8000 free afterwards.
```

## 6. Risks and unknowns

| # | Risk / unknown | Impact | Mitigation / owner |
|---|---|---|---|
| R1 | RAM ~500–680 MiB available; OOM risk when backend + frontend + tests run together | Medium — slows Fase 1–3 | One server at a time; stop servers after tests; install frontend only when its phase starts. **Fase 1 update: adding 2 GB swap was attempted and BLOCKED — `swapon: Operation not permitted` (container restriction); the prepared `/swapfile_gde2` was removed. Frontend `npm install` deferred to Fase 2 for this reason.** **Fase 2 update: install SUCCEEDED (35 packages, 27 s, no OOM) with `NODE_OPTIONS=--max-old-space-size=256`; the blocker was a bad TypeScript pin, not RAM. Dev-server RAM use is still untested — run one server at a time.** |
| R2 | No Docker | Low — native run works; no container parity for prod | Document native setup (done in README); revisit containerization in Fase 5 ops work if coordinator wants it |
| R3 | No git repo yet | Low — no history/rollback | **RESOLVED in Fase 1: `git init` done at phase start; first commit at phase end (see §10). No remote configured (local only).** |
| R4 | Auth design unspecified beyond roles (§1) | Medium — affects every endpoint | **RESOLVED in Fase 1: decision D9 (JWT + bcrypt) + D10 (seed admin).** |
| R5 | AI provider not chosen (by design, Fase 3) | None for Fase 1–2 | Keep adapter interface provider-neutral; never hard-code a provider SDK into services |
| R6 | Upload scanning ("scan where available", §14) | Low | Fase 1: type/size validation first; ClamAV or equivalent only if available on VM — verify, don't assume |
| R7 | PDF/DOCX export is optional (§11) | None for MVP | Explicitly out of MVP; do not build in Fase 5 unless coordinator approves |

## 7. Phase order (spec §15) — what each phase must prove

### Fase 1 — Foundation
Workspace/project CRUD; auth + roles + project isolation;
brief editor + revisions; source upload/catalog/authority; audit log.
*Acceptance (§15):* create/reopen project, save partial brief, upload +
classify sources, cannot access another user's unauthorized project.
*Tests:* §16 scenarios 1, 2, 3 (+15 partially — role restriction).

### Fase 2 — Document architecture
Plan proposal, tree editor, node purpose/reader/sections/dependencies/
formats/acceptance criteria; duplicate-path, dangling-ref, cycle
detection; plan revision + approval (frozen approved revision).
*Acceptance:* propose, edit, preview, approve, freeze, version a tree.
*Tests:* §16 scenarios 4, 5, 6, 7.

### Fase 3 — Generation
Template/schema registry + version pinning; provider adapter interface
(+ explicit no-provider error); context assembly with provenance;
single-document generation; dependency-ordered batch with checkpoint /
pause / resume / cancel / retry; immutable revisions.
*Acceptance:* one non-trivial brief → ≥3 interdependent Markdown docs,
complete provenance, missing info marked not fabricated.
*Tests:* §16 scenarios 8, 9, 10, 11, 22.

### Fase 4 — Validation, revision, approval
Markdown/JSON/CSV structural checks; required-section + schema
validation; reference/dependency validation; cross-document consistency;
advisory semantic review (labeled); revision diff + targeted revision;
review/approval/waiver workflow.
*Acceptance:* seeded defects detected; revise a finding, rerun
validation, approve the exact resulting revision.
*Tests:* §16 scenarios 12, 13, 14, 15, 16, 21.

### Fase 5 — Export and operations
Dynamic ZIP tree; control files + registers; manifest + real SHA-256;
ZIP integrity validation; role checks, monitoring, backups, restore
test, export audit.
*Acceptance:* approved release candidate exports a self-contained ZIP
readable without the app; manifest hashes verify; warnings/waivers
preserved.
*Tests:* §16 scenarios 17, 18, 19, 20, 23.

### MVP non-goals (all phases)
No media generation, no automatic external publishing, no autonomous
approval, no mandatory vector DB, no complex multi-agent design, no
fixed industry-specific document tree (§15).

## 8. Definition of done (spec §17, applied per phase)

A phase is complete only when: acceptance criteria pass; relevant
automated tests pass; errors are handled and displayed; persistence
survives reload/restart; authorization is enforced server-side;
documentation is updated; no placeholder is presented as production
functionality. The MVP is usable when the 9 outcomes in §17 hold
end-to-end (project → brief → sources → approved plan → ≥3 docs →
validation → revision → human approval → immutable ZIP readable
outside the app).

## 9. Files delivered in Phase 0

```text
IMPLEMENTATION_PLAN.md            (this file)
REQUIREMENTS_TRACEABILITY.md
README.md
requirements.txt
.env / .env.example / .gitignore
app/main.py  app/core/config.py  app/infra/db/session.py
app/{api/v1,services,domain,models,schemas}/  (package scaffolding, __init__.py)
alembic/ + alembic.ini + alembic/versions/9cbc65b8a3ab_phase0_empty_baseline.py
tests/test_health.py
frontend/package.json  frontend/README.md
.venv/  (not committed)
```

## 10. Fase 1 verification log (2026-11-28)

### 10.1 Deviations from the Phase 0 plan (all recorded, none silent)

1. **Auth library:** PyJWT 2.10.1 + bcrypt 4.3.0 (direct) + email-validator
   2.2.0 added to `requirements.txt`. passlib deliberately NOT used
   (D9). `email-validator` is required because `RegisterRequest` uses
   `EmailStr`.
2. **Follow-up migration `4a1d73271c45`:** the autogenerated Fase 1
   migration declared `briefs.current_revision_id` FK with
   `use_alter=True` but never emitted the constraint — verified by
   querying `pg_constraint` (only `briefs_project_id_fkey` existed).
   The follow-up migration adds the named FK `fk_briefs_current_revision`;
   the original migration file was left untouched (already applied).
   The FK was proven live: a cleanup DELETE of a referenced brief
   revision was correctly rejected by PostgreSQL.
3. **Storage env var name:** `STORAGE_DIR`, not `GDE_STORAGE_DIR`
   (pydantic-settings maps the field name). Caught by a failing test
   (file landed in repo `storage/`); fixed in `tests/conftest.py` and
   `.env.example`. The stray `storage/` dir was removed.
4. **Seed default email:** `admin@example.com`, not `admin@gde.local`
   (`email-validator` rejects `.local` as reserved — verified).
5. **Swap:** 2 GB swap file created with `fallocate` + `mkswap` OK, but
   `swapon` failed with `Operation not permitted`; swapfile removed.
   Frontend install deferred (see §0 F1-10).
6. **Brief revisions route shape:** `POST /projects/{id}/brief` creates
   a new revision on every save (201); there is no separate "create
   brief" vs "edit brief" endpoint — one call does both, which matches
   "tiap edit = revisi baru".

### 10.2 Verification evidence (exact outputs)

```text
$ .venv/bin/alembic upgrade head        (gde and gde_test)
144e478fe334 -> 4a1d73271c45, phase1b name briefs current_revision fk
$ .venv/bin/alembic current
4a1d73271c45 (head)
$ alembic revision --autogenerate -m "tmp diff check"  -> 0 op.* calls
  (model and database in sync; temp revision deleted)

$ .venv/bin/python -m app.scripts.seed_admin
admin user created: admin@example.com
$ .venv/bin/python -m app.scripts.seed_admin   (again)
admin user already exists: admin@example.com (password unchanged)

$ .venv/bin/python -m pytest tests/ -q
23 passed, 1 warning in 26.48s
(warning: unrelated anyio BlockingPortal DeprecationWarning from starlette TestClient)

Live server check (uvicorn 127.0.0.1:8000, dev DB gde):
  health: 200 {"status":"ok","database":"ok"}
  admin login: 200 (token length 225)
  me: 200 admin@example.com
  create project: 201 SETUP
  brief v1: 201 DRAFT 1
  upload: 201 UNTRUSTED EXTRACTED (sha256 prefix dd664329badc)
  audit: 200 [source.added, brief.revision.created, project.created]
  non-member GET project: 404
  add VIEWER: 201
  VIEWER brief edit: 403
  archive: 200 ARCHIVED
  server stopped cleanly; live-check projects/users deleted afterwards
  (dev DB left with only the seeded admin + its 3 audit events)
```

### 10.3 Files delivered in Fase 1

```text
app/domain/enums.py  app/domain/errors.py
app/core/security.py  app/core/errors.py  app/core/config.py (extended)
app/models/{user,workspace,project,brief,source,audit}.py + __init__.py
app/infra/storage.py
app/services/{auth_service,project_service,brief_service,source_service,audit_service}.py
app/schemas/{auth,project,brief,source,audit}.py
app/api/v1/{deps,auth,workspaces,projects,briefs,sources}.py
app/scripts/seed_admin.py
alembic/versions/144e478fe334_phase1_foundation_users_workspaces_.py
alembic/versions/4a1d73271c45_phase1b_name_briefs_current_revision_fk.py
tests/conftest.py  tests/test_phase1_{projects_brief,sources,untrusted,roles_isolation,audit,security}.py
.gitignore (storage/)  requirements.txt (PyJWT, bcrypt, email-validator)
README.md / IMPLEMENTATION_PLAN.md / REQUIREMENTS_TRACEABILITY.md (updated)
```

### 10.4 Known limitations / Fase 2 handover

- Frontend not installed (deferred, §0 F1-10). All Fase 1 verification
  is API-level. **RESOLVED in Fase 2 (§11.3): `npm install` succeeded.**
- No upload virus scan (R6): type/size validation only; ClamAV not
  verified on this VM.
- Brief `COMPLETE` status exists in the enum but nothing sets it yet
  (completion rules belong to Fase 2 plan gating). **Still open after
  Fase 2:** proposing a plan does not mark the brief COMPLETE; decide
  the completion rule in Fase 3 (generation gating).
- Project state machine beyond archive/restore is intentionally closed
  (D12); Fase 2 opens plan-related transitions. **Done in Fase 2 (D15).**
- Audit events are append-only by convention (no API mutation) but
  there is no database-level REVOKE/trigger enforcing it yet — consider
  a Fase 5 hardening item.

## 11. Fase 2 verification log (2026-11-28)

### 11.1 Deviations from the Phase 0 plan (all recorded, none silent)

1. **Dependency identity (D13):** dependencies reference nodes by
   stable `node_id` string, not FK — required so a dangling mandatory
   dependency can exist and be reported (§16-6).
2. **Approval roles (D14):** OWNER/ADMIN only; REVIEWER approval needs
   an assignment mechanism that does not exist yet (deferred to Fase 4).
3. **Project states (D15):** propose/revise → `PLAN_DRAFT`, approve →
   `PLAN_APPROVED`; approving a revision supersedes the previous
   APPROVED version.
4. **Validation persistence (D16):** plan findings are computed live
   (ruleset `plan-ruleset-1.0`); no `ValidationRun` model yet (Fase 4).
5. **DRAFT change history (D17):** `PlanChangeLog` table instead of a
   new plan version per DRAFT edit; new versions only for approved
   plans.
6. **Audit enum values:** autogenerate did not emit the 7 new
   `PLAN_*` `audit_event_type` values; the migration adds them with
   `ALTER TYPE ... ADD VALUE IF NOT EXISTS` (PostgreSQL 12+ allows
   this inside a transaction). Downgrade leaves the values in place
   (PostgreSQL cannot remove enum values) — noted in the migration.
7. **TypeScript pin:** `typescript@5.7.0` was never published as a
   stable release (registry: only `5.7.0-beta` / `5.7.0-dev.*`);
   corrected to `5.7.2` (see §11.3).

### 11.2 Verification evidence (exact outputs)

```text
$ .venv/bin/alembic upgrade head
4a1d73271c45 -> 9c8abf52dcf7, phase2 document plans nodes dependencies
$ .venv/bin/alembic current
9c8abf52dcf7 (head)
$ alembic revision --autogenerate -m "tmp diff check"  -> 0 op.* calls
  (model and database in sync; temp revision deleted)

$ .venv/bin/python -m pytest tests/ -q
37 passed, 1 warning in 45.15s
(23 Fase 1 + 14 Fase 2; warning: unrelated anyio BlockingPortal
DeprecationWarning from starlette TestClient)

Live server check (uvicorn 127.0.0.1:8001, dev DB gde):
  health: 200 {"status":"ok","database":"ok"}
  admin login: 200
  create project: 201 SETUP
  brief v1: 201 DRAFT 1
  propose: 201 v1 DRAFT category=technical nodes=3 valid=True
  validate: 200 valid=True errors=0
  approve: 200 APPROVED
  mutate approved node (PATCH title): 409 conflict
    "document plan v1 is APPROVED and immutable; create a new revision
     with POST /api/v1/document-plans/{id}/revise instead of editing it"
  revise: 201 v2 DRAFT
  impact v2 vs v1: 200 changed_nodes=[]
  audit: 200 [plan.revised, plan.approved, plan.validated,
    plan.proposed, brief.revision.created, project.created]
  server stopped; live-check project + plans + audit rows deleted
  (dev DB left with only the seeded admin)
```

### 11.3 Frontend install (attempted twice in Fase 2)

```text
Attempt 1: npm install --prefer-offline --no-audit --no-fund
  -> ETARGET: No matching version found for typescript@5.7.0
  (registry check: 5.7.0 stable was never published)
  Fix: pin corrected to typescript@5.7.2 in frontend/package.json.
Attempt 2 (same flags, NODE_OPTIONS=--max-old-space-size=256):
  -> added 35 packages in 27s, exit 0
  -> node_modules/next, node_modules/react, node_modules/.bin/next
     and package-lock.json all present; no OOM.
```

### 11.4 Files delivered in Fase 2

```text
app/domain/rules.py              # plan validation engine + deterministic proposal
app/domain/enums.py (extended)   # PlanStatus, Dependency*, DocumentNodeType, plan audit events
app/models/plan.py               # DocumentPlan, DocumentNode, Dependency, PlanChangeLog
app/models/__init__.py           # registry extended
app/models/project.py            # Project.plans relationship
app/schemas/plan.py
app/services/plan_service.py     # DocumentArchitectureService
app/api/v1/plans.py              # propose/list/get/patch/nodes/deps/validate/approve/revise/impact/history
app/api/v1/deps.py               # require_plan_access (+ read/write/approve shortcuts)
app/main.py                      # plans router wired
app/services/project_service.py  # D15 state transitions
tests/conftest.py                # new enum types in test DB reset
tests/test_phase2_plans.py       # 14 tests (§16-4, 5, 6, 7 + extras)
alembic/versions/9c8abf52dcf7_phase2_document_plans_nodes_dependencies.py
frontend/package.json            # typescript 5.7.0 -> 5.7.2
frontend/package-lock.json       # generated by successful install
frontend/README.md               # install status updated
README.md / IMPLEMENTATION_PLAN.md / REQUIREMENTS_TRACEABILITY.md (updated)
```

### 11.5 Known limitations / Fase 3 handover

- No frontend UI yet (dependencies installed only); plan editor UI
  (§12) is Fase 3 work alongside generation. **RESOLVED in Fase 3
  (§12): minimal UI built — login, projects, project detail with
  generate single+batch and job status; `next build` passes.**
- Plan validation runs are not persisted (D16); Fase 4 adds
  `ValidationRun`/`ValidationFinding` and reuses the same ruleset.
- REVIEWER plan approval needs the Fase 4 assignment mechanism (D14).
- Brief `COMPLETE` status still has no setter (see §10.4).
  **RESOLVED in Fase 3 (D19).**
- No provider adapter yet (by design, Fase 3); proposals are
  deterministic rules, never model output. **RESOLVED in Fase 3:
  adapter interface + null adapter + registry; no real provider is
  configured, and provider-engine generation fails with a clear 503.**

## 12. Fase 3 verification log (2026-11-28)

### 12.1 Deviations from the Phase 0 plan (all recorded, none silent)

1. **PostgreSQL cluster reset (environment, not code):** the VM's
   cluster was fresh at Fase 3 start — role `gde_app` and databases
   `gde`/`gde_test` were gone (only `postgres`/`template0`/`template1`
   existed). The repo (`~/workspace`) survived. Role + databases were
   recreated from the password in the repo `.env` (script
   `/tmp/recreate_gde.py`, password never printed or stored elsewhere),
   then `alembic upgrade head` rebuilt the Fase 0–2 schema. No
   application data was lost (the dev DB held only the seeded admin).
   Coordinator note: the cluster is not persistent across VM resets;
   treat the DB as rebuildable from migrations + seeds.
2. **Migration table order (8b4937776eef):** autogenerate emitted
   `document_revisions` (FK → `documents`, `generation_jobs`) before
   those tables existed. The migration was reordered to
   documents → generation_jobs → document_revisions → templates →
   template_revisions → schemas → schema_revisions, and the circular
   `generation_jobs.result_revision_id` FK plus the three
   `use_alter=True` current-revision FKs were deferred to follow-up
   migration `9fb6eba96bdc` (same pattern as Fase 1's `4a1d73271c45`).
3. **Audit enum storage:** SQLAlchemy stores enum member NAMES
   (`TEMPLATE_CREATED`), not the dotted values — the Fase 2 migration
   had added dotted labels that are unused. The Fase 3 migration adds
   the NAME labels (`BRIEF_COMPLETED`, `TEMPLATE_CREATED`, …); the
   dotted labels remain harmlessly in the type. The API still
   serializes `.value` (dotted), so API responses are unchanged.
4. **Batch checkpoint bug (found by test, fixed in-phase):** the batch
   loop rebound the `items` list after each document, detaching the
   item dicts from the list being iterated — the last document's
   checkpoint was lost (revision existed, item stayed PENDING). Fixed
   by rewriting `_run_batch_items` around one canonical in-place list
   + explicit index; the regression is covered by the batch test
   (all items SUCCEEDED) and the pause/resume test (no duplicate
   revision).
5. **Provider front matter normalization:** provider adapters may
   return stale/placeholder front matter, so the orchestrator rewrites
   front matter fields (document/project/title/template/schema/version)
   to real system values before saving a provider revision.
6. **SUMMARIZE vs required sections:** a summary is a derived digest,
   so the post-generation required-section check is skipped for
   SUMMARIZE only (front-matter + parse checks still apply).
7. **Job states:** PAUSED added (D18). **Brief COMPLETE:** rule D19.
   **Template fallback:** generic `general-report` fallback (D20).
8. **Batch execution is synchronous in-process** with a DB checkpoint
   after every document (D2); pause/resume/cancel are checked between
   documents, and `stop_after` gives a testable pause point. A Redis
   worker is still deferred.

### 12.2 Verification evidence (exact outputs)

```text
$ .venv/bin/alembic upgrade head
9c8abf52dcf7 -> 8b4937776eef, phase3 templates/schemas/documents/jobs
8b4937776eef -> 9fb6eba96bdc, phase3b deferred foreign keys
$ .venv/bin/alembic current
9fb6eba96bdc (head)
$ alembic revision --autogenerate -m "tmp diff check"  -> 0 op.* calls
  (model and database in sync; temp revision deleted)

$ .venv/bin/python -m app.scripts.seed_templates
seeded templates: ['b914bd5f-...', 'cf93fa97-...']   (general-report, technical-specification)
seeded schemas: ['7dcd7849-...']                     (document-schema)
$ .venv/bin/python -m app.scripts.seed_templates     (again)
seeded templates: none (already present)
seeded schemas: none (already present)

$ .venv/bin/python -m pytest tests/ -q
52 passed, 2 warnings in ~65s
(1 health + 22 Fase 1 + 14 Fase 2 + 15 Fase 3; warnings: unrelated
anyio BlockingPortal DeprecationWarning + SQLAlchemy cyclic-FK
sort warning for document_revisions/generation_jobs)

$ cd frontend && NODE_OPTIONS=--max-old-space-size=256 npx tsc --noEmit
(no errors)
$ NODE_OPTIONS=--max-old-space-size=512 npm run build
✓ Generating static pages (5/5)
  /  /projects  /projects/[id]  (First Load JS ~107-110 kB)

Live server check (uvicorn 127.0.0.1:8001, dev DB gde):
  health: 200 {"status":"ok","database":"ok"}
  register + login: 200 (token length 239)
  create project: 201
  brief: 201 COMPLETE v1 (auto-set by D19 rule)
  source upload: 201 PRIMARY EXTRACTED
  propose: 201 v1 DRAFT nodes=3 (Project Overview, User Guide, API Reference)
  approve: 200 APPROVED
  generate engine=PROVIDER: 503 provider_not_configured
    "no AI provider configured: set AI_PROVIDER to a configured
     provider adapter, or generate with engine='template' for a
     deterministic template-based draft"
  generate-batch: 201 SUCCEEDED items=N001:SUCCEEDED,N002:SUCCEEDED,N003:SUCCEEDED
  GET /jobs/{id}: 200 SUCCEEDED context_upstream=["N001"]
  sample doc saved: examples/sample-generated-user-guide-v1.md
    (front matter: DOC-002, real project/template IDs, v1, DRAFT,
     generation_mode TEMPLATE_DRAFT; 17 NEEDS_INPUT markers)
  server stopped; live-check project + user deleted (dev DB left with
  only the seeded admin + 2 seeded templates)
```

### 12.3 Files delivered in Fase 3

```text
app/domain/enums.py (extended)   # DocumentStatus, GenerationMode, GenerationJobStatus (+PAUSED, D18),
                                 # GenerationJobKind, TemplateScope, GenerationEngine, new audit events
app/domain/errors.py             # ProviderError, ProviderNotConfiguredError, ProviderTimeoutError
app/core/config.py               # AI_PROVIDER / AI_MODEL / GENERATION_MAX_ATTEMPTS (default: no provider)
app/models/template.py           # Template, TemplateRevision, SchemaDefinition, SchemaRevision
app/models/document.py           # Document, DocumentRevision (immutable, full provenance)
app/models/job.py                # GenerationJob (kind/mode/status/items checkpoints/context_log)
app/models/__init__.py           # registry extended
app/infra/providers/base.py      # adapter contract (identity, capabilities, limits, errors, usage)
app/infra/providers/null_provider.py  # NoProviderConfiguredAdapter — raises, never produces content
app/infra/providers/registry.py  # adapter registry + resolve_adapter (null fallback)
app/services/template_service.py # TemplateSchemaService (precedence D20, version pinning, seeds)
app/services/context_service.py  # ContextAssemblyService (spec 7 order + context_log)
app/services/local_draft.py      # LocalDraftGenerator (TEMPLATE_DRAFT, markers, labels, 7 modes)
app/services/generation_service.py  # GenerationOrchestrator (single/batch, retry, pipeline, jobs)
app/services/brief_service.py    # D19 brief COMPLETE rule + complete_brief
app/schemas/template.py app/schemas/document.py
app/api/v1/templates.py          # template + schema CRUD/revisions
app/api/v1/documents.py          # documents, generate, revise, generate-batch
app/api/v1/jobs.py               # jobs get/list/pause/resume/cancel
app/api/v1/deps.py               # require_document_access, require_job_access
app/api/v1/briefs.py             # POST /brief/complete
app/scripts/seed_templates.py    # idempotent seed of 2 templates + 1 schema
app/main.py                      # routers wired, version 0.3.0
alembic/versions/8b4937776eef_phase3_templates_schemas_documents_.py
alembic/versions/9fb6eba96bdc_phase3b_deferred_foreign_keys.py
tests/conftest.py                # new enum types in test DB reset
tests/test_phase3_generation.py  # 15 tests (§16-8, 9, 10, 11, 22 + extras)
frontend/tsconfig.json frontend/next.config.js
frontend/src/lib/api.ts
frontend/src/app/layout.tsx frontend/src/app/page.tsx (login)
frontend/src/app/projects/page.tsx
frontend/src/app/projects/[id]/page.tsx  # brief/plan/documents/batch/jobs
examples/sample-generated-user-guide-v1.md + examples/README.md
README.md / IMPLEMENTATION_PLAN.md / REQUIREMENTS_TRACEABILITY.md (updated)
```

### 12.4 Known limitations / Fase 4 handover

- No AI provider is configured (by design); provider-engine
  generation returns 503 until a real adapter is registered. The
  template engine is the working generation path.
- Batch jobs run synchronously in-process (D2); a Redis/persistent
  worker is still deferred. Pause/cancel only take effect between
  documents, not mid-document.
- Plan validation runs are not persisted (D16); Fase 4 adds
  `ValidationRun`/`ValidationFinding` and reuses the same ruleset.
- No Approval/Review/Waiver models yet (Fase 4): document approval
  is untestable through the API — the §16-11 test sets APPROVED
  state directly in the DB to prove the failed-job invariant.
- Global template/schema creation is open to any authenticated user
  in the MVP (no global-admin role exists yet); project/workspace
  scopes are membership-checked.
- The PostgreSQL cluster was reset once (see §12.1.1): DB contents
  are rebuildable from migrations + seeds, but are not guaranteed
  persistent across VM resets.
- `npm run dev` has not been run (one server at a time — RAM);
  the frontend is verified via `next build` + `tsc --noEmit` only.

## 13. Fase 4 verification log (2026-11-28)

### 13.1 Deviations from the Phase 0 plan (all recorded, none silent)

1. **PostgreSQL cluster NOT reset this phase.** At Fase 4 start the
   cluster was online with databases `gde`/`gde_test` and role
   `gde_app` intact (verified by query); no rebuild was needed. The
   Fase 3 warning still stands: DB contents are rebuildable from
   migrations + seeds, not guaranteed persistent across VM resets.
2. **Circular FK in the Fase 4 migration (`bf749e18157c`):**
   `validation_findings.waived_by_waiver_id` → `waivers` and
   `waivers.scope_finding_id` → `validation_findings` reference each
   other. Autogenerate emitted an un-runnable order; the migration
   was rewritten to create `waivers` first without the
   `scope_finding_id` FK and add it afterwards with
   `op.create_foreign_key` (same deferred-FK pattern as Fase 1/3).
   Audit enum values for the six new event types are added with
   `ALTER TYPE ... ADD VALUE IF NOT EXISTS`.
3. **Front-matter nullability (validator behaviour, found live):**
   generated front matter carries `schema_version: null` when no
   schema is pinned. Spec §11 explicitly allows a documented null,
   so `VAL-FRONT-MATTER` treats `schema_version`/`template_id` null
   as valid (`FRONT_MATTER_NULLABLE`); any other required field that
   is null/empty still FAILs.
4. **Placeholder counting (validator behaviour, found by test):**
   the generated Provenance section documents the marker vocabulary
   in plain words ("Markers: NEEDS_INPUT, ..."). `VAL-PLACEHOLDER`
   counts only the bracketed marker form (`[NEEDS_INPUT]`,
   `[UNRESOLVED_REFERENCE]`); the vocabulary line is not a defect.
5. **Plan validation stays live (D16 unchanged):** Fase 4 persists
   *document* validation runs only. Plan validation
   (`POST /document-plans/{id}/validate`) still computes live and is
   not stored as a ValidationRun.
6. **Layer B for non-Markdown documents:** required-section and
   front-matter checks apply to Markdown only; JSON/CSV documents
   are covered by the layer A parse/schema/CSV checks instead.
7. **Test-only defect seeding:** Fase 4 tests insert crafted
   revisions through the test DB session (same technique Fase 3 used
   for the approved-content invariant); validation itself always runs
   through the real API against real PostgreSQL rows.

### 13.2 Verification evidence (exact outputs)

```text
$ .venv/bin/alembic upgrade head
9fb6eba96bdc -> bf749e18157c, phase4 validation runs findings reviews approvals waivers
$ .venv/bin/alembic current
bf749e18157c (head)
$ alembic revision --autogenerate -m "tmp diff check"  -> 0 op.* calls
  (model and database in sync; temp revision deleted)

$ .venv/bin/python -m pytest tests/ -q
69 passed, 2 warnings in ~95s
(1 health + 22 Fase 1 + 14 Fase 2 + 15 Fase 3 + 17 Fase 4; warnings:
unrelated anyio BlockingPortal DeprecationWarning + SQLAlchemy
cyclic-FK sort warning for document_revisions/generation_jobs/
validation_findings/waivers)

$ cd frontend && NODE_OPTIONS=--max-old-space-size=256 npx tsc --noEmit
(no errors)
$ NODE_OPTIONS=--max-old-space-size=512 npm run build
✓ Generating static pages (5/5)
  /  /projects  /projects/[id]  /projects/[id]/reviews
  /projects/[id]/validation  (First Load JS ~107-110 kB)

Live server check (uvicorn 127.0.0.1:8001, dev DB gde):
  health: 200 {"status":"ok","database":"ok"}
  register + login: 200
  create project: 201
  brief: 201 COMPLETE v1
  propose: 201 v1 DRAFT nodes=3
  approve: 200 APPROVED
  generate-batch: 201 SUCCEEDED items=N001:SUCCEEDED,N002:SUCCEEDED,N003:SUCCEEDED
  validate N002: 201 run PASS summary {PASS: 9} ruleset validation-ruleset-1.0
  validate again: 201; history GET: 2 runs (newest first)
  validate semantic_mode=provider: 503 provider_not_configured
  readiness: 200 ready=False blockers=[not_validated N001, missing_approval N001,
    missing_approval N002, not_validated N003, missing_approval N003]
  ready-for-export (before approval): 409
  submit-review: 201 PENDING; editor decision: 403; reviewer approve: 200 DECIDED
  approvals: [(v1, is_current=True)]
  ready-for-export (after approval): 200 ready=True; doc status READY_FOR_EXPORT
  revise after approval: 201 new revision v2; approvals: [(v1, is_current=False)]
  ready-for-export (after revise): 409
  diff v1/v2: +7/-5 lines, "2 section(s) materially changed: 'Content' (changed),
    'Provenance and Limitations' (changed)"
  impact N001: dependents needing review [] (N001 itself unchanged)
  audit: [validation.completed x2, review.submitted, review.decision,
    approval.granted, document.ready_for_export, ...]
  server stopped; live-check project + 3 users deleted (dev DB left with
  only the seeded admin + 2 seeded templates)
```

### 13.3 Files delivered in Fase 4

```text
app/domain/enums.py (extended)   # ValidationStatus, ValidationSeverity,
                                 # ReviewStatus, ReviewDecision, WaiverScopeType,
                                 # new audit events + role sets (D24)
app/models/validation.py         # ValidationRun, ValidationFinding (+ ruleset constants)
app/models/review.py             # Review, Approval, Waiver
app/models/__init__.py           # registry extended
app/services/validation_service.py  # layers A-E, run persistence, readiness gate (D25)
app/services/review_service.py   # submit/decide review, approvals, waivers (D23/D24)
app/services/revision_service.py # diff_revisions, impact_analysis (D26)
app/schemas/validation.py app/schemas/review.py
app/api/v1/validation.py         # validate, run history/detail, project validations, readiness
app/api/v1/reviews.py            # decision, review/approval/waiver lists + waiver create
app/api/v1/documents.py          # submit-review, diff, impact, ready-for-export
app/api/v1/deps.py               # require_review_access
app/main.py                      # routers wired, version 0.4.0
alembic/versions/bf749e18157c_phase4_validation_runs_findings_reviews_.py
tests/conftest.py                # new enum types in test DB reset
tests/test_phase4_validation.py  # 17 tests (§16-12, 13, 14, 15, 16, 21 + extras)
frontend/src/lib/api.ts          # ValidationRun/Finding/Readiness/Review/Approval/Waiver types
frontend/src/app/projects/[id]/validation/page.tsx  # validation workspace
frontend/src/app/projects/[id]/reviews/page.tsx     # reviews & approvals workspace
frontend/src/app/projects/[id]/page.tsx  # links to validation + reviews
README.md / IMPLEMENTATION_PLAN.md / REQUIREMENTS_TRACEABILITY.md (updated)
```

### 13.4 Known limitations / Fase 5 handover

- No AI provider is configured (by design); provider-backed semantic
  review returns 503, and the advisory layer is heuristic only.
- Plan validation runs are still not persisted (D16); only document
  validation runs are stored.
- Batch jobs run synchronously in-process (D2); a Redis/persistent
  worker is still deferred.
- Global template/schema creation is open to any authenticated user
  in the MVP (no global-admin role exists yet).
- `npm run dev` has not been run (one server at a time — RAM);
  the frontend is verified via `next build` + `tsc --noEmit` only.
- The Fase 4 migration leaves a SQLAlchemy cyclic-FK sort warning
  (document_revisions / generation_jobs / validation_findings /
  waivers); harmless, same class as the Fase 3 warning.


## 14. Fase 5 verification log (2026-11-28)

### 14.1 Deviations from the Phase 0 plan (all recorded, none silent)

1. **PostgreSQL cluster NOT reset this phase.** At Fase 5 start the
   cluster was online with databases `gde`/`gde_test` and role
   `gde_app` intact (verified with `pg_lsclusters` + a `psql` database
   list); no rebuild was needed. The Fase 3 warning still stands: DB
   contents are rebuildable from migrations + seeds, not guaranteed
   persistent across VM resets.
2. **Synchronous export, no job (D27).** The Phase 0 plan listed
   `exports.py` with job-style endpoints, but building a local
   text-only ZIP is fast; `POST .../exports` returns 201 directly
   with the package. No job ID is returned. Documented in the service
   docstring, README, and D27.
3. **Manifest self-hash (design detail).** A manifest cannot contain
   the SHA-256 of itself. `integrity.manifest_sha256` is the SHA-256
   of the canonical JSON of the manifest WITHOUT the `integrity`
   block, so it is recomputable by anyone reading the package. The
   ZIP's own SHA-256 is stored on the `ExportPackage` row (and the
   download `X-Package-SHA256` header), not inside the manifest.
4. **JSONB in-place mutation bug (found by test, fixed in-phase).**
   The service first built the manifest dict, passed it to the
   `ExportPackage` constructor, flushed, then mutated the same dict
   in place to set the real `package_id`. SQLAlchemy keeps that same
   object as the attribute's committed-state snapshot, so the mutated
   value compared equal to the snapshot and the UPDATE silently
   skipped the `manifest` column (the stored manifest kept
   `package_id: null`, while the ZIP's manifest was correct). Fixed by
   copying the dict (`json.loads(json.dumps(manifest))`) BEFORE
   mutating it; the regression is covered by the metadata test
   (`manifest.package_id == package id`). The same hazard applies to
   any JSONB column mutated after flush — do not do it.
5. **Absolute document paths are rejected, not stripped (found by
   test).** The first `sanitize_document_path` silently stripped a
   leading `/` from `/abs/path.md`, turning an absolute path into a
   relative one. It now raises 422 for absolute/drive-letter paths.
6. **Backup/restore needs the postgres superuser (found live).**
   `pg_dump` does not understand SQLAlchemy's `postgresql+psycopg://`
   scheme — the script strips the `+psycopg` driver suffix for CLI
   tools. The app role cannot `CREATE DATABASE`, and the dump contains
   `ALTER DEFAULT PRIVILEGES FOR ROLE postgres` statements the app
   role cannot replay — so `--test-restore` creates/drops the scratch
   database and restores it via `sudo -u postgres`, while verification
   queries run as the app role.
7. **Audit enum values:** autogenerate did not emit the 3 new
   `EXPORT_*` `audit_event_type` values; the migration adds them with
   `ALTER TYPE ... ADD VALUE IF NOT EXISTS` (same pattern as Fase 2/4).
8. **Live-check httpx quirk (environment, not code).** The live-check
   script's `httpx.Client` failed at construction with an invalid
   port from the sandbox proxy environment (`HTTP_PROXY` /
   `ALL_PROXY`); passing `trust_env=False` fixed it. The application
   itself does not use those variables.

### 14.2 Verification evidence (exact outputs)

```text
$ pg_lsclusters
16  main  5432  online  postgres  /var/lib/postgresql/16/main
$ psql -h localhost -U gde_app -d postgres -tAc "SELECT datname ..."
gde
gde_test

$ .venv/bin/alembic upgrade head
bf749e18157c -> 7de0ce8906cd, phase5 export packages
$ .venv/bin/alembic current
7de0ce8906cd (head)
$ alembic revision --autogenerate -m "tmp diff check"  -> 0 op.* calls
  (model and database in sync; temp revision deleted)

$ .venv/bin/python -m pytest tests/test_phase5_export.py -q
14 passed, 2 warnings in 40.27s
$ .venv/bin/python -m pytest tests/ -q
83 passed, 2 warnings in 134.55s
(69 Fase 1-4 + 14 Fase 5; warnings: unrelated anyio
BlockingPortal DeprecationWarning + SQLAlchemy cyclic-FK sort warning)

$ bash scripts/backup_db.sh
Backing up database 'gde' -> backups/gde-20261128-121948.sql.gz
Backup OK: ... (8228 bytes)
Checksum: ede48d1966d09f70eed14b0c700cd54482d9406ff74f5b8bc83a955fce9ebd80 ...
$ bash scripts/backup_db.sh --test-restore
Verifying checksum ... OK
Restoring into scratch database 'gde_restore_test' ...
Restore OK. Verifying scratch database ...
tables=27
alembic_version=7de0ce8906cd
users=1
projects=0
documents=0
export_packages=0
Dropping scratch database 'gde_restore_test' ...
Restore test PASSED
(scratch database confirmed gone afterwards)

$ cd frontend && NODE_OPTIONS=--max-old-space-size=256 npx tsc --noEmit
(no errors)
$ NODE_OPTIONS=--max-old-space-size=512 npm run build
  /projects/[id]/exports  2.73 kB  108 kB   (7 routes total)

Live server check (uvicorn 127.0.0.1:8001, dev DB gde; script /tmp/live5_check.py):
  health: 200 {"status":"ok","database":"ok"}
  register owner: 201; login: 200
  create project: 201
  brief: 201 COMPLETE v1
  propose: 201 v1 DRAFT nodes=3
  approve: 200 APPROVED
  N001/N002/N003: create 201, generate 201 SUCCEEDED, validate 201,
    submit-review 201, approve 200, ready-for-export 200
  project readiness: 200 ready=True
  create export: 201 package v1 LIVE_FIVE_EXPORT_CHECK_package_v1.zip
    42369 bytes, sha256 74afc923d93fc49f...
  export metadata: 200 integrity VERIFIED, manifest.package_id matches
  download: 200, 42369 bytes, sha256 matches, X-Package-SHA256 matches
  ZIP verified outside app (stdlib zipfile/hashlib/json only):
    10 files, all 9 manifest hashes match
  ops status: 200 {app_version 0.5.0, database ok, queue_depth 0, exports 1}
  server stopped; live-check project + 2 users deleted (dev DB left with
  only the seeded admin + 4 audit events)
```

### 14.3 Files delivered in Fase 5

```text
app/domain/enums.py (extended)   # EXPORT_CREATED/DOWNLOADED/DELETED audit events,
                                 # EXPORT_ROLES (D27)
app/core/config.py               # app_version setting (0.5.0)
app/models/export.py             # ExportPackage (immutable snapshot)
app/models/__init__.py           # registry extended
app/services/export_service.py   # ExportService: eligibility (D28), dynamic tree
                                 # (D29), control files, manifest + real SHA-256,
                                 # ZIP build + verify_zip_bytes, path safety,
                                 # storage, delete (D30)
app/schemas/export.py            # ExportCreateRequest/ExportResponse/OpsStatusResponse
app/api/v1/exports.py            # create/list/get/download/delete exports
app/api/v1/ops.py                # GET /api/v1/ops/status
app/api/v1/deps.py               # require_export_access (ExportAccess)
app/main.py                      # routers wired, version 0.5.0
scripts/backup_db.sh             # pg_dump backup + --test-restore to gde_restore_test
alembic/versions/7de0ce8906cd_phase5_export_packages.py
tests/test_phase5_export.py      # 14 tests (§16-17, 18, 19, 20, 23 + extras)
frontend/src/lib/api.ts          # ExportPackage/OpsStatus types
frontend/src/app/projects/[id]/exports/page.tsx  # export workspace
frontend/src/app/projects/[id]/page.tsx  # link to Exports
.gitignore                       # backups/ added
README.md / IMPLEMENTATION_PLAN.md / REQUIREMENTS_TRACEABILITY.md (updated)
```

### 14.4 Known limitations / handover for the final report (§17)

- No AI provider is configured (by design); provider-backed semantic
  review returns 503, and the advisory layer is heuristic only.
- Plan validation runs are still not persisted (D16); only document
  validation runs are stored.
- Batch jobs run synchronously in-process (D2); a Redis/persistent
  worker is still deferred. Export creation is also synchronous (D27).
- Global template/schema creation is open to any authenticated user
  in the MVP (no global-admin role exists yet).
- `npm run dev` has not been run (one server at a time — RAM);
  the frontend is verified via `next build` + `tsc --noEmit` only.
- No upload virus scan (R6): type/size validation only; ClamAV not
  verified on this VM.
- No PDF/DOCX export (spec §11: optional, explicitly out of MVP, R7).
- No Docker / container parity (R2); native run only.
- Audit events are append-only by convention (no API mutation) but
  there is no database-level REVOKE/trigger enforcing it yet.
- The Fase 5 migration leaves the SQLAlchemy cyclic-FK sort warning
  (document_revisions / generation_jobs / validation_findings /
  waivers); harmless, same class as the Fase 3 warning.
- Export format choice is ZIP only in this version
  (`package_format` other than "zip" returns 422); the UI offers one
  option. TXT/JSON/CSV documents export in their own formats inside
  the ZIP; there is no separate per-format package download.
- The backup script requires `sudo -u postgres` for the restore test
  (CREATE DATABASE + superuser-owned privilege statements); on a host
  without that sudo access the restore test cannot run.
- The dev database holds only the seeded admin (+ 4 audit events);
  the live-check ZIP sample was kept at /tmp/live5/ (ephemeral) and
  the dev-DB export file was removed with the cleanup.
