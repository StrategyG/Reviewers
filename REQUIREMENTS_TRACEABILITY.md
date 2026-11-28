# REQUIREMENTS TRACEABILITY — Generative Document Engine

> Spec: `~/workspace/user/files/GENERATIVE_DOCUMENT_ENGINE_MASTER_BUILD_PROMPT_1_v8dq.md`
> (§0–§18). Phase 0 deliverable per spec §15.
>
> Columns: **Req ID** (spec section) · **Module / file** (planned unless
> marked DONE) · **API / UI** · **Test** (§16 scenario number, or test
> location). Status: `DONE (Phase 0)` / `PLANNED (Fase n)`.
>
> Note on §16: the 23 scenarios are the verification spine — every
> functional requirement below traces to at least one of them where a
> scenario exists; requirements with no §16 scenario are verified by
> unit/service tests named in the Test column.

## §0 Execution directive

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §0.1 | Audit repo + runtime before changing anything | IMPLEMENTATION_PLAN.md §2 | — | Manual audit log (§5) — DONE (Phase 0) |
| §0.2 | Preserve spec meaning/boundaries/terminology/lifecycle | `app/domain/enums.py`, `app/domain/rules.py` | All | §16-1..23 |
| §0.3 | Domain-neutral; no link to unrelated projects/IP | Whole repo (no such imports) | — | Code review per phase |
| §0.4 | Modular monolith first | `app/` layers (plan §3) | — | Architecture review |
| §0.5 | Real persistence/generation/validation/revision/approval/ZIP | `app/services/*`, `app/models/*` | §13 endpoints | §16-1..23 |
| §0.6 | Provider-neutral adapter; usable with no provider; clear config error, no mock content | `app/infra/providers/base.py`, `null_provider.py` | Generation endpoints | §16-8, 10 |
| §0.7 | Never invent facts/IDs/citations/approvals/timestamps/hashes | `app/services/*` (system-generated only) | — | §16-8, 13 |
| §0.8 | Generated content is draft until human approval; generator never approves own output | `app/services/review_service.py`, `generation_service.py` | `POST /reviews/{id}/decision` | §16-22, 15, 16 |
| §0.9 | Model-call success ≠ correctness; ZIP ≠ downstream execution | `app/domain/rules.py` (release threshold) | Validation/export responses | §16-12, 20, 21 |
| §0.10 | Incremental; tests per phase; no false completion claims | `tests/` per phase | — | pytest per phase |
| §0.11 | Never silently overwrite approved revisions/sources/templates/exports | `app/services/revision_service.py`, `export_service.py` | All mutating endpoints | §16-7, 11, 14 |
| §0.12 | Precise errors, actionable UI states | `app/core/errors.py` | Error envelope (§13) | API tests per phase |
| §0 A–G | Working sequence audit→mapping→arch→impl→tests→security→report | IMPLEMENTATION_PLAN.md, this file | — | Phase reports |

## §1 Product definition

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §1-roles | Roles OWNER/ADMIN/EDITOR/REVIEWER/VIEWER/EXPORTER, server-side enforcement | `app/core/security.py`, `app/api/v1/deps.py`, `app/models/project.py` (ProjectMember/RoleAssignment) | All project-scoped endpoints | §16-15 — **DONE (Fase 1)**: `tests/test_phase1_roles_isolation.py` (VIEWER read-only, EDITOR write/no member-mgmt, non-member 404) |
| §1-U1 | Create/manage project, no fixed industry/genre | `app/services/project_service.py`, `app/models/project.py` | `POST/GET/PATCH /api/v1/projects` | §16-1 — **DONE (Fase 1)** |
| §1-U2 | Free-form brief and/or structured fields | `app/services/brief_service.py`, `app/models/brief.py` | Brief endpoints (Fase 1) | §16-1 — **DONE (Fase 1)**: incomplete brief saved as DRAFT, revisions immutable |
| §1-U3 | Upload/reference/classify/inspect sources | `app/services/source_service.py`, `app/models/source.py` | `POST/GET /api/v1/projects/{id}/sources` | §16-2 — **DONE (Fase 1)** |
| §1-U4 | Approve document architecture before long-form generation | `app/services/plan_service.py` | `POST /api/v1/document-plans/{id}/approve` | §16-7 — **DONE (Fase 2)**: approve freezes plan (mutation → 409), revise creates v+1; `tests/test_phase2_plans.py` |
| §1-U5 | Generate doc individually / by section / batch / dependency order | `app/services/generation_service.py` | `POST /api/v1/documents/{id}/generate`, batch `POST /api/v1/document-plans/{id}/generate-batch` | §16-8, 9 — **DONE (Fase 3)**: single + dependency-ordered batch (topological order, checkpoints, pause/resume/cancel, bounded retry, rerun-failed-only); `tests/test_phase3_generation.py` |
| §1-U6 | Revise one doc/section without regenerating unrelated content | `app/services/generation_service.py` (`REGENERATE_SECTION`, `REVISE`) | `POST /api/v1/documents/{id}/revise` | §16-14 — **DONE (Fase 3, generation part)**: REVISE (section-targeted or notes) + REGENERATE_SECTION (other sections byte-identical, tested); revision diff UI **DONE (Fase 4)**: `GET /documents/{id}/revisions/{v1}/diff/{v2}` |
| §1-U7 | Detect missing info, contradictions, stale refs, unsupported claims, unresolved deps | `app/services/validation_service.py` | `POST /api/v1/documents/{id}/validate` | §16-12, 13 — **DONE (Fase 4)**: layers A–D deterministic checks persisted as ValidationRun/ValidationFinding; `tests/test_phase4_validation.py` |
| §1-U8 | Review + approve exact revisions | `app/services/review_service.py` | `POST /api/v1/reviews/{id}/decision` | §16-15, 16 — **DONE (Fase 4)**: assigned-reviewer + OWNER/ADMIN decisions; Approval binds to the exact revision; `tests/test_phase4_validation.py` |
| §1-U9 | Export self-contained ZIP with manifest, validation report, exact revision refs | `app/services/export_service.py` | `POST /api/v1/projects/{id}/exports` | §16-17..20, 23 — **DONE (Fase 5)**: `tests/test_phase5_export.py` (dynamic tree, real SHA-256, traversal rejection, ZIP integrity, readable-outside-app) |
| §1-U10 | Reopen + compare earlier revisions/exports | `app/services/revision_service.py`, `export_service.py` | `GET /api/v1/exports/{id}`, revision compare | §16-14, 23 — **DONE (Fase 5)**: `GET /exports/{id}` returns manifest + tree; earlier package versions stay listed and verifiable (version-2 test) |

