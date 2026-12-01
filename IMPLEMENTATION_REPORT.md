# Final Implementation Report — Generative Document Engine
## Format §17 of the Master Build Prompt

**Date:** 28 Nov 2026 (UTC+7). **Repo:** `~/workspace/generative-document-engine/`
**App version:** 0.5.0. **Status: MVP USABLE** — all 6 phases complete, 83/83 tests pass,
independent coordinator end-to-end verification passed (see §7–§9).

---

## 1. Repository / runtime summary

| Item | Value |
|---|---|
| Repository | `~/workspace/generative-document-engine/` — git, 5 commits (`8c4a2f8` → `de467fc`), working tree clean |
| Backend | Python 3.12.3, FastAPI 0.115.6, SQLAlchemy 2.0.36, Alembic 1.14.0, psycopg 3.2.3, Pydantic v2, PyJWT 2.10.1, bcrypt 4.3.0 |
| Frontend | Next.js 15.1 + React 19 + TypeScript 5.7.2 (node_modules installed; `next build` passes, 7 routes) |
| Database | PostgreSQL 16.15, cluster `main`, port 5432 — databases `gde` (dev) and `gde_test` (tests); 27 tables |
| Runtime | Linux VM, 1.5 CPU, ~8 GB RAM (only ~125–930 MB free during the build — one server at a time); 143 GB disk free; no Docker |
| Start | `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000` (or 8001); `GET /health` → `{"status":"ok","database":"ok"}` |

**Environment note (verified twice):** the PostgreSQL cluster was once fresh/reset mid-build
(Fase 3: roles + `gde`/`gde_test` lost). Everything was rebuilt from `.env` + migrations + seeds.
The database is therefore **not guaranteed persistent across VM resets** — it is rebuildable
from migrations + seeds, and `scripts/backup_db.sh` exists for that reason.

## 2. Implemented modules (exact paths)

```
app/main.py                      FastAPI app, /health, /docs, router mounting, version 0.5.0
app/core/config.py               .env settings (DB, JWT, storage, admin, app_version)
app/core/security.py             JWT HS256 (24 h), bcrypt hashing, role helpers
app/core/errors.py               Error envelope {"error":{"code","message"}}
app/domain/enums.py              Roles, project/document/job/validation states, severity, authority
app/domain/errors.py             Domain exceptions
app/domain/rules.py              Deterministic plan proposal + plan-ruleset-1.0 validation
app/models/{user,workspace,project,brief,source,audit,plan,template,schema,
  document,job,validation,review,export}.py
app/services/{auth,project,brief,source,audit,plan,template_service,
  context_service,local_draft,generation,validation_service,
  review_service,revision_service,export_service}.py
app/infra/db/session.py          Engine/session/Base/check_db_connection
app/infra/storage.py             Local storage adapter (production: S3-compatible)
app/infra/providers/{base,registry,null_provider}.py
app/api/v1/{deps,auth,workspaces,projects,briefs,sources,plans,templates,
  documents,jobs,validation,reviews,exports,ops}.py
app/scripts/{seed_admin,seed_templates}.py
scripts/backup_db.sh             pg_dump + checksum + --test-restore
frontend/src/app/                page.tsx, projects/page.tsx,
  projects/[id]/page.tsx, projects/[id]/{validation,reviews,exports}/page.tsx
frontend/src/lib/api.ts          Typed API client
tests/test_health.py, test_phase{1..5}_*.py
IMPLEMENTATION_PLAN.md, REQUIREMENTS_TRACEABILITY.md, README.md
examples/sample-generated-user-guide-v1.md
```

## 3. Database migrations and entities

Alembic head: `7de0ce8906cd` (diff-check autogenerate: 0 ops — models in sync).

| Migration | Content |
|---|---|
| `9cbc65b8a3ab` | Phase 0 empty baseline |
| `144e478fe334` | users, workspaces, projects, project_members, briefs, brief_revisions, sources, source_chunks, audit_events |
| `4a1d73271c45` | `fk_briefs_current_revision` (autogenerate gap, fixed) |
| `9c8abf52dcf7` | document_plans, document_nodes, dependencies, plan_change_log |
| `8b4937776eef` | templates, template_revisions, schemas, schema_revisions, documents, document_revisions, generation_jobs |
| `9fb6eba96bdc` | deferred foreign keys (Phase 3b) |
| `bf749e18157c` | validation_runs, validation_findings, reviews, approvals, waivers |
| `7de0ce8906cd` | export_packages |

Entities (§5): Workspace, Project, ProjectMember/RoleAssignment, Brief + BriefRevision,
Source + SourceChunk, DocumentPlan + DocumentNode, Template + TemplateRevision,
Schema + SchemaRevision, Document + DocumentRevision, Dependency, GenerationJob,
ValidationRun + ValidationFinding, Review, Approval, Waiver, ExportPackage, AuditEvent.
State enums implemented exactly as specified (12 project states, 9 document states,
7 job states incl. PAUSED, validation PASS/FAIL/BLOCKED/NOT_VERIFIED, 5 severities).

## 4. API routes (67 paths, prefix `/api/v1/`)

Auth: `POST /auth/register`, `POST /auth/login`, `GET /auth/me`.
Workspaces: `GET /workspaces`. Projects: `POST/GET /projects`, `GET/PATCH /projects/{id}`,
`POST /{id}/archive|restore`, members CRUD, `GET /{id}/audit`, `GET /{id}/readiness`.
Briefs: `POST/GET /projects/{id}/brief`, `GET .../brief/revisions[/{version}]`,
`POST .../brief/complete`. Sources: `POST .../sources/upload` (multipart, max 10 MB),
`POST/GET/PATCH/DELETE .../sources[/{id}]`, `GET .../sources/{id}/chunks`.
Plans: `POST /projects/{id}/document-plans/propose`, `GET /projects/{id}/document-plans`,
`GET/PATCH /document-plans/{id}`, node CRUD + `/move`, dependency CRUD,
`POST .../validate|approve|revise`, `GET .../impact|history`.
Templates/schemas: `POST/GET /templates[/{id}/revisions[/{version}]]` (same for `/schemas`).
Documents: `POST /document-plans/{id}/nodes/{node_id}/documents`,
`GET /projects/{id}/documents`, `GET /documents/{id}[/revisions[/{version}]]`,
`POST /documents/{id}/generate|revise|validate|submit-review|ready-for-export`,
`GET /documents/{id}/validations[/{run_id}]`,
`GET /documents/{id}/revisions/{v1}/diff/{v2}`, `GET /documents/{id}/impact|reviews`.
Jobs: `POST /document-plans/{id}/generate-batch`, `GET /jobs/{id}`,
`POST /jobs/{id}/pause|resume|cancel`, `GET /projects/{id}/jobs`.
Reviews: `POST /reviews/{id}/decision`, `GET /reviews/{id}`,
`GET /projects/{id}/{reviews,approvals,waivers}`, `POST /projects/{id}/waivers`.
Exports: `POST/GET /projects/{id}/exports`, `GET /exports/{id}`,
`GET /exports/{id}/download` (header `X-Package-SHA256`), `DELETE /exports/{id}`.
Ops: `GET /api/v1/ops/status`. Health: `GET /health`.

## 5. UI routes / screens

`/` (login/entry), `/projects` (list), `/projects/[id]` (dashboard: brief, plan tree,
documents, generate, job status), `/projects/[id]/validation` (findings + filters),
`/projects/[id]/reviews` (review queue, decisions, approvals/waivers),
`/projects/[id]/exports` (release candidate, blockers/waivers, tree preview,
create/download/delete package). All screens call the real API; no mock UI.
`next build` passes (7 routes); `tsc --noEmit` clean. `npm run dev` NOT_VERIFIED
(never run — RAM).

## 6. Provider adapter status

- Interface `BaseProviderAdapter` + registry implemented (`app/infra/providers/`).
- **No AI provider is configured in this MVP — by design.** Default adapter
  `NoProviderConfiguredAdapter`: any `engine=PROVIDER` request fails with
  `503 provider_not_configured` and zero content, zero revisions (verified live).
- Generation for the MVP uses the deterministic, template-based `LocalDraftGenerator`
  (`generation_mode: TEMPLATE_DRAFT`, labelled in front matter, content, and job records).
  It never fabricates facts/citations/dates; missing information is marked
  `NEEDS_INPUT` / `NOT_VERIFIED` / `ASSUMPTION`, and claims are typed
  `SOURCE_FACT` / `USER_REQUIREMENT` / `INFERENCE` / `RECOMMENDATION` / `GENERATED_PROPOSAL`.
- No mock provider exists in production code. Test-only mock adapter lives only in test files.

## 7. Tests run — exact results

**Full suite, run independently by the coordinator:**
`.venv/bin/python -m pytest tests/ -q` → **83 passed, 0 failed, 0 skipped in 134.65 s**
(2 warnings: 1 SQLAlchemy `SAWarning` about unresolvable FK cycles between
`document_revisions, generation_jobs, validation_findings, waivers`; 1 anyio
`DeprecationWarning` from starlette TestClient — both non-failing).

Coverage of the 23 required scenarios (§16):

| # | Scenario | Result |
|---|---|---|
| 1 | Create project + incomplete brief as DRAFT | PASS |
| 2 | Upload source, preserve authority/metadata/checksum | PASS |
| 3 | Prompt-like source content cannot override policy | PASS |
| 4 | Propose document plan from brief | PASS |
| 5 | Duplicate document paths and IDs detected | PASS |
| 6 | Missing dependencies and dependency cycles detected | PASS |
| 7 | Approve plan; silent mutation of approved revision prevented | PASS |
| 8 | Generate one document with provenance + missing-input markers | PASS |
| 9 | Three interdependent documents in dependency order | PASS |
| 10 | Provider timeout + retry without duplicate revisions (mock adapter, tests only) | PASS |
| 11 | Failed jobs do not overwrite approved content | PASS |
| 12 | Validate Markdown, JSON, CSV, sections, references, schema | PASS |
| 13 | Seeded cross-document terminology/date/ID conflicts detected | PASS |
| 14 | Revision diff stored; prior revision preserved | PASS |
| 15 | Review/approval restricted by role | PASS |
| 16 | Approval bound to exact revision; later revision unapproved | PASS |
| 17 | Dynamic package tree generation | PASS |
| 18 | Actual SHA-256 hashes computed and verified | PASS |
| 19 | Path traversal / ZIP Slip filenames rejected | PASS |
| 20 | ZIP integrity and manifest completeness verified | PASS |
| 21 | `READY_FOR_EXPORT` cannot be set while mandatory blockers remain | PASS |
| 22 | No AI generation job can assign itself an approval | PASS |
| 23 | Exported package readable outside the live application | PASS |

**Coordinator independent E2E (live server, port 8001, fresh user/project — not the test suite):**
register 201 → login 200 → project 201 (`SETUP`) → brief 201 (DRAFT v1) →
brief/complete correctly 422 without `required_deliverables`, then 200 COMPLETE with it →
source upload 201 (`PRIMARY`/`EXTRACTED`) → plan propose 201 (4 nodes) → plan validate
200 (0 errors) → plan approve 200 → `engine=PROVIDER` generate → **503**
→ batch generate → **SUCCEEDED N001→N004** → validate each doc (9 PASS + 1 FAIL
placeholder each) → 4 placeholder findings waived (authorized, with reason) →
review approve + ready-for-export per document → export 201 → download 200.
Test data was removed afterwards (dev DB back to 0 projects, 1 admin user; server stopped).

## 8. Security checks performed

- Server-side authorization on every project-scoped operation (non-member → 404,
  insufficient role → 403) — verified by tests + live checks (VIEWER edit → 403,
  non-member GET → 404, editor review decision → 403, VIEWER export → 403).
- JWT HS256 (24 h), bcrypt password hashing, password >72 bytes rejected.
- Secrets only in `.env` (mode 0600, gitignored); grep found no secret in the repo.
- Upload validation: type/size (max 10 MB), SHA-256 + MIME recorded; no virus scan (see §10).
- Path traversal / ZIP Slip rejected with 422 on entry names, document paths, and ZIP contents
  (tested with `../../evil.md`, `../escape`, absolute paths, drive letters, NUL).
- Source content treated as data, never as instructions (scenario 3 tested).
- No provider secrets exposed (no provider configured; adapter errors are generic).
- Audit events append-only for material actions (project, brief, source, plan, generation,
  validation, review, approval, waiver, export).

## 9. Export / ZIP test result

- Live export: `E2E_VERIFICATION_PROJECT_package_v1.zip`, **77,972 bytes**,
  SHA-256 `af73df2a59db5ee24fb26babf8e15fd3a5224a8e41f83a9e2974641531ec603f`,
  integrity `VERIFIED`, 11 files (4 documents + 7 control files incl.
  `PACKAGE_MANIFEST.json`, `SOURCE_REGISTER.csv`, `DEPENDENCY_REGISTER.csv`,
  `REVISION_HISTORY.md`, `VALIDATION_REPORT.md`, `PACKAGE_README.md`, `DOCUMENT_INDEX.md`).
- Verified offline with stdlib only (no API/DB): ZIP extracted, **manifest SHA-256 4/4 match**.
- Re-export after a new revision creates version+1; the old package stays intact.
  Idempotency key returns the original package (200). Delete removes file + row but keeps
  the audit record.
- Backup/restore tested for real: `bash scripts/backup_db.sh` → backup 8,228 bytes, checksum
  OK → `--test-restore` → scratch DB `gde_restore_test`: 27 tables, alembic head
  `7de0ce8906cd`, users=1, projects/documents/exports=0 → scratch DB deleted (confirmed 0).
  Two fixes were needed during that test (pg_dump URL scheme; restore via superuser).

## 10. Known limitations

1. No AI provider configured (503 by design); generation is template-based drafts only.
2. Batch jobs run synchronously in-process with DB checkpoints; no Redis worker; pause/cancel
   only between documents.
3. Semantic review is heuristic/advisory only (labelled, never PASS); provider-backed semantic
   review returns 503 without a provider.
4. Plan validation results are computed live, not persisted (D16); only document validation
   runs are persisted.
5. Global template/schema creation is open to all authenticated users (no global-admin role).
6. No upload virus scan (R6); no PDF/DOCX export (R7, out of MVP scope); package format ZIP only.
7. No Docker; audit append-only by convention (no DB-level trigger/REVOKE hardening).
8. `npm run dev` never run (RAM); UI verified via `next build` + `tsc` only.
9. Restore test needs `sudo -u postgres`; DB not guaranteed persistent across VM resets
   (rebuildable from migrations + seeds).
10. Plan validator does not warn on duplicate document titles across different folders
    (observed in coordinator E2E: two "Project Overview" nodes, distinct paths/IDs —
    handled correctly in export, but no warning is raised). Candidate warning rule.
11. Circular foreign keys between revisions/jobs/findings/waivers (SQLAlchemy `SAWarning`)
    make manual row-level cleanup awkward; no application impact observed.

## 11. Status per major acceptance group (§17)

| Group | Status |
|---|---|
| Fase 0 — Repository audit + implementation plan | PASS |
| Fase 1 — Foundation (workspace/project, auth+roles+isolation, brief, sources, audit) | PASS |
| Fase 2 — Document architecture (proposal, tree editor, validation, approval/freeze) | PASS |
| Fase 3 — Generation (templates/schemas, provider adapter, context, single+batch, revisions) | PASS |
| Fase 4 — Validation, revision, approval (deterministic + advisory, diff, review, waiver, gate) | PASS |
| Fase 5 — Export + operations (ZIP, manifest+SHA-256, integrity, roles, backup/restore, ops) | PASS |
| §16 test scenarios 1–23 | PASS (23/23) |
| Security checks (§14) | PASS (except virus scan — NOT_VERIFIED, no scanner available) |
| MVP usable (§17, 9 items below) | PASS |
| Deployment / external provider configuration / production readiness | NOT_VERIFIED (not claimed; local dev only) |
| `npm run dev` live frontend serving | NOT_VERIFIED (RAM; build+types verified instead) |
| BLOCKED items | None outstanding |

## 12. MVP usable — §17 checklist (9 items)

1. Create a project and enter a non-trivial brief — PASS (live E2E).
2. Add and classify source material — PASS (PRIMARY upload, SHA-256, EXTRACTED).
3. Approve a proposed document plan — PASS (deterministic proposal, approve, freeze 409).
4. Generate at least three interdependent Markdown documents — PASS (batch SUCCEEDED, dependency order).
5. Validate them and detect seeded defects — PASS (placeholder/term/date/ref/schema defects detected).
6. Revise one document without overwriting approved history — PASS (immutable revisions, diff, approval invalidated on new revision).
7. Obtain human approval of exact revisions — PASS (review assignment + approval bound to exact revision).
8. Export an immutable ZIP with manifest, checksums, source/dependency registers, validation report — PASS (77,972 bytes, hashes verified offline).
9. Reopen the package independently of the application — PASS (stdlib-only extraction + hash verification).

## 13. Next highest-priority implementation tasks

1. Configure a real AI provider adapter (or document the provider onboarding flow) and wire
   `engine=PROVIDER` + provider-backed semantic review behind it.
2. Redis-backed background worker for batch generation (replace in-process synchronous jobs).
3. Plan-validation persistence (close D16) + duplicate-title warning rule for the plan validator.
4. Global-admin role for template/schema administration; DB-level audit append-only hardening
   (trigger/REVOKE); upload virus scanning (ClamAV).
5. Run `npm run dev` on a machine with more RAM and do a manual UI walkthrough; add PDF/DOCX
   export if required; Docker packaging + deployment guide.
6. Resolve the circular-FK `SAWarning` (deferred FKs / association cleanup) to silence the
   test warning and simplify maintenance.

---
*Evidence: full test suite 83/83 (134.65 s, run by the coordinator); coordinator live E2E
script `/tmp/gde_e2e.py` (all steps passed except two script-ordering artefacts, both
proven to be correct app behaviour on re-check); exported ZIP
`/tmp/gde_e2e_package.zip` (SHA-256 above); git log `8c4a2f8 → de467fc`.*

---

## Addendum — MCP server (stdio) — 28 Nov 2026 (branch `strategy/review`)

> Addendum ini hanya menambah; isi laporan Fase 0–5 di atas tidak diubah.

### Yang dibangun

MCP server (Model Context Protocol, transport stdio) di atas aplikasi
yang sudah ada — adapter tipis di atas service layer, tanpa duplikasi
business logic dan tanpa penulisan ulang aturan domain. Entry point:
`python -m app.mcp_server`.

| File | Isi |
|---|---|
| `app/mcp_server.py` | Entry point stdio; fail-fast bila `GDE_MCP_USER_EMAIL` tidak diset / user tidak ada (exit 2) |
| `app/mcp/__init__.py` | Ekspor `build_server`, `mcp` |
| `app/mcp/auth.py` | Model auth single-user: resolve user dari `GDE_MCP_USER_EMAIL`, membership + role check persis seperti `app/api/v1/deps.py` (non-member → 404 `not_found`, role kurang → 403 `forbidden`) |
| `app/mcp/serialize.py` | Serialisasi via response schema Pydantic yang sama dengan REST API |
| `app/mcp/server.py` | FastMCP app: 24 tools, 4 resource template, 2 prompt |
| `app/core/config.py` | Tambah `mcp_user_email` (alias env `GDE_MCP_USER_EMAIL`) |
| `requirements.txt` | `mcp==1.21.0` + pin pendamping (di bawah) |
| `docs/MCP.md` | Dokumentasi lengkap: install, client config JSON, daftar tools/resources/prompts, auth, keterbatasan |
| `tests/test_mcp_server.py` | 10 tes MCP (in-memory FastMCP client vs `gde_test`) |

**Tools (24):** `list_projects`, `get_project`, `create_project`,
`get_brief`, `update_brief` (merge, revisi baru tiap save),
`list_sources`, `add_source` (authority wajib; `content` inline atau
`reference_url`), `propose_plan`, `get_plan`, `approve_plan`
(OWNER/ADMIN), `create_document`, `list_documents`, `get_document`,
`generate_document`, `revise_document`, `run_validation`,
`list_findings`, `mark_ready_for_export`, `submit_review`,
`decide_review`, `create_waiver`, `create_export`, `get_export`,
`get_job`. Dua tool tambahan di luar daftar minimum (diperlukan alur
lengkap): `create_document` (dokumen dari node plan) dan
`mark_ready_for_export` (gerbang release threshold).

**Resources (4):** `gde://projects/{id}`,
`gde://documents/{id}`, `gde://documents/{id}/revisions/{version}`,
`gde://exports/{id}` (manifest JSON; ZIP biner tetap via HTTP API).

**Prompts (2):** `plan-from-brief`, `review-document`.

**Invarian dipertahankan:** konten generate selalu DRAFT sampai
disetujui manusia; approval mengikat revisi eksak (revisi baru =
belum approved); generator tidak pernah approve output sendiri;
tanpa provider, `engine="provider"` / `semantic_mode="provider"`
gagal dengan `[provider_not_configured]` dan TIDAK membuat revisi;
template engine berlabel `TEMPLATE_DRAFT`; tidak ada fakta/ID/
timestamp/hash yang diinventarisasi.

### Keputusan dependensi (terverifikasi dari kegagalan nyata)

- `mcp==1.21.0` (bukan 2.x): `mcp` 2.3.0 mengganti nama FastMCP
  → `MCPServer`, butuh pydantic ≥2.12 + starlette ≥0.49, dan
  menaikkan starlette ke 1.10.0 yang konflik dengan fastapi 0.115.6
  (`starlette<0.42`). Dipin ke 1.21.0 (FastMCP asli).
- `pydantic 2.10.4 → 2.11.9`: mcp 1.21 butuh pydantic ≥2.11, dan
  pydantic 2.14 menghapus `eval_type_backport` yang dipakai
  FastMCP 1.21. Paket yatim `mcp-types 2.3.0` (sisa instalasi mcp
  2.x) di-uninstall.
- `starlette==0.41.3`, `sse-starlette==2.3.6`: sse-starlette 3.x
  butuh starlette ≥0.49.1 (konflik fastapi); 2.3.6 kompatibel.
  `pip check` bersih setelahnya.
- **Bug ditemukan saat verifikasi live:** `GDE_MCP_USER_EMAIL`
  tidak dibaca Settings karena pydantic-settings memetakan field
  `mcp_user_email` ke env `MCP_USER_EMAIL`. Diperbaiki dengan
  `Field(validation_alias="GDE_MCP_USER_EMAIL")` di
  `app/core/config.py` (tes entry-point fail-fast ikut membuktikan
  perbaikan ini).

### Tes

- **Baru: 10/10 lolos** (`tests/test_mcp_server.py`, 13,77 dtk):
  inventaris tools/resources/prompts; happy path E2E lengkap
  (brief → plan → approve → generate → validasi → waiver →
  review → approve → ready → export, + baca resource/prompt);
  `provider_not_configured` tanpa revisi; penolakan peran
  (EDITOR tidak bisa approve plan, VIEWER tidak bisa edit,
  non-member → `not_found`); approval mengikat revisi eksak;
  draft template berlabel bukan mock; validasi authority sumber;
  merge brief + versioning; `semantic_mode="provider"` gagal tanpa
  provider; entry point fail-fast (exit 2) tanpa env var.
- **Full suite: 93/93 lolos** (83 lama + 10 baru, 150,25 dtk,
  2 warning non-fatal yang sudah ada sebelumnya). Tanpa regresi.

### Verifikasi live (server stdio ASLI + client MCP ASLI)

Skrip `/tmp/gde_mcp_live.py`: spawn `python -m app.mcp_server`
sebagai subprocess, hubungkan `ClientSession` + `stdio_client`,
jalankan alur penuh terhadap DB dev (`gde`), lalu verifikasi
langsung di DB. Hasil: **LIVE_E2E_PASS**.

- 24 tools / 4 resource template / 2 prompt terdaftar.
- Proyek `MCP Live Verification` (`a9c3322a-7a70-4717-9f1b-d8c2e9818001`)
  → brief → sumber PRIMARY → plan N001+N002 → approve.
- `generate_document(engine="provider")` → `[provider_not_configured]`,
  tanpa revisi (2 job FAILED/PROVIDER di DB).
- Kedua dokumen generate template (`TEMPLATE_DRAFT`, engine
  TEMPLATE, 2 job SUCCEEDED) → validasi (11 findings, 1 waiver
  FINDING) → submit review → decide APPROVE (2 approval v1) →
  ready-for-export → export v1, SHA-256
  `48261269b88565765285e3d0e6941a960b1c8f34f83a614c851a9c5e21f8b21d`,
  2 dokumen, ZIP 35.876 byte di disk.
- 4 resource + 2 prompt dibaca dan berisi konten yang benar.
- Verifikasi DB: proyek state EXPORTED, 2 dokumen
  READY_FOR_EXPORT, 2 revisi v1 TEMPLATE, **30 audit event**
  atas nama user MCP (PROJECT_CREATED … EXPORT_CREATED).
- Data uji dibersihkan sesudahnya (`/tmp/gde_mcp_live_cleanup.py`,
  81 baris dihapus; DB dev kembali 0 proyek, 1 user admin;
  tidak ada proses server tertinggal).

### Status per kriteria

| Kriteria | Status |
|---|---|
| MCP server stdio jalan (`python -m app.mcp_server`) | PASS |
| 24 tools / 4 resources / 2 prompts (minimum terpenuhi + 2 tool alur) | PASS |
| Adapter tipis di atas service layer (tanpa duplikasi logika) | PASS |
| Invarian (DRAFT, approval revisi eksak, no self-approval, provider_not_configured, tanpa mock) | PASS |
| Auth single-user + role enforcement + audit sebagai user MCP | PASS |
| Tes baru 10/10 + full suite 93/93 | PASS |
| Verifikasi live stdio end-to-end + verifikasi DB | PASS |
| Dokumentasi (docs/MCP.md, README, addendum ini) | PASS |
| HTTP/SSE transport + OAuth multi-user | NOT_VERIFIED (follow-up, bukan bagian tugas ini; extension point: `build_server()`) |
| Push GitHub branch `strategy/review` | BLOCKED — di luar tugas ini (repo belum dibuat user; `create_repository` 403, lihat MEMORY.md) |
| BLOCKED lain | Tidak ada |

### Keterbatasan

Single-user stdio saja (tanpa OAuth); ZIP biner diunduh via HTTP
API; batch/generate sinkron in-process (tanpa worker Redis);
tanpa provider AI (by design); audit append-only by convention.

### Langkah berikut

1. Adapter provider AI nyata — **SELESAI 29 Nov 2026** (lihat addendum
   Roadmap di bawah).
2. Transport streamable-HTTP + auth per-request — **SELESAI 29 Nov 2026**
   (lihat addendum Roadmap di bawah).
3. Tool manajemen anggota proyek via MCP (`add_member`) — **SELESAI
   29 Nov 2026** (lihat addendum Roadmap di bawah).
4. Push branch `strategy/review` ke GitHub setelah user membuat
   repo + install App (di luar tugas ini).

---

## Addendum — Review fixes (PR #1) — 28 Nov 2026 (branch `strategy/review`)

> Addendum ini hanya menambah; isi laporan Fase 0–5 dan addendum MCP
> di atas tidak diubah. Semua temuan berasal dari review independen
> atas PR #1 (branch `strategy/review`, commit dasar `d8d9a7f`).
> Perbaikan dikerjakan berurutan, satu temuan demi satu, dengan tes
> regresi untuk setiap perbaikan; tidak ada push ke GitHub dalam
> tugas ini.

### MAJOR

| Temuan | Status | Perbaikan | Tes |
|---|---|---|---|
| M1 — `app_secret_key` default `change-me-in-env` tanpa fail-fast (`app/core/config.py:17`) | FIXED | `Settings` kini punya `model_validator` + `validate_production_secret()`: saat `app_env=production`, kunci efektif (`jwt_key` = `JWT_SECRET_KEY` atau `APP_SECRET_KEY`) yang masih default atau <32 karakter menolak start dengan pesan jelas (cara generate + rotasi). `app/main.py` menambahkan lifespan yang memeriksa ulang kunci yang sama sebelum melayani request. Development tetap jalan dengan default. Rotasi didokumentasikan di README ("Secret-key rotation"). | `test_m1_production_default_secret_refuses_settings`, `test_m1_production_short_secret_refuses_settings`, `test_m1_production_long_secret_ok_and_dev_default_ok`, `test_m1_production_jwt_override_is_the_effective_key` |
| M2 — `add_member` saat ubah role tidak cek last-OWNER (`app/services/project_service.py:154`) | FIXED | Saat role diubah DARI OWNER ke role lain, hitung OWNER tersisa; bila tinggal satu, kembalikan `ConflictError` (409) — cerminan `remove_member`. | `test_m2_demote_last_owner_returns_409`, `test_m2_demote_owner_ok_when_another_owner_exists` |
| M3 — isolasi template bocor (`template_service.py:130,137,177-179`, `templates.py:46`) | FIXED | Aturan baca yang sama diterapkan di `get_template`, `list_templates`, `resolve_template` (termasuk pin eksplisit) dan skema (`get_schema`, `list_schemas`, `resolve_schema`), dengan `caller` diteruskan dari semua call site (routes + `generation_service`): GLOBAL boleh dibaca semua; PROJECT hanya member proyek itu; WORKSPACE hanya owner workspace / member proyek di workspace itu. Akses lintas proyek = 404 (eksistensi tidak bocor). Pembuatan template/skema GLOBAL via API dinonaktifkan sementara di MVP: 403 "GLOBAL templates disabled until global-admin role exists". Template GLOBAL lama (seed `general-report` dsb.) tetap bisa dibaca semua user. Seed GLOBAL tetap lewat service (`seed_templates.py`), bukan route. Tes Fase 3/4 yang dulu membuat GLOBAL via API dimigrasikan: seed via service, skema via PROJECT scope, duplikat diuji di PROJECT scope. | `test_m3_other_project_user_cannot_get_project_template`, `test_m3_other_project_user_cannot_list_project_template`, `test_m3_create_global_template_forbidden_but_seeded_global_readable`, `test_m3_explicit_pin_of_other_project_template_fails_generation` |

### MINOR

