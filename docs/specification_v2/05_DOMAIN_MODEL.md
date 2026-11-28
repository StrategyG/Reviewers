# 05 — Domain Model & Persistence Entities

## 1. Entity inventory

| Entity | Identity | Key relationships |
|---|---|---|
| Workspace | `workspace_id` | owns projects, members, templates |
| Principal | `principal_id` | member of workspaces |
| Project | `project_id` | has brief, sources, plans, documents, runs, releases |
| ProjectBrief | `brief_id` | belongs to project |
| BriefRevision | `brief_revision_id` | immutable revisions of brief |
| Requirement | `requirement_id` | extracted from brief/source; traced to documents |
| Source | `source_id` | belongs to project; has extraction/locator records |
| SourceSegment | `segment_id` | belongs to source; selected in context bundles |
| DocumentPlan | `plan_id` | belongs to project |
| PlanVersion | `plan_version_id` | immutable plan revisions |
| DocumentNode | `node_id` | belongs to plan version; defines expected document |
| Document | `document_id` | logical document identity |
| DocumentRevision | `revision_id` | immutable content revision |
| DocumentSection | `section_id` | stable section identity inside document lineage |
| Dependency | `dependency_id` | upstream/downstream document or section relation |
| Template | `template_id` | has immutable template versions |
| TemplateVersion | `template_version_id` | content and rendering contract |
| Schema | `schema_id` | has immutable schema versions |
| SchemaVersion | `schema_version_id` | JSON Schema or domain schema |
| ContextBundle | `context_bundle_id` | exact inputs selected for generation/validation |
| GenerationRun | `generation_run_id` | project and target document/node |
| GenerationAttempt | `attempt_id` | one provider/host-assisted attempt |
| ValidationRun | `validation_run_id` | target revision/plan/release |
| ValidationFinding | `finding_id` | belongs to validation run |
| Review | `review_id` | target exact revision/plan |
| Approval | `approval_id` | exact target and decision |
| Waiver | `waiver_id` | exact rule/finding and authorized reason |
| Release | `release_id` | frozen set of approved revisions |
| ExportPackage | `export_id` | release and output files |
| AuditEvent | `event_id` | actor/action/target/time |

## 2. Key relationships

- Workspace 1:N Project.
- Project 1:N BriefRevision, Source, Requirement, DocumentPlan, Document, GenerationRun, Release.
- DocumentPlan 1:N PlanVersion.
- PlanVersion 1:N DocumentNode.
- Document 1:N DocumentRevision.
- DocumentRevision 1:N ValidationRun, Review.
- GenerationRun 1:N GenerationAttempt and 0:N resulting DocumentRevision.
- ValidationRun 1:N ValidationFinding.
- Release 1:N ReleaseItem; each ReleaseItem points to exactly one DocumentRevision.
- ExportPackage references exactly one immutable Release and its manifest.

## 3. Identity rules

Database primary keys must be UUID/ULID or equivalent collision-resistant opaque IDs. Human-readable IDs (such as `DOC-001`) are display identifiers only. Never recycle IDs. Every relation must be enforced by foreign keys or equivalent repository constraints.

## 4. Canonical facts

A canonical fact is a named, typed project value with:
- `fact_id`;
- `project_id`;
- `key`;
- `value_json`;
- `value_type`;
- `authority_source_id` or decision reference;
- `effective_from` and optional `effective_until`;
- `status` (`PROPOSED`, `APPROVED`, `SUPERSEDED`, `DISPUTED`);
- version and provenance.

Documents should reference canonical fact IDs for shared facts rather than copy mutable values into many independent fields. Export rendering may denormalize values for portability but must preserve `fact_id` provenance in machine-readable metadata when required.

## 5. Requirement model

Each requirement stores:
- stable ID;
- statement;
- category (`FUNCTIONAL`, `CONTENT`, `FORMAT`, `QUALITY`, `CONSTRAINT`, `SECURITY`, `DELIVERY`);
- priority (`MUST`, `SHOULD`, `COULD`, `WONT`);
- origin (`USER_EXPLICIT`, `SOURCE_DERIVED`, `INFERRED_PROPOSED`);
- source/brief locator;
- verification method;
- acceptance criteria;
- status (`OPEN`, `MAPPED`, `SATISFIED`, `FAILED`, `WAIVED`, `NOT_VERIFIED`).

Inferred requirements must be approved or explicitly accepted before they can become mandatory.

## 6. Document revision model

`Document` is a stable logical object. `DocumentRevision` is immutable and includes:
- `revision_id`, `document_id`, `revision_number`;
- `parent_revision_id`;
- content storage URI or content blob reference;
- content hash;
- metadata JSON;
- template/schema version IDs;
- plan/node version IDs;
- context bundle ID;
- generation run ID (nullable for manual revisions);
- author/actor ID;
- change summary;
- lifecycle status;
- creation timestamp.

The current revision pointer on `Document` is updated with optimistic concurrency. A previous revision is never edited in place.

## 7. Release model

A Release is a frozen manifest of exact revisions, plan version, source-register snapshot, validation runs, approvals, and waivers. It must not refer to a floating `latest` revision. If one document changes, create a new release candidate.

## 8. Database constraints

Required constraints include:
- unique `(project_id, document_code)` where document_code exists;
- unique normalized output path within a release;
- unique `(document_id, revision_number)`;
- unique `(plan_id, version_number)`;
- foreign keys for all dependencies and provenance relations;
- check constraints for enumerated states;
- no self-dependency;
- no duplicate release item for the same document unless multi-variant output is explicitly modeled.

Dependency cycles require graph validation in application logic because simple foreign keys cannot prevent cycles.