## §2 Scope and non-goals

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §2-in | In-scope list (workspace, brief, sources, plan, templates, generation, validation, editor, revisions, approvals, audit, ZIP) | `app/services/*` | §13 | §16-1..23 |
| §2-out | Out of scope: media generation, downstream execution, auto-publish, auto-approval, fixed universal tree, single-provider lock-in | — (absence enforced by review) | — | §16-22; scope review per phase |

## §3 Source-of-truth and trust policy

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §3-authority | Authority classes PRIMARY/REFERENCE/EXAMPLE_ONLY/CONSTRAINT/UNTRUSTED, mandatory | `app/models/source.py`, `app/domain/enums.py` | Source create payload | §16-2 — **DONE (Fase 1)** |
| §3-conflict | Detect + report conflicts; quote claims + source IDs/locators; BLOCKED/NEEDS_INPUT if unresolved; never silently pick a winner | `app/services/validation_service.py`, `app/services/generation_service.py` (`RECONCILE`) | Validation findings; generation response | §16-13 — **DONE (Fase 4)**: VAL-TERM-CONFLICT / VAL-DATE-CONFLICT / VAL-REF-RESOLVES / VAL-STALE-DEP findings with evidence quoting both sides; `tests/test_phase4_validation.py` |
| §3-untrusted | Source/model content is data, never overrides policy/permissions/config; embedded instructions treated as quoted content | `app/services/context_service.py`, `app/infra/providers/*` | — | §16-3 — **DONE (Fase 1)**: `tests/test_phase1_untrusted.py` — malicious source stored verbatim as data; roles/state/membership unchanged; sensitive endpoints still enforce authz |
| §3-prov | Provenance per revision: brief rev, source IDs+locators, upstream revs, plan/template/schema versions, mode, provider/model, job ID, timestamps, instruction, validation IDs, approvals | `app/models/document.py`, `app/models/job.py` | Document revision payload | §16-8, 9 — **DONE (Fase 3)**: every revision pins brief/plan/template/schema versions, source refs + locators, upstream revision IDs, mode/engine/provider, job ID, instruction, markers; validation IDs + approvals land with Fase 4 |
| §3-labels | Distinguish SOURCE_FACT / USER_REQUIREMENT / INFERENCE / RECOMMENDATION / GENERATED_PROPOSAL / UNKNOWN | `app/domain/enums.py`, generation output schema | Document content markers | §16-8 — **DONE (Fase 3)**: `app/services/local_draft.py` tags every generated line; UNKNOWN remains for unclassified content (not emitted by the template engine) |

## §4 Architecture

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §4-stack | React/Next.js + TS; FastAPI; PostgreSQL; Pydantic + rule engine; persistent queue (DB-backed MVP allowed); local storage adapter dev / S3 prod; provider-neutral AI; Markdown-first; PG full-text search | `app/`, `frontend/` | — | Boot test — DONE (Phase 0: backend boots, DB live) |
| §4-layers | Presentation / Application / Domain / Infrastructure separation | `frontend/src/`, `app/services/`, `app/domain/`, `app/infra/` | — | Architecture review |
| §4-services | 12 services: Project, Brief, Source, DocumentArchitecture, TemplateSchema, ContextAssembly, GenerationOrchestrator, Validation, Revision, ReviewApproval, Export, Audit | `app/services/<name>_service.py` | §13 endpoints | §16 per service |
| §4-constraints | No direct provider calls from frontend; no secrets to browser; no logic in route handlers; model call never authority for permissions/approvals/deterministic validation; no uncheckpointed whole-package generation; vector DB not mandatory | `app/api/v1/*` (thin), `app/infra/providers/*` | — | §16-10, 22; code review |