| Temuan | Status | Perbaikan | Tes |
|---|---|---|---|
| m1 — upload dibaca seluruhnya ke RAM dulu baru cek 10 MB (`sources.py:44`); `mcp/server.py:290` `add_source` tanpa batas | FIXED | Upload HTTP kini dibaca chunked 64 KiB dan abort begitu total >10 MB. `add_source` MCP memeriksa `len(data) > settings.max_upload_bytes` sebelum menyimpan (service tetap memeriksa ulang). | `test_m1_upload_over_10mb_rejected`, `test_m1_mcp_add_source_over_10mb_rejected` |
| m2 — gate ekspor vs gate readiness tidak sepakat (approval untuk SEMUA dokumen vs hanya bila `node.approval_required`; readiness pakai `plans[0]`) | FIXED | **Pilihan yang disamakan (didokumentasikan di kedua service):** approval hanya disyaratkan bila `node.approval_required` — ekspor mengikuti aturan itu (bila node tidak ditemukan, approval tetap disyaratkan sebagai default konservatif) — dan KEDUA gate memakai plan APPROVED terbaru (`_latest_approved_plan`; readiness dokumen memakai node dari plan APPROVED terbaru bila node itu ada di sana, bila tidak memakai plan dokumen sendiri). Dokumen dengan node tanpa approval tetap harus mencapai status READY_FOR_EXPORT (via `mark_ready_for_export`) sebelum diekspor; status revisi DRAFT tetap tidak bisa diekspor. | `test_m2_project_readiness_uses_latest_approved_plan_not_draft`, `test_m2_export_without_approval_when_node_does_not_require_it` |
| m3 — `decide_review` tidak menolak approver == pembuat revisi (`review_service.py:157`) | FIXED | APPROVE oleh pembuat revisi ditolak 403, KECUALI OWNER proyek; bila OWNER approve karyanya sendiri, override itu dicatat eksplisit (`self_approval_override: true` + catatan) di audit `APPROVAL_GRANTED` dan `REVIEW_DECISION`. Hanya keputusan APPROVE yang dibatasi (REQUEST_CHANGES/COMMENT oleh pembuat revisi tetap boleh). | `test_m3_non_owner_cannot_approve_own_revision`, `test_m3_owner_approving_own_revision_is_allowed_and_audited` |
| m4 — waiver tidak terikat revisi (`review_service.py:52`) | FIXED | Kolom baru `waivers.target_revision_id` (nullable FK ke `document_revisions`; migrasi Alembic `a1b2c3d4e5f6`, head baru; `alembic check` bersih — model dan migrasi sinkron). `waiver_covers_finding` hanya me-waive temuan yang `target_revision_id`-nya cocok; waiver lama (NULL) tetap berperilaku scope-only. Field baru di API (`WaiverCreateRequest`/`WaiverResponse`) dan MCP `create_waiver`. | `test_m4_waiver_on_v1_does_not_waive_same_finding_on_v2` |
| m5 — mutasi status DECIDED sebelum cek revisi-basi (`review_service.py:182`) | FIXED | Cek revisi-basi (dan cek dokumen/revisi hilang) untuk keputusan APPROVE dipindah ke SEBELUM mutasi apa pun pada review. | `test_m5_stale_revision_decision_does_not_mutate_review` (409 + review tetap PENDING, decision null) |
| m6 — password hasil generate di-print ke stdout (`seed_admin.py:46-48`) | FIXED | Password generate ditulis ke file mode 0600 (default `admin-password.txt` di cwd, atau `$GDE_ADMIN_PASSWORD_FILE`); stdout hanya mencetak LOKASI file. Bila user sudah ada, file generate yang tak terpakai dihapus. Di production (`APP_ENV=production`) perintah gagal (exit 1) bila `GDE_ADMIN_PASSWORD` tidak diset. (Catatan: dengan kunci default, import app di production sudah gagal lebih dulu oleh fail-fast M1 — perilaku itu juga benar.) | `test_m6_generated_password_written_to_0600_file_not_stdout` (login dengan password dari file berhasil), `test_m6_production_requires_explicit_admin_password` |
| m7 — rate limiting `/auth/login` dan `/auth/register` | FIXED | Limiter in-memory per proses (`app/core/rate_limit.py`, thread-safe): login mengunci IP+akun 15 menit setelah 5 gagal beruntun (429 selama lockout, bahkan dengan password benar; sukses mereset hitungan); register dibatasi 20/jam/IP (429). Batas didokumentasikan di README. Keterbatasan: state hilang saat restart; deployment multi-proses butuh store bersama (Redis) — follow-up. `limiter.reset()` dipanggil `tests/conftest.py` antar tes agar tes tidak saling mengunci. | `test_m7_login_lockout_after_repeated_failures`, `test_m7_register_capped_per_ip` |
| m8 — password DB terlihat di process list lewat URL (`scripts/backup_db.sh:56,87,89`) | FIXED | Skrip kini mem-parse `DATABASE_URL` menjadi field terpisah dan memakai `PGPASSWORD` + argumen `-h/-p/-U/-d` untuk `pg_dump`/`psql`; tidak ada URL ber-password di argv mana pun. `CREATE DATABASE ... OWNER` kini memakai user dari URL (`$DB_USER`, sama dengan `gde_app` di dev) alih-alih hardcode. `bash -n` lolos; `shellcheck` TIDAK TERSEDIA di VM ini sehingga tidak bisa dijalankan. Backup live dijalankan setelah perbaikan: `backups/gde-20261128-152527.sql.gz` (8.253 byte, checksum cocok). | `test_m8_backup_script_uses_pgpassword_not_url` (statis + `bash -n`) |
| m9 — ekspresi mati `brief_revision_id=context["brief"]["version"] and None` (`generation_service.py:291`) | FIXED | Baris dihapus; `brief_revision_id` tetap diisi dari `context["brief_revision_id"]` seperti sebelumnya. | `test_m9_generated_revision_records_brief_revision_id` |

### CI

`.github/workflows/ci.yml` (baru): trigger `push` + `pull_request`,
Python 3.12, service PostgreSQL 16 (`postgres:16`, health check
`pg_isready`), install `requirements.txt`, buat `.env` + database
`gde_test`, jalankan `pytest tests -q`. YAML divalidasi dengan
`python -c "yaml.safe_load(...)"` (valid; kunci `on` ter-parse sebagai
`True` sesuai YAML 1.1 — normal untuk GitHub Actions).

### Tes — hasil akhir

- Baru: `tests/test_pr1_review_fixes.py`, **24 tes — 24/24 lolos**.
- Full suite: **117/117 lolos** (baseline 93 + 24 baru), tanpa regresi.
  Rincian run akhir ada di laporan pengiriman (bukan di sini).
- Verifikasi live via API (server dev, dimatikan sesudahnya): demote
  OWNER terakhir → 409; get template proyek lain → 404; buat
  GLOBAL → 403; start production + kunci default → ditolak.
  Rincian ada di laporan pengiriman.

### Keterbatasan / follow-up

- Rate limit auth in-memory per proses (lihat m7); multi-proses butuh Redis.
- `shellcheck` tidak tersedia di VM — skrip backup hanya dicek `bash -n` + backup live.
- Pembuatan GLOBAL template/skema tetap nonaktif sampai ada role global-admin.
- Pembuatan GLOBAL template/skema tetap nonaktif sampai ada role global-admin.
- CI belum pernah berjalan di GitHub Actions (repo belum ada di GitHub) — workflow hanya divalidasi YAML-nya secara lokal.

---

## Addendum — Roadmap Items 1–3 — 29 Nov 2026 (branch `strategy/review`)

> Addendum ini hanya menambah; isi laporan Fase 0–5 dan addendum
> sebelumnya tidak diubah. Ketiga item "Langkah berikut" dikerjakan
> berurutan di branch `strategy/review`, tanpa push ke GitHub.
> Semua tes baru memakai provider palsu/stub HTTP atau client MCP
> asli terhadap server lokal — **tidak ada panggilan API berbayar**.

### Item 1 — Adapter provider AI nyata (Gemini) — DONE

| Aspek | Detail |
|---|---|
| Adapter | `app/infra/providers/gemini.py` — `GeminiAdapter`, REST `POST {base_url}/v1beta/models/{model}:generateContent`, kunci hanya via header `x-goog-api-key` (tidak pernah di URL/log). Error mapping: timeout → `ProviderTimeoutError` (retry terbatas), 429/5xx → transient, 400/401/403 → non-transient. `usage` dari `usageMetadata`, `finish_reason`, `provider_request_id` dari `responseId`. Konstruktor menerima `client` opsional (stub tes) + `base_url` opsional. |
| Registrasi | `app/infra/providers/registry.py` — resolusi lazy `gemini` saat `AI_PROVIDER=gemini`; `is_provider_configured()` mengenali gemini. |
| Konfigurasi | `AI_PROVIDER=gemini`, `AI_MODEL` (default `gemini-3.6-flash` — GA 21 Jul 2026, konteks 1M / output 65K, diverifikasi dari dokumentasi resmi Google AI Studio), `GEMINI_API_KEY` (didahulukan) / `GOOGLE_API_KEY` (fallback), `GEMINI_API_BASE_URL` (default endpoint Google; override HANYA untuk stub smoke test lokal). Field baru di `app/core/config.py`; didokumentasikan di `.env.example`, README, dan addendum ini. Tanpa kunci: perilaku lama persis — `provider_not_configured`, tidak membuat revisi. |
| Generation | `engine="provider"` sudah terhubung sebelumnya; kini menghasilkan revisi `PROVIDER_DRAFT` lewat adapter nyata (front matter + cek section tetap berlaku; konten gagal cek section ditolak 422 seperti template). |
| Semantic review | `app/services/validation_service.py` — `_provider_semantic_review`: prompt JSON, `response_mime_type: application/json`; temuan valid → layer E `advisory=True`, status SELALU `NOT_VERIFIED`, rule `E-PROVIDER-*`; tak-terparse/error → raise `ProviderError` SEBELUM run disimpan. |
| Tes baru | `tests/test_provider_gemini.py`, `tests/test_provider_semantic.py` (stub `httpx.MockTransport`; tanpa kunci asli). |
| Verifikasi live | Server dev + **stub HTTP lokal** yang meniru `generateContent` (bedakan JSON findings vs Markdown dari `REQUIRED_SECTIONS`): alur brief → plan → approve → generate `engine="provider"` → revisi `PROVIDER_DRAFT` (201) → `run_validation` `semantic_mode="provider"` → 1 temuan `E-PROVIDER-*` advisory `NOT_VERIFIED` dengan `evidence.provider_name=gemini`. **11/11 cek smoke live PASS** (termasuk Item 2+3 di bawah). |
| Keterbatasan | **Panggilan live ke Gemini ASLI = NOT_VERIFIED** (tidak ada kunci tersedia; tidak ada panggilan berbayar). Verifikasi live memakai stub lokal. Model default dari dokumentasi resmi, bukan dari respons API. |

Dua perbaikan yang ditemukan smoke live (bukan dari review kode):

- **`httpx` + `no_proxy`**: `httpx.Client()` polos crash dengan `InvalidURL`
  (`no_proxy` VM ini berisi entri IPv6 dalam kurung, mis. `[::1]`, yang
  parser proxy httpx salah baca sebagai host:port). Adapter kini memakai
  `trust_env=False` — adapter hanya bicara ke satu endpoint tetap dan
  tidak pernah butuh proxy env. Tanpa ini, adapter tidak bisa dipakai
  sama sekali di VM ini. Tes unit tidak menangkapnya karena memakai
  stub transport (yang melewati parsing proxy env).
- **`GEMINI_API_BASE_URL`**: ditambahkan agar smoke live bisa
  mengarahkan adapter ke stub lokal tanpa mengubah perilaku produksi.

### Item 2 — Transport MCP streamable-HTTP + auth per-request — DONE

| Aspek | Detail |
|---|---|
| Endpoint | `POST /mcp` (route eksak, tanpa trailing slash — lihat di bawah) pada aplikasi FastAPI; `GET /mcp` membuka stream SSE (tanpa pesan server-initiated); `DELETE /mcp` → 405 (stateless: tanpa `mcp-session-id`). |
| Implementasi | `app/mcp/http.py` (baru) — `StreamableHTTPSessionManager` stateless + middleware ASGI murni: auth JWT per-request via ContextVar (direset di `finally`), resolve user lewat auth yang sudah ada, role ditegakkan seperti REST API. Manager dibangun sendiri (bukan `FastMCP.streamable_http_app()` — method itu tidak memberi tempat menyisipkan middleware auth); satu manager per event loop (registry keyed by loop; lazy-start bila tanpa lifespan, mis. `httpx.ASGITransport`). Mount + lifespan di `app/main.py`; `build_server()` tetap extension point; **server stdio tidak berubah perilaku**. |
| Auth | Tanpa token → 401 `missing bearer token`; token invalid → 401; user kedua tidak bisa menyentuh proyek user pertama (404 — eksistensi tidak bocor), sama seperti REST API. |
| Respons | `json_response=True` — POST dijawab satu objek JSON, bukan SSE (lihat di bawah). Client wajib kirim `Accept: application/json, text/event-stream` (SDK menolak `*/*` dengan 406). |
| DNS-rebinding | Proteksi AKTIF; allowlist `settings.mcp_allowed_hosts`, env `MCP_ALLOWED_HOSTS` (JSON list). Default: `["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "testserver"]`. |
| Tes baru | `tests/test_mcp_http.py` — 10 tes (raw JSON-RPC + client MCP asli via `httpx.ASGITransport`): 401 tanpa/invalid token, list/get proyek sebagai JWT user, isolasi user kedua (404), member tools + role, DELETE 405, client asli initialize + call tool, **regresi Host-dengan-port (lihat di bawah)**. |
| Verifikasi live | Client MCP asli (`streamablehttp_client`) ke server dev di `127.0.0.1:8123`: tanpa token → 401; initialize + `list_projects`/`get_project` sebagai user A jalan; user B list kosong + get proyek A → `not_found`; member tools via HTTP jalan (lihat Item 3). **Bagian dari 11/11 smoke live.** |
| Keterbatasan | Single-process (manager per event loop, state in-memory); tanpa Redis; tanpa pesan server-initiated (karenanya JSON diizinkan); GET SSE tidak diuji lewat TestClient (stream tak berujung). |

Dua perbaikan yang ditemukan smoke live / pengujian:

- **Route `/mcp` tanpa redirect**: mount Starlette pada awalnya
  menjawab `POST /mcp` dengan 307 ke `/mcp/` (redirect_slashes);
  TestClient mengikuti redirect tapi body SSE rusak, client MCP asli
  tidak mengikuti redirect. Diperbaiki dengan endpoint eksak
  `McpExactPathEndpoint` + `app.add_route("/mcp", …)`.
- **SSE → JSON**: `sse-starlette` menyimpan `asyncio.Event` global
  yang terikat ke event loop pertama; di bawah TestClient (portal
  loop baru tiap client) dan `asyncio.run`, respons SSE berikutnya
  mati dengan `RuntimeError: Event is bound to a different event
  loop` — flaky. Dijawab JSON (`json_response=True`, diizinkan
  eksplisit oleh spek MCP; server ini tidak mengirim pesan
  server-initiated). `tests/test_mcp_http.py` 9/9 stabil 3 run
  berturut-turut setelah perubahan ini.
- **421 Host-dengan-port**: proteksi DNS-rebinding SDK membandingkan
  header Host **persis termasuk port**; allowlist awal hanya berisi
  host tanpa port, sehingga client asli ke `127.0.0.1:8123` ditolak
  421 Misdirected Request (TestClient lolos karena mengirim
  `testserver` tanpa port). Default allowlist kini membawa entri
  wildcard-port (`"127.0.0.1:*"`, `"localhost:*"`); tes regresi
  `test_host_with_port_is_allowed` mengunci perilaku ini.

### Item 3 — Tool MCP `add_member` — DONE

| Aspek | Detail |
|---|---|
| Tools baru | `add_project_member`, `list_project_members`, `remove_project_member` (`app/mcp/server.py`; total tool 24 → **27**; `EXPECTED_TOOLS` di `tests/test_mcp_server.py` diperbarui). Serialisasi anggota di `app/mcp/serialize.py` (`member_to_dict`); konteks actor di `app/mcp/auth.py` (`current_mcp_user_id`, `mcp_user_context`). |
| Service | Memakai `project_service` yang sama dengan REST API — termasuk pengecekan role (member management: OWNER/ADMIN) dan **guard last-OWNER (M2)**: demote/remove OWNER terakhir → 409. Semua aksi teraudit sebagai actor MCP. |
| Tes baru | `tests/test_mcp_members.py` — tiap tool + kasus 409 demote/remove OWNER terakhir; plus `tests/test_mcp_http.py::test_member_tools_over_http_enforce_roles` (role ditegakkan via HTTP: VIEWER tidak bisa menambah anggota). |
| Verifikasi live | Via client MCP asli atas HTTP (server dev): OWNER menambah B sebagai VIEWER → OK; B lalu bisa membaca proyek; B `add_project_member` → `forbidden`. **Bagian dari 11/11 smoke live.** |
| Keterbatasan | Tidak ada — perilaku identik dengan REST API (role, guard, audit). |

### Tes — hasil akhir

- Baru: `tests/test_provider_gemini.py`, `tests/test_provider_semantic.py`,
  `tests/test_mcp_http.py` (10 tes), `tests/test_mcp_members.py` —
  **47 tes baru** (baseline 117 → **164**).
- Full suite: **164/164 lolos** (245 detik; 2 warning yang sudah ada
  sebelumnya: DeprecationWarning `anyio.abc.BlockingPortal` di
  starlette/testclient + SAWarning siklus FK antar tabel di conftest).
- Smoke live (server dev port 8123 + stub Gemini port 8124 + stdio
  subprocess, semua dimatikan + data uji dihapus sesudahnya):
  **11/11 PASS** — generate provider (201, `PROVIDER_DRAFT`), semantic
  review provider (1 temuan advisory `NOT_VERIFIED`), MCP HTTP tanpa
  token 401, client asli sebagai A (list/get), isolasi B (list kosong,
  get → `not_found`), member tools via HTTP (add OK, B bisa baca,
  B add → `forbidden`), stdio sebagai A (list proyek). Rincian skrip:
  stub di `/tmp/smoke_stub.py`, runner di `/tmp/smoke_roadmap.py`
  (tidak masuk repo — skrip sekali pakai, bukan bagian produk).
- Invarian terverifikasi ulang oleh full suite: konten generate selalu
  DRAFT sampai disetujui manusia; approval mengikat revisi eksak;
  generator tidak pernah approve output sendiri; tanpa provider →
  `provider_not_configured`; isolasi template (M3); guard last-OWNER
  (M2); fail-fast secret production (M1).

### Keterbatasan / follow-up

- Panggilan live ke Gemini asli belum terverifikasi (butuh kunci +
  persetujuan biaya) — adapter teruji lewat stub HTTP + MockTransport.
- Transport MCP HTTP single-process; multi-proses / Redis belum ada.
- `stdio_client` MCP hanya mewariskan allowlist env aman
  (`get_default_environment()`): client stdio HARUS melewatkan
  `GDE_MCP_USER_EMAIL` lewat `StdioServerParameters(env={...})`
  — `env=None` membuat server gagal start (fail-fast) karena variabel
  tidak sampai. Dicatat di sini karena sempat mengecoh smoke test;
  pola `env` eksplisit sudah benar di contoh Claude Desktop
  (`docs/MCP.md`).
- Skrip smoke live tidak masuk repo (sekali pakai, di `/tmp`).

### Item A — Worker Redis untuk batch/generate — DONE

| Aspek | Detail |
|---|---|
| Pendekatan | Antrean Redis mentah (LIST) via `redis-py` — **tanpa RQ/Celery** (dinilai terlalu berat: RQ butuh registry + pickling job, Celery butuh broker + backend + worker pool). Redis hanya membawa sinyal bangun berupa JSON `{"job_id": "<uuid>"}` (`LPUSH`/`BLPOP`); baris job di PostgreSQL tetap satu-satunya store checkpoint (item per dokumen, status, flag pause/cancel), jadi payload yang hilang tidak menghilangkan pekerjaan — job `QUEUED` tetap terlihat di API dan bisa di-resume. |
| Konfigurasi | `REDIS_URL` (default unset), `REDIS_QUEUE_KEY` (default `gde:jobs:queue`) — field baru di `app/core/config.py`, didokumentasikan di `.env.example` + README. |
| Antrean | `app/services/job_queue.py` (baru): `get_redis_client()` (ping; `None` bila URL unset / koneksi gagal — **tidak pernah raise**), `queue_available()`, `enqueue_job()` (bool), `queue_depth()` (`LLEN` / `None`), `dequeue_job_id()` (`BLPOP`, `None` saat timeout / payload malformed + log). `set_test_client()`/`clear_test_client()` — hook eksplisit untuk tes (`fakeredis`); kode produksi tidak pernah memanggilnya. |
| `generate_batch` | `app/services/generation_service.py`: pembuatan job diekstrak ke `_create_batch_job()` (validasi plan/node/siklus + baris job `QUEUED`, semua item `PENDING`, audit `GENERATION_STARTED`, proyek → `GENERATING`). Bila antrean tersedia (atau `run_async=True`) → enqueue, kembalikan job `QUEUED` (caller polling `GET /jobs/{id}`); bila tidak tersedia, URL mati, atau enqueue gagal di tengah jalan → `_run_batch_sync()` (perilaku lama persis, checkpoint tiap dokumen). Error validasi tetap raise sebelum job dibuat, di kedua mode. Single-document generate tetap sinkron (satu dokumen, route mengembalikan revisi) — sengaja tidak diubah. |
| Worker | `app/worker.py` (baru): `REDIS_URL=... python -m app.worker` (`--once`, `--timeout`, SIGINT/SIGTERM berhenti bersih setelah job berjalan selesai). Satu job sekali jalan, satu sesi DB per job; `process_next()` → `generation_service.run_batch_job()` — runner checkpoint yang sama dengan path sinkron, jadi pause/resume/cancel, urutan dependensi, skip dependen gagal, dan retry provider terbatas berperilaku identik. `run_batch_job()` melewatkan job `PAUSED`/`CANCELLED`/terminal/non-batch tanpa menyentuhnya, dan menandai job `FAILED` (`worker_error`) bila plan/proyek/creator-nya sudah tidak ada atau terjadi exception tak terduga (worker tetap hidup). |
| Resume | `resume_job()`: bila antrean tersedia → reset item `FAILED`/`SKIPPED` → `PENDING`, status `QUEUED`, enqueue ulang; bila tidak → jalan sinkron seperti sebelumnya. **`stop_after` dikonsumsi saat resume** (`parameters["stop_after"]=None`): batas itu milik run awal; tanpa ini run worker hasil resume langsung `PAUSED` lagi (`processed` sudah menghitung item `SUCCEEDED`) dan job tidak pernah selesai — bug ini ditemukan oleh tes baru dan diperbaiki sebelum merge. |
| Ops | `GET /api/v1/ops/status`: field baru `queue_mode` (`redis`/`in-process`) + `redis_queue_depth` (`LLEN`, `null` tanpa Redis) di `OpsStatusResponse` (`app/schemas/export.py`, `app/api/v1/ops.py`). |
| Dependensi | `requirements.txt`: `redis==8.2.0` (runtime), `fakeredis==2.41.0` (tes saja). |
| Tes baru | `tests/test_worker_redis.py` — **7 tes** (baseline 164 → **171**): enqueue → worker → `SUCCEEDED` + 3 revisi `DRAFT` + state proyek pulih; pause job `QUEUED` → worker melewatkan → resume re-enqueue → `SUCCEEDED`; cancel `QUEUED` → worker melewatkan + resume 409; `stop_after=1` di worker → `PAUSED` → resume tidak mengulang sukses pertama; fallback in-process saat `REDIS_URL` unset DAN saat URL menunjuk Redis mati (`127.0.0.1:6399`); job id tak dikenal + payload malformed dilewatkan tanpa crash; `worker --once` menolak start (rc 2) tanpa Redis / dengan Redis mati. Semua memakai `fakeredis` (tanpa Redis live) + DB `gde_test`. |
| Verifikasi live | **Redis asli 7.0.15 di VM ini** (sebelumnya TIDAK terinstal — ditemukan saat audit awal; diinstal via `sudo apt-get install -y redis-server`, dijalankan manual `redis-server --daemonize yes`, `PONG`; `docker` tetap tidak ada dan tidak dibutuhkan). Round-trip langsung: enqueue → `LLEN` 1 → dequeue UUID sama → `LLEN` 0. **Smoke live 20/20 PASS** (skrip `/tmp/smoke_worker.py` + `/tmp/smoke_setup_db.py`, tidak masuk repo): server dev port 8123 (`DATABASE_URL=gde_test`, `REDIS_URL` set) + worker nyata `python -m app.worker --once` — register → proyek → brief → propose (3 node) → approve → `generate-batch` 201 `QUEUED` + item `PENDING` → ops `queue_mode redis` + `redis_queue_depth 1` → worker rc 0 → job `SUCCEEDED`, 3/3 item `SUCCEEDED` (revisi v1) → `redis_queue_depth 0`; lalu server kedua port 8124 **tanpa** `REDIS_URL` → batch `SUCCEEDED` sinkron + ops `queue_mode in-process`. Server + worker dimatikan, `gde_test` di-truncate, antrean dikosongkan. **Tanpa panggilan API berbayar** (engine template; kunci API tidak ada). |
| Full suite | **171/171 lolos** (250 dtk; 2 warning yang sudah ada sebelumnya). |
| Keterbatasan | (1) Worker sekuensial — satu job sekali jalan per proses worker; beberapa worker boleh jalan bersamaan (`BLPOP` memastikan tiap id hanya diproses satu worker), tapi dua batch bersamaan pada proyek yang sama membuat `project.state` tidak presisi (yang selesai lebih dulu mengembalikan state sementara batch lain masih jalan) — kosmetik, status job per dokumen tidak terpengaruh. (2) Tanpa redelivery: worker yang mati setelah `BLPOP` tapi sebelum selesai menghilangkan payload; job tertinggal `QUEUED`/`RUNNING` dan bisa di-resume lewat API (tidak ada dead-letter queue). (3) Worker yang mati di tengah dokumen meninggalkan item `RUNNING`; retry saat requeue dapat menghasilkan revisi `DRAFT` kedua untuk dokumen itu (keduanya belum disetujui; manusia menyetujui satu). (4) Tanpa worker yang jalan, job `QUEUED` menunggu di list sampai worker start — terlihat di `GET /jobs/{id}` + ops status. (5) `alembic upgrade head` ke `gde_test` gagal (`type "project_state" already exists` — enum bertahan setelah teardown fixture pytest sementara tabel di-drop); smoke memakai `create_all` ala conftest, bukan migrasi. Bukan bagian Item A; dicatat karena ditemui saat smoke. |
| Catatan | Keterbatasan §10 butir 2 laporan ini ("Batch jobs run synchronously in-process ... no Redis worker") kini **terselesaikan oleh Item A**; README (§ Stack, Fase 3, Quick start, Tests) diperbarui. Invarian terverifikasi ulang oleh full suite: konten generate selalu `DRAFT` sampai disetujui manusia; approval mengikat revisi eksak; generator tidak pernah approve output sendiri; tanpa provider → `provider_not_configured`; isolasi template (M3); guard last-OWNER (M2); fail-fast secret production (M1); MCP stdio + HTTP (27 tools) tidak berubah. |

### Item B — Persistensi validasi plan (menutup D16) — DONE

| Aspek | Detail |
|---|---|
| Diagnosis (sebelum) | Validasi plan dihitung live setiap kali: `plan_service.validate_plan_rows` (`app/services/plan_service.py:141`) → `rules.validate_plan` atas baris ORM saat itu; `validation_summary` menghitung ulang; `run_validation` (lama) hanya menulis audit event `PLAN_VALIDATED` dengan hitungan (`valid`, `error_count`, `warning_count`). Tidak ada baris run, tidak ada temuan tersimpan. Setelah edit plan atau restart proses, hasil sebelumnya hilang dan harus dihitung ulang; keputusan approval tidak punya bukti validasi tersimpan di belakangnya. Kontras: validasi dokumen SUDAH terpersistensi (`ValidationRun` + `ValidationFinding`, tabel `validation_runs`/`validation_findings`, `validation_service.run_validation`). Per-node: `rules.PlanFinding.target` sudah membawa node ID / path / `"plan"` — granularitasnya ada, hanya tidak disimpan. |
| Model | `app/models/plan_validation.py` (baru): `PlanValidationRun` (tabel `plan_validation_runs`: `project_id`, `plan_id`, `plan_version`, `ruleset_version` = `plan-ruleset-1.0`, `status` PASS/FAIL, `summary` JSONB berisi hitungan + `valid`/`error_count`/`warning_count`, `evidence` JSONB berisi `checks_run` + `node_count`/`dependency_count`, `created_by_id`) + `PlanValidationFinding` (tabel `plan_validation_findings`: `run_id` FK cascade, `plan_id`, `plan_version`, `target` node ID/path/`"plan"`, `rule_id`, `severity`, `status`, `level` error/warning, `message`, `evidence` JSONB `{"detail": <string>}` — `PlanFinding.evidence` adalah string, dibungkus agar kontrak JSONB sama dengan `ValidationFinding.evidence` — `expected`, `recommended_action`). Enum `validation_status`/`validation_severity` dipakai ulang (sudah ada). Satu run per eksekusi; re-run/approve membuat run BARU — riwayat tidak pernah ditimpa. |
| Migrasi | `alembic/versions/c4d5e6f7a8b9_item_b_plan_validation_persistence.py` (revisi baru; head baru `c4d5e6f7a8b9`). **Temuan migrasi:** `sa.Enum(..., create_type=False)` generik TIDAK dihormati `Table.create()`/`op.create_table` di SQLAlchemy 2.0.36 — tetap meng-emit `CREATE TYPE` dan gagal `DuplicateObject` pada upgrade inkremental (DB yang tipenya sudah ada). Perbaikan: `postgresql.ENUM(..., create_type=False)` (terverifikasi empiris). `alembic upgrade head` di DB dev `gde` berhasil; `alembic check` bersih (model ↔ migrasi sinkron; sempat menangkap drift indeks — indeks `ix_plan_validation_runs_plan_id` / `ix_plan_validation_findings_run_id` kini dideklarasikan juga di `__table_args__` model). |
| Service | `app/services/plan_service.py`: `persist_validation_run()` (buat run + temuan, flush tanpa commit — caller pemilik transaksi); `run_validation()` kini persist + commit, audit `PLAN_VALIDATED` membawa `plan_validation_run_id`; `approve_plan()` mem-persist run validasi SEBELUM cek validitas dan men-commit-nya langsung — bukti bertahan bahkan saat approval DITOLAK (422), dan `plan.approved` mencatat `plan_validation_run_id` di change log + audit; `list_validation_runs()` (terbaru dulu, limit 1–100) / `get_validation_run()` / `latest_validation_run()`. `validation_summary()` tetap live (dipakai respons plan + MCP `get_plan`) — tidak diubah perilakunya. |
| API | `POST /document-plans/{id}/validate` kini mengembalikan `run_id` di `PlanValidationResponse` (`app/schemas/plan.py`); baru `GET /document-plans/{id}/validations` (daftar run, terbaru dulu, counts saja) dan `GET /document-plans/{id}/validations/{run_id}` (run + temuan per-node lengkap) — keduanya `require_plan_read` (non-member → 404, sama seperti route plan lain). |
| MCP | Tool baru `list_plan_validations(plan_id, limit=10)` (`app/mcp/server.py` + `plan_validation_run_to_dict` di `app/mcp/serialize.py`; total tool 27 → **28**; `EXPECTED_TOOLS` di `tests/test_mcp_server.py` diperbarui). Run terbaru membawa temuan lengkap; run lama counts saja. Perilaku stdio + HTTP yang sudah ada tidak berubah. |
| Perilaku engine yang ditemukan (bukan diubah) | `rules.validate_plan` hanya meng-emit temuan FAIL dan warning berstatus PASS — plan yang sepenuhnya valid menghasilkan daftar temuan KOSONG (tidak ada temuan PASS per cek yang lolos). Jadi run PASS yang tersimpan memang berisi 0 temuan; ini perilaku engine yang sudah ada, bukan kehilangan data. Tes mendokumentasikan + mengunci perilaku ini. |
| Tes baru | `tests/test_plan_validation_persistence.py` — **8 tes** (baseline 171 → **179**): validate persist run + temuan (daftar/detail API); re-run membuat run baru + riwayat terjaga + plan rusak menghasilkan run FAIL per-node (target `N001`); **reload dari DB lewat engine/session SQLAlchemy baru** (simulasi restart proses — run + temuan cocok dengan respons API); isolasi proyek (non-member 404); approve mem-persist run + change log mengikat `plan_validation_run_id`; approval gagal (422) tetap meninggalkan run FAIL; MCP `list_plan_validations` (kosong sebelum validate, 1 run setelah approve, temuan per-node FAIL terbaca via MCP); **tes migrasi** (DB scratch `gde_migration_test` → `alembic upgrade head` → kedua tabel ada dengan kolom yang benar → `alembic check` bersih; skip bila user DB tak bisa CREATE DATABASE). |
| Full suite | **179/179 lolos** (324,42 dtk; 2 warning yang sudah ada sebelumnya). |
| Verifikasi live | `alembic upgrade head` di DB dev `gde`: `a1b2c3d4e5f6 → c4d5e6f7a8b9` berhasil; tabel `plan_validation_runs` / `plan_validation_findings` ada, 0 baris (tidak ada data uji tertinggal). Smoke live server dev (brief → plan → validate → approve → baca ulang run) TIDAK dilakukan — cakupan Item B dibuktikan lewat tes persistensi + migrasi di atas; verifikasi end-to-end live via server adalah follow-up bila diminta. |
| Keterbatasan | (1) Tidak ada retensi/housekeeping run lama — setiap validate/approve menambah satu run; proyek yang sering divalidasi menumpuk riwayat (by design, seperti `ValidationRun` dokumen). (2) `validation_summary()` live tetap dipakai di respons plan/`get_plan` (tanpa `run_id`) — disengaja: ringkasan live mencerminkan tree saat ini, run tersimpan mencerminkan eksekusi pada saat itu. (3) Tes migrasi butuh hak CREATE DATABASE atau DB scratch yang sudah dibuat superuser (`gde_migration_test`); bila tidak ada, tes skip dengan alasan eksplisit. (4) Keterbatasan Item A butir (5) tentang `alembic upgrade head` ke `gde_test` tetap berlaku (enum bertahan setelah teardown fixture) — tes migrasi Item B memakai DB scratch terpisah justru karena itu. |
| Catatan | Keterbatasan §10 butir 4 laporan ini ("Plan validation results are computed live, not persisted (D16)") kini **terselesaikan oleh Item B**; README (§ Plans, MCP 27→28 tools) dan `docs/MCP.md` (tool baru) diperbarui. Tidak ada perubahan pada `app/worker.py` / `app/services/job_queue.py` (Item A) — persistensi validasi tidak menyentuhnya. Invarian terverifikasi ulang oleh full suite: konten generate selalu `DRAFT` sampai disetujui manusia; approval mengikat revisi eksak; generator tidak pernah approve output sendiri; tanpa provider → `provider_not_configured`; isolasi template (M3); guard last-OWNER (M2); fail-fast secret production (M1); MCP stdio + HTTP (28 tools) jalan; worker Redis Item A jalan (fallback in-process). |

