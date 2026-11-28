# 03 — System Architecture

## 1. Architectural style

Implement a **modular monolith with durable background workers** as the initial architecture. Modules must have explicit interfaces and dependency direction. Extract services only when operational load, deployment isolation, or team ownership justifies it.

## 2. Logical architecture

```mermaid
flowchart TD
  HOST[Compatible MCP Host] --> CLIENT[MCP Client]
  CLIENT <-->|MCP JSON-RPC| SERVER[MCP Server Gateway]
  SERVER --> APP[Application Service Layer]
  APP --> AUTH[Identity & Authorization]
  APP --> ORCH[Document Workflow Orchestrator]
  ORCH --> INTAKE[Brief & Requirement Engine]
  ORCH --> ARCH[Document Architecture Engine]
  ORCH --> GEN[Generation Engine]
  ORCH --> VAL[Validation Engine]
  ORCH --> REV[Revision & Release Engine]
  GEN --> GATEWAY[Model Provider Gateway]
  GATEWAY --> PROVIDERS[Configured Model Adapters]
  APP --> REPO[Domain Repositories]
  REPO --> DB[(PostgreSQL)]
  APP --> STORE[Object/File Storage]
  ORCH --> QUEUE[Durable Job Queue]
  QUEUE --> WORKER[Background Workers]
  APP --> AUDIT[Audit & Observability]
```

## 3. Separation of responsibilities

- **MCP Gateway:** protocol parsing, capability registration, tool/resource/prompt dispatch, principal context. No business logic.
- **Application Services:** use cases, transactions, permission checks, idempotency, status transitions.
- **Domain Core:** document/project rules, state machines, invariants, dependency graph.
- **Generation Layer:** context assembly, provider adapter, output parsing, draft persistence.
- **Validation Layer:** deterministic rules, reference checks, optional semantic review.
- **Persistence Layer:** repositories, migrations, object storage, durable job storage.
- **Operations Layer:** audit, metrics, traces, job health, backup, rate/cost control.

## 4. Generation deployment modes

### Mode A — SERVER_MODEL

The server calls a configured LLM provider through a provider-neutral interface. This is the mode required for server-owned autonomous document-generation jobs. Provider credentials remain server-side.

### Mode B — HOST_ASSISTED

The server creates a bounded generation task and exposes its exact context, schema, and instructions. The MCP host/model generates the draft and submits it using a `submit_generated_document` tool. The server stores and validates it. The server does not claim to have run model inference itself.

### Mode C — DETERMINISTIC_ONLY

The server performs document planning from structured user input, template rendering, data transformation, validation, and export without an LLM. Useful for repeatable jobs and deployments without a model provider.

Modes may coexist per workspace or project. The selected mode must be recorded per generation run.

## 5. Internal execution boundary

The MCP tool call may create a durable run and return a run ID. Actual multi-document work occurs in background workers. Workers call domain services, not MCP tools through loopback. This avoids recursive tool invocation and keeps business logic independent of the transport.

## 6. Transaction boundaries

- Creating a project and its initial brief: one transaction.
- Approving a document plan: one transaction with validation of plan invariants.
- Creating a document revision: one transaction that inserts the revision and updates current-revision pointer using optimistic concurrency.
- Approving a revision: one transaction bound to exact revision ID.
- Export: freeze selected revision IDs first, then build files; persist export result and hashes only after package checks pass.
- Generation batch: each document result is committed independently with a run checkpoint; batch failure must not erase completed documents.

## 7. Concurrency

Use optimistic concurrency via revision numbers or ETags. A write must include `expected_version` or `base_revision_id`. If the current revision changed, return `REVISION_CONFLICT`; never silently overwrite.

## 8. Scaling path

Initial deployment: one API/MCP process, one worker process, PostgreSQL, and file/object storage. Scale workers horizontally when queue volume requires it. Keep database constraints and idempotency so duplicate workers do not create duplicate revisions.

## 9. Architecture invariants

- MCP layer depends on application interfaces; domain core does not depend on MCP SDK.
- Document generation never writes directly to exported files without revision persistence.
- Validation never edits target documents.
- Approval never occurs inside model generation.
- Export reads exact frozen revisions only.
- Provider-specific SDK types never leak into domain models.