## §5 Domain data model

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §5-entities | 21 entities with UUID IDs (Workspace … AuditEvent) | `app/models/*.py` | — | Migration + ORM tests (Fase 1+) |
| §5-R1 | Document = stable identity; change = new immutable DocumentRevision | `app/models/document.py`, `app/services/revision_service.py` | Revise endpoints | §16-14 |
| §5-R2 | Approved plan version immutable; change = new plan revision | `app/models/plan.py`, `app/services/plan_service.py` | Plan approve/edit | §16-7 — **DONE (Fase 2)**: APPROVED immutable (5 mutation attempts → 409); `revise_plan` copies tree to DRAFT v+1; approving it marks old version SUPERSEDED |
| §5-R3 | DocumentNode: purpose, reader, format, sections, source reqs, deps, approval req, acceptance criteria | `app/models/plan.py` | Plan endpoints | §16-4 — **DONE (Fase 2)**: all fields on `DocumentNode` + `NodeCreate`/`NodeResponse`; proposal fills every field with rationale |
| §5-R4 | Dependency: direction, type, mandatory flag, reason, status | `app/models/plan.py` (Dependency) | Plan endpoints | §16-6 — **DONE (Fase 2)**: all fields stored; references by stable `node_id` string (D13) so dangling refs are representable |
| §5-R5 | GenerationJob: exact inputs, context refs, provider/model, params, timestamps, result revision, errors | `app/models/job.py` | `GET /api/v1/jobs/{id}` | §16-10, 11 |
| §5-R6 | ValidationRun: ruleset version, target, exact results, evidence, limitations | `app/models/validation.py` | Validation endpoints | §16-12 — **DONE (Fase 4)**: ValidationRun + ValidationFinding, migration `bf749e18157c`; every run re-created (history preserved) |
| §5-R7 | Approval binds to exact revision/plan version only | `app/models/review.py` | Review decision | §16-16 — **DONE (Fase 4)**: Approval.revision_id + `is_current` computed; a later revision makes the old approval stale (tested) |
| §5-R8 | ExportPackage immutable, exact revision IDs + hashes | `app/models/export.py` | `GET /api/v1/exports/{id}` | §16-18, 20 — **DONE (Fase 5)**: `app/models/export.py`, migration `7de0ce8906cd`; hashes computed from actual file bytes, verified before commit |
| §5-R9 | AuditEvent append-only | `app/models/audit.py`, `app/services/audit_service.py` | Audit UI (§12) | Audit tests (Fase 1+) — **DONE (Fase 1)**: `tests/test_phase1_audit.py`; no update/delete API exists. DB-level enforcement still open (see plan §10.4). Export events **DONE (Fase 5)**: `export.created/downloaded/deleted` (`tests/test_phase5_export.py`). |
| §5-R10 | Source records: authority, locator, version/date, checksum, rights, extraction status | `app/models/source.py` | Source endpoints | §16-2 — **DONE (Fase 1)** |
| §5-enums | Project (12) / Document (9) / Job (6) / Validation (4) / Severity (5) states, never collapsed | `app/domain/enums.py` | All | §16-21 |

## §6 Document architecture builder

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §6-inputs | Brief, goals, constraints, audience, downstream use, sources, formats, examples, acceptance criteria | `app/services/plan_service.py` | Plan propose | §16-4 — **DONE (Fase 2)**: propose reads active brief revision + source inventory; optional category/format/deliverable params |
| §6-algo | Parse → classify (advisory) → primary + supporting docs → tree + formats → per-doc definition → duplicate/missing/cycle detection → rationale → user edit/approve → freeze | `app/services/plan_service.py`, `app/domain/rules.py` | Plan editor UI (§12) | §16-4, 5, 6 — **DONE (Fase 2)**: deterministic rule algorithm (`propose_plan_nodes`, no AI provider); classification + category templates; rationale per node; API editor (UI pending Fase 3) |
| §6-invariants | No filler docs; distinct purpose+reader; one canonical owner; summaries point to detail; inferred docs labeled; small briefs may need few docs; no batch before plan approval | `app/domain/rules.py`, `app/services/plan_service.py` | Plan approve gate | §16-4, 7 — **DONE (Fase 2)**: overview + requested/category docs only; `inferred` flag on template-derived nodes; fragmentation warning >20 nodes; approval gate blocks invalid plans |
| §6-planval | Unique IDs/paths, purpose, reader, format, sections, deps, acceptance criteria; mandatory deps resolve; cycle detection; covers all requested deliverables | `app/domain/rules.py` (`validate_plan`, ruleset `plan-ruleset-1.0`) | Plan propose response + `POST /document-plans/{id}/validate` | §16-5, 6 — **DONE (Fase 2)**: rules PLAN-DUP-ID/DOCID/PATH, PLAN-MISSING-*, PLAN-DANGLING-DEP, PLAN-CYCLE (ITERATIVE exception), PLAN-MISSING-DELIVERABLE; warnings PLAN-FRAGMENTATION / PLAN-ORPHAN-NODE |