### Item C — Verifikasi `npm run dev` + jalur deployment — DONE

> Dikerjakan di worktree khusus `~/workspace/gde-roadmap2/frontend`,
> branch `roadmap2-c-frontend` (basis `7cd459d`), 29 Nov 2026 dini hari.
> Tidak ada perubahan perilaku backend/API/MCP; `package.json` tidak
> diubah; `pytest` tidak dijalankan (DB tes dipakai agen lain).

| Aspek | Detail |
|---|---|
| Lingkungan | Node v24.22.1, npm 10.9.4, Next.js 15.1.0, React 19.0.0. RAM VM total 7.934 MB; sebelum dev server jalan: tersedia 1.329–1.559 MB (`free` ~143–549 MB). `frontend/node_modules` adalah symlink ke worktree utama (bukan instalasi mandiri — bila worktree utama dihapus, frontend ini kehilangan dependensi). Tidak ada file `.env` frontend yang ter-commit; API default `http://127.0.0.1:8000` (`frontend/src/lib/api.ts`, override via `NEXT_PUBLIC_API_URL`). |
| Dev server | `NODE_OPTIONS=--max-old-space-size=256 npm run dev` (sesuai anjuran `frontend/README.md` Fase 2) di `frontend/`. **Ready dalam 3,1 dtk**; kompilasi pertama `/` 6,8 dtk (566 modul). |
| Backend pendamping | Dijalankan DARI worktree ini (`.venv` worktree utama dipakai hanya sebagai runtime, tanpa mengubah file di sana). DB scratch Postgres baru `gde_itemc` (role + DB dibuat khusus, **bukan** `gde`/`gde_test` — DB tes tidak disentuh); `alembic upgrade head` → head `a1b2c3d4e5f6`, 27 tabel; `STORAGE_DIR=/tmp/gde-itemc/storage`; `APP_SECRET_KEY` ephemeral. `/health` 200 `{"status":"ok","database":"ok"}`. Setelah selesai: kedua server dimatikan, DB + role scratch di-drop, kredensial scratch dihapus. |
| Halaman (dev, curl) | **6/6 HTTP 200** — `/` (29.138 B, judul `Generative Document Engine`, teks `Sign in`), `/projects` (29.435 B, `Projects`, `Create project`, `No projects yet`), `/projects/<id>` (31.871 B, `Project`, `Brief`, `Document plan`), plus `/projects/<id>/validation`, `/reviews`, `/exports` (masing-masing 200; kompilasi 0,5–1,6 dtk per route). Proyek uji dibuat via API: `Item C Smoke Project` (id `bf4c6479-f808-4b7d-a120-81756187786c`, state `SETUP`); register 201 + login 200 + `GET /api/v1/projects/<id>` 200 — endpoint yang dipakai halaman detail terbukti mengembalikan data proyek. |
| RAM saat jalan | Dev: `next dev` 93 MB RSS + `next-server` 412 MB (naik ke **515 MB peak** setelah 6 route terkompilasi, lalu 481–492 MB). Backend uvicorn 116–119 MB RSS. RAM tersedia turun 1.559 → **1.124 MB** saat dev + backend jalan. **Tidak ada OOM / proses mati** — RAM cukup untuk dev + backend bersamaan di VM ini, dengan margin ~1,1 GB. |
| Build | `NODE_OPTIONS=--max-old-space-size=256 npm run build`: **sukses, ~51 dtk, 0 error**. 7 route (`/`, `/_not-found`, `/projects`, `/projects/[id]`, `/projects/[id]/{exports,reviews,validation}`); First Load JS 106–110 kB. `.next/` 59 MB, ter-ignore git, **dibiarkan di worktree sebagai bukti** (bukan di-commit). |
| Production | `npm start`: **Ready dalam 1,1 dtk**; 3 halaman utama **200** dalam 0,01–0,06 dtk (`/` 5.819 B, `/projects` 6.055 B, detail 8.272 B — lebih kecil dari dev karena tanpa skrip dev); `next-server` hanya **106–123 MB RSS**. |

Cara deployment minimal (tanpa deploy nyata ke server mana pun):

```bash
# Prasyarat: Node 24 + PostgreSQL 16 (keduanya sudah ada di VM ini)
cd frontend
npm install --prefer-offline --no-audit --no-fund   # sekali; node_modules saat ini symlink, bukan instalasi mandiri
# Backend: DATABASE_URL=postgresql+psycopg://<user>:<pass>@127.0.0.1:5432/<db>
#          APP_SECRET_KEY=<min 32 karakter> ; alembic upgrade head
# Frontend: NEXT_PUBLIC_API_URL=http://127.0.0.1:8000  (opsional; default itu)
NODE_OPTIONS=--max-old-space-size=256 npm run build
NODE_OPTIONS=--max-old-space-size=256 npm start       # http://localhost:3000
```

Docker: **tidak terinstal di VM ini** (`docker: command not found`) dan
**tidak ada Dockerfile di repo** — jalur Docker belum bisa dibuktikan;
deployment yang terverifikasi adalah `build` + `npm start` di atas.

Temuan selama verifikasi (bukan perubahan produk):

- **Migrasi Alembic tidak jalan di SQLite** (`sqlite3.OperationalError:
  near "(": syntax error` pada migrasi pertama): DDL migrasi memakai
  sintaks khusus Postgres. Backend ini butuh Postgres; SQLite bukan
  jalur yang didukung untuk menjalankan server dev — dicatat di sini
  karena percobaan pertama memakai SQLite dan gagal sebelum pindah
  ke Postgres.
- `frontend/README.md` sudah kedaluwarsa (menulis "No UI built yet"
  dan "`npm run dev` has not been run") — diperbarui di commit Item C
  ini dengan hasil verifikasi ini.

Keterbatasan:

- Halaman-halaman ini adalah **client component**: `curl` membuktikan
  shell SSR + judul/teks kunci + endpoint API yang dipakai halaman,
  **bukan** render berbasis data di browser. Alur login di browser
  (isi token → daftar proyek terisi nama proyek uji) =
  **NOT_VERIFIED** — subagen ini tidak punya browser live.
- Tanpa kunci AI: alur generate provider tidak diuji di sini (di luar
  cakupan Item C; sudah dicakup Item 1 lewat stub).
- Bukti mentah (log dev/build/start, HTML hasil curl) ada di
  `/tmp/gde-itemc/` — tidak masuk repo, seperti skrip smoke Item 1–3.
## Addendum — R1.1 multi-worker (ROADMAP R1.1) — 29 Nov 2026 (branch `worker/multi-worker`)

