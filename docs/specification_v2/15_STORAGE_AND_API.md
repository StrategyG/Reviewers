# 15 — Storage, Repository & Internal API Design

## 1. Storage responsibilities

- PostgreSQL: entities, relationships, state, revisions, approvals, validation findings, jobs, releases, audit records.
- Object storage: source files, large document bodies where configured, rendered packages, generated reports.
- Search index: extracted text and metadata; PostgreSQL full-text search is sufficient for MVP.
- Optional vector index: semantic retrieval; never the authority store.
- Durable queue: generation/validation/export jobs with checkpoints.

## 2. Repository interfaces

Define domain-facing repository contracts:
- `ProjectRepository`
- `BriefRepository`
- `SourceRepository`
- `RequirementRepository`
- `DocumentPlanRepository`
- `DocumentRepository`
- `RevisionRepository`
- `DependencyRepository`
- `TemplateRepository`
- `SchemaRepository`
- `GenerationRunRepository`
- `ValidationRepository`
- `ReviewRepository`
- `ReleaseRepository`
- `ExportRepository`
- `AuditRepository`

Domain services depend on interfaces, not direct ORM sessions.

## 3. Transaction rules

- Project + initial brief creation: atomic transaction.
- Plan approval: validate graph and requirement coverage before state transition.
- Revision creation: immutable insert + compare-and-swap current revision pointer.
- Review/approval: bind exact revision and persist decision + audit event atomically.
- Release creation: freeze exact revision set and source/dependency snapshots.
- Export completion: persist manifest only after files and hashes are verified.
- Batch generation: commit each document independently and checkpoint run state.

## 4. Idempotency

Mutating operations should accept `idempotency_key` where network retries could duplicate effects. Store key, principal, operation, request hash, and response/result reference. Reusing a key with a different request body must return `IDEMPOTENCY_CONFLICT`.

## 5. Concurrency

Use `expected_version` or `base_revision_id` for writes. A mismatch returns `REVISION_CONFLICT` and includes the currently valid revision reference. Do not use last-write-wins for documents, plans, or approvals.

## 6. Internal API boundaries

MCP handlers call application services. Background workers call the same application services directly. Do not invoke the MCP server from its own worker. This keeps protocol and domain execution separate.

## 7. File storage policy

- Store original source file separately from extracted text.
- Record MIME type, size, checksum, storage key, and extraction status.
- Sanitize paths and filenames.
- Never use client-provided path as a filesystem destination.
- Exports are built in a temporary isolated workspace and atomically moved after verification.
- Expire temporary files according to retention policy.

## 8. Database indexing

Index project/workspace foreign keys, state fields, revision lookups, created timestamps, document codes, dependency endpoints, run states, and audit target/time. Use unique constraints for IDs/codes/paths where required. Avoid excessive JSONB-only storage for fields used in joins, filters, authorization or state transitions.

## 9. Migration discipline

All schema changes use versioned migrations. Migrations must be tested against an empty database and a prior-version fixture. Destructive data migrations require backup and rollback/forward recovery plan.