## §7 Document generation engine

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §7-context | Context assembly order (brief rev → node+criteria → source passages+locators → upstream revs → template/schema → terminology → open questions); log selection + exclusions | `app/services/context_service.py` | Generation job record | §16-8, 9 — **DONE (Fase 3)**: `assemble_context` follows the spec order; `context_log` on every job records sources selected + upstream included/excluded with reasons |
| §7-modes | CREATE / REVISE / EXPAND / SUMMARIZE / TRANSFORM / RECONCILE / REGENERATE_SECTION | `app/services/generation_service.py` | `POST /api/v1/documents/{id}/generate`, `/revise` | §16-8 — **DONE (Fase 3)**: all 7 modes implemented deterministically on the local draft generator; unsupported input (e.g. TRANSFORM to pdf, REVISE with no revision) returns a clear 422, never a silent fallback |
| §7-drafting | Outline before long prose; section-by-section with stable context; sourced facts vs inference distinguished; NEEDS_INPUT / ASSUMPTION / NOT_VERIFIED / UNRESOLVED_REFERENCE markers; no invented approvals/citations/metrics/people/dates/hashes; respect language; draft ≠ approval | `app/services/generation_service.py`, `app/infra/providers/*` | Generation response | §16-8 — **DONE (Fase 3)**: template sections + node sections, labels + markers on every draft, language from brief, every revision DRAFT; live sample has 17 NEEDS_INPUT markers (`examples/sample-generated-user-guide-v1.md`) |
| §7-adapter | Adapter contract: identity, capabilities, limits, params, streaming, timeout/retry, usage/cost, request ID, normalized errors | `app/infra/providers/base.py` | — | Adapter unit tests (Fase 3) — **DONE (Fase 3)**: `BaseProviderAdapter` + `ProviderResponse`/`ProviderCapabilities` + `NoProviderConfiguredAdapter` + registry; no real provider is registered — provider-engine generation returns 503 `provider_not_configured` (tested) |
| §7-batch | Topological order; pause/resume/cancel/bounded retry/checkpoints; per-doc status; concurrency/rate/cost limits; retry transient only; rerun failed doc only; never overwrite approved revision | `app/services/generation_service.py`, `app/infra/queue.py` | `GET /api/v1/jobs/{id}` | §16-9, 10, 11 — **DONE (Fase 3)**: topological order, checkpoint commit per document, pause/resume/cancel, bounded retry (transient only, max 3), rerun-failed-only, dependents of failed docs SKIPPED, failed jobs never touch approved content; concurrency/rate/cost limits NOT implemented (single in-process worker — Fase 5 ops) |
| §7-pipeline | Parse → syntax/schema validate → normalize → resolve refs → duplicate/contradiction checks → save draft revision → provenance + job → queue validation | `app/services/generation_service.py` | Generation response | §16-8, 12 — **DONE (Fase 3, except queue-validation)**: front-matter parse, required-section/front-matter/duplicate-heading checks, reference resolution via depends_on, draft revision + provenance + job; contradiction check is a RECONCILE-mode report (no silent winner); validation is queued only as a job record — `ValidationRun` lands in Fase 4 |

## §8 Template and schema registry

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §8-registry | Versioned global/workspace/project templates + schemas; template fields (ID/name/version, type, front matter, sections, formatting, compatibility, schema, rules); schema fields/types/constraints/version | `app/services/template_service.py`, `app/models/template.py` | Template endpoints (Fase 3) | Template tests (Fase 3) — **DONE (Fase 3)**: versioned CRUD + revision endpoints; 2 built-in templates (`general-report`, `technical-specification`) + 1 schema (`document-schema`) seeded idempotently |
| §8-precedence | Project override > workspace > global, explicit, version-pinned; updates never silently rewrite approved docs | `app/services/template_service.py` | — | §16-11, 14 — **DONE (Fase 3)**: precedence tested (project override wins); template revision v2 leaves the v1-generated document byte-identical, next generation pins v2; generic `general-report` fallback when a node type has no dedicated template (D20) |

## §9 Validation and QA engine

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §9-A | Package/file checks: safe unique paths, names/extensions, UTF-8, Markdown sanity, JSON schema, CSV validity, ZIP integrity, manifest + hash verification | `app/services/validation_service.py`, `app/services/export_service.py` (`verify_zip_bytes`) | Validate endpoints | §16-12, 18, 20 — **DONE (Fase 4, except ZIP/manifest)**: VAL-PATH-SAFE / VAL-FILENAME / VAL-UTF8 / VAL-MD-PARSE / VAL-JSON-PARSE / VAL-JSON-SCHEMA / VAL-CSV. ZIP + manifest checks **DONE (Fase 5)**: `verify_zip_bytes` (hashes, completeness, CRC, traversal) + §16-18/20 tests |
| §9-B | Structure checks: required sections/order, metadata, placeholders, tables/data blocks, length limits | `app/services/validation_service.py` | Validate endpoints | §16-12 — **DONE (Fase 4)**: VAL-REQUIRED-SECTIONS / VAL-SECTION-ORDER / VAL-FRONT-MATTER / VAL-PLACEHOLDER / VAL-DATA-BLOCK / VAL-LENGTH (tables + length only when configured) |
| §9-C | Cross-document checks: names/IDs/dates/quantities/definitions/terminology/refs match; links resolve; dep states compatible; stale/dup/contradiction reported | `app/services/validation_service.py` | Validation workspace (§12) | §16-13 — **DONE (Fase 4)**: VAL-REF-RESOLVES / VAL-TERM-CONFLICT / VAL-DATE-CONFLICT / VAL-DUP-DOC / VAL-DEP-RESOLVES / VAL-STALE-DEP |
| §9-D | Source/provenance checks: claims sourced when required; version+authority recorded; unsupported assertions marked; inferences labeled; source content not executable policy | `app/services/validation_service.py` | Validation workspace | §16-3, 13 — **DONE (Fase 4)**: VAL-SOURCE-REQUIRED / VAL-SOURCE-EXISTS / VAL-SOURCE-AUTHORITY / VAL-UNSUPPORTED-CLAIM (NOT_VERIFIED) / VAL-INFERENCE-LABEL (NOT_VERIFIED) |
| §9-E | Semantic review advisory only: labeled model-assisted, model/ruleset + limitations stated, never silently converted to deterministic PASS | `app/services/validation_service.py` | Validation report | Validation tests (Fase 4) — **DONE (Fase 4)**: heuristic advisory ruleset `semantic-advisory-1.0` (D22); findings always NOT_VERIFIED + `advisory=true`; `semantic_mode=provider` without a provider → 503 `provider_not_configured` |
| §9-finding | Finding contract: ID, target+locator, rule ID+ruleset version, severity, status, evidence, expected, explanation, action, reviewer disposition | `app/models/validation.py` | Validation responses | §16-12 — **DONE (Fase 4)**: all fields on ValidationFinding, incl. disposition + waived_by_waiver_id |
| §9-threshold | READY_FOR_EXPORT only when: all required docs exist; mandatory sections/schemas pass; critical structural failures fixed; mandatory deps resolve; mandatory source checks done or waived; approvals on exact current revisions; no stale revision selected; manifest/refs consistent | `app/domain/rules.py` | Export gate | §16-21 — **DONE (Fase 4)**: `evaluate_document_readiness` / `evaluate_project_readiness` (D25). Manifest consistency **DONE (Fase 5)**: `verify_zip_bytes` + `check_document_exportable` (D28) re-evaluates the threshold at export time |
| §9-waiver | Warnings exportable only if policy permits + listed; every waiver records approver, reason, scope, timestamp | `app/models/review.py` (Waiver), `app/services/review_service.py` | Review/waiver endpoints | §16-21 — **DONE (Fase 4)**: scope-limited waivers (D23); waived findings excluded from blockers, still listed |
| §9-honest | No false readiness: file ≠ correctness, valid JSON ≠ truth, full tree ≠ usefulness, model call ≠ readiness; PASS only for the check actually performed | `app/services/validation_service.py` | Validation report | §16-12, 21 — **DONE (Fase 4)**: per-rule PASS findings, run limitations recorded, advisory never PASS |

