# 04 — Subsystem Catalog

| ID | Subsystem | Owns | Must not own |
|---|---|---|---|
| SS-01 | MCP Gateway | MCP capability registration and dispatch | Domain business rules |
| SS-02 | Identity & Authorization | Principals, scopes, role checks | Document content generation |
| SS-03 | Project Manager | Project settings and lifecycle | Document body truth |
| SS-04 | Brief Intake | Brief revisions and intake state | Silent requirement invention |
| SS-05 | Source Registry | Source metadata, authority, extraction state | Treating source text as system commands |
| SS-06 | Requirement Engine | Atomic requirements and traceability | Approval of its own extraction |
| SS-07 | Document Architecture | Document plan and node graph | Drafting all content in one step |
| SS-08 | Template/Schema Registry | Versioned templates and schemas | Mutating pinned historical versions |
| SS-09 | Context Assembly | Exact relevant context bundle | Unbounded project dump |
| SS-10 | Model Gateway | Provider adapter and model invocation | Authorization or final approval |
| SS-11 | Document Generator | Draft content and generation metadata | Release approval |
| SS-12 | Dependency Manager | Document dependency graph and freshness | Choosing conflicting facts silently |
| SS-13 | Validator | Structural, schema, reference and semantic findings | Modifying the document under review |
| SS-14 | Revision Manager | Immutable revisions and diffs | Destructive overwrite |
| SS-15 | Review/Approval | Human decisions and waivers | AI self-approval |
| SS-16 | Release Manager | Frozen release composition | Changing frozen content |
| SS-17 | Exporter | File rendering, manifests, hashes, ZIP | Rewriting source document content |
| SS-18 | Audit/Observability | Logs, metrics, traces, evidence references | Storing secrets in logs |

## 1. Required module contracts

Each subsystem must declare:
- public input/output DTOs;
- repository dependencies;
- domain invariants it enforces;
- errors it may raise;
- events it emits;
- security scope required;
- test suite and coverage target.

## 2. Dependency direction

Allowed dependency direction:

`MCP Adapter → Application Service → Domain Core → Repository Interface`

Infrastructure implements repository/provider/storage interfaces. Domain Core must not import MCP SDK, provider SDK, web framework, or database-specific session objects.

## 3. Required internal events

Minimum domain events:
- `ProjectCreated`
- `BriefRevisionCreated`
- `SourceRegistered`
- `RequirementsExtracted`
- `DocumentPlanProposed`
- `DocumentPlanApproved`
- `GenerationRunStarted`
- `DocumentDraftCreated`
- `ValidationCompleted`
- `RevisionCreated`
- `ReviewDecisionRecorded`
- `DocumentRevisionApproved`
- `ReleaseCreated`
- `ExportCompleted`

Events are persisted or reliably delivered through an outbox pattern when they trigger asynchronous work. An event does not by itself imply that a dependent operation succeeded.