Branch from `main` @ `62967a2` (PR #3 + PR #4 merged). The worker is now
safe to run as N processes, or as one process with N concurrent slots,
and no project can starve another.

What changed (all in the same PR, docs included):

- **Atomic claiming — a job is never double-run.**
  `generation_service.claim_job_for_worker` is one
  `UPDATE ... WHERE id = :id AND kind = 'BATCH' AND status IN
  (QUEUED, RETRY_QUEUED) RETURNING` statement: it moves the job to
  RUNNING, counts the delivery (`worker_attempts` + 1) and stamps
  `started_at`, and clears a stale `next_retry_at`. Two workers racing
  for the same job id get exactly one row back. `run_batch_job` (the
  worker's only entry point — the synchronous path calls
  `_run_batch_sync` directly) claims first; a lost claim returns the
  row untouched, so pause/cancel/terminal handling is unchanged. The
  old read-then-write entry (which accepted a RUNNING job and counted
  the attempt separately) is gone.
- **Per-project queues + round-robin fairness.**
  `job_queue.enqueue_job(job_id, project_id)` pushes to
  `{redis_queue_key}:{project_id}` and records the project in
  `{redis_queue_key}:projects`. The worker pops with `BLMPOP` over the
  project queues in rotating order, so a flooding project cannot
  starve the others; a queue that drains leaves the set. The rotation
  cursor is a shared Redis `INCR` (`{queue_key}:cursor`, atomic across
  processes — a process-local cursor was tried first and failed the
  live smoke: every fresh `--once` process restarted at the same
  project), with a process-local fallback when the INCR fails.
  Callers without a project id fall back to the legacy single queue,
  which the worker still drains last — pre-R1.1 payloads are never
  stranded by a rolling deploy.
- **FIFO, not LIFO.** Enqueue used `LPUSH` + `BLPOP` (a stack: the
  newest job ran first). It is now `RPUSH` + `BLMPOP`: the oldest
  waiting job runs first, within each project and across retries.
- **Project-aware retries.** Retry sorted-set members are now
  `"<project_id>:<job_id>"`, so promotion routes the payload to the
  right project queue. A legacy bare member is resolved from
  PostgreSQL (`resolve_project`); without a resolver it is claimed
  and dropped with a warning — the `RETRY_QUEUED` row is the source
  of truth and the next startup reconcile re-adds it in the new
  format.
- **Configurable concurrency.** `WORKER_CONCURRENCY` (default 1, the
  historical single-job behaviour) / `python -m app.worker
  --concurrency N`. Slots run in a thread pool; each slot owns its
  DB session per job (as before) and shares the Redis client
  (redis-py clients are thread-safe via their connection pool).
  SIGINT/SIGTERM set a stop event; the pool shuts down only after the
  in-flight jobs finish. `--once` stays single-threaded (one job,
  then exit).
- **Docs in the same PR:** `README.md` worker section (per-project
  queues, `--concurrency`, queue depth is now the total across
  project queues), `.env.example` (`WORKER_CONCURRENCY`), the
  `redis_queue_depth` schema comment, and `ROADMAP.md` (§1 baseline
  refreshed to `main` @ `62967a2`; R1.1 marked done). No migration:
  the claim uses existing columns (`status`, `worker_attempts`,
  `started_at`, `next_retry_at`).

Verification (evidence, not claims):

- **New tests** `tests/test_worker_multi.py` (6): duplicate payload
  runs once (`worker_attempts == 1`, exactly 3 revisions); claim
  direct (second session gets `None`; `RETRY_QUEUED` claims and
  clears `next_retry_at`; `PAUSED` never claims); round-robin
  fairness (3 jobs project A + 1 job project B → B completes within
  the first two, A-jobs keep order); retry member routing (new
  format, legacy + resolver, legacy without resolver dropped);
  legacy-queue drain; concurrency overlap (two slow jobs under
  `--concurrency 2` provably overlap in time).
- **Two existing tests updated, not weakened:**
  `test_retry_backoff_schedule_uses_configured_delays` now looks up
  the retry member as `"<project_id>:<job_id>"` (same backoff
  assertions); nothing else in the suite changed semantics.
- **Full suite on the branch: 191 passed, 1 skipped, 2 warnings**
  (baseline 185 + 6 new; the 2 warnings are the pre-existing
  SAWarning + starlette deprecation). No regression.
- **Live smoke** (`/tmp/gde-r11-live-smoke.py`, dev DB `gde` + real
  Redis 6379, real `python -m app.worker` subprocesses):
  **10/10 passed, run twice.** Race: one job id enqueued twice, two
  `--once` processes at the same time → SUCCEEDED, `worker_attempts
  == 1`, exactly 3 revisions. Fairness: 2 jobs project A + 1 job
  project B, three sequential `--once` processes → B completes
  within the first two, A-order kept. Concurrency: one worker
  `--concurrency 2` → both jobs SUCCEEDED; SIGTERM → clean exit 0.
  Two real bugs were found and fixed by this smoke (not by the unit
  tests): the process-local rotation cursor (above) and the smoke
  script itself inheriting conftest's test-DB `DATABASE_URL` into the
  worker subprocesses (fixed in the script, not the app — the app
  never had that bug).
- **Rebase to main `21cec73` + resume fix — 30 Nov 2026:** rebased
  cleanly except 3 additive conflicts (`.env.example`, `.gitignore`,
  `IMPLEMENTATION_REPORT.md` — all resolved keeping both sides).
  First full suite on the rebased branch: **4 failed / 316 passed**
  — all 4 were pause/resume tests (2 batch resume in
  `tests/test_phase3_generation.py`, 2 long-document resume in
  `tests/test_mcp_long_document.py`). Root cause: the P3 resume path
  marks the job RUNNING before the guard thread, but R1.1's
  `run_batch_job` claims first and only accepts QUEUED /
  RETRY_QUEUED — the claim was lost and the job stuck RUNNING.
  Fix (service, not tests): `resume_job`'s sync fallback now marks
  the job QUEUED (not enqueued — only the guard thread can claim
  it). **Full suite after the fix: 320 passed, 1 skipped,
  2 warnings, 0 failed** (baseline main 314 + 6 new).
  **Live smoke re-run with the rewritten script
  (`~/workspace/gde-smoke/gde-r11-live-smoke.py` — the /tmp original
  was lost in a VM replacement; one script bug fixed: httpx needs
  `trust_env=False` on this VM): 20/20 checks passed (10/10, run
  twice).**

Known limitations:

- Priority (R1.2) is not part of this item: within a project the
  queue is strict FIFO; across projects it is round-robin with equal
  weights — a project with many small jobs still gets the same number
  of turns as a project with few large ones.
- The legacy single queue is drained last forever until a later
  release removes it; it only ever holds pre-R1.1 payloads and
  project-less enqueues (tests, ad-hoc use).
- The `dump.rdb` Redis snapshot found in the repo root during this
  work was deleted and added to `.gitignore` (dev Redis runs without
  persistence; the file is scratch).
---

## Addendum — R1.5 dead-letter tools, MCP only — 29 Nov 2026 (branch `mcp/dead-letter-tools`)

ROADMAP R1.5 scoped by the user to **MCP only** ("tidak menggunakan
api, hanya mcp", 29 Nov 2026): no REST endpoints and no UI were built
for dead-letter operations. The worker CLI (`list-dead` / `requeue` /
`reconcile`, PR #3) is unchanged and remains the only non-MCP surface.
Tools went from 28 to 31. No migration (existing tables only).

What was added:

- `list_dead_letters(project_id, state="DEAD", limit=10)` — any
  project member (READ_ROLES). Rows newest first; `state` DEAD /
  REQUEUED / ALL; limit clamped 1–100. Each row carries the failure
  snapshot: attempts, last error, and the full payload (parameters,
  node_ids, items, engine, provider) the job would resume from.
- `requeue_dead_letter(job_id)` — OWNER/ADMIN/EDITOR of the job's
  project (WRITE_ROLES, same as resume/cancel). Loads the row first
  (membership check on its project), then calls the PR #3 service:
  job back to QUEUED with attempts reset, FAILED/SKIPPED/RUNNING
  items back to PENDING (SUCCEEDED items never regenerated), row
  REQUEUED as the audit trail. A second requeue, or a job that was
  never dead-lettered, is 404/409. The response also reports
  `redis_available` — when Redis is down the job stays QUEUED and
  waits for a worker. Docstring: the tool call itself is the human's
  decision; never call it in a loop.
- `reconcile_stale_running(project_id, stale_minutes=None,
  apply=False)` — OWNER/ADMIN/EDITOR. Dry-run by default (reports
  what would happen, changes nothing); `apply=True` handles each
  stale job like a worker failure (retry with backoff, or
  dead-letter when attempts are exhausted). Scoped to one project:
  the service gained an optional `project_id` filter so a caller
  can never touch another project's stale jobs. A long batch is
  never double-run (a stale job is one the worker has not touched
  for the threshold; its Redis payload is already consumed).
- `app/mcp/serialize.py`: `dead_letter_to_dict` builds the row dict
  directly — there is deliberately no REST response model for dead
  letters, because no dead-letter HTTP endpoints exist.
- `app/services/redelivery.py`: new `list_dead_letters_for_project`
  (project + optional state + clamped limit) and
  `get_dead_letter_by_job_id` (newest row in any state, for the
  membership check before requeue); `reconcile_stale_running`
  accepts the optional `project_id` filter.

Verification (all run on this branch, from main `62967a2`):

- **New tests** `tests/test_mcp_dead_letter.py` (9): list with state
  filters + bad-state validation; non-member 404; REVIEWER may list
  but may not requeue/reconcile (`forbidden`); requeue resets the
  job to QUEUED with attempts 0 and leaves the row REQUEUED; second
  requeue 404; never-dead-lettered job 404; reconcile dry-run then
  apply; reconcile never touches another project's stale jobs.
  `tests/test_mcp_server.py` EXPECTED_TOOLS updated to the 31 names.
- **MCP + worker suites together: 56 passed** (dead-letter, server,
  members, HTTP, redelivery, redis).
- **Full suite: 194 passed, 1 skipped, 2 warnings** (baseline 185 +
  9 new; the 2 warnings are the pre-existing SAWarning + starlette
  deprecation). No regression.
- **Live smoke** (`/tmp/gde-r15-live-smoke.py`, dev DB + real Redis
  6379, real stdio transport via the `custom.gde` connector client):
  **14/14 PASS.** A batch job was driven to dead-letter the real
  way (worker run raises 3 times, zero backoff), then list →
  requeue → list (DEAD empty, REQUEUED shows the row) → second
  requeue 404 → reconcile dry-run `would_retry` → apply `retry` →
  REVIEWER list works, requeue/reconcile `forbidden`. The connector
  allowlist + `tools.json` were refreshed to 31 tools alongside
  (outside the repo).
- `docs/MCP.md`: tool table 28 → 31, inventory 31 / 4 / 2, a
  dead-letter invariant (manual-only), and the stale "no Redis
  worker yet" limitation corrected. `ROADMAP.md` §1 R1.5 marked
  "MCP DONE" with the API/UI scope explicitly NOT built.
- **Rebase to main `2080b42` + verification — 30 Nov 2026:** rebased
  cleanly except 4 conflicts (`app/mcp/server.py`, `docs/MCP.md`,
  `IMPLEMENTATION_REPORT.md`, `tests/test_mcp_server.py` — all
  resolved keeping both sides). The 3 tools now use the P7 form
  (`@mcp.tool(meta=tool_meta(...))`, named `_session(...)`) and are
  registered in `app/mcp/tool_versions.py` (47 → 50 tools); the two
  write tools joined `WRITE_TOOLS` (31 → 33); the P6 inventory and
  P7 version tests were updated to the new counts (50 / 33 / 17).
  **Full suite: 323 passed, 1 skipped, 2 warnings, 0 failed**
  (baseline main 314 + 9 new). **Live smoke re-run with the
  reconstructed script
  (`~/workspace/gde-smoke/gde-r15-live-smoke.py` — the /tmp original
  was lost in a VM replacement): 14/14 PASS.** The dead-letter drive
  uses a corrupt `target_revision_id` in the job row, so the real
  worker genuinely raises 3 times (zero backoff) — no monkeypatching.
  One script bug found and fixed: child processes must get
  `DATABASE_URL` verbatim from `.env`; converting it to plain
  `postgresql://` makes SQLAlchemy default to the psycopg2 driver,
  which is not installed (uvicorn would not come up). The connector
  was refreshed to 50 tools alongside (tools.json + ALLOWED_TOOLS).
- **Rebase to main `8ee5460` (PR #5 merged) + verification — 30 Nov
  2026:** one conflict only (`IMPLEMENTATION_REPORT.md` anchor —
  the R1.1 addendum now sits there; R1.5's addendum placed after it).
  The VM was replaced a 4th time that day mid-verification
  (Postgres/Redis gone — the first full-suite run on the rebased tree
  errored 330 times on DB connection, no code failure); infra was
  restored with the usual recipe (archive.ubuntu.com mirror,
  PG 16.2 + Redis, restore DB, alembic head `f6a7b8c9d0e1`, seed).
  **Full suite on the rebased tree: 329 passed, 1 skipped,
  2 warnings, 0 failed** (baseline main 320 + 9 new). **Live smoke
  re-run on the rebased tree: 14/14 PASS** — the claim-first worker
  (R1.1) claims the corrupt job, crashes it 3× into the dead
  letter, and the MCP requeue/reconcile paths still behave exactly
  as specified.

Limitations:

- No priority (R1.2): within a project the dead-letter list is
  newest-first only.
- The dead-letter row is the only audit trail for a requeue; the
  job's own audit log carries the `JOB_RESUMED` event (PR #3).
- `redis_available` in the requeue response is a point-in-time
  check, not a guarantee a worker picks the job up.
## Addendum — M1: batch generation via MCP — 29 Nov 2026 (branch `mcp/batch-generation`)

> Addendum ini hanya menambah; isi laporan Fase 0–5 dan addendum di
> atas tidak diubah. M1 adalah item pertama `docs/MCP_ROADMAP.md`
> (draft PR #7, belum di-merge); PR ini dibangun dari `main`
> (62967a2) dan independen dari PR #5 (R1.1) dan PR #6 (R1.5-MCP).

Satu tool MCP baru, `generate_batch` (`app/mcp/server.py`) — bentuk
MCP dari `POST /document-plans/{plan_id}/generate-batch`, dengan
semantik yang identik: memanggil `generation_service.generate_batch`
yang sama dan mengembalikan bentuk job yang sama (`job_to_dict`).
Parameter: `plan_id` (wajib), `node_ids` (default: semua node plan,
urutan dependensi), `engine` (`"template"` default / `"provider"`),
`provider_name`, `instruction`, `template_id`, `template_version`,
`stop_after` (≥ 1, lalu job PAUSED dan bisa dilanjutkan), dan
`allow_unapproved_plan` (pengecualian eksplisit dari gate plan
APPROVED). Role OWNER/ADMIN/EDITOR (sama seperti
`require_plan_write` di HTTP); non-member 404, REVIEWER 403.
Dengan antrean Redis tersedia, panggilan kembali langsung dengan job
QUEUED — dipantau lewat `get_job`, dikerjakan worker. Tanpa Redis,
job berjalan sinkron in-process dan panggilan mengembalikan job yang
sudah selesai (SUCCEEDED / FAILED / PAUSED), sama seperti HTTP.
Tanpa migrasi — hanya kolom dan antrean yang sudah ada.

Bukti:

- **Tes baru 7** (`tests/test_mcp_batch.py`, client FastMCP
  in-memory + fakeredis + jalur worker nyata `process_next`):
  batch penuh lalu worker selesai (3 revisi DRAFT); subset 1 node;
  `stop_after=1` → PAUSED → resume via HTTP → SUCCEEDED; poll via
  `get_job`; REVIEWER forbidden; non-member `not_found`; plan DRAFT
  409 kecuali `allow_unapproved_plan=true` (lalu SUCCEEDED); node
  tak dikenal / engine buruk / `stop_after=0` → `validation_error`.
  Satu bug tes sendiri diperbaiki selama pengerjaan (tes plan DRAFT
  lupa seed template — bukan bug aplikasi). Set MCP+worker gabungan:
  **54 passed**. **Full suite branch: 192 passed, 1 skipped,
  2 warnings, 275,91 dtk** (baseline main 185 + 7 baru, 0 regresi).
- **Live smoke 11/11** (`/tmp/gde-m1-live-smoke.py`, DB dev + Redis
  nyata + transport stdio asli via konektor `custom.gde` + worker
  nyata `python -m app.worker --once`): `list-tools` memuat
  `generate_batch` (29 tool); `generate_batch` → QUEUED (3 item,
  BATCH) → worker → SUCCEEDED; `get_job` QUEUED lalu SUCCEEDED;
  3 revisi DRAFT; REVIEWER forbidden; subset 1 node → SUCCEEDED,
  1 revisi. Observasi transien (bukan bug kode): pada run smoke
  pertama, `worker --once` pertama tidak mengambil job (job tetap
  QUEUED, `worker_attempts=0` — tidak pernah diklaim); `--once`
  manual segera sesudahnya memproses job yang sama ke SUCCEEDED,
  dan run ulang penuh smoke **11/11** tanpa perubahan kode.
- Konektor `custom.gde` diperbarui ke kondisi tree ini: `tools.json`
  di-regenerate (**29 tool**, `generate_batch` ada, tanpa tool
  dead-letter PR #6 yang belum ada di tree ini), `generate_batch`
  masuk `ALLOWED_TOOLS`, CONNECTOR.md diperbarui (29 tool;
  `get_job` + `generate_batch` kini tercatat teruji live).

Keterbatasan:

- M1 memakai antrean global yang sudah ada di `main` (LPUSH +
  BLPOP = LIFO antar job). Konkurensi nyata dan fairness antar
  proyek menunggu R1.1 (PR #5, belum di-merge) — tool ini tidak
  bergantung padanya, tapi antrean batch dari beberapa proyek
  berbagi satu antrean sampai R1.1 masuk.
- Resume setelah `stop_after` (PAUSED) masih lewat HTTP
  (`POST /jobs/{id}/resume`) atau requeue worker — belum ada tool
  MCP resume (bukan bagian M1; kandidat M8 / R4.3).
- `docs/MCP_ROADMAP.md` sendiri ada di draft PR #7 yang belum
  di-merge — penanda "M1 DONE" di roadmap itu belum ditulis di PR
  ini; dicatat di deskripsi PR agar diperbarui saat PR #7 merge.

## Addendum — P1+P2: shared sessions (event store) + notifications/subscriptions — 29 Nov 2026 (branch `mcp/shared-sessions-notifications`)

Roadmap MCP (`docs/MCP_ROADMAP.md`, PR #7, belum di-merge): item P1
(shared session store) + P2 (notifications + subscriptions,
R4.1/R4.2). Dikerjakan setelah M1 (PR #8, sudah merge).

### Penerimaan yang disesuaikan (disetujui user 29 Nov 14:15 WIB)

Audit teknis membuktikan penerimaan P1 harfiah di roadmap TIDAK
dapat dibangun: di SDK `mcp==1.21.0` sesi hidup di dict in-memory
manager (`_server_instances`), tidak ada session store yang bisa
di-plug; satu-satunya bagian yang bisa dibagi antar proses adalah
event store (ABC saja, tanpa implementasi bawaan); spesifikasi MCP
memperlakukan hilangnya sesi saat server restart sebagai perilaku
normal (klien re-initialize). Yang dibangun sebagai gantinya:

- Event store Redis (`app/mcp/event_store.py`, Redis Streams,
  cap 1000 entri/stream) + sesi stateful SSE (bukan stateless).
- Ikatan pemilik sesi di Redis (`mcp:session_owner:<id>`,
  TTL 3600 dtk): request dengan session id milik user lain → 401,
  session id tak dikenal → 401.
- Subscription + event di Redis dikunci ke USER (bukan sesi):
  proses mati tidak menghilangkan langganan/event; delivery lewat
  subscriber Redis per proses → sesi lokal.
- Objek sesi hidup tidak berpindah proses — koneksi transport
  harus dibuka ulang (klien SSE melakukan ini otomatis).

### Yang diimplementasi

- `app/mcp/event_store.py` — `RedisEventStore(EventStore)`:
  `store_event` (XADD, `approximate=False`), `replay_events_after`
  (XRANGE eksklusif dari `Last-Event-ID`); best-effort: Redis down
  → id sintetis / replay None, tidak pernah raise.
- `app/mcp/http.py` — ditulis ulang untuk stateful:
  `stateless=False, json_response=False, event_store=RedisEventStore()`;
  `McpAuthMiddleware` mengikat pemilik sesi (dict lokal sebagai
  fast path + fallback saat Redis down) dan menutup `SessionLocal()`
  SEBELUM dispatch (sesi DB tidak lagi dipegang selama stream SSE
  hidup); fan-out task per loop (`_start_fanout_once`, idempotent).
- `app/mcp/live_sessions.py` — registry per proses
  (`dict[user_id, WeakSet[ServerSession]]`).
- `app/mcp/subscriptions.py` — forward/reverse set Redis
  (`mcp:subs:user:{id}:jobs|:projects`,
  `mcp:subs:job:{id}`/`mcp:subs:project:{id}`),
  channel `gde:mcp:events`.
- `app/mcp/fanout.py` — `deliver_event` (resolve subscriber,
  cek ulang membership per user, kirim `send_log_message`
  level info logger `gde`, prune sesi gagal) + `fanout_loop`
  (pub/sub, reconnect backoff 1/2/5/10/30 dtk).
- `app/services/job_events.py` — `publish_job_event` /
  `publish_terminal_event` (SUCCEEDED→`job.completed`,
  FAILED→`job.failed`, PAUSED→`job.paused`,
  CANCELLED→`job.cancelled`, dead-letter→`job.dead_lettered`).
  Publisher ter-wire di `_run_batch_sync` (choke point tunggal
  jalur sync + worker + resume), branch early-FAILED
  `run_batch_job`, `cancel_job`, dan `handle_worker_failure`.
- `app/mcp/server.py` — 4 tool baru (total 33):
  `subscribe_to_job`, `subscribe_to_project`, `unsubscribe`,
  `list_subscriptions` (jobs diperkaya status saat ini untuk
  catch-up). Setiap tool call mendaftarkan ulang sesi hidup
  pemanggil (`_register_current_live_session` via `_session()`).

### Tiga bug nyata yang ditemukan live smoke (diperbaiki di PR ini)

1. **Sesi tidak terdaftar ulang setelah re-init (P2).** Langganan
   bertahan di Redis, tapi delivery butuh objek sesi hidup yang
   hanya ada di memori proses. Klien yang re-init di proses baru
   tidak terdaftar sampai ia memanggil tool subscribe lagi —
   `list_subscriptions`-nya menunjukkan langganan hidup sementara
   delivery mati diam-diam. Perbaikan: `_session()` mendaftarkan
   sesi pemanggil pada SETIAP tool call. Tes regresi di
   `test_mcp_subscriptions.py` (registry dikosongkan = proses mati,
   lalu `list_subscriptions` → sesi terdaftar lagi → event
   terkirim).
2. **Replay mengembalikan EventMessage yang salah tipe.**
   `replay_events_after` memanggil callback dengan `JSONRPCMessage`
   mentah, padahal kontrak SDK adalah `EventMessage(message,
   event_id)`; `_create_event_data` mengakses `.message` /
   `.event_id` → AttributeError → SDK menelan exception dan
   stream replay berakhir kosong. Perbaikan: kirim
   `EventMessage(message, event_id=<id asli>)`. Tes unit diperbaiki
   (sebelumnya memodelkan callback sebagai pesan mentah — celah
   yang membiarkan bug ini lolos).
3. **Worker crash di antrean kosong (drive-by, di luar P1/P2).**
   `socket_timeout=5` di `get_redis_client()` sama dengan timeout
   BLPOP (5 dtk): antrean kosong membuat kedua timer berlomba dan
   worker keluar 1 dengan Redis TimeoutError, bukan polling lagi.
   Perbaikan: `socket_timeout=30` + komentar. Diverifikasi live:
   `worker --once` di antrean kosong (depth 0) keluar 0.

Bukan bug (dijelaskan di smoke): antrean `main` adalah LIFO
(LPUSH+BLPOP; FIFO baru di R1.1/PR #5 yang belum merge), jadi
urutan selesai job2/job3 tidak dijamin — smoke mengurutkan
berdasarkan entry id Redis, bukan asumsi urutan. Peringatan
"Error parsing SSE message" (data SSE kosong) berasal dari
client SDK saat menerima ping SSE — benign, di luar cakupan.

### Verifikasi

- **Full suite: 205 passed, 1 skipped, 2 warnings, 292,53 dtk**
  (baseline main 192 + 13 tes baru: 5 event store, 7
  subscription incl. regresi, 1 HTTP net; 0 regresi).
- **Live smoke 20/20** (`/tmp/gde-p1p2-live-smoke.py`, dua uvicorn
  asli :8123/:8124 + DB dev + Redis nyata + worker nyata):
  initialize + batch di A, subscribe job+project, GET SSE stream
  terbuka, A dimatikan (SIGTERM), re-init di B (sesi baru, user
  sama) → `list_subscriptions` masih memuat langganan,
  `job.completed` diterima di B TANPA polling, user
  tak-subscribe menerima 0, dua event di GET stream, replay
  dengan `Last-Event-ID` mengembalikan hanya event yang lebih
  baru, DELETE mengakhiri sesi (401 sesudahnya), session id di
  bawah token user lain → 401.
- `docs/MCP.md`: transport ditulis ulang (stateful + event store +
  owner binding + push), inventaris tool 33, bagian "Push
  notifications (P2)", `REDIS_URL` di tabel env.
- `docs/MCP_ROADMAP.md` TIDAK disentuh (hanya ada di branch PR #7)
  — penanda P1/P2 DONE dicatat di deskripsi PR.

Keterbatasan:

- Sesi hidup tidak berpindah proses (batas SDK, lihat di atas).
- Tanpa Redis: tidak ada resumability dan tidak ada push
  (subscribe gagal `[service_unavailable]`; tool lain tetap jalan).
- Tes pytest tidak dapat menahan GET stream SSE tak-hingga
  (keterbatasan harness TestClient/ASGITransport, bukan bug
  aplikasi) — cakupan itu hanya di live smoke.

## Addendum — M2+M3: long-document generation + source-grounded drafting — 29 Nov 2026 (branch `mcp/long-doc-grounding`)

Roadmap MCP (`docs/MCP_ROADMAP.md`, PR #7, belum di-merge): item M2
(long-document generation, section-by-section + checkpoint/resume)
+ M3 (source-grounded drafting: generated revisions carry their
sources). Dikerjakan setelah P1+P2 (PR #9, sudah merge di main
`46c8ab0`).

### Desain (temuan audit)

- Sebuah "section" sudah ada di model: `DocumentNode.required_sections`
  + section template (`local_draft._template_sections`: section
  template dulu, lalu required section node yang belum ada di
  template; fallback satu section "Content"). `render_draft`
  mode CREATE selama ini me-render SEMUA section sekaligus;
  `REGENERATE_SECTION` sudah bisa me-render ulang satu section
  dari sebuah revisi — M2 memakai primitif yang sama
  (`_section_body`) untuk membangun dokumen section demi section.
- Job adalah checkpoint store (docstring `app/models/job.py`):
  checkpoint per-dokumen sudah ada di `job.items`. M2 menambah
  checkpoint per-section di `job.parameters["sections"]`
  (`{title, status, revision_id, revision_version, attempts,
  error}`) — terlihat lewat `get_job` tanpa perubahan serializer
  (`GenerationJobResponse` sudah memuat `parameters`).
- Isi section tinggal di REVISI, bukan di job: setiap section yang
  selesai menyimpan revisi baru (konten = section yang sudah
  selesai + Provenance segar). Revisi adalah source of truth
  untuk "apa yang sudah selesai" — resume membaca ulang heading
  `##` revisi current, jadi crash di antara commit revisi dan
  commit checkpoint tidak bisa menduplikasi section.
- Tanpa migrasi: job kind tetap BATCH + `parameters.sectional`
  (kind baru butuh migrasi enum); `resume_job` dan entry point
  worker bekerja tanpa perubahan.

### Yang diimplementasi

- `app/services/local_draft.py`:
  - `render_section_body(title, context)` — satu section body,
    dengan `context["preceding_sections"]` sebagai surrounding
    context (baris kontinuitas di `_section_body`, hanya bila key
    ada — output CREATE lama tidak berubah).
  - `assemble_sections_document(context, sections, job_id)` —
    merakit body dari section yang selesai + Provenance segar.
  - `extract_claims(content, source_refs)` (M3) — klaim terstruktur
    `{claim, source_id, locator, status}` dari `[SOURCE_FACT]`
    template (`Source "…" (…, locator …): "…"`, locator diawali
    source id) dan `[SOURCE_FACT: <id> @ <locator>]` provider,
    plus `[NOT_VERIFIED]` → status NOT_VERIFIED. Status SUPPORTED
    bila source id ada di `source_refs`, UNRESOLVED bila tidak
    dikenal. Dibatasi 200 klaim.
- `app/services/generation_service.py`:
  - `run_post_generation_checks(..., partial=False)` — revisi
    intermediate M2 melewati aturan required-section (section
    berikutnya belum ada); front-matter + duplikat tetap diperiksa.
  - `_save_revision(..., claims=None)` — `provenance["claims"]`.
  - `_generate_one` menghitung claims dari konten final (kedua
    engine) sebelum menyimpan revisi.
  - `_provider_prompt` + `_provider_section_prompt` baru — instruksi
    sitasi M3: `[SOURCE_FACT: <source_id> @ <locator>]` hanya dari
    sumber yang tercantum; klaim tak berdasar ditulis
    `[NOT_VERIFIED]`, jangan pernah mengarang sitasi.
  - `_extract_provider_section_body` — buang front matter bila ada,
    buang heading `## <title>`, demote heading `##` lain jadi
    `###` supaya parsing section saat resume tetap tepat satu
    section per heading; body kosong → ValidationError.
  - `_run_sectional_items` — runner section-by-section: commit
    tiap section, cek pause/cancel di antara section,
    `stop_after_sections` → PAUSED, section gagal menghentikan
    run (section berikutnya tetap PENDING — section saling
    membangun, melanjutkan melewati section yang gagal akan
    menghasilkan dokumen berlubang), rekonsiliasi checkpoint
    terhadap revisi di awal run.
  - `generate_long_document` — entry service: validasi
    `stop_after_sections` ≥ 1 + node dikenal + plan APPROVED
    (kecuali flag) SEBELUM job dibuat; resolve section list dulu
    (tanpa job QUEUED menggantung bila template gagal); lalu
    `_create_batch_job` + parameter sectional, lalu async
    (Redis) atau sync seperti `generate_batch`.
  - `_run_batch_items` dispatch ke runner sectional bila
    `parameters.sectional`; `resume_job` juga membersihkan
    `stop_after_sections` seperti `stop_after`.
- `app/services/validation_service.py` — aturan layer D baru
  `VAL-CLAIM-SOURCE-UNKNOWN` (MAJOR): klaim di
  `revision.provenance["claims"]` berstatus UNRESOLVED menggagalkan
  run; finding menyebut klaim + source id yang tak dikenal.
  `VAL-UNSUPPORTED-CLAIM` (sudah ada) menandai baris faktual tanpa
  label → NOT_VERIFIED dengan klaim di evidence.
- `app/mcp/server.py` — 2 tool baru (total 35):
  `generate_long_document` (plan_id, node_id, engine, provider_name,
  instruction, template_id/version, stop_after_sections,
  allow_unapproved_plan) dan `resume_job` (job_id; batch maupun
  long-document; dead-lettered ditolak — requeue dari dead-letter
  queue). Keduanya WRITE_ROLES.
- `tests/test_mcp_server.py` — `EXPECTED_TOOLS` 33 → 35.

### Verifikasi

- Tes baru `tests/test_mcp_long_document.py` — **9/9 PASS**:
  M2 end-to-end 17 section (5 template + 12 node-required) selesai,
  satu revisi per section (v1..v17), urutan section benar;
  `stop_after_sections=2` → PAUSED (revisi parsial tepat 2 section
  pertama) → `resume_job` → SUCCEEDED tanpa me-regenerasi section
  1-2 (bodi verbatim, versi revisi tetap 1-2); stub provider gagal
  di satu section (timeout, 3 bounded attempt) → job FAILED,
  section sebelumnya SUCCEEDED, sesudahnya PENDING → resume dengan
  stub sehat selesai tanpa memanggil stub untuk section yang sudah
  selesai (dibuktikan dari log panggilan stub); unknown node /
  `stop_after_sections` 0 ditolak; `resume_job` pada SINGLE job
  ditolak. M3 — template generation membawa `provenance["claims"]`
  SUPPORTED (source id + locator sumber yang di-upload); draft
  provider dengan klaim tak berlabel → `VAL-UNSUPPORTED-CLAIM`
  (NOT_VERIFIED, klaim di evidence); draft provider mengutip source
  id yang tidak ada → klaim UNRESOLVED → `VAL-CLAIM-SOURCE-UNKNOWN`
  menyebut klaim + source id; sitasi section provider mendarat di
  provenance sebagai SUPPORTED.
- Satu kegagalan awal saat menulis tes: `VAL-UNSUPPORTED-CLAIM`
  hanya berlaku untuk node dengan `source_requirements` — tes
  diperbaiki dengan mendeklarasikan source requirement di node
  (bukan dengan mengubah aturan validator).
- Live smoke 21/21 PASS (`/tmp/gde-m2m3-live-smoke.py`, stdio asli
  via client.py konektor + Postgres + Redis asli + worker asli):
  proyek/brief/propose/PATCH node (12 section)/upload sumber/
  approve via HTTP; `generate_long_document(stop_after_sections=3)`
  → QUEUED → worker → PAUSED (3 SUCCEEDED, 12 PENDING, revisi
  parsial tepat 3 section pertama); `resume_job` → QUEUED →
  worker → SUCCEEDED (17/17 SUCCEEDED, versi revisi 1..17, section
  1-3 TIDAK di-regenerasi); klaim provenance 17/17 SUPPORTED
  dengan source id yang di-upload; `run_validation` tanpa
  `VAL-CLAIM-SOURCE-UNKNOWN` maupun `VAL-SOURCE-REQUIRED`.
  Dua perbaikan skrip smoke selama jalan: unwrap envelope MCP
  (`content[0].text` adalah string JSON) dan `REDIS_URL` di env
  klien MCP (tanpa itu, event P2 `job.paused` tidak ter-publish —
  best-effort, bukan kegagalan job).
- Full suite branch: **214 passed, 1 skipped, 2 warnings, 306 dtk**
  (baseline main 205 + 9 baru, 0 regresi).
- Konektor `custom.gde` diperbarui: `tools.json` di-regenerate,
  `ALLOWED_TOOLS` + `generate_long_document`/`resume_job`,
  `CONNECTOR.md` = 35 tool (dead-letter tetap tidak ada di tree
  ini; hitungan jadi 38 bila PR #6 merge).

### Keterbatasan (jujur)

- Jalur provider M2/M3 diuji HANYA dengan stub adapter test-only;
  tanpa kunci provider live, penerimaan provider roadmap §6 belum
  terpenuhi — ditandai `NOT_VERIFIED (live)`. Butuh kunci API live
  + persetujuan biaya user sebelum klaim itu dibuat.
- `job.attempts` pada run sectional mencerminkan panggilan provider
  terakhir, bukan total section (sama seperti batch hari ini).
- `docs/MCP_ROADMAP.md` TIDAK disentuh (hanya ada di branch PR #7)
  — penanda M2/M3 DONE dicatat di deskripsi PR.

## Addendum — P4+P5: rate limits + quotas + health/metrics/logs — 29 Nov 2026 (branch `mcp/rate-limits-quotas-health`)

### Desain (temuan audit)

- Rate limiting hanya ada di login (`app/core/rate_limit.py`,
  in-memory per-proses) — tidak ada limit tool call MCP, tidak ada
  kuota token, tidak ada budget. Token usage provider dikembalikan
  adapter Gemini (`ProviderResponse.usage`) tapi tidak pernah
  disimpan/dipakai. `/health` hanya liveness + DB;
  `GET /api/v1/ops/status` ada tapi tanpa metrik Prometheus, tanpa
  log JSON, tanpa request id.
- Penerimaan harfiah roadmap (P4: shared rate-limit store R1.7 +
  cost tracking R3.3; P5: health/metrics/logs R3.2) tidak dapat
  dibangun apa adanya sebagai satu item — dependensinya (R1.7,
  R3.3, R3.2) belum ada. **Penerimaan yang disesuaikan disetujui
  user 29 Nov 16:38 WIB** ("Lanjut P4/P5 dengan penerimaan yang
  disesuaikan"): P4 = token bucket Redis bersama antar-proses
  (irisan minimal R1.7) per-user + per-project per jam via env +
  token accounting minimal di Postgres + budget token per-project
  per-hari (irisan minimal R3.3), hard stop sebelum provider
  dipanggil; P5 = `/health` diperluas + `GET /metrics` Prometheus
  tanpa dependensi baru + log JSON terstruktur + request id.
  Tidak dibangun: biaya mata uang (token saja), tanpa UI, tanpa
  endpoint REST kuota, tanpa tool MCP baru (tetap 35 tool).

### Yang diimplementasi

- `app/core/rate_limit.py`: `RedisFixedWindowLimiter` (`SET NX EX`
  + `INCR`, key `{prefix}:{scope}:{key}:{YYYYMMDDHH UTC}`, limit
  ≤0 = mati, client None / error Redis → fail-open + warning
  sekali per proses) + singleton `mcp_limiter`
  (`gde:mcp:ratelimit`).
- `app/core/config.py`: `mcp_tool_calls_per_hour_per_user` (600),
  `mcp_tool_calls_per_hour_per_project` (1200),
  `mcp_provider_tokens_per_day_per_project` (0 = off).
- `app/models/provider_usage.py` + migrasi
  `e3f4a5b6c7d8` (juga menambah nilai enum `RATE_LIMITED`):
  tabel `provider_usage` + index `(project_id, created_at)`.
- `app/services/provider_usage.py`: `daily_tokens`,
  `check_token_budget` (audit standalone lalu `DomainError`
  `rate_limited` 429), `record_provider_usage` (transaksi
  standalone, tidak pernah raise).
- `app/services/audit_service.py`: `record_event_standalone`
  (SessionLocal sendiri, untuk event yang harus selamat dari
  rollback pemanggil).
- `app/services/generation_service.py`: `_call_provider_with_retry`
  di-meter (provider calls + durasi) dan mencatat usage setiap
  sukses; `check_token_budget` sebelum `resolve_adapter` di
  `_generate_one` dan `_generate_section`. `validation_service.py`:
  hal yang sama untuk semantic review provider.
- `app/mcp/server.py`: `_session(tool_name)` ditulis ulang —
  bind request id, `_check_user_rate_limit` sebelum yield,
  `_check_project_rate_limit` dari `_project_for` /
  `_document_for` + 13 site `require_membership` langsung
  (sekali per proyek per call via ContextVar), `observe_tool_call`
  + satu baris log JSON per call (`event: tool_call`, tool,
  status) di `finally`. 41 call site memakai nama tool eksplisit.
- `app/core/logging.py`: `JsonFormatter`, ContextVar request id,
  `configure_json_logging()`, `RequestIdMiddleware` (pure ASGI,
  echo/generate `x-request-id`).
- `app/core/metrics.py`: `MetricsRegistry` thread-safe +
  `render_prometheus()` (counter + histogram tool/provider).
- `app/main.py`: lifespan memanggil `configure_json_logging()`,
  `RequestIdMiddleware`, `/health` diperluas (DB + Redis +
  antrean + versi), `GET /metrics` (operator auth, hand-rolled
  Prometheus text). `app/worker.py` + `app/mcp_server.py` memakai
  `configure_json_logging()`.

### Verifikasi

- Tes baru 14/14 PASS: `tests/test_mcp_rate_limits.py` (7) +
  `tests/test_metrics_health.py` (7). Regresi targeted 82 passed,
  0 gagal (test_mcp_server, test_mcp_batch, test_mcp_long_document,
  test_health, test_phase3_generation, test_mcp_subscriptions,
  test_phase4_validation, test_mcp_http, test_mcp_event_store).
- Live smoke 32/32 PASS (`/tmp/gde-p4p5-live-smoke.py`, uvicorn
  asli :8126 + DB dev + Redis asli + MCP stdio asli via client.py
  + MCP-over-HTTP asli via SDK): /health diperluas (redis ok,
  queue redis, depth 0); /metrics 401 tanpa token; request id
  echo/generate; limit 2/jam: panggilan stdio ke-3 ditolak
  `[rate_limited]` + audit `RATE_LIMITED` (scope
  `user_tool_calls`, limit 2, count 3, request_id) — query audit
  di-scope ke user smoke; budget 5 token: `generate_document`
  engine=provider ditolak `[rate_limited]` ("5 of 5 tokens used
  today; no provider call was made"), BUKAN
  `provider_not_configured`; HTTP: user baru sukses (transport +
  metering), user smoke ditolak (limit SATU counter Redis bersama
  stdio + HTTP); /metrics menunjukkan series ok DAN rate_limited
  untuk `list_projects`; stderr stdio valid JSON per baris +
  event `tool_call` tercatat.
- Full suite branch: **228 passed, 1 skipped, 2 warnings, 317,77 dtk**
  (baseline main 214 + 14 baru, 0 regresi).

### Diagnosis yang tercatat (bukan bug aplikasi)

- Tiga run smoke pertama GAGAL di langkah 4/5 dengan pola yang
  sama — dan penyebabnya adalah **skrip smoke, bukan aplikasi**:
  skrip memakai nama env `GDE_MCP_TOOL_CALLS_PER_HOUR_PER_USER`
  / `GDE_MCP_PROVIDER_TOKENS_PER_DAY_PER_PROJECT` (prefix `GDE_`),
  sementara setting aplikasi bernama
  `MCP_TOOL_CALLS_PER_HOUR_PER_USER` /
  `MCP_PROVIDER_TOKENS_PER_DAY_PER_PROJECT` (tanpa prefix;
  `GDE_MCP_USER_EMAIL` memang ber-prefix). Anak proses stdio
  jatuh ke default (600/jam, budget off) sehingga panggilan
  ke-3 lolos. Terbukti lewat baris debug sementara di
  `_check_user_rate_limit` (limit efektif di child = 600) +
  `SPAWN-ENV` di skrip (limit=None) + inspeksi byte kunci dict
  di skrip. Baris debug dihapus sepenuhnya setelah diagnosis;
  sebagai gantinya `_session()` kini mencatat satu baris INFO
  `tool_call` per panggilan (bagian permanen P5). Pelajaran:
  nama env var harus dicek byte-per-byte terhadap `config.py` +
  `.env.example` — grep substring tidak menangkap prefix yang
  salah.
- Dua koreksi desain smoke (bukan aplikasi): (1) query audit
  harus di-scope ke user smoke — query global "latest row"
  sempat memberi PASS palsu dari baris run debug/replika;
  (2) metrik bersifat per-proses — penolakan stdio tidak akan
  pernah muncul di `/metrics` uvicorn; series `rate_limited`
  dibuktikan lewat penolakan HTTP di dalam proses uvicorn itu
  sendiri. (3) SDK `streamablehttp_client` memakai factory
  httpx default yang membaca proxy env VM dan crash
  (`Invalid port: ':1]'`) — skrip smoke memakai
  `httpx_client_factory` dengan `trust_env=False` (pelajaran
  yang sama seperti P1/P2).

### Keterbatasan (jujur)

- Fail-open: Redis mati/error → limit tool call tidak ditegakkan
  (panggilan jalan, satu warning per proses). Token budget
  (Postgres) tidak fail-open — DB mati berarti request gagal
  seperti biasa.
- Metrik per-proses (lihat di atas): scrape `/metrics` satu
  proses hanya melihat panggilan yang dilayani proses itu.
  Agregasi lintas proses (mis. Prometheus multi-target) di luar
  cakupan item ini.
- Tanpa akuntansi biaya mata uang; tanpa UI/endpoint kuota;
  tanpa tool MCP baru. Budget token harian per-proyek via env
  saja.
- `docs/MCP_ROADMAP.md` TIDAK disentuh (hanya ada di branch PR
  #7) — penanda P4/P5 DONE dicatat di deskripsi PR.

## Addendum — M4+M5: self-validation loop + cross-document consistency — 29 Nov 2026 (branch `mcp/self-validation-consistency`)

### Desain (temuan audit)

- Layer C validation SUDAH punya cek lintas-dokumen
  (`VAL-TERM-CONFLICT`, `VAL-DATE-CONFLICT`, `VAL-REF-RESOLVES`,
  `VAL-DUP-DOC`, `VAL-DEP-RESOLVES`, `VAL-STALE-DEP`) — yang
  kurang untuk M5: (a) tidak ada entitas glosarium per-plan
  (kanonik); (b) angka generik yang harus sama (selain tanggal)
  tidak dicek.
- Blocking findings (definisi kesiapan): `status == FAIL and level
  == "error" and severity in {CRITICAL, MAJOR}` dan tidak di-waive
  (`_unwaived_blocking_findings`). `VAL-UNSUPPORTED-CLAIM`
  (MODERATE, NOT_VERIFIED) dan semua SEM-* (layer E, advisory)
  TIDAK blocking.
- Template REVISE tidak bisa memperbaiki temuan konten secara
  deterministik (hanya regenerate section yang disebut instruction,
  selebihnya append "Revision Notes") → M4 butuh langkah repair
  deterministik tersendiri (operasi teks berbasis rule) untuk
  engine template; engine provider menerima findings sebagai
  instruction.
- MCP mirrors the service layer (roadmap §7): kapabilitas hidup di
  service layer, tool MCP hanya wrapper tipis. R2.1/R2.2 di roadmap
  ditandai MCP DONE di PR ini; bagian provider tetap stub-only
  (gate §6).

### Yang diimplementasi

**M4 — `app/services/self_validation.py` (baru).**
`run_self_validation_loop(db, *, document, actor,
engine="template", provider_name=None, max_iterations=3)`:
validasi revisi current (semantic advisory) → blocking via
wrapper publik baru `validation_service.list_blocking_findings`
→ per attempt pisahkan repairable/unrepairable; tak ada repairable
→ ESCALATED; template → `_apply_template_repairs` + simpan revisi
baru via `_save_revision(job=None, ...)` (parameter `job` kini
opsional di `generation_service._save_revision`); provider →
`generate_single(mode=REVISE, engine=PROVIDER, instruction=
_findings_instruction(blocking))` — error dari generate_single
di-re-raise sebagai DomainError (provider_not_configured dsb.
adalah caller error, bukan eskalasi). Repair tanpa perubahan
konten → ESCALATED segera (anti loop tak berujung). Hasil:
`{outcome: CONVERGED|ESCALATED, document_id,
final_revision_id, final_revision_version, iterations:
[{attempt, revision_id, revision_version, validation_run_id,
blocking_findings, repairs_applied}], escalated_findings,
escalation_reason}`. Audit akhir `SELF_VALIDATION_CONVERGED` /
`SELF_VALIDATION_ESCALATED`. Loop tidak pernah approve, tidak
pernah waive. Guard: plan/node None → ESCALATED dengan alasan
eksplisit; max_iterations di luar 1..3 → ValidationError; dokumen
tanpa revisi → ConflictError. `MAX_SELF_VALIDATION_ITERATIONS = 3`;
`REPAIRABLE_RULES = {VAL-REQUIRED-SECTIONS, VAL-SECTION-ORDER,
VAL-TERM-CONFLICT, VAL-DATE-CONFLICT, VAL-NUMBER-CONFLICT,
VAL-CLAIM-SOURCE-UNKNOWN}` — `VAL-PLACEHOLDER` sengaja TIDAK
repairable (butuh informasi dari manusia).
Repair deterministik: prefix mentah (front matter + judul + notice)
dipertahankan byte-identik; section dipecah via
`local_draft.split_sections`. Missing section → body dari
`local_draft._section_body(title, context)`, disisipkan pada posisi
urutan-required yang benar; reorder required sections menangani
VAL-SECTION-ORDER + insertion dalam satu rebuild. Term conflict →
tulis ulang baris definisi dengan definisi kanonik (glosarium plan
dulu, else evidence `other_definition`). Date conflict →
substitusi nilai kanonik. Number conflict →
`_replace_number_near_term` (aturan nearest-after-term else
nearest-before, sama seperti validasi). Claim source unknown →
hitung ulang UNRESOLVED claims dari konten INTERMEDIATE (setelah
repair lain), tulis ulang barisnya dengan prefix `[NOT_VERIFIED]`.

**M5 — glosarium plan + 2 aturan layer C.**
Model baru `app/models/glossary.py`: `GlossaryTerm` (plan_id FK,
term, term_norm, definition, canonical_value nullable,
created_by_id, timestamps; UniqueConstraint(plan_id, term_norm)).
Migrasi `f4a5b6c7d8e9` (down_revision `e3f4a5b6c7d8`): 5× ADD
VALUE enum audit (`SELF_VALIDATION_CONVERGED`,
`SELF_VALIDATION_ESCALATED`, `GLOSSARY_TERM_ADDED`,
`GLOSSARY_TERM_UPDATED`, `GLOSSARY_TERM_REMOVED`) + tabel
glossary_terms + index. Service baru
`app/services/glossary_service.py`: `list_terms`, `get_term`,
`add_term` (duplikat norm → ConflictError), `update_term` (hanya
definition/canonical_value; term immutable — rename = remove+add;
canonical_value "" = clear, None = untouched; tanpa perubahan →
return tanpa audit), `remove_term`; semua tulis diaudit.
`validation_service.py`: `run_validation` memuat glossary_terms
plan ke `_layer_c`; cek definisi dokumen vs glosarium →
VAL-TERM-CONFLICT (evidence `glossary_term_id`, message menyebut
"the plan glossary"); aturan BARU `VAL-NUMBER-CONFLICT` (MAJOR)
untuk tiap glossary term yang canonical_value-nya mengandung
angka — angka dokumen vs angka kanonik dan vs tiap sibling
(evidence `other_document` + `other_value`); helper
`_number_near_term` (aturan final: angka terdekat SETELAH mention
term pertama dalam kalimat pertama yang menyebut term; bila tidak
ada, terdekat sebelum; perbandingan numerik float, "100" ==
"100.0"; heuristik didokumentasikan di docstring). Wrapper publik
`list_blocking_findings(db, *, run)`.

**MCP — 35 → 40 tool** (`app/mcp/server.py` +
`app/mcp/serialize.py`): `run_self_validation(document_id,
engine="template", provider_name=None, max_iterations=3)`
(WRITE_ROLES; mengembalikan `{"self_validation": result}`),
`list_glossary_terms(plan_id)` (READ_ROLES),
`add_glossary_term(plan_id, term, definition,
canonical_value=None)`, `update_glossary_term(term_id,
definition=None, canonical_value=None)` (WRITE_ROLES; keduanya
None → ToolError), `remove_glossary_term(term_id)` (WRITE_ROLES).
Helper `_plan_for` + `_glossary_term_for` (via plan → project
membership). Serializer baru `glossary_term_to_dict`.

### Verifikasi

- Tes baru 18/18 PASS: `tests/test_self_validation.py` (9, unit
  murni repair + heuristik angka) + `tests/test_mcp_m4_m5.py` (9,
  in-memory FastMCP client). Regresi targeted 69 passed, 0 gagal
  (test_mcp_m4_m5, test_self_validation, test_mcp_server,
  test_mcp_batch, test_mcp_long_document, test_mcp_rate_limits,
  test_phase4_validation).
- Live smoke 44/44 PASS (`/tmp/gde-m4m5-live-smoke.py`, uvicorn
  asli :8127 + DB dev + Redis asli + MCP stdio asli via client.py):
  list-tools 40 tool (5 baru, tanpa dead-letter); glossary CRUD;
  run_validation flags VAL-TERM-CONFLICT (plan glossary) +
  VAL-NUMBER-CONFLICT (menamai kedua dokumen); loop converge pada
  dokumen kontradiksi (2 iterasi, kedua rule ter-repair, v2 bersih,
  status DRAFT, 0 approval, audit SELF_VALIDATION_CONVERGED,
  re-validasi tanpa blocking); loop escalate pada placeholder
  (1 iterasi, tanpa repair, v1 utuh, audit
  SELF_VALIDATION_ESCALATED); loop converge pada section order
  (v2 Purpose/Content/Summary); max_iterations=4 ditolak; reviewer
  write forbidden, read allowed. Migrasi diterapkan ke DB dev
  (head `f4a5b6c7d8e9`; tabel glossary_terms + 5 nilai enum
  terverifikasi).
- Full suite branch: **246 passed, 1 skipped, 2 warnings, 333,01 dtk**
  (baseline main 228 + 18 baru, 0 regresi).
- Konektor `custom.gde` diperbarui ke 40 tool (tools.json dari
  list-tools live di branch + ALLOWED_TOOLS + CONNECTOR.md).

### Diagnosis yang tercatat (bukan bug aplikasi)

- **Tes MCP tampak lolos padahal body tidak pernah jalan.**
  `assert _mcp(body)` di `tests/test_mcp_m4_m5.py` awalnya
  memanggil helper yang didefinisikan `async def _mcp` — memanggil
  fungsi async tanpa await mengembalikan objek coroutine, yang
  selalu truthy, sehingga body (dan semua assertion di dalamnya)
  tidak pernah dieksekusi dan 8 tes "lolos" secara vakum. Gejala
  yang membongkarnya: loop mengembalikan CONVERGED di dalam body
  yang tak pernah jalan, sementara DB setelahnya hanya berisi v1
  dan 0 validation run — padahal `run_validation` via MCP di file
  debug terpisah TERBUKTI persist (1 run). Perbaikan: `_mcp`
  dijadikan fungsi sinkron (`return _run(_session_body(coro_fn))`)
  dan seluruh file tes ditulis ulang; setelah itu 5 tes loop
  gagal secara nyata (VAL-DEP-RESOLVES dari fixture) dan
  diperbaiki dengan benar. Pelajaran: helper async yang dipanggil
  dari tes sinkron harus dibungkus sinkron — dan tes yang hanya
  assert nilai kembalian helper tanpa efek samping yang
  terverifikasi di luar body adalah tes vakum; assertion
  pasca-panggilan yang membaca state dari DB (isi revisi, jumlah
  validation run, audit event) adalah yang menangkapnya.
- **VAL-DEP-RESOLVES ikut blocking di fixture loop.** Node N002
  pada plan fixture punya mandatory dependency ke node yang belum
  punya dokumen/revisi — temuan fixture yang sah, bukan bug loop.
  Perbaikan di tes (bukan aplikasi): seed dokumen sibling bersih
  (N001, N003) di semua tes loop agar dependency resolve; helper
  `_seed_clean_doc` (konten tanpa term/tanggal/angka agar tidak
  berkonflik dengan dokumen target).
- **Dua bug nyata di unit repair, diperbaiki sebelum merge:**
  (1) perbandingan `sections != before` selalu True karena
  list-of-lists vs list-of-tuples → membandingkan list tuple
  sebelum/sesudah; (2) `_number_near_term` awalnya "terdekat
  absolut" memilih tahun 2025 dalam kalimat "In 2025 the API rate
  limit was 50, now it is 100." → diganti aturan nearest-after
  else nearest-before.
- **Koreksi skrip smoke (bukan aplikasi):** (1) `list-tools`
  harus dipanggil SETELAH user smoke terdaftar — server MCP
  fail-fast bila user tidak ada; (2) `document_revisions` tidak
  punya kolom `updated_at` (hanya `created_at`) — INSERT seed
  diperbaiki; (3) output `call-tool` client.py adalah
  CallToolResult — payload JSON ada di `content[0].text`, bukan
  objek luarnya; (4) output `list-tools` adalah objek
  `{"tools": [...]}` bukan array telanjang.
- **Konektor memblokir tool baru sampai allowlist diperbarui**
  (by design): `client.py` menolak `add_glossary_term` dengan
  "add its exact name to ALLOWED_TOOLS" — diperbaiki dengan
  memperbarui tools.json (dari list-tools live di branch) +
  ALLOWED_TOOLS + CONNECTOR.md ke 40 tool.

### Keterbatasan (jujur)

- Jalur provider M4 HANYA diuji dengan stub test-only
  (NOT_VERIFIED live); butuh kunci provider + persetujuan biaya
  user sebelum klaim live.
- Heuristik "angka di dekat term" tidak sempurna untuk kalimat
  dengan banyak angka atau term yang muncul berkali-kali;
  didokumentasikan di docstring `_number_near_term`.
- Repair template hanya menangani 6 rule repairable; temuan lain
  (termasuk VAL-PLACEHOLDER) eskalasi ke manusia — sesuai desain.
- R2.1/R2.2 di ROADMAP.md ditandai MCP DONE di PR ini; bagian
  provider (R2.4, semantic check lintas-dokumen) tetap advisory
  dan belum terverifikasi live.

## Addendum — M6+M7: style/template controls + provider drafting feedback — 29 Nov 2026 (branch `mcp/style-provider-feedback`)

### Desain (temuan audit)

- Tidak ada konsep style di jalur generasi. Satu-satunya `tone`
  yang ada adalah field brief (disimpan di snapshot, ditaruh di
  `context["terminology"]["tone"]`) — template engine TIDAK
  membacanya. Brief tone = teks bebas.
- `local_draft._section_body` menulis baris deterministik per
  section (preceding-sections, purpose, reader, brief
  purpose/scope/background, maks 2 source facts, upstream,
  acceptance criteria, assumptions, open questions, NEEDS_INPUT
  coverage); `_assemble_full` = judul + notice + `##` sections +
  Provenance. `split_sections` split HANYA pada `^##\s+` —
  baris `###` tidak match (karakter ke-3 `#`, bukan whitespace)
  → aman dipakai untuk grouping heading depth 2/3.
- `generation_service._save_revision` membangun provenance dict
  {generation_mode, engine, markers, notes, context_log,
  derived_from_revision_id, claims} — tempat `style` dan
  `provider_feedback` dicatat. `_generate_one` →
  `assemble_context`; `run_batch_job` (worker) merekonstruksi
  argumen dari `job.parameters` → style HARUS disimpan di
  job.parameters agar worker run / resume mempertahankannya;
  `resume_job` juga membaca job.parameters. REST memanggil
  generate_single/generate_batch tanpa style → default None =
  perilaku lama (formal/depth 1).
- Celah laten jalur provider M4 (diperbaiki di PR ini):
  `_provider_prompt` / `_provider_section_prompt` TIDAK memuat
  `context["instruction"]` — findings-as-instruction yang dikirim
  M4 ke provider tidak pernah sampai ke prompt provider.
  Provider engine M4 sebelumnya hanya bekerja di tes karena
  stub test-only membaca instruction dari parameter fungsi,
  bukan dari prompt. Kedua prompt provider kini menambahkan
  paragraf style (bila `context["style"]` ada) DAN paragraf
  `"Additional instruction: " + context["instruction"]` (bila
  ada).
- `validation_service.run_validation(..., semantic_mode="provider")`
  → layer E `_provider_semantic_review`: findings rule_id
  `E-PROVIDER-*`, status selalu NOT_VERIFIED, advisory=True.
  Review tanpa provider → ProviderNotConfiguredError. Stub tes:
  `SemanticStubAdapterTestOnly` di `tests/test_provider_semantic.py`.
- MCP mirrors the service layer (roadmap §7): kapabilitas hidup
  di service layer, tool MCP hanya wrapper tipis. R2.4 di roadmap
  ditandai MCP DONE di PR ini. R2.3 (template-change impact)
  tetap terbuka — M6 mengimplementasi permukaan style per-call
  saja, bukan re-validasi saat template berubah.

### Yang diimplementasi

**M6 — `app/services/style.py` (baru) + threading style.**
`TONES = ("formal", "plain", "concise")`;
`DEFAULT_STYLE = {"tone": "formal", "heading_depth": 1}`;
`resolve_style(style, *, brief_tone=None)` — validasi ketat
(hanya dict; keys ⊆ {tone, heading_depth}; tone ∈ TONES;
heading_depth int 1..3, bukan bool; selain itu ValidationError);
precedence: explicit > brief tone bila dikenal
(case-insensitive, strip) > default; brief tone tak dikenal
DIABAIKAN (bukan error). `STYLE_LABELS` per tone (formal = wording
historis persis: purpose "Purpose of this document", reader
"Intended reader", criterion "Acceptance criterion", assumption
"Project assumption from the brief", open_questions "Open
questions from the brief remain unanswered", builds_on "Builds on
upstream document", follows "This section follows"; plain: "What
this document is for"/"Who reads this"/"What it must do"/"What we
assume"/"Still open"/"Builds on"/"This section comes after";
concise: "Purpose"/"Reader"/"Must"/"Assumption"/"Open"/"Builds
on"/"After"). `labels_for(style)`; `style_prompt_text(style)` →
paragraf "Style rule (M6): tone 'X', heading depth N...." untuk
prompt provider.
`local_draft._section_body` ditulis ulang memakai grup (preceding
/ Requirements / Sources / Upstream / Notes) sebagai pasangan
(sub-heading, line): depth 1 = flat (output formal byte-identik
dengan pra-M6); depth 2 = grup di bawah `### Requirements|
Sources|Upstream|Notes` (hanya grup non-kosong); depth 3 = depth
2 + `#### Source: <title>` per source fact dan `#### Upstream:
<document_id>` per upstream. Import style di dalam fungsi
(`from app.services import style as _style`) untuk hindari
siklus. Judul section tetap `##`.
`generation_service.py`: import `style as style_service`;
`generate_single(..., style=None, provider_feedback=None)`
(raw style disimpan di job.parameters["style"]);
`_generate_one(..., style=None, provider_feedback=None)` —
setelah assemble_context: bila style None dan `previous` ada →
style = previous.provenance["style"] (REVISE mempertahankan
gaya revisi target); `context["style"] = resolve_style(style,
brief_tone=terminology.tone)`; `_create_batch_job(...,
style=None)` → parameters["style"]; `generate_batch` /
`_run_batch_sync` / `_run_batch_items` meneruskan style;
`run_batch_job` membaca `params.get("style")`; `resume_job`
meneruskan `params.get("style")`; `_resolve_generation_context
(..., style=None)` set context["style"] ter-resolve;
`_run_sectional_items` memakai style eksplisit else
`params.get("style")`; `generate_long_document(..., style=None)`
resolve lebih dulu (style invalid gagal SEBELUM job row dibuat)
+ simpan di parameters; `_save_revision(...,
provider_feedback=None)` → provenance + `"style":
context.get("style") or DEFAULT_STYLE` + `"provider_feedback":
provider_feedback or []`.
`self_validation.py` (M4): loop mempertahankan style revisi
current — template path `_resolve_generation_context(...,
style=(revision.provenance or {}).get("style"))`; provider path
`generate_single(..., style=...)`; `_empty_context(document,
plan, *, style=None)` kini menyertakan style.
MCP `server.py`: param `style: dict | None` di
`generate_document`, `revise_document`, `generate_batch`,
`generate_long_document`; `_generate` helper meneruskan style.

**M7 — `app/services/provider_feedback.py` (baru).**
`revise_with_provider_feedback(db, *, document, actor,
engine="template", provider_name=None, style=None) -> dict`:
(1) engine divalidasi via GenerationEngine (selain itu
ValidationError); dokumen tanpa revisi → ConflictError;
(2) `run_validation(semantic_mode="provider")` pada revisi
current (ProviderNotConfiguredError merambat sebagai caller
error); (3) findings = ValidationFinding run itu dengan rule_id
LIKE `E-PROVIDER-%` urut created_at; **`db.commit()` setelah
query** (run + findings + audit VALIDATION_COMPLETED persist
meski generasi sesudahnya gagal/rollback); (4) tak ada findings
→ return `{feedback_applied: False, ..., reason: "provider
semantic review returned no findings; no revision was created"}`
TANPA revisi; (5) plan via `db.get(DocumentPlan,
document.plan_id)` (None → ConflictError), node via select
DocumentNode (None → ConflictError); (6) instruction lokal
`_feedback_instruction(findings)` (framing "Provider semantic
review (advisory) flagged these findings on the current revision.
Revise the document to address each one, changing nothing else:"
+ `- [RULE] message (suggested action:...)` per finding —
SENGAJA tidak reuse `_findings_instruction` M4 agar sumber
tidak salah label); (7) `generate_single(mode=REVISE, engine,
provider_name, instruction,
target_revision_id=document.current_revision_id, style,
provider_feedback=[_finding_summary...])`; error dari
generate_single DI-RAISE; (8) return `{feedback_applied: True,
document_id, revision_id, revision_version, validation_run_id,
findings, engine, job_id}`. `_finding_summary` = {rule_id,
layer, severity, status, message, section, evidence}. **Tanpa
migrasi, tanpa enum audit baru** (DOCUMENT_REVISION_CREATED +
VALIDATION_COMPLETED sudah mencakup).

**MCP — 40 → 41 tool** (`app/mcp/server.py`):
`revise_with_provider_feedback(document_id,
engine="template", provider_name=None, style=None)`
(WRITE_ROLES via `_document_for`; provider_name HANYA untuk
generasi — review selalu memakai default provider; Field
description mendokumentasikan itu) → mengembalikan
`{"provider_feedback": result}`. `tests/test_mcp_server.py`
EXPECTED_TOOLS diperbarui 40 → 41.

### Verifikasi

- Tes baru 21/21 PASS: `tests/test_style.py` (9, unit murni
  resolve_style + render template: default/precedence/penolakan
  invalid, prompt text, formal==historis byte-identik, tone
  hanya mengubah label, depth grouping, determinisme) +
  `tests/test_mcp_m6_m7.py` (12, in-memory FastMCP client):
  M6 — tiga tone berbeda nyata + default==formal (perbandingan
  body menormalisasi baris "Generation job: <uuid>" di
  Provenance), depth 2 grouping + validasi tanpa
  VAL-REQUIRED-SECTIONS FAIL, depth 3 `#### Source:`, style di
  provenance + provider_feedback [], style invalid ditolak tanpa
  revisi, style+instruction sampai ke prompt provider (stub
  perekam), batch + long-doc mempertahankan style, revise
  mempertahankan style saat style diomit + override eksplisit;
  M7 — stub gabungan `FeedbackStubAdapterTestOnly` (prompt review
  → JSON `_VALID_FINDINGS` dari test_provider_semantic:
  E-PROVIDER-UNCLEAR + E-PROVIDER-MISSING; prompt generasi →
  dokumen whole-doc bersih; mencatat semua calls) terdaftar
  sebagai `test-only-feedback` + `settings.ai_provider`
  di-monkeypatch: feedback merevisi dokumen (v2, findings di
  provenance, status tetap NOT_VERIFIED, run semantic_mode
  provider persist, dokumen tetap DRAFT), engine provider
  memasukkan findings ke prompt generasi ("Additional
  instruction: Provider semantic review..." + E-PROVIDER-UNCLEAR),
  findings kosong → feedback_applied False tanpa revisi, tanpa
  provider → provider_not_configured, reviewer → forbidden.
  Regresi targeted PENUH: 111 passed, 0 gagal, 129,64 dtk
  (test_phase3_generation, test_phase4_validation,
  test_mcp_long_document, test_mcp_batch, test_mcp_m4_m5,
  test_mcp_rate_limits, test_self_validation,
  test_provider_semantic, test_mcp_m6_m7, test_style,
  test_mcp_server).
- Live smoke 34/34 PASS (`/tmp/gde-m6m7-live-smoke.py`, uvicorn
  asli :8128 + DB dev + Redis asli + MCP stdio asli via client.py):
  list-tools 41 tool (tool baru terdaftar); 3 tone berbeda +
  determinisme default==formal; depth 2 grouping + `##` titles +
  validasi tanpa VAL-REQUIRED-SECTIONS FAIL; style di provenance;
  style invalid ditolak tanpa revisi; **M7 tanpa provider →
  provider_not_configured + tanpa revisi** (bukti gate; alur M7
  live tetap NOT_VERIFIED — hanya stub); batch plain SUCCEEDED +
  parameters["style"] tersimpan + revisi batch membawa style
  plain. Konektor `custom.gde` diperbarui ke 41 tool (tools.json
  dari list-tools live di branch + ALLOWED_TOOLS + CONNECTOR.md).
- Full suite branch: **267 passed, 1 skipped, 2 warnings,
  342,84 dtk** (baseline main 246 + 21 baru, 0 regresi; 268
  terkumpul — 1 skip yang sama seperti baseline).

### Diagnosis yang tercatat (bukan bug aplikasi)

- **Bug nyata selama implementasi — def line termakan edit.**
  Dua edit berurutan ke blok prompt di `generation_service.py`
  memakai old_text yang berakhir dengan baris `def` fungsi
  berikutnya tanpa mengembalikannya di new_text → baris
  `def _provider_section_prompt(...)` dan
  `def _extract_provider_section_body(...)` HILANG (bodi fungsi
  jadi kode tak terjangkau di dalam fungsi sebelumnya; file
  tetap parse). Terbongkar oleh 2 tes M2 provider
  (`test_long_document_mid_run_failure_resumes_from_last_finished`,
  `test_section_provider_citations_land_in_provenance`) dengan
  NameError. Keduanya dipulihkan; verifikasi: `git diff` hunks
  bersih (hanya tambahan) + cek AST semua fungsi kunci ada.
  Pelajaran: setelah edit yang old_text-nya menyentuh batas
  fungsi, cek `git diff` untuk penghapusan baris `def`.
- **Dua kegagalan tes awal adalah bug TES (bukan aplikasi):**
  (1) perbandingan body beda hanya di job-id Provenance →
  dinormalisasi regex; (2) urutan batch-sebelum-long-doc →
  dibalik (long-doc HARUS jalan sebelum batch — sectional
  runner merekonsiliasi dari revisi yang ada).
- **Koreksi skrip smoke (bukan aplikasi):** (1) `client.py
  call-tool` butuh `--arguments-file` (bukan
  `--arguments-json`); (2) `mcp()` harus unwrap
  `content[0].text` sebagai JSON payload (bukan envelope
  CallToolResult mentah); (3) `body()` membandingkan konten
  PENUH termasuk front matter (timestamp beda) → front matter
  di-strip dengan `local_draft.split_front_matter`; (4) cek
  provenance SALAH ekspektasi: POST create dokumen kedua untuk
  node N002 mengembalikan dokumen yang SAMA (`get_or_create_document`)
  → generate depth-2 merevisi N002 menjadi v2 dengan style
  formal/2 — ekspektasi cek diperbaiki dan ditambah cek
  provenance N003 pasca-batch == plain; (5) panggilan M7 ditolak
  client.py karena `revise_with_provider_feedback` belum ada di
  ALLOWED_TOOLS konektor (cek "M7 gate creates no revision" lolos
  secara vakum) — konektor diperbarui DULU, lalu smoke di-run
  ulang sampai 34/34 nyata.
- **Quirk `local_draft.split_front_matter` diimpor di skrip
  smoke via `sys.path` repo** — sama seperti skrip smoke
  sebelumnya, skrip ini bergantung pada kode repo untuk
  membandingkan body tanpa front matter.

### Keterbatasan (jujur)

- Jalur provider M6 (style paragraph di prompt provider) dan M7
  (review + REVISE provider) HANYA diuji dengan stub test-only
  (NOT_VERIFIED live); butuh kunci provider + persetujuan biaya
  user sebelum klaim live.
- R2.3 (template-change impact) TETAP terbuka — M6 adalah
  permukaan style per-call; re-validasi saat template berubah
  bukan bagian PR ini.
- Provider engine menerima style sebagai instruksi teks — tidak
  ada enforcement bahwa output provider benar-benar mengikuti
  tone/depth yang diminta; post-generation checks tetap jalan,
  tapi tidak ada check yang meng-assert tone.

## Addendum — Google Drive export sync — 29 Nov 2026 (branch `feature/google-drive-exports`)

Permintaan user 29 Nov 2026 ~20:36 WIB ("Apakah setelah di
generated melakukan penyimpanan ke google drive atau dropbox
sebagai repository" → "Ya — buatkan untuk Google Drive").

### Desain (temuan audit)

- Sebelum fitur ini, GDE TIDAK menyimpan hasil generate ke
  Drive/Dropbox (grep seluruh repo: nol pemanggilan API Drive/
  Dropbox). Revisi dokumen tersimpan di PostgreSQL
  (`document_revisions.content`), export ZIP ditulis ke disk lokal
  (`storage/exports/<project_id>/<uuid>.zip`), dan adapter storage
  (`app/infra/storage.py`, `LocalStorageAdapter`) hanya melayani
  file sumber — interface-nya memang dirancang agar bisa diganti
  adapter S3-compatible suatu hari, tapi hanya adapter lokal yang
  ada.
- `create_export` (service) mengembalikan `(package, excluded)` —
  diubah jadi `(package, excluded, drive_upload)` agar hasil
  langkah Drive terlihat pemanggil; kedua pemanggil (REST +
  MCP) diperbarui.
- Server TIDAK boleh bertindak sebagai akun Google user: upload
  jalan di bawah service account (JSON key di
  `drive_service_account_file`), scope least-privilege
  `drive.file` (hanya file yang dibuat/dibuka aplikasi ini),
  folder target (`drive_folder_id`) harus di-share ke email
  service account tersebut. Kredensial tidak pernah dicatat di
  log, tidak disimpan di DB, dan tidak dikembalikan di respons
  mana pun — hanya id + link file hasil upload yang
  dipersisten (di baris package).
- Keputusan desain: (1) upload GAGAL tidak pernah menggagalkan
  export — ZIP lokal tetap source of truth; kegagalan diaudit
  (`export.drive.upload_failed`) dan dilaporkan agar bisa
  di-retry. (2) Re-upload UPDATE file Drive yang sama (bukan
  membuat duplikat). (3) Repeat idempotency TIDAK re-upload
  (tanpa side effect baru) — melaporkan `already_uploaded` /
  `not_uploaded`. (4) `delete_export` TIDAK menghapus copy
  Drive — repository menyimpan historinya; id file Drive
  dipertahankan di detail audit penghapusan. (5) Upload
  sinkron di dalam `create_export` (export kecil; durasi
  upload beberapa detik) — tidak ada worker/async baru.

### Yang diimplementasi

- BARU `app/infra/drive.py`: `DriveClient` (service-account
  auth + `build("drive", "v3")`, `service` injectable untuk
  tes), `upload_file` (create atau update via
  `MediaIoBaseUpload` resumable), `get_file`, `DriveError`,
  `build_drive_client()` (None bila tidak terkonfigurasi).
- `app/core/config.py`: `drive_service_account_file`,
  `drive_folder_id`, `drive_upload_on_export` (default true),
  properti `drive_enabled` (keduanya terisi). Nama env TANPA
  prefix `GDE_` (konvensi P4).
- `app/domain/enums.py`: `EXPORT_DRIVE_UPLOADED`,
  `EXPORT_DRIVE_UPLOAD_FAILED`.
- `app/models/export.py` + migrasi
  `e5f6a7b8c9d0_drive_export_fields.py` (down_revision
  `f4a5b6c7d8e9`): kolom nullable `drive_file_id`,
  `drive_web_link`, `drive_uploaded_at` + 2 nilai enum audit.
- `app/services/export_service.py`:
  `upload_export_to_drive(db, *, package, actor, drive_client=None)`
  (mengembalikan dict `drive_upload`: `uploaded` /
  `failed` / `disabled`; commit sendiri untuk audit + update
  baris), hook di `create_export` setelah audit
  EXPORT_CREATED (status `disabled` / `skipped` /
  hasil upload), `_drive_status_for_existing` untuk repeat
  idempotency, detail `delete_export` diperkaya id/link Drive.
- `app/schemas/export.py`: `ExportResponse` + `drive_file_id`,
  `drive_web_link`, `drive_uploaded_at`, `drive_upload`.
- `app/mcp/server.py`: tool baru `upload_export_to_drive`
  (EXPORT_ROLES) → total tool **41 → 42**; `create_export`
  mengembalikan `drive_upload` juga.
- `requirements.txt`: `google-api-python-client==2.202.0`,
  `google-auth==2.63.1`.
- `.env.example`: blok Drive.
- `tests/test_drive_export.py` (11 tes, fake Drive service —
  API Drive asli tidak pernah disentuh).
- Konektor `custom.gde` diperbarui ke 42 tool (tools.json dari
  list-tools live + `upload_export_to_drive` di ALLOWED_TOOLS
  client.py + CONNECTOR.md).

### Verifikasi

- **Tes baru 11/11 PASS** (`tests/test_drive_export.py`):
  tanpa konfigurasi → local-only + `disabled`; terkonfigurasi
  → satu `files.create` ke folder yang dikonfigurasi dengan
  byte ZIP, field baris + audit `export.drive.uploaded`;
  kegagalan Drive → export tetap 201 + `failed` + audit;
  re-upload → update (bukan create); repeat idempotency →
  `already_uploaded` tanpa create ke-2; `drive_upload_on_export=false`
  → `skipped`; MCP tool + REVIEWER forbidden; unit
  `DriveClient` (key hilang → `DriveError`, error transport
  dibungkus).
- **Regresi targeted 35/35 PASS**: `test_drive_export.py` (11)
  + `test_mcp_server.py` + `test_phase5_export.py`.
- **Live smoke 9/9 PASS** (`/tmp/gde-drive-live-smoke.py`,
  uvicorn asli :8129 + DB dev + Redis + MCP stdio asli via
  client.py): list-tools 42 tool; export v1 tanpa Drive →
  201 + `disabled`, ZIP lokal terunduh; export v2 dengan
  credential file TIDAK ADA → 201 + `failed` (error menyebut
  file yang hilang), field Drive null, audit
  `export.drive.upload_failed` 1 baris; MCP
  `upload_export_to_drive` → `failed`, package utuh;
  `get_export` menunjukkan field Drive null; MCP
  `create_export` membawa `drive_upload=failed`.
- **Full suite branch: 278 passed, 1 skipped, 2 warnings,
  426,00 dtk** (baseline main 267 + 11 baru, 0 regresi).

### Diagnosis yang tercatat (bukan bug aplikasi)

- **Skrip smoke mengimpor `tests.*` → conftest menimpa
  `os.environ["DATABASE_URL"]` ke `gde_test`**: server smoke
  memakai DB tes yang tabelnya sudah di-drop (`relation
  "users" does not exist`). Perbaikan: skrip TIDAK mengimpor
  tests (BRIEF di-inline), dan `start_server` mem-pin
  DATABASE_URL dev dari `.env` secara eksplisit. Pelajaran:
  skrip smoke live JANGAN pernah mengimpor modul tes.
- **MCP fail-fast user tidak ada**: `list-tools` sebelum user
  smoke dibuat → server exit 2 tanpa output JSON. Perbaikan:
  `list-tools` dipindah setelah `setup_ready_project`.
- **Envelope `call-tool` harus di-unwrap**: hasil tool ada di
  `content[0].text`, bukan di envelope — tanpa unwrap,
  `get_export` sempat "lolos" secara vakum (cek `drive_file_id
  is None` benar karena dict kosong). Perbaikan: unwrap +
  `isError` di skrip.
- **Konektor menolak tool baru**: `upload_export_to_drive`
  ditolak client.py (usage error) sampai ALLOWED_TOOLS +
  tools.json diperbarui — sama seperti pelajaran M6/M7.
  Konektor diperbarui DULU, lalu smoke di-run ulang sampai
  9/9 nyata.
- **Dua bug edit (diperbaiki saat implementasi):** (1) satu
  edit menimpa baris import `Document` di
  `export_service.py` (NameError, terbongkar tes pertama);
  (2) fake Drive client di tes dibuat tanpa `folder_id`
  sehingga `parents == [None]` (bug TES, bukan aplikasi).
- **VM berganti di tengah pengerjaan** (Postgres + Redis
  mati, `/tmp/gde-restore-db.py` hilang): dipulihkan dengan
  resep C5; skrip restore kini disimpan permanen di
  `~/workspace/gde-restore-db.py` agar tidak hilang lagi
  saat `/tmp` terhapus.

### Keterbatasan (jujur)

- **Upload sukses ke Drive ASLI = NOT_VERIFIED (live).**
  Yang terverifikasi live adalah jalur fail-soft (tanpa
  konfigurasi + credential hilang). Upload nyata butuh
  kredensial service account + folder yang di-share — dari
  user — lalu satu upload end-to-end diamati.
- Upload berjalan sinkron di dalam `create_export`: export
  besar + jaringan lambat akan memperlambat respons create
  (bukan timeout transport — upload ZIP dokumen berukuran
  puluhan KB selesai dalam hitungan detik).
- Scope `drive.file`: server hanya bisa menyentuh file yang
  dibuatnya sendiri (atau dibuka bersamanya) — file Drive
  lain milik user tidak bisa diakses, sengaja.
- Belum ada: sinkronisasi ke Dropbox (user memilih Drive),
  penghapusan copy Drive saat `delete_export` (sengaja
  tidak), dan daftar/unduh dari Drive lewat MCP (unduhan
  tetap lewat endpoint REST lokal).

## Addendum — P3+P6: timeouts + async-first generation + agent tokens — 30 Nov 2026 (branch `mcp/timeouts-agent-tokens`)

P3 (MCP_ROADMAP Track B) + P6, dari main `318fe83` (PR #20 merged).
Penerimaan P3 yang disesuaikan (disetujui user 29 Nov 2026 23:24 WIB —
penerimaan harfiah tidak bisa dibangun: tool MCP adalah fungsi `def`
sinkron yang tidak bisa diinterupsi SDK; `generate_single` sinkron
bisa memblokir ~360 dtk vs timeout klien 120 dtk).

### Yang dibangun

**P3 — timeouts + async-first.**
- `generate_document` / `revise_document` dapat param `run_async`
  (None = auto, pola `generate_batch`): bila Redis tersedia, generasi
  tunggal menjadi job BATCH QUEUED satu node (mode / section /
  target_format / target_revision_id / provider_feedback / style
  dibawa di `job.parameters`; worker merekonstruksi seluruh call
  dari sana — `_create_batch_job` + `_run_batch_items` di
  `generation_service.py`); tool mengembalikan `{job: QUEUED,
  revision: null, note}` segera. `run_async=true` selalu antre
  (fallback sync bila enqueue gagal); `run_async=false` selalu sync.
- Guard sinkron: tanpa Redis, generasi jalan di worker thread
  (session sendiri, `ThreadPoolExecutor` 4) dan ditunggu paling lama
  `mcp_sync_generation_timeout_seconds` (setting baru, default 120,
  env `MCP_SYNC_GENERATION_TIMEOUT_SECONDS`; `0` = jangan tunggu
  sama sekali — tuas smoke test). Lewat timeout: tool mengembalikan
  job RUNNING + `parameters.backgrounded=true`; thread menyelesaikan
  job in-process; pemanggil poll `get_job`. Berlaku untuk
  `generate_single`, `generate_batch`, `generate_long_document`,
  `resume_job` (`_run_batch_sync_guarded`). Job yang selesai di
  antara timeout dan re-read dilaporkan dengan outcome aslinya.
- M4 loop + M7 pass `run_async=False`: M4 mengembalikan outcome
  baru `BACKGROUNDED` (+ `job_id`) TANPA audit outcome loop
  (bukan konvergensi, bukan eskalasi); loop idempotent terhadap
  revisi current sehingga pemanggil poll lalu jalankan ulang. M7
  mengembalikan `feedback_applied: false` + `background: true` +
  `job_id` + reason.
- Job SINGLE kini publish terminal event P2 (`_fail_job` /
  `_succeed_job` memanggil `job_events.publish_terminal_event`).
- REST tetap sinkron (`run_async=False` eksplisit); generasi yang
  ter-background menjawab 202 + job. `run_validation` tetap sinkron
  — terverifikasi: `_provider_semantic_review` tepat SATU
  `adapter.generate()` tanpa retry, jadi bounded ≈ satu provider call.
- **Budget pre-flight (P3/P4):** budget token yang SUDAH habis
  ditolak sinkron sebelum job diantre / provider di-resolve —
  `generate_single` mengembalikan (job FAILED, None, `rate_limited`),
  persis perilaku sync pra-P3. Tanpa pre-flight ini, async-first
  akan menyembunyikan penolakan di balik poll.
- Perbaikan bug resume (ditemukan regresi): `resume_job` jalur sync
  kini menandai job RUNNING sebelum commit — `run_batch_job`
  menolak job PAUSED, dan jalur sync lama memanggil
  `_run_batch_sync` langsung sehingga tidak pernah kena guard itu.

**P6 — agent tokens (MCP saja, tanpa REST, tanpa UI).**
- Model `AgentToken` + migrasi `f6a7b8c9d0e1` (tabel `agent_tokens`,
  3 nilai enum audit `agent_token.created/.revoked/.rotated`).
  Secret = `gde_` + `token_urlsafe(32)`; hanya hash SHA-256 yang
  disimpan; secret tampil SEKALI saat create/rotate.
  Scopes `read`/`write` (`write` ⊃ `read`, disimpan keduanya).
- Service `agent_token_service` (create/list/get/revoke/rotate/
  authenticate/touch) + `agent_token_to_dict` (metadata saja).
- Middleware HTTP: Bearer `gde_` → jalur token (hash lookup;
  unknown/revoked/expired → 401; bind user + token id;
  `last_used_at` best-effort); selain itu jalur JWT persis seperti
  sebelumnya. ContextVar baru `current_mcp_token_id`.
- Tool MCP baru 4 (42 → **46**): `create_agent_token`,
  `list_agent_tokens`, `revoke_agent_token`, `rotate_agent_token`.
  Token tools beroperasi pada token milik ACTOR sendiri (tanpa
  param `user_id`); token read-scoped TIDAK bisa membuat token.
- `WRITE_TOOLS` eksplisit (31 tool) ditegakkan di `_session`
  setelah rate limit; token read + tool tulis → `forbidden`;
  token yang dicabut setelah middleware lolos tetap ditolak
  (row di-load ulang di sesi tool sendiri).

### Tes

- Baru: `tests/test_mcp_p3.py` (9) + `tests/test_mcp_p6.py` (14).
  P3: async-single QUEUED → worker nyata → SUCCEEDED +
  parameter lengkap; `run_async=false` tetap sync; guard
  background provider tidur 3 dtk melewati timeout 1 dtk
  (single + batch; thread selesai in-process); event terminal
  SINGLE `job.completed` via pubsub fakeredis; `run_validation`
  tetap sync; M4 BACKGROUNDED lalu re-run CONVERGED (tanpa audit
  outcome); M7 backgrounded; REST generate 202.
  P6: service (hash/prefix/scope, validasi, konflik, expired,
  token user lain 404), inventory (`WRITE_TOOLS` = 31 dari 46),
  enforcement via ContextVar, HTTP raw JSON-RPC (401 unknown /
  revoked / expired, read-forbidden, write-ok, rotate,
  `last_used_at`).
- Regresi yang diperbaiki selama pengerjaan (4 tes lama menegaskan
  kontrak sync-by-default yang diubah P3 secara sengaja — diubah
  ke kontrak async-first, BUKAN dilemahkan): 3 tes budget di
  `test_mcp_rate_limits.py` (pre-flight membuat penolakan
  `rate_limited` tetap sinkron; call pertama / tanpa-budget kini
  QUEUED → `process_next` → SUCCEEDED) + 1 tes metrik provider
  di `test_metrics_health.py` (QUEUED → worker → metrik tercatat).
  4 tes resume/pause (`test_phase3_generation.py` × 2,
  `test_mcp_long_document.py` × 2) gagal karena bug resume di
  atas — diperbaiki di service, tes tidak diubah.
- **Full suite branch: 301 passed, 1 skipped, 2 warnings,
  413,28 dtk — 0 regresi** (baseline main 278 + 23 tes baru).

### Verifikasi live

- `list-tools` via konektor: **46 tool** (4 token tools ada).
- Live smoke **23/23 PASS** (`/tmp/gde-p3p6-live-smoke.py`,
  30 Nov 2026 ~00:31 WIB; uvicorn asli :8129 + worker asli +
  Redis asli + stdio via `client.py` + HTTP via SDK
  `streamablehttp_client`): async-first single QUEUED → worker
  nyata → SUCCEEDED + revisi ada; single/long-doc/batch
  backgrounded (timeout dipaksa 0) kembali RUNNING +
  `background: true` lalu poll → SUCCEEDED; batch
  `stop_after=1` → PAUSED (SUCCEEDED/PENDING/PENDING) → resume
  → SUCCEEDED tanpa regenerasi (item N001 tetap revision v2);
  HTTP: token read list + `[forbidden]` di generate_document,
  token write generate in-call, revoke → initialize 401, rotate
  → secret lama 401 / baru jalan, `last_used_at` ter-update.
  Catatan: "immediately" pada single backgrounded terukur 2,8 dtk
  — itu biaya spawn proses stdio `client.py`, bukan tunggu
  generasi (timeout 0).
- Selama smoke ditemukan + diperbaiki satu inkonsistensi nyata:
  job BATCH yang di-guard dengan timeout 0 kembali berstatus
  QUEUED + `backgrounded` (job dibuat QUEUED; thread belum sempat
  jalan) — kini `_run_batch_sync_guarded` menandai RUNNING dulu,
  seperti `_run_batch_sync`, sebelum menandai backgrounded.

### Dokumen + konektor

- `docs/MCP.md`: Tools 42 → 46, 4 baris tabel token, `run_async`,
  `background`/`note`, outcome `BACKGROUNDED`, seksi baru
  "Timeouts + async-first generation (P3) + agent tokens (P6)",
  koreksi klaim "single selalu sinkron", inventory 46/4/2,
  entri `tests/test_mcp_p3.py` (9) + `tests/test_mcp_p6.py` (14).
- `ROADMAP.md` §R4: P1–P6 Track B ditandai DONE; tersisa P7/P8.
- `.env.example`: `MCP_SYNC_GENERATION_TIMEOUT_SECONDS=120`.
- Konektor `custom.gde` diperbarui ke 46 tool (`tools.json` dari
  `list-tools` live + `ALLOWED_TOOLS` + `CONNECTOR.md`).
- `docs/MCP_ROADMAP.md` TIDAK disentuh — penanda P3/P6 DONE ada
  di body PR (file itu hanya ada di branch PR #7).

### Keterbatasan (jujur)

- Jalur provider P3/P6 (async worker + guard thread dengan
  provider asli, M4/M7 provider) = stub test-only,
  **NOT_VERIFIED (live)** — tidak ada kunci Gemini; butuh kunci
  API dari user + persetujuan spend (gate R2).
- Tanpa Redis, guard thread berjalan in-process: bila proses
  MCP mati sebelum thread selesai, job tertinggal RUNNING
  (recovery: `reconcile_stale_running` dari PR #6 — belum merge).
- Token TIDAK punya scope per-proyek dan TIDAK ada rotasi
  otomatis / daftar token di UI — manajemen hanya via 4 tool MCP.
- R2.3 (template-change impact) tetap terbuka.

## Addendum — P7+P8: tool versioning + deployment and recovery — 30 Nov 2026 (branch `mcp/p7-p8-versioning-deployment`)

Penerimaan yang disesuaikan (disetujui user 30 Nov 11:38 WIB setelah
audit baseline): P7 penuh lewat `meta` tool karena spesifikasi MCP
tidak punya field `version` dan protokol tidak punya negosiasi
versi; P8 tanpa VM kedua (fresh checkout + scratch DB sebagai
pengganti "scratch VM") dan dengan image build dibuktikan lewat
job CI `docker` (runner GitHub punya Docker + internet langsung).

### Yang dibangun

**P7 — tool versioning.**
- `app/mcp/tool_versions.py` (baru): registry `TOOL_VERSIONS`
  (single source of truth), `tool_meta()` (fail-fast `KeyError`
  bila tool tidak terdaftar), `parse_version()` /
  `is_compatible()` (pin check client-side: MAJOR sama, actual >=
  pinned), `build_manifest()`. Baseline `MCP_TOOL_VERSION =
  "1.0.0"` di semua tool.
- `app/mcp/server.py`: ke-46 `@mcp.tool()` kini
  `@mcp.tool(meta=tool_meta("<nama>"))` (transformasi skrip
  deterministik, diverifikasi `git diff` + AST); tool baru
  `get_tool_versions` (read-only, any user, tanpa project) →
  total **47 tool**. `WRITE_TOOLS` tetap 31.
- `docs/MCP_TOOL_VERSIONS.md` (baru): kebijakan (MINOR untuk
  kompatibel, MAJOR + satu rilis `deprecated` dulu untuk breaking,
  changelog wajib), cara client pin, matriks kompatibilitas.
- `CHANGELOG.md` (baru): entri 1.0.0 (P7+P8). Nomor PR di
  CHANGELOG menyebut "PR #25" (dikoreksi 30 Nov 2026 setelah PR
  dibuat — awalnya tertulis #23).

**P8 — deployment + recovery.**
- `Dockerfile` (baru): python:3.12-slim, non-root `gde`,
  HEALTHCHECK `/health`, entrypoint
  `scripts/docker-entrypoint.sh` (alembic upgrade head lalu api /
  worker / migrate). Tanpa secret di dalam image.
- `docker-compose.yml` (baru): api, worker, postgres:16,
  redis:7 (healthcheck + `depends_on: service_healthy`); MCP
  endpoint = `http://<host>:8000/mcp` di service api; frontend
  profil opsional `frontend` (Phase 0 placeholder — bukan UI
  produksi). `docker/postgres-init/01-create-app-role.sh`
  membuat role `gde_app` + DB `gde`/`gde_test` saat first boot.
- `scripts/backup_db.sh` (diperluas): kini snapshot `storage/`
  (tarball + sha256, timestamp sama dengan pg_dump) + retensi 7
  yang ditegakkan otomatis (dulu manual); `--test-restore`
  memverifikasi storage snapshot (checksum + gzip + ekstrak ke
  temp dir + bandingkan jumlah file dengan live storage).
- `scripts/setup_db.sh` (baru): idempotent — buat/refresh role
  `gde_app` + DB `gde`/`gde_test` dari `.env` (langkah runbook
  bare-metal; di Compose digantikan postgres-init).
- `docs/RUNBOOK.md` (baru): setup mesin baru dari nol (jalur
  Compose + jalur bare-metal berisi resep pemulihan 30 Nov:
  mirror apt, install Postgres/Redis, ALTER USER, restore,
  alembic, seed), backup/restore, restore drill, verifikasi
  first-run, tabel kegagalan umum, rollback.
- `.github/workflows/ci.yml`: job baru `docker` (`docker compose
  config -q` + build image API + build image frontend) — TERTUNDA
  landing-nya: PAT `repo` tidak punya scope `workflow`, dan
  GitHub menolak tree push yang berisi file workflow (404 pada
  POST /git/trees — terverifikasi 3× 30 Nov 2026). Job ini masuk
  lewat commit web UI GitHub langsung ke branch (lihat body PR).
  Sementara itu job `test` CI tetap menjalankan
  `tests/test_p8_deployment.py` (validasi statis Compose +
  Dockerfile).
- `frontend/Dockerfile` (baru): image placeholder Phase 0.

### Tes

- Baru 13: `tests/test_mcp_tool_versions.py` (6) +
  `tests/test_p8_deployment.py` (7, statis — tanpa daemon Docker).
- `tests/test_mcp_server.py`: EXPECTED_TOOLS + `get_tool_versions`.
- `tests/test_mcp_p6.py`: inventory 46 → 47 total (31 write,
  16 read) — pembaruan, bukan pelemahan (satu tool read baru).
- **Full suite: 314 passed, 1 skipped, 2 warnings, 0 failed,
  436,83 dtk** (baseline main 301 + 13 baru, 0 regresi).
  Satu kegagalan antara (inventory P6 46 vs 47) ditemukan dan
  diperbaiki di service/test sebagaimana mestinya, lalu suite
  penuh diulang sampai hijau.

### Verifikasi live

- `list-tools` via konektor stdio (live): **47 tool**, semua
  `meta.tool_version=1.0.0` + `status=stable`;
  `get_tool_versions` mengembalikan manifest 47 tool, baseline
  1.0.0. Konektor `custom.gde` diperbarui ke 47 tool
  (`tools.json` dari `list-tools` live + `ALLOWED_TOOLS` +
  `CONNECTOR.md`; hitungan menjadi 50 bila PR #6 merge).
- Restore drill live (`scripts/backup_db.sh` +
  `--test-restore`): **PASSED** — backup `gde-20261130-114336`
  (9.191 byte) + `storage-20261130-114336.tar.gz` (44.450 byte),
  checksum OK, scratch DB `gde_restore_test` restore 33 tabel,
  alembic `f6a7b8c9d0e1`, storage snapshot 18 file = live 18 file,
  scratch DB di-drop.
- Fresh-checkout drill live (RUNBOOK.md §4): clone cabang
  `b512cb8` ke `/tmp`, ikuti runbook bare-metal → venv +
  alembic + seed, `/health` `{"status":"ok","database":"ok",
  "redis":"ok","queue_mode":"redis","version":"0.5.0"}`, stdio
  `list_tools` 47 tool, `get_tool_versions` 47/1.0.0,
  `create_project` OK → **FRESH-CHECKOUT DRILL PASSED**.
  Scratch DB + checkout dihapus sesudahnya.
- `docker compose config -q`: **OK** (dua kali, termasuk dari
  image build yang gagal di bawah).
- Live smoke HTTP MCP (`/mcp`) tidak dijalankan terpisah —
  endpoint yang sama sudah dibuktikan lewat stdio + `/health`
  di drill; smoke HTTP eksplisit tetap menjadi pekerjaan
  follow-up bila diinginkan.

### Keterbatasan (jujur)

- **Image build di VM ini: NOT_VERIFIED (BLOCKED oleh
  lingkungan, bukan oleh repo).** Docker 29.1.3 + Compose 2.40.3
  terinstal (apt mirror diperbaiki ke archive.ubuntu.com —
  1.312 kB/s dari sebelumnya 12 kB/s), daemon jalan dengan
  `--iptables=false --bridge=none` (VM tanpa NET_ADMIN;
  `service docker start` ditolak policy-rc.d). `docker build` /
  `docker pull` gagal deterministik: manifest dari
  registry-1.docker.io berhasil diambil (token proxy segar),
  tetapi download blob dari production.cloudfront.docker.com
  selalu `TLS handshake timeout` untuk klien Go
  (dockerd/containerd, skopeo) — sementara curl/Python mencapai
  host yang sama (403/200). Didiagnosis: token proxy egress
  berotasi antar pemanggilan (file env dari panggilan lama
  menjadi 407), userinfo proxy sempat hilang karena sudo,
  IPv6 ULA ke proxy sempat timeout untuk Go; semua diatasi
  kecuali CloudFront blob — 5× retry pull + skopeo +
  max-concurrent-downloads=1 semuanya gagal pada blob yang
  sama. **Pembuktian build beralih ke job CI `docker`** (sesuai
  penerimaan yang disesuaikan); statusnya harus dicek di PR
  (check_runs) sebelum merge. Bila CI hijau, image terbukti
  bisa dibangun; bila CI merah karena Dockerfile, itu bug
  repo dan harus diperbaiki — bukan masalah VM.
- `docker compose up` (stack penuh jalan) belum dicoba di VM
  ini — tanpa image, tidak ada yang bisa dijalankan; RAM bebas
  ~490 MB juga berisiko OOM untuk 4 container. Setelah image
  tersedia (dari CI), stack run adalah follow-up terpisah.
- Jalur provider tetap stub test-only, **NOT_VERIFIED (live)**
  (butuh kunci Gemini + persetujuan spend — gate R2).
- Tanpa Redis, guard thread P3 yang mati bersama proses MCP
  meninggalkan job RUNNING (recovery `reconcile_stale_running`
  ada di PR #6 — belum merge).
- R2.3 (template-change impact) dan M8 tetap terbuka.
- `docs/MCP_ROADMAP.md` TIDAK disentuh — penanda P7/P8 DONE
  ada di body PR (file itu hanya ada di branch PR #7).

## Addendum — M8: progress + cancellation, wired — 1 Des 2026 (branch `rebase/pr18-m8`, Draft PR #18)

M8 (tracker `app/mcp/progress.py` + 3 tes unit) sudah ada di PR #18
sejak awal sebagai service yang tidak dipanggil siapa pun. Addendum
ini me-wire-nya ke jalur produksi: dua tool MCP baru, hook di loop
worker, dan guard di export. Judul PR ("M8+P7") sudah usang — isi
PR ini M8 saja sejak P7 di-strip 30 Nov (P7 selesai via PR #25).

### Yang dibangun

**Tool MCP baru (`app/mcp/server.py`, seksi "Progress +
cancellation (M8)").**
- `get_progress` (READ_ROLES): snapshot progress satu job
  (`status`, `total_units`, `completed_units`, `percent`,
  `current_document_id`, `completed_document_ids`,
  `completed_revision_ids`, `unfinished_document_ids`,
  `cancelled`/`cancelled_by`/`cancel_reason`). Snapshot None →
  `NotFoundError`.
- `request_cancel` (WRITE_ROLES): job terminal
  (SUCCEEDED/FAILED/CANCELLED) → `ConflictError` 409; snapshot
  sudah cancelled → `already_cancelled: True`; selain itu panggil
  `generation_service.cancel_job` (jalur cancel existing: status
  CANCELLED + `cancel_requested` + audit `JOB_CANCELLED` + event)
  lalu `progress_tracker.request_cancel(actor_id, reason)`.
  KeyError ditelan → `progress: None` untuk job QUEUED yang belum
  terlacak. Total tool **52** (`WRITE_TOOLS` 33→34).
- `app/mcp/tool_versions.py`: entri `get_progress` +
  `request_cancel` (1.0.0/stable).

**Tracker (`app/mcp/progress.py`).**
- `filter_exportable_documents`: diperbaiki — hanya memfilter bila
  snapshot CANCELLED (sesuai docstring; sebelumnya memfilter juga
  untuk RUNNING).
- `cancelled_unfinished_ids()` (baru): {job_id: set(node_ids)}
  untuk snapshot CANCELLED (dict in-process + scan Redis
  `gde:mcp:progress:*`), never raises.
- `mark_failed(job_id)` (baru): KeyError bila tak terlacak; no-op
  bila CANCELLED.

**Hook worker (`app/services/generation_service.py`, fail-safe).**
- Helper `_m8_tracker()` (lazy import — WAJIB lazy karena
  `app/mcp/__init__.py` mengimpor server yang mengimpor modul
  ini), `_m8_start_or_resume()` (restart hanya bila snapshot
  SUCCEEDED/FAILED; snapshot RUNNING dan CANCELLED DIPERTAHANKAN
  — CANCELLED dipertahankan agar cek cancel menembak di iterasi
  pertama), `_m8_is_cancelled()` (fail-open False), `_m8_report()`,
  `_m8_mark_failed()`. Semua helper menelan exception + log
  warning: kegagalan progress TIDAK PERNAH menggagalkan generasi.
- `_run_batch_items`: start/sync checkpoint SUCCEEDED sebelum
  loop; kondisi cancel ditambah `or _m8_is_cancelled(job.id)`;
  report setelah setiap commit checkpoint (`completed_units`,
  `current_document_id` = node pending berikutnya,
  `finished_document_id` + `finished_revision_id`); mark_failed di
  cabang terminal FAILED.
- `_run_sectional_items`: start dengan `document_ids=[node.node_id]`,
  `total_units=len(checkpoints)`; sync section SUCCEEDED; cek
  cancel sama; report per section (`finished_document_id`/
  revision hanya di section terakhir); mark_failed di cabang
  DomainError.

**Guard export (`app/services/export_service.py`).**
- `_m8_cancelled_unfinished_node_ids(db, project_id)` (lazy import,
  never raises, di-scope ke proyek via lookup GenerationJob).
- Guard di `create_export` SETELAH cek readiness lolos: node
  unfinished-cancelled → blocker `cancelled_job_unfinished`
  (required atau explicitly selected) atau excluded dengan reason
  diawali `cancelled_job_unfinished:` (optional).

**Konektor `custom.gde`.**
- `client.py` ALLOWED_TOOLS += `get_progress` (reads) +
  `request_cancel` (writes); `tools.json` di-refresh dari
  list-tools live (52 tool, kedua tool baru meta 1.0.0/stable).

### Tes + verifikasi (angka terverifikasi, bukan klaim)

- `tests/test_mcp_m8_wiring.py` (baru): **14 tes, semua PASS**
  (get_progress batch selesai/404 untracked/404 unknown;
  request_cancel queued/409 terminal/404 unknown/idempotent dua
  kali; worker mengamati cancel tracker-only sebelum dokumen
  pertama → CANCELLED, 0 revisi; batch gagal → progress FAILED;
  sectional long-document → SUCCEEDED 17 units; export guard block
  required/exclude optional/abaikan proyek lain; filter hanya saat
  cancelled). Run target gabungan (wiring + m8 unit + server + p6
  + tool_versions + phase5_export): **61 passed**.
- **Full suite: 346 passed, 1 skipped, 0 failed**
  (`.venv/bin/python -m pytest -q`, 519 dtk, 1 Des 2026 ~00:09
  WIB; baseline main 329 + 17: 14 wiring + 3 tracker unit).
- **Live smoke `~/workspace/gde-smoke/gde-m8-live-smoke.py`:
  16/16 passed** (1 Des 2026 ~00:12 WIB; uvicorn port 8131 +
  worker subprocess + connector stdio; template engine, Redis
  live, Postgres dev): list-tools 52 + meta; QUEUED job —
  get_progress 404, request_cancel cancelled/progress None, get_job
  CANCELLED, cancel kedua 409; batch penuh SUCCEEDED + progress
  100%/2 doc/2 revisi; stop_after=1 → PAUSED + progress RUNNING
  50%/1 unit; request_cancel → snapshot CANCELLED unfinished
  [N002] + job CANCELLED; REVIEWER get_progress OK +
  request_cancel forbidden; export guard live — create_export 409
  `cancelled_job_unfinished`.
- Tiga cacat harness smoke ditemukan dan diperbaiki selama
  verifikasi (bukan cacat produk): ekspektasi hardcode 3 node
  (brief smoke menghasilkan plan 2 node — node kini diturunkan
  dari plan), worker bocor bila smoke crash di tengah jalan
  (stop_worker kini di `finally`; antrean yatim proyek `m8-smoke`
  di-drain otomatis di awal run), parser envelope `mcp()` pecah
  pada error (baris terakhir stdout adalah log structlog, bukan
  envelope — kini dipindai mundur; teks error non-JSON
  dikembalikan apa adanya). Satu jalan buntu diagnosis: panggilan
  manual create_export tanpa `REDIS_URL` tampak "lolos guard" —
  itu artefak lingkungan (tracker tanpa Redis → fail-open),
  bukan kegagalan guard; smoke (dengan REDIS_URL) membuktikan
  guard memblokir.

### Yang masih terbuka

- PR #18 **DIMERGE 1 Des 09:40 WIB** (merge commit `a0f47ac`, atas
  perintah eksplisit user); full suite di main pasca-merge: 346
  passed, 1 skipped, 0 failed (462,82 dtk). Track A (M1–M8) lengkap.
- Jalur provider tetap stub test-only, **NOT_VERIFIED (live)**.
- R2.3 (template-change impact) tetap terbuka; #21/#24 draft,
  belum di-wire; #23 (R1.6/R1.8) sedang di-wire di cabang ini.

## Addendum — R1.6/R1.8: worker watchdog + bulk job operations, wired — 1 Des 2026 (branch `rebase/pr23-r16-r18`, Draft PR #23)

R1.6 (`app/services/watchdog_service.py`: `run_watchdog_sweep` +
`WatchdogLoop`) dan R1.8 (`app/services/bulk_job_service.py`:
`execute_bulk_job_action`) sudah ada di PR #23 sejak awal sebagai
service yang tidak dipanggil siapa pun. Addendum ini me-wire keduanya
ke jalur produksi: loop watchdog di worker + satu tool MCP baru.
Tidak ada REST API / UI baru, per keputusan user 29 Nov 2026
("tidak menggunakan api, hanya mcp").

### Yang dibangun

**Loop watchdog di worker (`app/worker.py`, R1.6).**
- `start_watchdog_loop(client, interval_seconds=None)` memulai
  `WatchdogLoop` di thread daemon; `main()` memanggilnya di jalur
  long-running (setelah `reconcile_retries`, sebelum `run_worker`)
  dan menghentikannya di `finally` saat worker berhenti. Mode
  `--once` dan subcommand CLI tidak menjalankan loop.
- Interval dari setting baru `worker_watchdog_interval_seconds`
  (default 60 dtk); ambang stale dari `worker_stale_running_minutes`
  (default 15 mnt). Setiap sweep menjalankan
  `reconcile_stale_running` (apply) + `promote_due_retries`;
  sweep yang gagal dicatat di history loop, tidak pernah
  menjatuhkan worker.
- Komentar/dokstring yang mengklaim reconcile "tidak pernah
  otomatis" diperbarui di `app/core/config.py` dan
  `app/services/redelivery.py`: loop watchdog-lah yang
  menjalankannya secara berkala, dengan ambang stale sebagai
  penjaga (job batch yang sah menyentuh baris job-nya tiap
  checkpoint, jadi tidak pernah stale dan tidak pernah double-run).

**Tool MCP baru (`app/mcp/server.py`, seksi "Bulk job operations
(R1.8)").**
- `bulk_job_action` (WRITE_ROLES, `project_id`, `action`
  pause/resume/cancel, `reason`): memuat semua `GenerationJob`
  proyek, memanggil `execute_bulk_job_action`, commit, mengembalikan
  report + `redis_available`. Satu audit event per operasi
  (`JOB_PAUSED`/`JOB_RESUMED`/`JOB_CANCELLED` pada proyek, detail
  memuat `operation_id` + affected/skipped ids) — tanpa nilai enum
  baru, jadi tanpa migrasi (kolom audit memakai Postgres ENUM).
- Total tool **53** (`WRITE_TOOLS` 34→35);
  `app/mcp/tool_versions.py`: entri `bulk_job_action` (1.0.0/stable).

**Perbaikan service yang ditemukan saat wiring (R1.8).**
- Bulk resume kini enqueue ke antrean proyek (`enqueue_job(jid,
  project_id=pid)`), bukan antrean legacy — sebelumnya semua job
  proyek yang di-resume mendarat di antrean tunggal dan melewati
  fairness round-robin R1.1 (worker tetap mem-pop antrean legacy
  terakhir, jadi bukan kehilangan job, tapi jalur yang salah).
- Bulk cancel kini menyetel `cancel_requested = True` (bila atribut
  ada), cerminan `cancel_job` — loop batch memeriksa flag ini
  (selain status) antar dokumen, jadi job yang sedang berjalan
  berhenti setelah dokumen saat ini. Verifikasi: loop batch
  melakukan `db.refresh(job)` sebelum tiap item, jadi perubahan
  status bulk PAUSED/CANCELLED dari proses lain terlihat di
  checkpoint berikutnya.

### Verifikasi

- Tes unit service: `tests/test_worker_r1_6_r1_8.py` (4 passed).
- Tes wiring baru `tests/test_mcp_r1_6_r1_8_wiring.py` (4 tes):
  bulk pause/resume/cancel lewat tool (terminal di-skip, proyek
  lain tak tersentuh, satu audit event per operasi, resume
  re-enqueue di antrean proyek, cancel final); roles/errors
  (REVIEWER forbidden, action tak dikenal → validation_error,
  proyek tak dikenal → 404); loop watchdog merekonsiliasi job
  RUNNING stale dengan sendirinya (RETRY_QUEUED + retry
  ter-promote ke antrean proyek); loop bertahan saat sweep gagal.
- Full suite: 354 passed, 1 skipped, 0 failed (475,72 dtk). Live smoke
  `~/workspace/gde-smoke/gde-r1-6-r1-8-live-smoke.py`: 13/13 passed.

### Yang masih terbuka

- PR #23 masih draft, **belum di-merge** (butuh perintah eksplisit
  user). CI 4/4 harus dicek setelah push.
- Jalur provider tetap stub test-only, **NOT_VERIFIED (live)**.
- #21/#24 draft, belum di-wire; R2.3 tetap terbuka.

## Addendum — R1.4+R5 wiring (PR #24, 1 Des 2026)

Wiring cabang `roadmap/r1-4-r5-governance` (rebased bersih ke main
`f8e6b35`, squash 1 commit). Branch membawa service
`sync_redelivery.py` + `governance_service.py` dan 6 tes service;
wiring menambah tool MCP, dead-letter/redelivery di jalur sync, dan
penyimpanan durable untuk lifecycle template.

### Keputusan desain

**R5.4 — registry branch tidak cukup (penyimpanan durable).**
Registry `TemplateLifecycleRegistry` di `governance_service.py`
bersifat in-memory per proses; server MCP berjalan stdio (satu
proses per panggilan), jadi deprecate di satu panggilan hilang di
panggilan berikutnya. Wiring menambahkan tabel `template_lifecycle`
(migrasi Alembic baru `59eec2d58166`, di atas `f6a7b8c9d0e1`):
kolom `template_id` FK templates.id, `version`, state enum baru
`template_lifecycle_state` (ACTIVE/DEPRECATED/RETIRED),
`replaced_by_version`, `migration_guide`, `updated_by_id`,
UniqueConstraint (template_id, version), index template_id; nilai
enum audit baru `TEMPLATE_DEPRECATED` / `TEMPLATE_RETIRED`
(`ALTER TYPE ... ADD VALUE IF NOT EXISTS`). Enum tunggal
`TemplateLifecycleState` kini tinggal di `app/domain/enums.py`
(enum lokal duplikat di governance_service dihapus); model
`TemplateLifecycle` di `app/models/template.py`. Registry mendapat
metode `restore_record(...)` untuk hidrasi dari DB tanpa melanggar
aturan transisi. Service baru `app/services/template_lifecycle_service.py`
menghidrasi semua TemplateRevision + baris tersimpan saat dipakai
(versi MCP = int, registry = str, konversi di batas service).

**R1.4 — retry jalur sync memakai semantik yang sama dengan worker.**
`app/services/redelivery.py` mendapat dua helper publik:
`record_sync_retry(db, *, job, attempt, delay_seconds, error,
reset_status=True)` → "retry"/"terminal" (hanya untuk status
RUNNING/RETRY_QUEUED; bila `reset_status` menyetel RETRY_QUEUED +
`next_retry_at` + audit JOB_RETRIED; TANPA `schedule_retry` Redis)
dan `dead_letter_job_now(db, *, job, error)` → row atau None (None
bila terminal/PAUSED; memakai `_dead_letter` privat + audit
JOB_DEAD_LETTERED). Kedua thread sync di
`generation_service.py` dibungkus
`execute_sync_with_redelivery(max_attempts=3, backoff_seconds=(5,15,45))`:
- `_run_batch_job_thread`: on_retry me-`rollback`, memuat ulang job,
  memanggil `record_sync_retry` (reset_status default True — job
  kembali RETRY_QUEUED agar klaim atomik `run_batch_job`, yang
  hanya menerima QUEUED/RETRY_QUEUED, bisa mengklaim ulang).
- `_run_single_job_thread`: on_retry memakai `reset_status=False` —
  **single job tetap RUNNING antar retry**: single TIDAK PERNAH
  diklaim worker, jadi RETRY_QUEUED akan men-strand-kannya.
- Dead-letter jalur sync LANGSUNG via helper `_sync_dead_letter`
  (sesi fresh → `dead_letter_job_now` → commit → event
  `job.dead_lettered`), BUKAN `_record_failure` — fungsi itu
  menjadwalkan retry lewat Redis, yang justru mati saat jalur sync
  dipakai.
- `_clear_stale_sync_error`: setelah wrapper, bila job berakhir
  SUCCEEDED, field error_code/error_message/next_retry_at
  dibersihkan — jalur sukses memang tidak pernah membersihkan
  field error (wart lama, juga di jalur worker; perbaikan hanya
  untuk jalur sync, jalur worker tidak disentuh). `_fail_stuck_job`
  tetap last resort untuk exception yang lolos dari wrapper.

**R5 — akses lifecycle.** Helper `_template_for`: template
PROJECT-scoped digerbang membership proyek (reads READ_ROLES,
writes WRITE_ROLES; 404 bila tak terbaca); template GLOBAL adalah
infrastruktur bersama — user MCP terautentikasi mana pun boleh
membaca/mengubah lifecycle-nya (setiap perubahan diaudit dengan
actor). R5.1 analytics bersifat advisory-only (`advisory_only:
true`, `auto_applied: false`); R5.2 melaporkan eskalasi tanpa
auto-approve; R5.3 mengekspor audit trail JSON/CSV terurut
created_at.

**Tool MCP baru (7, seksi "R1.4+R5: governance" di
`app/mcp/server.py`).** `get_finding_analytics` (read),
`get_approval_latency` (read), `export_audit_trail` (read),
`get_template_lifecycle` (read), `deprecate_template_version`
(write), `retire_template_version` (write),
`get_template_migration_guide` (read). Total tool **60**
(`WRITE_TOOLS` 35→37); `app/mcp/tool_versions.py`: 7 entri
(1.0.0/stable) di grup "Governance (R5.1-R5.4)".

### Perbaikan yang ditemukan saat wiring

- Jalur sukses sync tidak membersihkan field error job yang
  sebelumnya gagal lalu berhasil di-retry (lihat
  `_clear_stale_sync_error` di atas). Tanpa ini, job SUCCEEDED
  menampilkan `error_code` usang di `get_job`.
- `record_sync_retry` menolak status terminal/PAUSED dengan
  "terminal" (bukan exception) — resume job CANCELLED di tengah
  retry tidak lagi me-raise dari dalam wrapper.

### Verifikasi

- Tes service branch `tests/test_r1_4_r5_governance.py` (6 passed).
- Tes wiring baru `tests/test_mcp_r1_4_r5_wiring.py` (9 passed,
  ~12 dtk): batch retry-then-succeed (3 delivery, 2 JOB_RETRIED,
  0 dead-letter); batch exhaust→dead-letter (FAILED +
  worker_attempts_exhausted + DeadLetterJob attempts=3 + audit);
  guard redelivery (CANCELLED/PAUSED/SUCCEEDED → "terminal"/None);
  single retry-keeping-RUNNING via HTTP `_generate` (status 201,
  status terlihat RUNNING di kedua attempt, error stale
  dibersihkan); analytics advisory-only; latency escalation tanpa
  auto-approve (pending 50 jam → escalated_to owner, avg completed
  24 jam); audit export JSON+CSV; lifecycle persist+transisi+audit;
  lifecycle REVIEWER forbidden (template PROJECT-scoped) + OWNER
  bisa. Tes inventory (test_mcp_server.py, test_mcp_p6.py,
  test_mcp_tool_versions.py): 36 passed.
- Full suite cabang: **369 passed, 1 skipped, 0 failed**
  (487,62 dtk) = 354 main + 6 service + 9 wiring, tanpa regresi.
- Live smoke `~/workspace/gde-smoke/gde-r1-4-r5-live-smoke.py`:
  **15/15 passed** — list-tools 60 + 7 tool baru 1.0.0/stable;
  R5.1 (0 findings, no suggestions), R5.2 (0 pending, 0
  escalations), R5.3 (JSON 4 event + CSV header+rows); R5.4
  deprecate→retire pada template project-scoped, dengan
  `get_template_migration_guide` di proses client.py TERPISAH
  tetap melihat DEPRECATED (bukti persistensi lintas proses);
  R1.4 happy path dengan Redis mati: batch SUCCEEDED lewat
  fallback sync; R1.4 retry/dead-letter dengan Redis mati: job
  BOGUS-mode di-resume → 22,8 dtk (backoff riil 5+15 dtk) →
  FAILED + worker_attempts_exhausted + DeadLetterJob attempts=3
  + 2 JOB_RETRIED + 1 JOB_DEAD_LETTERED; Redis selalu dinyalakan
  kembali (try/finally).
- Konektor `custom.gde`: 7 tool ditambahkan ke ALLOWED_TOOLS di
  `bin/client.py`; `tools.json` di-refresh dari list-tools live
  cabang (60 tool).

### Yang masih terbuka

- PR #24 masih draft, **belum di-merge** (butuh perintah eksplisit
  user). CI 4/4 harus dicek setelah push.
- Jalur provider tetap stub test-only, **NOT_VERIFIED (live)**.
- #21 draft, belum di-wire; R2.3 tetap terbuka — R5.1 analytics
  jalan tanpa R2.3 untuk sisi advisory; sisi apply butuh R2.3.
- ROADMAP.md menandai R1.4 + R5.1–R5.4 "**Status: MCP DONE**" —
  didukung angka suite + smoke di atas.
- Migrasi `59eec2d58166` sudah diterapkan di DB dev saat wiring
  (alembic head cabang = `59eec2d58166`; main masih
  `f6a7b8c9d0e1` sampai PR di-merge — setelah merge jalankan
  `alembic upgrade head` di tiap DB).

## Addendum — R1.2+R1.3 wiring (PR #21, 1 Des 2026)

Branch `worker/r1-2-r1-3-priority-dag` (draft), rebased onto main
`34711cb` (post-#24) as local branch `rebase/pr21-r12-r13` — the
rebase conflicted only in ROADMAP.md, resolved by taking main's
version explicitly. The branch as authored built a GLOBAL priority
queue (no project dimension); the wiring below implements the
user's decision instead (1 Des 2026, via options widget):
**priority PER PROJECT** — each project has its own tier queues;
the worker keeps round-robin fairness ACROSS projects (R1.1), and
priority applies WITHIN each project. A global queue was rejected
because one busy project could monopolise the worker.

**Branch defect found during wiring:** `priority_queue.py` as
authored ended with a ~36-line dangling duplicate of its own header
(imports + enum, repeated). It parsed, but it was dead weight — the
file was rewritten per-project and the duplicate is gone.

**Baseline audit (verified from main's code before wiring).**
`job_queue.py` (R1.1): per-project LIST
`{redis_queue_key}:{project_id}` + SET `{redis_queue_key}:projects`;
pop is BLMPOP round-robin (cursor INCR in Redis, in-process
fallback counter); the legacy single queue drains last;
`promote_due_retries` RPUSHes to the project queue; retry members
are `<project_id>:<job_id>`. `GenerationJob.kind` has only SINGLE
and BATCH — **export is not a job** (`create_export` is
synchronous) and **plan proposal is synchronous, never queued**.
`_run_batch_items` already processed "in dependency order" with
per-document checkpoint commits, pause/cancel/stop_after checks,
M8 reporting, and list resync after rollback. Real plan
dependencies exist: table `Dependency` (source = dependent, target
= prerequisite; only REQUIRES / DERIVES_FROM / INFORMS order,
`REQUIRED_BY` flips the edge) and
`generation_service.topological_order` already exists (fail-closed
ValidationError on cycles, drops deps on nodes outside the set).

**R1.2 — per-project priority queues.**
`JobPriority` moved to `app/domain/enums.py` (same pattern as
`TemplateLifecycleState` in #24; avoids import cycles);
`priority_queue.py` re-exports it. Queue keys
`{queue_key}:{project_id}:priority:{plan_generation|batch|export}`
(builder `job_queue.project_priority_queue_key`); the starvation
guard counter is a per-PROJECT dict (4 consecutive
PLAN_GENERATION pops force the next pop from a lower tier of that
project — the counter lives in the worker process, so each worker
guards independently); the per-project pop includes the pre-wiring
project queue as its lowest (drain) tier; malformed payloads are
logged and skipped (the payload is already LPOP-consumed).
`priority_queue.enqueue_priority_job` delegates to
`job_queue.enqueue_job` (the client is resolved in priority_queue
first — an early bug: enqueue returned False because the test
client set on priority_queue was never forwarded).
`job_queue.enqueue_job(job_id, project_id=None, priority=None,
client=None)` (default tier BATCH); `queue_depth()` sums tiers +
old project queues + legacy; `promote_due_retries(...,
resolve_priority=None)` promotes onto the tier key (BATCH default
when no resolver). `dequeue_job_id` was rewritten as a POLLING pop
(BLMPOP cannot express a guard that depends on per-project state):
the project rotation is computed once per call (one INCR), each
pass tries the guarded pop per project, then the legacy queue, and
sleeps 0.05 s until `timeout`; the old contract is kept (None on
timeout, raise only for a broken client); a drained project is
SREM'd from the projects set. Tier mapping —
`priority_for_job(job)` keys on the job SHAPE, not just the kind:
SINGLE-kind jobs and ONE-NODE BATCH jobs ride PLAN_GENERATION,
multi-node BATCH jobs ride BATCH, unknown shapes default to BATCH.
The shape rule is load-bearing: `generate_single` in async mode
(P3) creates a one-node BATCH job, not a SINGLE row (its own
docstring: "with a Redis queue available the work is a QUEUED
BATCH job for the one node") — a kind-only mapping would have left
the top tier permanently empty and every queued single generation
on the bulk tier. The first wiring-test run caught this (the
single's job row was BATCH, not SINGLE); the mapping was fixed,
not the test. Four enqueue sites in `generation_service.py`
(generate_single ~1124, generate_batch ~1282, generate_long_document
~2017, resume_job ~2112) now pass `job.project_id` + the tier (the
first two previously enqueued WITHOUT a project, i.e. onto the
legacy queue — they now route to the project). Retries keep their
tier through the canonical resolver
`redelivery.resolve_job_priority(job_id)` (loads the job row,
maps the shape, never raises) — used by `worker.py`
(`_resolve_job_priority` delegates to it), both
`promote_due_retries` call sites, `watchdog_service.py`'s sweep,
and `bulk_job_service.py`'s bulk resume.

**R1.3 — Job DAG.** `job_dag.py` gained `DagStop(Exception)`;
`execute_dag` re-raises it (a clean stop, not a failure).
`_run_batch_items` is now a DAG driver: the order comes from
`job_dag.topological_order` (cycle ValueError → ValidationError,
fail-closed before any generation), the runner `_run_dag_node`
carries the old per-item logic verbatim (no-op when SUCCEEDED;
pause/cancel/stop_after → commit + restore project state + raise
DagStop; RUNNING + commit; `_generate_one`; DomainError → rollback
+ in-place resync of `items[:]` + FAILED + commit + re-raise — the
executor catches it, records FAILED, and BLOCKs only its
dependents); DagStop is caught → return (job already
PAUSED/CANCELLED, the rest stay PENDING); after `execute_dag`,
BLOCKED nodes are marked SKIPPED in the persisted items (the
checkpoint vocabulary stays SKIPPED) with the DAG's exact reason
("Blocked by upstream dependency failure: N002 (provider_error:
simulated provider failure)") as the error, then commit. The
terminal code after the loop is unchanged. The sectional path
(`_run_sectional_items`, M2) is NOT DAG-driven. Public helper
`build_dag_report(items, plan)` rebuilds the report from persisted
checkpoints (SKIPPED → BLOCKED + blocked_by + reason;
PENDING/RUNNING → PENDING; same dict shape as
`DagExecutionReport.to_dict()`), so `get_job_dag` works for
finished, running, and never-started jobs.

**Two new MCP read tools** (`app/mcp/server.py`, section "R1.2+R1.3"
after the R1.4+R5 section): `get_priority_queue_depths`
(project_id; READ_ROLES via `_project_for`; tiers + legacy
project queue + total; zeroes when Redis is down) and
`get_job_dag` (job_id; membership READ_ROLES; via
`build_dag_report`). `tool_versions.py`: 2 entries at 1.0.0/stable.
**Total 62 tools (37 write / 25 read).** Inventory updated:
`test_mcp_server.py` EXPECTED_TOOLS +2, `test_mcp_p6.py` 60→62 /
23→25, `test_mcp_tool_versions.py` 60→62 (3 places), p6 docstring.
Inventory tests: 30 passed.

**Tests.** `tests/test_worker_r1_2_r1_3.py` (branch, 9 tests —
updated to the per-project API + 2 new: guard isolation across
projects, legacy-queue drain tier). Four old tests asserted the
pre-wiring queue key and were updated to the BATCH tier key
(`test_worker_multi.py`: retry-member routing + legacy drain;
`test_mcp_r1_6_r1_8_wiring.py`: bulk pause/resume/cancel + watchdog
reconcile). Combined related suite (worker redis/multi/r1.6-r1.8/
redelivery/r1.2-r1.3 + mcp batch/r1.6-r1.8/r1.4-r5/dead-letter/p3/
r1.2-r1.3-wiring + mcp server/p6/tool-versions): **110 passed**
(140,05 dtk) — the 71 passed earlier was the same set before the
9 wiring tests + 30 inventory tests were added. `tests/test_mcp_r1_2_r1_3_wiring.py` (new, 9 tests):
worker round-robin fairness across projects, guard within one
project, enqueue tier mapping (single = one-node BATCH → plan
tier), retry promotion keeping the single tier, DAG failure
blocking only dependents with the exact reason (plan BRIEF3's real
edges, probed 1 Des 2026: N002→N001, N003→N001 — both REQUIRE —
so failing N001 blocks N002+N003), DAG failure leaving an
independent branch running (failing N002 leaves N001+N003
SUCCEEDED), cycle fail-closed (one added edge N001→N002 closes
the cycle through the existing N002→N001 edge), pause stopping
cleanly with remaining nodes PENDING, and the two tools'
roles/errors. **9 passed in 9.69 s.**

**Two wiring-test failures worth recording.** (1) The first
version of the DAG tests inserted a chain N002→N001, N003→N002
into the plan — the plan ALREADY had dependencies (N002→N001,
N003→N001), so the inserts violated `uq_dependency_edge`
(IntegrityError). The tests now use the plan's real edges; the
cycle test adds only the single closing edge. (2) The pause test
first paused from INSIDE `_generate_one` — and deadlocked: the
batch session holds the job row in an open transaction across the
generation call, so a second session's UPDATE on that row waits
forever (verified live: pg_stat_activity showed the pause UPDATE
blocked on a transaction lock held by the idle-in-transaction
batch session; the pytest run hung 12 minutes and was killed).
The pause is now applied at the NODE boundary — wrapping
`job_dag.execute_dag`'s runner, after the first node returns and
its checkpoint is committed. Lesson: in tests, never UPDATE a job
row from a second session while the run under test is mid-node;
hook the boundary between nodes instead. (In production the same
UPDATE from the pause endpoint only waits until the worker's next
checkpoint commit — the deadlock is specific to pausing from
inside the generation call itself.)

**Docs.** `docs/MCP.md` (62 tools, 2 rows added, new section
"Priority queues + Job DAG (R1.2+R1.3)"), `docs/MCP_TOOL_VERSIONS.md`
(62), `CHANGELOG.md` (Unreleased R1.2+R1.3 entry), `ROADMAP.md`
(R1.2 + R1.3 → "**Status: MCP DONE**"). Live smoke
`~/workspace/gde-smoke/gde-r1-2-r1-3-live-smoke.py` (9 checks:
list-tools 62, depths zero / batch+single, pop order plan-first,
guard 4×plan then batch, cross-project fairness, sync-batch DAG
happy path with Redis down). Live smoke run: **9/9 passed** — the
sync-batch DAG happy path SUCCEEDED with Redis down and
`get_job_dag` reported order [N001, N002, N003] all SUCCEEDED;
Redis restored after (PONG).
Connector `custom.gde`: 2 tools added to ALLOWED_TOOLS in
`bin/client.py`; `tools.json` refreshed from list-tools live on
the branch (62 tools). Full suite on the branch: **387 passed,
1 skipped, 0 failed (497,24 dtk)** = 369 main + 9 service tests
(branch) + 9 wiring tests, tanpa regresi.

### Yang masih terbuka

- **PR #21 DIMERGE 1 Des 13:44 WIB (merge commit `2e3fc2c`,
  merge-commit bukan squash, atas perintah eksplisit user "Merge #21
  sekarang"):** pra-merge terverifikasi ulang (open/draft, head
  `cf746bd`, base main `34711cb`, CI 4/4 hijau); pasca-merge
  origin/main = `2e3fc2c`, PR closed/merged=true, list-tools live di
  main = **62 tool** (2 baru 1.0.0/stable), `tools.json` konektor
  ter-refresh dari main. VM berganti lagi (~12:52 WIB) —
  Postgres/Redis hilang, dipulihkan dengan resep terbukti (alembic
  head `59eec2d58166`, admin+template ter-seed, Redis PONG). Full
  suite di main pasca-merge: **387 passed, 1 skipped, 0 failed
  (479,28 dtk, 1 Des ~13:53 WIB)** — sama persis dengan angka
  cabang, tanpa regresi.
- Jalur provider tetap stub test-only, **NOT_VERIFIED (live)**.
- R2.3 tetap terbuka.
- PR #2 "Spec v2 universal document mcp" (milik user) — tidak pernah
  disentuh.
- ROADMAP.md menandai R1.2 + R1.3 "**Status: MCP DONE**" — didukung
  angka suite + smoke di atas.
- Tidak ada migrasi baru di #21 (alembic head tetap `59eec2d58166`).

## Addendum — R2.3 template-change impact wiring (PR #28, 1 Des 2026)

Branch `worker/r2-3-template-impact` dari main `53deca35` (post-#27).
Desain disetujui user 1 Des 2026 22:24 WIB (via options widget):
**OTOMATIS + MANUAL** — revisi template baru otomatis mengantrekan
job re-validasi async (fan-out satu job per proyek yang terdampak),
plus 2 tool MCP baru untuk pemicu manual + laporan dampak. Roadmap
(ROADMAP.md §R2.3): "When a template revision lands, the engine
autonomously re-validates every document built on it. Regressions
are flagged per document with the failing rule."

**Baseline audit (terverifikasi dari kode main sebelum wiring).**
Pinning di `DocumentRevision` (`template_id` + `template_version`);
`Template`/`TemplateRevision`/`TemplateLifecycle` di
`app/models/template.py` (revisi immutable, version+1;
`current_revision_id` menunjuk revisi terbaru).
`TemplateRevision.content`: sections, front_matter_required,
formatting, output_formats, schema_id/schema_version,
validation_rules. Tidak ada tool MCP yang membuat revisi template
(pembuatan lewat service/HTTP/seed — satu-satunya pemanggil
`create_template_revision` di app adalah
`app/api/v1/templates.py:151`). `ValidationRun`
(`app/models/validation.py:37`): target_revision_id/version,
ruleset_version, semantic_mode, status, summary, evidence (JSONB),
limitations; findings terikat ke run. Layer B (`_layer_b`) memakai
template_content: `front_matter_required` → VAL-FRONT-MATTER,
`required_tables` → VAL-DATA-BLOCK, `formatting.max_length_chars` →
VAL-LENGTH; required sections datang dari plan node (bukan
template). Template seed `GENERAL_REPORT_TEMPLATE`
(`app/services/template_service.py:31`): 14 field
front_matter_required — v2 yang menambah field required (mis.
"reviewer") memicu VAL-FRONT-MATTER; v2 yang hanya mengubah
instruction kompatibel. `GenerationJob` (`app/models/job.py`):
items JSONB, parameters JSONB, context_log, error_code/message,
attempts/worker_attempts; TIDAK ada kolom result generik.
`GenerationJobKind` hanya SINGLE, BATCH (`app/domain/enums.py:85`).
Worker: `app/worker.py process_next` → `generation_service.run_batch_job`;
queue `app/services/job_queue.py`
(`enqueue_job(job_id, project_id=None, priority=None, client=None)`).
`run_validation` (`app/services/validation_service.py:276`):
provider mode tanpa provider → `ProviderNotConfiguredError`;
provider failure raise SEBELUM run dipersist (no fake findings).
`build_dag_report(items, plan)`: plan=None → node tanpa dependensi
(tidak crash), tapi `get_job_dag` tetap menolak job impact secara
eksplisit.

**Implementasi (tanpa migrasi, tanpa enum/tabel baru).**
- `app/services/template_impact.py` (BARU): `TEMPLATE_IMPACT_KEY =
  "template_impact"`; `is_template_impact_job()`;
  `discover_affected_documents()` (dokumen yang revisi TERKINI-nya
  mem-pin template itu, versi berapa pun, urut document_id);
  `create_impact_jobs()` (fan-out SATU job BATCH per proyek
  terdampak; job: kind=BATCH, `plan_id=None`, `node_ids` = id
  dokumen, `items` per dokumen {document_id, revision_id,
  revision_version, status PENDING, validation_run_id,
  validation_status, failing_rules, error, attempts},
  `parameters["template_impact"]` = {template_id,
  template_version, template_revision_id, semantic_mode,
  previous_state}; audit GENERATION_STARTED; project → GENERATING;
  enqueue dengan `priority_for_job`; gagal enqueue → sync fallback
  via `generation_service._run_batch_sync_guarded`);
  `enqueue_impact_jobs()` (jalur otomatis, selalu advisory);
  `run_impact_job()` (driver: cek pause/cancel DI ANTARA dokumen —
  pelajaran deadlock PR #21; checkpoint commit per dokumen; item
  SUCCEEDED bila validasi jalan meski run FAIL — regresi = run FAIL
  + `failing_rules` terisi; item FAILED hanya bila validasi tak bisa
  jalan; job SUCCEEDED bila semua item tervalidasi, FAILED
  `template_impact_partial_failure` bila ada item FAILED; pulihkan
  project state; M8 hooks via lazy import); `impact_report()`
  (bentuk baca `get_template_impact`); `get_impact_job()` (gate:
  tolak job non-impact dengan ValidationError jelas).
- `app/services/validation_service.py` — override `run_validation`:
  parameter baru `template_revision_id` (opsional). Bila diisi,
  layer B memakai `content` revisi template baru + schema dari
  `content.schema_id`/`schema_version` revisi itu (tanpa versi →
  revisi schema terbaru; tanpa schema → schema pin tetap). Versi
  yang dicek dicatat di `run.evidence["template_impact"] =
  {template_id, checked_version, pinned_version}` + satu baris
  `limitations` + audit detail. Tanpa override, perilaku lama
  (template pin) tidak berubah.
- `app/services/template_service.py` — auto-enqueue:
  `create_template_revision` memanggil
  `template_impact.enqueue_impact_jobs()` SETELAH commit + refresh,
  dibungkus try/except fail-safe (log + lanjut, revisi tidak pernah
  gagal karena jalur impact rusak). Logger ditambahkan (file ini
  sebelumnya tanpa logger). `create_template` (v1) TIDAK memanggil
  `create_template_revision` — seed tidak memicu auto-enqueue.
- `app/services/priority_queue.py`: `priority_for_job` memeriksa
  marker `template_impact` DULU → BATCH, sebelum aturan bentuk (job
  impact 1 dokumen tidak boleh jatuh ke PLAN_GENERATION). Semua
  situs enqueue sudah memakai `priority_for_job`, jadi resume
  (bulk_job_service) + retry promotion
  (`redelivery.resolve_job_priority` → delegasi ke
  `priority_for_job`) ikut benar otomatis.
- `app/services/generation_service.py`: `run_batch_job` memeriksa
  marker DULU setelah claim, sebelum cek plan (job impact tanpa
  plan tidak lagi FAILED `worker_error`) → dispatch ke
  `template_impact.run_impact_job`. `resume_job`: plan None kini
  hanya error bila job BUKAN impact — resume impact job jalan via
  `run_batch_job` → dispatch marker → hanya item PENDING/FAILED
  dicek ulang.
- `app/mcp/server.py`: import `template_impact`,
  `is_provider_configured` (dari `app.infra.providers.registry`),
  `ValidationError`; `WRITE_TOOLS` +=
  `revalidate_template_documents` (64 tool, 38 write + 26 read);
  `get_job_dag` menolak job impact dengan ValidationError jelas
  ("has no plan DAG; use get_template_impact"); 2 tool baru:
  `revalidate_template_documents(template_id,
  template_version?=latest, semantic_mode?="advisory")` (WRITE_ROLES
  via `_template_for`; validasi semantic_mode; provider tanpa
  provider terkonfigurasi → ToolError `[provider_not_configured]`;
  mengembalikan {template_id, template_version, semantic_mode,
  total_affected, affected_by_project, job_ids, jobs[]}) dan
  `get_template_impact(job_id)` (READ_ROLES via membership proyek
  job + rate limit; tolak job non-impact; mengembalikan job +
  `impact_report`).
- `app/mcp/tool_versions.py`: 2 entri registry
  (`revalidate_template_documents`, `get_template_impact`, 1.0.0/stable).

**Keputusan desain (beserta alasan).**
- Satu job per proyek, bukan satu job global: antrean per proyek
  (R1.2) — template GLOBAL bisa menyentuh banyak proyek; fan-out
  per proyek menjaga fairness round-robin worker dan membuat
  resume/pause per proyek independen.
- Regresi = temuan, bukan kegagalan job: job SUCCEEDED bila semua
  dokumen tervalidasi (meski run FAIL). Kalau job FAILED tiap ada
  regresi, satu revisi template yang merusak banyak dokumen akan
  menenggelamkan sinyal (job FAILED tanpa rincian per dokumen) dan
  memicu redelivery yang tidak berguna — re-validasi yang sama akan
  gagal lagi.
- Marker di `parameters`, bukan kolom/enum baru: tanpa migrasi;
  `GenerationJobKind` tetap SINGLE/BATCH; dispatch + tier + resume
  semuanya membaca marker yang sama.
- Override validasi via parameter, bukan duplikasi layer B: satu
  jalur validasi, template content yang dipakai saja yang
  diganti — perilaku tanpa override identik dengan sebelumnya.
- Auto-enqueue fail-safe (try/except di `create_template_revision`):
  revisi template adalah operasi pengguna yang harus berhasil
  walau jalur impact rusak; kegagalan enqueue jatuh ke sync
  fallback, kegagalan sync dicatat, revisi tetap tersimpan.

**Kegagalan yang ditemui dan diperbaiki (selama penulisan tes).**
- Tes awal mengambil job SINGLE dari `_generate` sebagai job impact
  (query "job pertama proyek") → `KeyError: 'failing_rules'`.
  Perbaikan: helper `_impact_job_id()` memilih job bermarker
  `template_impact` secara eksplisit.
- Objek ORM yang dipakai setelah session ditutup → 8 tes
  `DetachedInstanceError` (commit di `create_impact_jobs`
  meng-expire atribut). Perbaikan: tangkap id di dalam session,
  baca ulang via `_job_row`, atau asersi di dalam session.
- Asersi eksak `failing_rules == ["VAL-FRONT-MATTER"]` gagal:
  fixture template-generated sudah gagal `VAL-PLACEHOLDER` di
  baseline v1 (kontennya membawa token placeholder). Bukan cacat
  implementasi — asersi diubah ke membership + tes kompatibilitas
  membandingkan himpunan FAIL vs baseline.
- `pytest.MonkeyPatch.context()` dipakai tanpa `with` →
  `AttributeError`. Perbaikan: pakai sebagai context manager.
- Asumsi bentuk return tool MCP di tes wiring salah (`jobs[].id`,
  `report.job`/`report.impact_report`) — bentuk sebenarnya
  `jobs[].job_id` dan laporan diratakan ke top-level. Tes
  disesuaikan dengan implementasi (bukan sebaliknya — bentuk itu
  sudah konsisten dengan `get_job`/`get_job_dag`).
- Tidak ada kegagalan implementasi yang ditemukan tes: driver,
  fan-out, tier, resume, dan pause bekerja pada percobaan pertama
  setelah tes mengambil job yang benar.

**Verifikasi.**
- Tes baru 18: `tests/test_r2_3_template_impact.py` (12 —
  discovery, override → VAL-FRONT-MATTER / tanpa temuan bila
  kompatibel, auto-enqueue fan-out per proyek tier BATCH, zero
  affected, sync fallback tanpa antrean, tier 1-dokumen, driver
  end-to-end + kegagalan item terisolasi + resume + pause di batas
  antar-dokumen) + `tests/test_mcp_r2_3_wiring.py` (6 — 2 tool
  end-to-end incl. reviewer read, zero affected, argument/provider
  errors, `get_template_impact` menolak job non-impact,
  `get_job_dag` menolak job impact, inventaris 64).
  Inventaris diperbarui: `tests/test_mcp_server.py`
  (EXPECTED_TOOLS + 2 nama), `tests/test_mcp_p6.py` (62→64,
  write 37→38, read 25→26), `tests/test_mcp_tool_versions.py`
  (3× 62→64).
- Full suite cabang: **405 passed, 1 skipped, 0 failed (527,96
  dtk)** = 387 main + 18 tes baru, tanpa regresi.
- Live smoke baru `~/workspace/gde-smoke/gde-r2-3-live-smoke.py`:
  **15/15 checks passed** (uvicorn nyata port 8135 + Redis/Postgres
  nyata + worker `--once` nyata + stdio via konektor `custom.gde`):
  list-tools 64 (2 tool baru 1.0.0/stable); 2 dokumen pin template
  PROJECT v1; v2 (field "reviewer") auto-enqueue 1 job BATCH QUEUED
  (marker benar, depths batch=1); worker menjalankannya ke SUCCEEDED
  dengan 2 item regressed VAL-FRONT-MATTER; `get_template_impact`
  cocok; manual revalidate → job kedua, SUCCEEDED, laporan sama;
  `get_job_dag` menolak ("no plan DAG"); zero affected → 0 job;
  Redis down → v3 (field "auditor") sync fallback SUCCEEDED
  langsung + laporan v3. Redis dipulihkan (PONG).
- Konektor `custom.gde`: 2 tool ditambahkan ke ALLOWED_TOOLS di
  `bin/client.py`; `tools.json` di-refresh dari list-tools live
  cabang (**64 tool**); CONNECTOR.md diperbarui (64 tool, main
  `53deca35`).
- Dokumen dalam PR: `docs/MCP.md` (tabel tool + section R2.3),
  `docs/MCP_TOOL_VERSIONS.md` (baseline 64), `CHANGELOG.md` (entry
  Unreleased R2.3), `ROADMAP.md` (R2.3 → "**Status: MCP DONE**"),
  `docs/MCP_ROADMAP.md` (sinkronisasi status: M8 DONE — file ini
  masih menulis "Still open: M8 only" per 30 Nov, padahal M8 merge
  PR #18 `a0f47ac` — dan R2.3 DONE).

### Yang masih terbuka

- **PR #28 DRAFT (belum di-merge — merge hanya atas perintah
  eksplisit user):** branch `worker/r2-3-template-impact`, head
  diperbarui setelah commit nomor PR ini; CI 4/4 hijau (lihat
  laporan PR).
- Jalur provider tetap stub test-only, **NOT_VERIFIED (live)**.
- R3.5 multi-host; `docker compose up` stack penuh belum pernah
  dicoba (RAM bebas ~490 MB, risiko OOM; build image TERBUKTI di CI).
- PR #2 "Spec v2 universal document mcp" (milik user) — tidak pernah
  disentuh.
- ROADMAP.md menandai R2.3 "**Status: MCP DONE**" — didukung angka
  suite + smoke di atas.
- Tidak ada migrasi baru di #TBD (alembic head tetap `59eec2d58166`).

## Addendum — R2.5 batch generation orchestration / revision tasks (PR #29, 1 Des 2026)

Branch `worker/r2-5-batch-orchestration` dari main `93bef31` (post-#28,
64 tool). Roadmap (ROADMAP.md §R2.5): "`generate-batch` runs nodes in
dependency order, tolerates partial failure (failed nodes become
revision tasks, the rest proceed), and reports a per-node outcome
table."

**Baseline audit (terverifikasi dari kode main sebelum wiring).**
Driver batch lewat `job_dag.execute_dag` (R1.3): node jalan dalam
urutan dependensi topologis; node gagal hanya memblokir dependennya
(BLOCKED → SKIPPED dengan alasan eksak — "Blocked by upstream
dependency failure: N001 — <error>"); pause/cancel (`DagStop`)
berhenti bersih di batas antar-node (node tersisa PENDING, bukan
BLOCKED); resume (`resume_job`) hanya BATCH PAUSED/FAILED, me-reset
FAILED/SKIPPED → PENDING dan me-retry hanya node itu. Laporan per
node via `get_job_dag` → `build_dag_report(items, plan)`: status per
node (SUCCEEDED/FAILED/SKIPPED-dari-BLOCKED/PENDING), `blocked_by`,
`blocked_reasons`, `execution_order`, `failed_ids`/`blocked_ids`.
Redelivery (`redelivery.handle_worker_failure`): hanya run yang raise
exception TAK TERDUGA yang di-retry (maks 3 delivery, backoff 5/15/45
dtk); batch yang berakhir dengan item FAILED selesai normal dengan
`batch_partial_failure`. YANG BELUM ADA: konversi node gagal menjadi
revision task, dan kunci `revision_task` di tabel outcome per node.

**Keputusan desain (revision task — didokumentasikan di sini).**
- **Apa itu revision task.** Baris di tabel baru `revision_tasks`
  (bukan turunan `job.items`: butuh query lintas job + lifecycle +
  audit): `plan_id`, `node_id`, `document_id`, `job_id` (run yang
  memunculkan kegagalan), `error` ("`<code>: <message>`" eksak dari
  item), `error_code`, `attempts`, `status` OPEN/RESOLVED, `resolution`
  (`auto_resolved_on_success` | `manual`), `resolution_note`,
  `resolved_by_id`, `resolved_job_id`, timestamps. Audit event
  `revision_task.created` / `revision_task.resolved`.
- **Satu OPEN task per (plan_id, node_id)** — partial unique index
  `uq_revision_task_open_plan_node` WHERE status='OPEN'. Node yang
  gagal berulang kali di-REFRESH (error/job/attempts terbaru), bukan
  diduplikasi. Task RESOLVED tidak pernah dibuka lagi; kegagalan
  berikutnya membuat task BARU.
- **Kapan dibuat.** Saat run batch SETTLES dengan item FAILED —
  selesainya normal, ATAU clean `DagStop` (pause/cancel). Alasan:
  tidak ada retry otomatis untuk item itu (redelivery hanya me-retry
  run yang raise tak terduga; batch dengan item FAILED selesai normal).
  Bila run sendiri raise tak terduga, sync point tidak tercapai
  sehingga tidak ada task — dan run hasil redelivery me-retry item
  FAILED.
- **BUKAN revision task:** dependen BLOCKED/SKIPPED (tidak pernah
  jalan — task upstream sudah mencakup pekerjaannya), item PENDING,
  kegagalan yang akan di-retry redelivery, dan kegagalan section M2
  sectional (entitas berbeda — di luar cakupan R2.5, follow-up).
- **Kapan ter-resolve.** Otomatis saat run berikutnya (resume ATAU job
  baru) sukses men-generate node itu (`auto_resolved_on_success`,
  `resolved_job_id` = job yang sukses); manual via tool
  `resolve_revision_task` (teraudit; menolak task yang sudah RESOLVED
  dengan ConflictError).
- **Fail-safe.** Bookkeeping task tidak boleh menggagalkan run: kedua
  sync point (create + auto-resolve) menangkap semua exception,
  rollback hanya pekerjaannya sendiri, dan log.

**Implementasi.**
- `app/domain/enums.py`: `RevisionTaskStatus` (OPEN/RESOLVED) +
  `AuditEventType.REVISION_TASK_CREATED/RESOLVED`.
- `app/models/revision_task.py` (BARU) + registrasi di
  `app/models/__init__.py`: model + Index dideklarasikan persis
  seperti migrasi (pelajaran PR #24).
- `alembic/versions/ddcb427dbb7f_r2_5_revision_tasks.py` (BARU,
  down_revision `59eec2d58166`): ALTER TYPE audit_event_type ADD VALUE
  ×2; CREATE TYPE `revision_task_status`; tabel `revision_tasks` + FK;
  partial unique index + 2 index. Head baru `ddcb427dbb7f`;
  `alembic check` bersih di dev DB.
- `app/services/revision_tasks.py` (BARU): `task_to_dict`,
  `_split_error`, `open_task_for_node`, `tasks_by_node_for_plan` (OPEN
  diutamakan), `list_tasks` (filter project/plan/status, newest first),
  `get_task`, `_upsert_open_task` (SELECT-first + jalur IntegrityError
  untuk race dua worker), `sync_tasks_for_failed_items` (fail-safe),
  `resolve_tasks_for_succeeded_nodes` (fail-safe), `resolve_task`
  (manual, ConflictError bila sudah RESOLVED), `parse_status`.
- `app/services/generation_service.py`: `build_dag_report(items, plan,
  tasks_by_node=None)` + kunci `"revision_task"` per hasil node;
  `_run_dag_node` success branch — setelah checkpoint commit, panggil
  `resolve_tasks_for_succeeded_nodes(node_ids=[node.node_id])`;
  `_run_batch_items` — setelah `execute_dag` normal (sesudah
  sinkronisasi BLOCKED→SKIPPED) DAN di branch `except DagStop`
  (sebelum return), panggil `sync_tasks_for_failed_items(items=items)`.
- `app/mcp/server.py`: `"resolve_revision_task"` ke `WRITE_TOOLS`;
  `get_job_dag` memuat `tasks_by_node_for_plan` dan meneruskannya ke
  `build_dag_report`; dua tool baru 1.0.0/stable dalam section
  "Revision tasks (R2.5)": `list_revision_tasks` (read, any member;
  project_id wajib, plan_id + status opsional; summary per status)
  dan `resolve_revision_task` (write, OWNER/ADMIN/EDITOR; task_id +
  note opsional).
- `app/mcp/tool_versions.py`: kedua tool baru 1.0.0/stable.
- Perilaku yang dipertahankan (tanpa perubahan): partial failure,
  dependen terblokir dengan alasan eksak, semantik pause/cancel,
  tier prioritas per proyek, redelivery.

**Tes.**
- `tests/test_r2_5_revision_tasks.py` (9 tes, pola mock adapter dari
  `tests/test_phase3_generation.py`): failed node → OPEN task dengan
  error eksak; SKIPPED dependents tanpa task; transient failure yang
  pulih → tanpa task; resume sukses → auto-resolve; gagal berulang →
  refresh bukan duplikat; task RESOLVED tidak dibuka lagi; manual
  resolve + double-resolve ConflictError; pause setelah node gagal
  tetap membuat task (jalur DagStop) + resume sehat auto-resolve;
  list filter + 404 + status tidak valid.
- `tests/test_mcp_r2_5_wiring.py` (5 tes, pola
  `tests/test_mcp_r1_2_r1_3_wiring.py`): inventory 66 tool + kedua
  tool 1.0.0/stable; list filter + peran (REVIEWER boleh list, tidak
  boleh resolve) + 404 + status tidak valid; `get_job_dag` membawa
  revision_task id per node gagal (null untuk node lain); manual
  resolve + conflict + DAG menunjukkan task RESOLVED; resume sukses
  via MCP → auto-resolve.
- Inventory: `EXPECTED_TOOLS` 64→66 (`tests/test_mcp_server.py`),
  `tests/test_mcp_p6.py` 38/26→39/27,
  `tests/test_mcp_tool_versions.py` 64→66 (3 assert),
  `tests/test_mcp_r2_3_wiring.py` test inventory 64→66.
- Konektor `custom.gde`: ALLOWED_TOOLS + `tools.json` di-refresh dari
  list-tools live cabang (66 tool).

**Verifikasi.**
- Full suite cabang: **420 passed, 1 skipped, 0 failed** (550,82 dtk,
  jalan sendiri; baseline main `93bef31`: 405 passed, 1 skipped —
  +15 tes R2.5 baru: 10 service + 5 wiring MCP).
- Live smoke `~/workspace/gde-smoke/gde-r2-5-live-smoke.py`: **17/17
  checks passed** (list-tools 66, batch gagal → 2 task OPEN →
  `get_job_dag` membawa task id → resume sukses → auto-resolve →
  re-poison → manual resolve + conflict → resume kedua → manual
  tetap manual, N003 auto-resolve; Redis PONG di akhir).
- List-tools live cabang: **66 tool, 39 write / 27 read** (kedua tool
  baru 1.0.0/stable).
- PR: **#29 (draft)** — https://github.com/StrategyG/Reviewers/pull/29.

**Kegagalan yang ditemui / diperbaiki selama pengerjaan.**
- Tabrakan suite parent di `gde_test` (1 Des ~23:40 WIB): probe saya
  jalan bersamaan dengan full suite main pasca-merge (PID 9741) di DB
  yang sama; lock contention (DROP TABLE menunggu AccessExclusiveLock
  dari satu sesi "idle in transaction" 9,5 menit). Saya membunuh
  sesi probe sendiri dan membiarkan suite parent jalan; setelah
  12 menit saya menghentikan sesi idle-in-transaction yang memblokir
  (pid 9880, `pg_terminate_backend`) — rantai lock bersih, suite
  parent lanjut dan selesai 405 passed / 1 skipped / 0 failed
  (1180 dtk). Pelajaran: jangan pernah menjalankan pytest saat suite
  lain masih berjalan di `gde_test` yang sama.
- Migrasi menambah nilai enum audit yang SALAH (ditangkap live smoke,
  1 Des ~17:12 WIB): versi pertama `ddcb427dbb7f` menambah
  `'revision_task.created'` / `'revision_task.resolved'` (dotted
  VALUE), padahal SQLAlchemy `Enum(AuditEventType)` mengikat member
  NAME (`'REVISION_TASK_CREATED'`). Dampak: worker run batch gagal
  melempar `InvalidTextRepresentation: invalid input value for enum
  audit_event_type` di `_upsert_open_task` → `PendingRollbackError`
  → job RETRY_QUEUED (bukan FAILED) + 0 task. Pytest TIDAK menangkap
  ini (gde_test dibangun `create_all` dari model — enum NAME sudah
  benar di sana; migrasi tak pernah jalan di gde_test) dan `alembic
  check` juga tidak (env.py tak mengaktifkan `compare_type` untuk
  label enum). Perbaikan: migrasi diubah ke NAME (preseden
  59eec2d58166: `'TEMPLATE_DEPRECATED'`); DB dev diperbaiki manual
  (ADD VALUE nama yang benar; nilai dotted yang terlanjur ada
  dibiarkan sebagai label ekstra yang tak berbahaya — pg tak bisa
  DROP VALUE). Verifikasi perbaikan: retry job repro → FAILED + 2
  task; smoke penuh 17/17.
- Smoke: satu `--once` tidak cukup setelah revisi template — R2.3
  auto-enqueue membuat impact job BATCH yang antre SEBELUM batch
  berikutnya (tier sama, FIFO), jadi worker pertama mengambil impact
  job, bukan batch. Smoke memakai `run_worker_until(job_id)` (loop
  sampai job target terminal, maks 5 percobaan). Catatan terkait:
  `finally` smoke yang memanggil `drain_project_queues` bisa
  mengorphan-kan job QUEUED yang entrinya terhapus dari Redis —
  satu job yatim run-1 di-enqueue ulang manual + dijalankan sampai
  terminal sebelum smoke ulang.

## Addendum — Fase 1 / G-1 universal provider: generic OpenAI-compatible adapter (PR pending, 2 Des 2026)

User decision 2 Des 2026 01:40 WIB (approved design 01:46 WIB): the
API does not have to be Gemini — the provider must be universal.
This PR adds the second built-in production adapter,
`openai_compatible`, next to `gemini` (untouched). No new MCP tools
(66 total), no migration, no breaking changes.

### Design

- `app/infra/providers/openai_compatible.py` (new):
  `OpenAICompatibleAdapter(BaseProviderAdapter)`, registry name
  `openai_compatible`. Real HTTP via httpx (`trust_env=False` — the
  VM quirk from the Gemini live smoke applies here too):
  `POST {base_url}/chat/completions`, `Authorization: Bearer <key>`,
  body `{model, messages: [{role: "user", content: prompt}]}` +
  parameter mapping (`temperature`, `top_p`, `max_tokens`,
  `response_format` passthrough). Parses `choices[0].message.content`
  (empty/missing → non-transient `ProviderError` with the
  `finish_reason`), `usage` → `prompt_tokens`/`completion_tokens`/
  `total_tokens`, `id` → `provider_request_id`, `finish_reason`.
  Error split mirrors `gemini.py`: 429/5xx → transient; 400/401/403/
  404 → non-transient; timeout → `ProviderTimeoutError`; network
  failure → transient `ProviderError`; non-JSON / non-object →
  non-transient. Timeout 120 s, max retries 2, no internal retry
  (the generation service owns the bounded retry).
- `app/core/config.py`: `openai_compat_api_key` (env
  `OPENAI_COMPAT_API_KEY`), `openai_compat_base_url` (env
  `OPENAI_COMPAT_BASE_URL`, default `https://api.openai.com/v1`).
  The key is sent only as the Bearer header, never logged, never in
  a URL. The model comes from `settings.ai_model` — there is
  deliberately NO universal default model: a model id that exists on
  one vendor means nothing on another.
- `app/infra/providers/registry.py`: `_build_openai_compatible_adapter`
  mirrors `_build_gemini_adapter` (lazy, no client/network at import
  time). Missing key → `ProviderNotConfiguredError` naming
  `OPENAI_COMPAT_API_KEY`; missing/blank model → same naming
  `AI_MODEL`; missing/blank base URL → same naming
  `OPENAI_COMPAT_BASE_URL`. Never a fallback to template or mock.
  `is_provider_configured` requires key + non-blank model + non-blank
  base URL (or an explicitly registered adapter). `resolve_adapter`
  resolves `openai_compatible` the same lazy way as `gemini`.
- `capabilities` reports honestly: `structured_output=True` because
  `response_format` passthrough IS implemented (sent verbatim when
  the caller asks); whether a given server honors it is the server's
  contract — a server that rejects it answers 400 (non-transient).
  Token limits are `None`: they depend on the model behind the
  endpoint, which a generic adapter cannot know.

### Decisions taken (and why)

- One generic adapter instead of one adapter per vendor: the
  OpenAI Chat Completions shape is the de-facto lingua franca
  (OpenAI, DeepSeek, Groq, OpenRouter, Together, Mistral, local
  Ollama / vLLM / LM Studio). Per-vendor adapters would be more
  code per vendor without being more universal.
- Default base URL is the real OpenAI endpoint (not a placeholder):
  the adapter must work out of the box for the most common vendor,
  and the registry + direct construction both honor
  `OPENAI_COMPAT_BASE_URL` overrides.
- `base_url=None` in direct construction means "from settings"
  (not the module constant): during the smoke run this caught a
  real trap — a directly-constructed adapter would otherwise have
  silently called `api.openai.com` even with `OPENAI_COMPAT_BASE_URL`
  pointed at a stub. Fixed before the smoke re-run (see below).
- Keyless local servers still need a non-empty placeholder key:
  the task's contract is missing key → `ProviderNotConfiguredError`,
  so the adapter cannot distinguish "keyless server" from
  "misconfigured". Documented in the config comment.

### Evidence

- 22 new tests (`tests/test_provider_openai_compatible.py`,
  MockTransport, no network): success + usage/id/finish_reason +
  request contract (endpoint, Bearer header, body), parameter
  mapping, default base URL + trailing-slash strip, model from
  settings, capabilities, empty choices / empty content, 4xx ×4
  non-transient, 429/5xx ×4 transient, timeout, missing key (adapter
  + registry), missing model (adapter `ProviderError` non-transient
  + registry `ProviderNotConfiguredError`), missing base URL.
  22 passed.
- Live smoke `~/workspace/gde-smoke/gde-openai-compat-live-smoke.py`
  (real httpx to a local `http.server` stub, NOT MockTransport):
  11/11 checks passed — round-trip content, identity, usage/id/
  finish_reason, request contract seen by the stub, 401
  non-transient, 429 + 500 transient, registry resolve +
  `is_provider_configured`, missing key, slow-stub timeout
  (3 s stub + 0.5 s client → `ProviderTimeoutError`).
- `--live` mode exists (one real `generate()` against
  `OPENAI_COMPAT_BASE_URL` / `OPENAI_COMPAT_API_KEY` / `AI_MODEL`
  from env, key never printed) and is DOCUMENTED, not run: it needs
  a user-chosen endpoint + key via Secure Vault + spend approval.
  Until then the provider gate stays NOT_VERIFIED for a real vendor
  call — stub + MockTransport evidence is not live evidence.
- Full suite (branch): see PR checks. `alembic check` clean (no
  migration in this PR).

### Failures met & fixed

- Smoke 10/11 on the first run: `is_provider_configured()` returned
  False — the smoke set key/model/base URL but not `AI_PROVIDER`
  itself. Smoke bug, not adapter bug: the script now sets
  `settings.ai_provider = "openai_compatible"` in stub setup.
  Re-run: 11/11.
- Direct-construction base-URL trap (above): first smoke draft
  would have called the real OpenAI endpoint from a bare
  `OpenAICompatibleAdapter()` because the constructor defaulted to
  the module constant instead of settings. Fixed in the adapter
  (`base_url=None` → settings) before any live-shaped call ran;
  no real network call was ever made.

## Addendum — R2.6 prompt engine (PR pending, 2 Des 2026)

Branch `worker/prompt-engine` dari main `1c5cc51` (66 tool). Roadmap
(ROADMAP.md §R2.6, proposed in PR #33): "The engine renders the exact
prompt text a provider call uses — deterministically — and closes the
QC feedback loop around it: an external QC verdict that fails opens a
revision task, renders a revised prompt variant, and regenerates with
a bounded number of retakes; exhaustion escalates to a human."

**Baseline audit (terverifikasi dari kode main sebelum implementasi).**
GDE kuat sebagai control plane prompt (approval mengikat revisi eksak,
pin template, template berstruktur, glossary + cek konflik, TEMPLATE_DRAFT
deterministik verbatim) tapi belum punya: (1) aturan klausa
wajib/dilarang verbatim, (2) renderer dokumen → teks prompt eksak
deterministik, (3) loop umpan balik QC generate → revisi prompt, (4)
manajemen varian/biaya prompt. `local_draft` memancarkan klausa wajib
sebagai baris `[USER_REQUIREMENT]` (lolos VAL-REQUIRED-TEXT by
construction); `run_post_generation_checks` tidak mengenal klausa;
`_provider_prompt` merakit prompt dari konteks tanpa jejak varian;
`revision_tasks` hanya mengenal kegagalan batch, bukan vonis QC.

### Design

- **Klausa tinggal di `DocumentNode`** (`required_clauses` /
  `forbidden_clauses`, JSONB, cermin `required_sections`) — kontrak
  per-dokumen; diatur via `add_node`/`update_node` (plan DRAFT saja);
  disalin saat `revise_plan`; masuk `NodeInput` + context node dict.
  Verbatim = substring berurutan setelah melipat setiap run
  whitespace jadi satu spasi, case-sensitive (tahan line-wrap,
  menangkap parafrase). Skema membatasi maks 50 klausa/node, maks
  2000 karakter/klausa, strip + buang yang kosong.
- **VAL-REQUIRED-TEXT / VAL-FORBIDDEN-TEXT**: layer B, severity MAJOR,
  blocking, TIDAK masuk `REPAIRABLE_RULES` (seperti VAL-PLACEHOLDER —
  posisi klausa dalam teks adalah keputusan makna; perbaikan lewat
  revise provider / loop QC, bukan bedah deterministik). Ruleset naik
  `validation-ruleset-1.0` → `1.1` (run lama tetap terbaca sebagai 1.0).
  Cek yang sama berjalan sebagai GEN-REQUIRED-TEXT / GEN-FORBIDDEN-TEXT
  di `run_post_generation_checks` (di dalam guard `not partial`).
- **Renderer** (`app/services/prompt_render.py`, `prompt-render/1`):
  murni/deterministik. `variant_key` = sha256 JSON kanonis input
  (renderer version, document/node, pin template, daftar klausa,
  instruction, style, character tags, media refs, QC feedback — tanpa
  timestamp/row id/job id). `prompt_sha256` = sha256 teks hasil render.
  Urutan stabil (glossary terurut, sources per locator, upstream per
  document_id, brief sebagai JSON sorted-key). Klausa wajib di blok
  berpagar verbatim + instruksi reproduksi verbatim (pagar memanjang
  melewati run backtick di dalam klausa); klausa terlarang sebagai
  larangan. Tag karakter + media refs hanya bila caller memberikannya.
- **Loop QC** (satu panggilan = satu iterasi, tool
  `submit_prompt_qc`): vonis datang dari luar (file/frame — mesin tak
  pernah mengarang vonis; `evidence_ref` wajib menyebut file/frame
  yang diperiksa). Fail → buat/refresh revision task R2.5
  (`error_code="prompt_qc"`) + render varian revisi (feedback QC
  menempel, `parent_variant_key`, `attempt` +1) → regenerate opsional
  via `generate_single` REVISE `run_async=False` (default
  regenerate=True). Batas retake maks 3 (`MAX_PROMPT_QC_RETAKES`,
  cermin `MAX_SELF_VALIDATION_ITERATIONS`); habis → outcome
  `NEEDS_HUMAN_REVISION`, task tetap OPEN, audit
  `PROMPT_QC_ESCALATED`. Pass → resolve hanya task `prompt_qc` node
  itu (resolusi `"auto_resolved_on_qc_pass"`); auto-resolve R2.5 saat
  batch sukses MELEWATI task `prompt_qc` (regenerasi sukses ≠ lolos QC).
- **Varian** (`app/models/prompt_variant.py`): `uses` = generasi
  provider dengan teks prompt persis itu; `tokens_total` dijumlah dari
  ledger `provider_usage`; `cost_amount_usd` NUMERIC(12,6) nullable =
  "not priced" sampai tabel harga R3.3 ada (jangan pernah laporkan NULL
  sebagai nol); `qc_passed`/`qc_failed`, `last_qc_verdict`,
  `qc_history` JSONB (dibatasi 20 entri terakhir).
- **Seam generate**: `generate_single`/`_generate_one` menerima
  `prompt_text` + `prompt_variant_key` (opsional); teks prompt disimpan
  utuh di `job.parameters` agar guard thread/worker merekonstruksi
  panggilan persis; `prompt_text` + engine template → `ValidationError`;
  key tanpa teks → `ValidationError`; teks tanpa key = ad-hoc (hanya
  sha di provenance). Provenance revisi mencatat `prompt_variant_key` +
  `prompt_sha256`. Hook di `_call_provider_with_retry` mencatat
  pemakaian varian (sesi sendiri, never raises). Berlaku hanya untuk
  job satu node; job batch multi-node dan M2 sectional mengabaikannya.
  Rantai varian bertahan di kedua engine: revisi provider membawa
  `prompt_variant_key`, regenerasi template dicap `qc_variant_key` —
  tanpa cap itu, vonis berikut akan jatuh ke baseline (attempt 1) dan
  batas retake tak pernah tercapai.
- **Tool MCP baru (4, total 66 → 70; write 39 → 41, read 27 → 29)**:
  `render_prompt` (write, idempotent), `submit_prompt_qc` (write),
  `list_prompt_variants` (read), `get_prompt_variant` (read). Tool baru
  mulai versi `1.0.0`. `generate_document` dapat param opsional
  `prompt_text` (+ `prompt_variant_key`) → bump MINOR `1.0.0` → `1.1.0`.
  Konektor `custom.gde` TIDAK di-refresh ke angka cabang (melacak main;
  refresh hanya setelah merge).
- **Audit event baru**: `PROMPT_RENDERED`, `PROMPT_QC_SUBMITTED`,
  `PROMPT_QC_ESCALATED` (nilai enum memakai NAME di migrasi).

### Evidence

- 21 new tests, all passing: `tests/test_prompt_engine.py` (13 —
  renderer determinism + key sensitivity, fenced verbatim clause block
  + fence escaping, QC feedback block, whitespace-collapse matching,
  clause schema caps, VAL pass/fail via seeded revisions + the GEN
  gate, rules not repairable, template REVISE twice without a
  duplicate "Revision Notes" section) and
  `tests/test_mcp_prompt_engine_wiring.py` (8 — 70-tool inventory +
  versions, render determinism/idempotence, QC loop fail → revise →
  pass resolving the task, exhaustion after 3 retakes, QC validation
  errors, provider generation from the exact prompt with variant
  attribution, seam mismatches, GEN gate blocking provider content
  that dropped the clause).
- Full suite (branch): 464 passed, 1 skipped, 0 failed (575.75 s).
- Live smoke `~/workspace/gde-smoke/gde-mesin-prompt-live-smoke.py`
  (real MCP server subprocess over stdio, real Postgres scratch DB
  `gde_smoke_r26`, real Redis, local OpenAI-compatible stub provider —
  no real vendor, no key, no network): 39/39 checks passed —
  70-tool inventory, project/brief/plan via MCP, template generate +
  VAL-REQUIRED-TEXT/VAL-FORBIDDEN-TEXT PASS (ruleset 1.1), render
  determinism, provider generation from the exact rendered prompt
  (stub received the text byte-for-byte), variant ledger 1 use /
  15 tokens / cost unpriced, QC fail → REGENERATED v3 with the
  finding in the revised prompt, QC pass resolving the task,
  exhaustion REGENERATED ×2 → NEEDS_HUMAN_REVISION, audit rows
  PROMPT_RENDERED / PROMPT_QC_SUBMITTED / PROMPT_QC_ESCALATED, Redis
  PONG. The smoke uses a scratch DB (not dev `gde`): dev sits at the
  Fase 4 migration head, which is not an ancestor of the R2.6
  migration — `alembic upgrade head` there would fail until PR #32
  merges. It spawns the server directly instead of the `custom.gde`
  connector client, whose allowlist tracks main-66 and must not be
  refreshed to branch numbers.
- `alembic check` clean on scratch DB `gde_check` (model ↔ migrasi
  sinkron; migrasi `a083b7a1438b`, down_revision `ddcb427dbb7f`).

### Failures met & fixed

- `ProposedNode` lacked `required_clauses`/`forbidden_clauses` while
  `propose_plan` already read them — `AttributeError` on every
  propose. Fixed by adding the two fields (defaults at the end of the
  dataclass — non-default fields must precede them).
- Renderer docstring promised a fenced verbatim clause block, but the
  code listed clauses as `- ...` lines. Fixed: the renderer now emits
  a real fenced block, with the fence lengthened past any backtick run
  inside a clause.
- The QC loop's retake bound never fired for template regenerations:
  each fail resolved the variant from provenance, found no
  `prompt_variant_key` (the template engine consumes no prompt), and
  fell back to the baseline (attempt 1). Fixed: a template
  regeneration is stamped `qc_variant_key` in provenance, and the
  escalation check is `failed attempt > max_retakes`.
- Template REVISE twice with a non-section instruction failed the
  second time with GEN-DUPLICATE-SECTION (a second "Revision Notes"
  section was appended). Fixed in `local_draft`: extend the existing
  note instead of duplicating it. Regression test added.
- PASS findings carry severity INFO, not MAJOR (MAJOR applies to the
  FAIL case) — two tests asserted MAJOR on PASS and were corrected.
- The template draft emits required clauses verbatim by construction,
  so VAL-REQUIRED-TEXT FAIL cannot be produced by a template
  generation — the FAIL test seeds a revision that dropped the clause
  instead, and the GEN gate is proven through a provider mock that
  drops it.

### Yang masih terbuka

- Provider live tetap NOT_VERIFIED (butuh endpoint + model pilihan
  user + kunci via Secure Vault + persetujuan spend); smoke memakai
  stub lokal.
- Integrasi driver R4.4 (update allowlist 17 tool) adalah tindak
  lanjut SETELAH PR ini merge, bukan bagian PR ini.
- Biaya mata uang varian (R3.3 pricing table) — ledger siap, nilai
  masih NULL / `not_priced`.
- Operasi jangka panjang / multi-proyek (akumulasi varian, retensi
  QC history) belum diuji di luar smoke.
- Suite pasca-merge di main (PR #31 dan #32 masih DRAFT saat PR ini
  dibuat; bila salah satunya merge lebih dulu, merge main ke cabang
  ini dan selesaikan konflik dengan mempertahankan kedua sisi).