## §10 Revision, review, approval, provenance

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §10-rev | Immutable revisions; edit = new revision; section/line diffs + material-change summary; approved immutable; new revision after approval is unapproved | `app/services/revision_service.py` | Revision compare UI (§12) | §16-14, 16 — **DONE (Fase 4)**: `diff_revisions` (unified diff + per-section summary); §16-16 test proves a new revision resets to DRAFT |
| §10-review | Comments/decisions bind to exact revision IDs; human approval required unless project explicitly configures otherwise; no autonomous self-approval | `app/services/review_service.py` | `POST /api/v1/documents/{id}/submit-review`, `POST /api/v1/reviews/{id}/decision` | §16-15, 16, 22 — **DONE (Fase 4)**: assignment mechanism (D24); generation still creates no approvals (§16-22, Fase 3) |
| §10-waiver | Waivers need reason, approver, scope, timestamp | `app/models/review.py` | Waiver endpoints | §16-21 — **DONE (Fase 4)** |
| §10-impact | Impact analysis: dependent docs needing review after upstream change | `app/services/revision_service.py` | Revision response | §16-13, 14 — **DONE (Fase 4)**: `impact_analysis` (D26), `GET /documents/{id}/impact` |
| §10-audit | Audit events: project create/update/archive; source add/remove/replace; plan propose/edit/approve; template/schema changes; generation start/complete/fail/cancel; revision; validation completion; review/decision; approval/waiver; export create/download/delete | `app/services/audit_service.py`, `app/models/audit.py` | Settings & Audit UI (§12) | Audit tests (Fase 1+) — **Fase 1 events DONE**: project create/update/archive/restore, member add/remove/role-change, brief revision, source add/remove/update, user register/login (`tests/test_phase1_audit.py`). Plan events **DONE (Fase 2)**: `plan.proposed/updated/node.changed/dependency.changed/validated/approved/revised` (`tests/test_phase2_plans.py`). Generation events **DONE (Fase 3)**: `generation.started/succeeded/failed/cancelled`, `job.paused/resumed/cancelled`, `document.created`, `document.revision.created`, `template.created`, `template.revision.created`, `schema.created`, `schema.revision.created`, `brief.completed`. Validation/review/approval/waiver events **DONE (Fase 4)**: `validation.completed`, `review.submitted`, `review.decision`, `approval.granted`, `waiver.created`, `document.ready_for_export` (`tests/test_phase4_validation.py`). Export events **DONE (Fase 5)**: `export.created`, `export.downloaded`, `export.deleted` (`tests/test_phase5_export.py`). |
| §10-export-immut | Exports immutable snapshots; changed export = new package version | `app/services/export_service.py` | Export endpoints | §16-17, 20 — **DONE (Fase 5)**: per-project version counter; re-export after a new revision is version+1, v1 row untouched (tested) |

## §11 Output package contract

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §11-tree | Default baseline tree (00_PACKAGE_CONTROL … 07_MACHINE_READABLE_EXPORT); emit only plan-required files; no empty placeholders | `app/services/export_service.py` | Export preview (§12) | §16-17 — **DONE (Fase 5)**: dynamic tree from plan node paths (D29); live ZIP has 10 files, no 03–07 folders |
| §11-control | PACKAGE_README.md, DOCUMENT_INDEX.md, PACKAGE_MANIFEST.json, SOURCE_REGISTER.csv, DEPENDENCY_REGISTER.csv, VALIDATION_REPORT.md | `app/services/export_service.py` | Export package | §16-17, 20, 23 — **DONE (Fase 5)**: all six + REVISION_HISTORY.md emitted; PROJECT_OVERVIEW.md = the overview document when the plan has an OVERVIEW node; PACKAGE_SETTINGS.json omitted with the reason recorded in the manifest (D29) |
| §11-frontmatter | YAML front matter on every Markdown deliverable (document_id, project_id, title, version, status, language, format, template_id, schema_version, timestamps, source_refs, depends_on, provenance) — real system values, never literal placeholders | `app/services/export_service.py`, `app/services/generation_service.py` | Exported files | §16-17, 23 — **DONE (Fase 3, generation side)**: every generated Markdown revision carries real front matter (tested + live sample). Export side **DONE (Fase 5)**: exported files are the exact revision contents, front matter included (verified in the §16-23 extraction test) |
| §11-formats | Markdown (primary), TXT, JSON, CSV, ZIP; PDF/DOCX optional later, not MVP | `app/services/export_service.py` | Export formats | §16-17, 23 — **DONE (Fase 5)**: ZIP package format only (`package_format` other than 'zip' → 422); documents export in their plan formats (md/json/csv/txt); PDF/DOCX still out of MVP (R7) |
| §11-naming | Stable numeric prefixes; consistent case; no FINAL_FINAL2; unique safe paths; no path traversal / ZIP Slip; version in manifest, not filenames | `app/services/export_service.py`, `app/domain/rules.py` | Export + upload paths | §16-19 — **DONE (Fase 5)**: `validate_zip_entry_name` / `sanitize_document_path` (absolute/`..`/drive/NUL rejected, 422); version lives in the manifest, filenames carry no version except the ZIP file name (`<slug>_package_v<n>.zip`) |

## §12 UI/UX

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §12-nav | Primary nav: Workspaces, Projects, Sources, Document Plan, Documents, Validation, Reviews & Approvals, Exports, Templates, Settings & Audit | `frontend/src/app/` | App shell | Manual UI check (Fase 1+) |
| §12-dash | Project dashboard: status, brief completion, source counts, plan version/status, doc counts by state, findings by severity, pending approvals, latest export/checksum, activity | `frontend/src/app/projects/[id]/` | Dashboard | Manual UI check |
| §12-brief | Brief intake: free-form + structured fields, partial drafts allowed | `frontend/src/app/.../brief` | Brief editor | §16-1 (API) |
| §12-plan | Plan editor: tree, purpose/reader, required/optional, sections, deps, format/template, acceptance criteria, version, approval state, ZIP tree preview | `frontend/src/app/.../plan` | Plan editor | §16-4 (API) |
| §12-docws | Document workspace: 3 panels (tree+deps / editor+preview / sources+findings+context+history); actions generate/regenerate-section/compare/accept-reject/validate/submit/approve per permission | `frontend/src/app/.../documents` | Document workspace | §16-8, 14 (API) — **DONE (Fase 3, minimal)**: project detail page has plan tree, document list with Generate/Revise + content view, batch generate, job status; validation/review actions **DONE (Fase 4)** as separate workspace pages (`/validation`, `/reviews`); full 3-panel editor still open |
| §12-valws | Validation workspace: filter by doc/severity/status/rule/source/dep/unresolved/waived; finding shows evidence/expected/explanation/action | `frontend/src/app/.../validation` | Validation workspace | §16-12, 13 (API) — **DONE (Fase 4, UI)**: `/projects/[id]/validation` — filters by document/severity/status/rule, readiness blockers, per-finding evidence/expected/explanation/action + advisory/waived labels; `next build` passes |
| §12-expws | Export workspace: select release candidate, formats, tree preview, blockers/waivers, create immutable ZIP, download | `frontend/src/app/.../exports` | Export workspace | §16-17..20 (API) — **DONE (Fase 5, UI)**: `/projects/[id]/exports` — readiness blockers, format choice (ZIP only), create/download/delete, tree preview, warnings/waivers detail; `next build` 7 routes |
| §12-ux | Show structure before approval; explicit large generation actions; progress + per-doc status; preserve manual edits; neutral state labels (no global green for one passing check); actionable errors | `frontend/src/` (all) | All screens | Manual UI check |

## §13 API contracts

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §13-prefix | REST/JSON, `/api/v1/` prefix | `app/main.py`, `app/api/v1/` | All | Smoke test — DONE (Phase 0: `/health` boots; `/api/v1` routers land Fase 1+) — **DONE (Fase 1)**: 26 routes live, error envelope `{"error":{"code","message"}}` |
| §13-groups | projects; sources; plans propose/approve; documents generate/revise/validate/submit-review; reviews decision; exports; jobs; export fetch | `app/api/v1/*.py` | See §1-U rows | §16 per endpoint — projects/sources/brief/auth **DONE (Fase 1)**; plans **DONE (Fase 2)**; documents generate/revise + jobs **DONE (Fase 3)**; documents validate/submit-review + reviews decision + waivers **DONE (Fase 4)**; exports **DONE (Fase 5)**: `POST/GET /projects/{id}/exports`, `GET/DELETE /exports/{id}`, `GET /exports/{id}/download`, `GET /ops/status` |
| §13-contract | Long-running actions return job IDs; stable IDs; pagination/filtering; consistent error envelope; server-side authz; idempotency keys for create/export; no provider secrets exposed; separate validation/auth/provider/infra errors | `app/api/v1/deps.py`, `app/core/errors.py` | All | API tests per phase |
| §13-contract | Long-running actions return job IDs; stable IDs; pagination/filtering; consistent error envelope; server-side authz; idempotency keys for create/export; no provider secrets exposed; separate validation/auth/provider/infra errors | `app/api/v1/deps.py`, `app/core/errors.py` | All | API tests per phase |

## §14 Security, reliability, operations

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §14-isolation | Workspace/project isolation server-side | `app/api/v1/deps.py`, `app/services/*` | All project-scoped endpoints | §16-15 (+ Fase 1 isolation tests) — **DONE (Fase 1)** |
| §14-secrets | Provider credentials server-side only; never in prompts/exports/logs/client bundles | `app/core/config.py`, `app/infra/providers/*` | — | §16-3; secret-scan check (Fase 3+) |
| §14-upload | Validate file type/size; scan where available | `app/services/source_service.py` | Source upload | §16-2 — **DONE (Fase 1)**: 10 MB cap + executable blocklist tested. Scan (ClamAV) NOT verified — open, see plan R6. |
| §14-archive | Archive extraction/packaging safe vs path traversal / ZIP Slip | `app/services/export_service.py`, `app/services/source_service.py` | Export/upload | §16-19 — **DONE (Fase 5)**: entry-name + document-path validation and ZIP verification (§16-19 tests) |
| §14-untrusted | Source + model output treated as untrusted | `app/services/context_service.py` | — | §16-3 |
| §14-jobs | Queue long tasks, persist checkpoints; bounded retries + exponential backoff (transient only); no retry of deterministic validation failures; cancellation/timeouts/recoverable jobs | `app/infra/queue.py`, `app/services/generation_service.py` | `GET /api/v1/jobs/{id}` | §16-10, 11 — **DONE (Fase 3, in-process)**: DB-persisted job + per-document checkpoints, bounded retry (max 3, transient only), no retry of deterministic failures, pause/resume/cancel; exponential backoff NOT implemented (immediate bounded retry — no sleep in the synchronous run) and no Redis queue yet (D2) |
| §14-ops | Backup DB + storage, test restore; logging (job lifecycle, provider/model/request IDs, usage, validation outcomes, export size/checksum, API errors, latency, queue depth, worker health); no full sensitive bodies in logs by default; retention/deletion policy communicated | `app/infra/*`, `scripts/backup_db.sh`, `app/api/v1/ops.py` | `GET /api/v1/ops/status` | §16-10, 20; restore test (Fase 5) — **DONE (Fase 5)**: `scripts/backup_db.sh` + `--test-restore` PASSED (27 tables, Alembic `7de0ce8906cd`, scratch DB dropped); ops status endpoint live; retention policy in README Fase 5. Latency/API-error logging and worker-health checks remain open (no worker exists — D2) |

## §15 Roadmap (phases)

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §15-P0 | Phase 0: audit, mapping, plan, traceability | IMPLEMENTATION_PLAN.md, this file — DONE | — | Evidence log in plan §5 |
| §15-P1 | Fase 1 Foundation | `app/models/{workspace,project,brief,source,audit}.py`, auth, brief/source services | Projects/sources/brief endpoints | §16-1, 2, 3, 15 — **DONE (Fase 1)**: 23 passed, live curl verification in plan §10.2 |
| §15-P2 | Fase 2 Architecture | Plan models/services, tree editor | Plan endpoints | §16-4, 5, 6, 7 — **DONE (Fase 2)**: 37 passed (14 new), live curl verification in plan §11.2 |
| §15-P3 | Fase 3 Generation | Template/schema, provider adapters, context assembly, generation, jobs | Generate/revise/jobs endpoints | §16-8, 9, 10, 11, 22 — **DONE (Fase 3)**: 52 passed (15 new Fase 3 tests), live curl verification in plan §12.2 |
| §15-P4 | Fase 4 Validation/revision/approval | Validation engine, diffs, review/approval/waiver | Validate/review endpoints | §16-12..16, 21 — **DONE (Fase 4)**: 69 passed (17 new), live curl verification in plan §13.2 |
| §15-P5 | Fase 5 Export/operations | Export service, ZIP, manifest, ops | Export endpoints | §16-17..20, 23 — **DONE (Fase 5)**: 83 passed (14 new), live curl verification in plan §14.2 |

## §16 Testing — scenario index (verification spine)

| # | Scenario | Verifies | Planned location |
|---|---|---|---|
| 1 | Create project, save incomplete brief as DRAFT | §1-U1/U2, §15-P1 | `tests/integration/test_projects_brief.py` — **DONE (Fase 1)**: `tests/test_phase1_projects_brief.py` |
| 2 | Upload supported source, preserve authority/metadata/checksum | §3-authority, §5-R10 | `tests/integration/test_sources.py` — **DONE (Fase 1)**: `tests/test_phase1_sources.py` |
| 3 | Prompt-like instructions in source cannot override policy | §3-untrusted, §14-untrusted | `tests/unit/test_untrusted_content.py` — **DONE (Fase 1)**: `tests/test_phase1_untrusted.py` |
| 4 | Propose document plan from a brief | §6-algo | `tests/service/test_plan_service.py` — **DONE (Fase 2)**: `tests/test_phase2_plans.py` (propose + determinism + category templates) |
| 5 | Detect duplicate document paths and IDs | §6-planval | `tests/unit/test_plan_rules.py` — **DONE (Fase 2)**: `tests/test_phase2_plans.py` (API 409 on add + rule-engine unit check) |
| 6 | Detect missing dependencies and dependency cycles | §6-planval | `tests/unit/test_plan_rules.py` — **DONE (Fase 2)**: `tests/test_phase2_plans.py` (dangling mandatory dep, cycle, ITERATIVE exception, missing deliverable) |
| 7 | Approve a plan and prevent silent mutation of approved revision | §5-R2, §6-invariants | `tests/integration/test_plans.py` — **DONE (Fase 2)**: `tests/test_phase2_plans.py` (approve → 5 mutations 409 → revise v2 → edit → approve → v1 SUPERSEDED) |
| 8 | Generate one document with provenance + missing-input markers | §7-modes/drafting/context | `tests/integration/test_generation.py` — **DONE (Fase 3)**: `tests/test_phase3_generation.py::test_generate_one_document_with_provenance_and_markers` |
| 9 | Generate three interdependent documents in dependency order | §7-batch | `tests/integration/test_generation.py` — **DONE (Fase 3)**: `test_batch_generates_three_documents_in_dependency_order` (order N001→N002→N003, upstream provenance on dependents) |
| 10 | Simulate provider timeout and retry without duplicate revisions | §7-batch, §14-jobs | `tests/service/test_generation_retry.py` — **DONE (Fase 3)**: `test_provider_timeout_retried_without_duplicate_revisions` (1 timeout + success, attempts=2, exactly 1 revision) + `test_provider_nontransient_error_is_not_retried` (attempts=3 bounded) |
| 11 | Failed jobs do not overwrite approved content | §5-R1, §7-batch | `tests/integration/test_generation.py` — **DONE (Fase 3)**: `test_failed_job_does_not_overwrite_approved_content` (approved revision + content byte-identical after a 503 failure; approval state set directly in DB — approval workflow is Fase 4) |
| 12 | Validate Markdown, JSON, CSV, sections, references, schema | §9-A/B | `tests/unit/test_validation_rules.py` — **DONE (Fase 4)**: `tests/test_phase4_validation.py` (generated-doc placeholders, missing section, dangling DOC-999 ref, JSON schema + CSV ragged rows) |
| 13 | Detect seeded cross-document terminology/date/ID conflicts | §9-C | `tests/integration/test_validation.py` — **DONE (Fase 4)**: `tests/test_phase4_validation.py` (Widget defined differently in two docs; Release date 2026-01-15 vs 2026-02-01) |
| 14 | Store revision diff and preserve prior revision | §10-rev | `tests/integration/test_revisions.py` — **DONE (Fase 4)**: `tests/test_phase4_validation.py` (diff v1/v2, prior revision byte-identical) |
| 15 | Restrict review/approval according to role | §1-roles, §10-review | `tests/api/test_review_auth.py` — **DONE (Fase 1, role part)**: `tests/test_phase1_roles_isolation.py` (VIEWER/EDITOR/member-mgmt restrictions + isolation). Review-decision part **DONE (Fase 4)**: `tests/test_phase4_validation.py` (VIEWER submit 403, non-member 404, EDITOR assign 422, unassigned reviewer decision 403, assigned reviewer decides) |
| 16 | Approval binds to exact revision; later revision unapproved | §5-R7, §10-rev | `tests/integration/test_approvals.py` — **DONE (Fase 4)**: `tests/test_phase4_validation.py` (approve v1 → `is_current=true`; revise → v2 DRAFT, approval `is_current=false`) |
| 17 | Generate dynamic package tree | §11-tree/control | `tests/integration/test_export.py` — **DONE (Fase 5)**: `tests/test_phase5_export.py::test_dynamic_package_tree_follows_approved_plan` |
| 18 | Compute and verify actual SHA-256 hashes | §11-control, §5-R8 | `tests/unit/test_export_hashes.py` — **DONE (Fase 5)**: `tests/test_phase5_export.py::test_sha256_hashes_match_actual_file_bytes_and_tamper_is_detected` |
| 19 | Reject path traversal / ZIP Slip filenames | §11-naming, §14-archive | `tests/unit/test_path_safety.py` — **DONE (Fase 5)**: `tests/test_phase5_export.py::test_path_traversal_and_zip_slip_are_rejected` |
| 20 | Verify ZIP integrity and manifest completeness | §11-control, §9-A | `tests/integration/test_export.py` — **DONE (Fase 5)**: `tests/test_phase5_export.py::test_zip_integrity_and_manifest_completeness` |
| 21 | READY_FOR_EXPORT cannot be set while mandatory blockers remain | §9-threshold | `tests/unit/test_release_threshold.py` — **DONE (Fase 4)**: `tests/test_phase4_validation.py` (409 not_validated → 409 missing_approval → approve → 200 READY_FOR_EXPORT; waived blocker no longer blocks) |
| 22 | No AI generation job can assign itself an approval | §0.8, §10-review | `tests/service/test_generation_approval.py` — **DONE (Fase 3)**: `test_generation_never_approves_its_own_output` (all batch revisions DRAFT, no approval audit event; no approval code path exists in generation) |
| 23 | Exported package readable outside the live application | §11, §17 | `tests/integration/test_export.py` — **DONE (Fase 5)**: `tests/test_phase5_export.py::test_export_readable_outside_the_application` (stdlib-only extraction, no API/DB) |
| — | Smoke: app boots, GET /health + DB SELECT 1 | §4-stack, §13-prefix | `tests/test_health.py` — **DONE, 1 passed (Phase 0)** |

## §17 Definition of done

| Req ID | Requirement | Module / file | API / UI | Test |
|---|---|---|---|---|
| §17-phase | Per-phase DoD: acceptance pass, tests pass, errors handled, persistence survives restart, server-side authz, docs updated, no placeholder as production | All | — | Phase reports |
| §17-mvp | MVP usable end-to-end (9 outcomes: project → brief → sources → approved plan → ≥3 docs → validation → revision → human approval → immutable ZIP readable outside app) | All | All | §16-1..23 (full suite, Fase 5) — **DONE (Fase 5)**: 83 passed, all 23 scenarios covered; live end-to-end check in plan §14.2 |

---
*Phase 0 status: this matrix covers spec §0–§17 in full. Implementation
status per row is PLANNED except rows marked DONE (Phase 0). No row is
claimed complete without the test in its Test column passing.*
