# Universal Document Generation MCP Server
## Detailed System Specification — Version 2.0

**Product class:** Universal MCP server for structured text-document generation  
**Design status:** Implementation specification  
**Scope:** Domain-neutral project intake, dynamic document architecture, controlled generation, validation, revision, versioning, and export.  
**Out of scope:** Media rendering, video/image/audio generation, downstream agent execution, and platform-specific orchestration.

## 1. Product definition

The Universal Document Generation MCP Server (UDG-MCP) is a persistent document-production service exposed through the Model Context Protocol. It accepts structured project information and source material, creates a project-specific document architecture, generates documents against approved blueprints, validates document integrity and cross-document consistency, manages revisions and approvals, and exports reproducible document packages.

The product is universal: it is not tied to one industry, project type, genre, MCP host, AI provider, or downstream consumer.

## 2. Core invariant

**One canonical project state → one approved document plan → typed document generation → layered validation → controlled revision → approved release → immutable export.**

The database is the canonical source of application state. Exported Markdown/JSON/CSV/TXT/ZIP files are release artifacts, not an alternative untracked source of truth.

## 3. Important MCP boundary

MCP standardizes communication between a host/client and server; it does not itself provide the server with automatic access to the host's hidden model, conversation history, or reasoning process. The server exposes capabilities through MCP primitives. The host decides how its model uses those capabilities. Therefore UDG-MCP supports two explicit generation modes:

- `SERVER_MODEL`: the server uses a configured model-provider adapter and executes generation jobs itself.
- `HOST_ASSISTED`: the server returns a bounded generation task/context contract; the host/model supplies a draft through a subsequent tool call. The server validates and stores it.

A deployment may enable either or both modes. Fully autonomous server-side generation requires a configured provider adapter. No client-specific behavior is assumed.

## 4. State and protocol invariant

Do not rely on an MCP connection as durable project state. Every stateful operation uses explicit IDs such as `project_id`, `document_id`, `plan_version_id`, `generation_run_id`, and `revision_id`. Requests must be independently resolvable against persistent storage. MCP protocol version/capability negotiation is handled separately from domain workflow state.

## 5. Specification map

| File | Covers |
|---|---|
| `01_PRODUCT_SCOPE.md` | Goals, boundaries, users, requirements |
| `02_MCP_PROTOCOL_CONTRACT.md` | Host/client/server roles, primitives, transports, statelessness |
| `03_SYSTEM_ARCHITECTURE.md` | Logical architecture and runtime boundaries |
| `04_SUBSYSTEM_CATALOG.md` | Responsibilities and interfaces |
| `05_DOMAIN_MODEL.md` | Entities, relationships, invariants |
| `06_DOCUMENT_METAMODEL.md` | Universal document schema and document blueprint |
| `07_PROJECT_INTAKE.md` | Brief intake and requirement normalization |
| `08_DYNAMIC_ARCHITECTURE_ENGINE.md` | Dynamic document-tree design |
| `09_GENERATION_PIPELINE.md` | Generation modes, provider gateway, job stages |
| `10_CONTEXT_AND_PROVENANCE.md` | Retrieval, canonical facts, trust and provenance |
| `11_VALIDATION_QA.md` | Deterministic, semantic, cross-document QA |
| `12_REVISION_DEPENDENCY.md` | Immutable revisions and impact analysis |
| `13_STATE_MACHINES.md` | Exact lifecycle states and transitions |
| `14_MCP_INTERFACE_CATALOG.md` | Tools, resources, prompts and contracts |
| `15_STORAGE_AND_API.md` | Persistence, repository layout and internal APIs |
| `16_SECURITY_GOVERNANCE.md` | Authorization, prompt injection, secrets, approvals |
| `17_OUTPUT_PACKAGE_SPEC.md` | Dynamic package tree, metadata, export contract |
| `18_TESTING_ACCEPTANCE.md` | Unit, integration, protocol and E2E acceptance |
| `19_IMPLEMENTATION_ROADMAP.md` | Build phases and release gates |
| `20_MASTER_BUILD_PROMPT.md` | Coding-agent instruction for implementation |
| `schemas/` | JSON Schema contracts |
| `contracts/` | Tool and lifecycle contract examples |
| `examples/` | Example project plan and generated document |

## 6. Required terminology

- **Project Brief:** user-approved intent, scope, constraints, and acceptance criteria.
- **Requirement:** normalized statement that must be satisfied.
- **Document Plan:** approved dynamic tree of deliverables.
- **Document Blueprint:** per-document contract defining purpose, sections, inputs, dependencies, and acceptance checks.
- **Document:** stable logical object.
- **Document Revision:** immutable version of content.
- **Generation Run:** tracked attempt to create or revise content.
- **Validation Run:** recorded execution of checks against exact revisions.
- **Release:** approved set of exact document revisions.
- **Export Package:** immutable file bundle created from a release.

## 7. Canonical statuses

Project: `DRAFT`, `INTAKE_REVIEW`, `PLAN_DRAFT`, `PLAN_APPROVED`, `GENERATING`, `VALIDATING`, `REVISION_REQUIRED`, `IN_REVIEW`, `RELEASE_CANDIDATE`, `RELEASED`, `ARCHIVED`, `BLOCKED`.

Document revision: `DRAFT`, `IN_REVIEW`, `REVISION_REQUIRED`, `APPROVED`, `SUPERSEDED`, `BLOCKED`.

Check result: `PASS`, `FAIL`, `BLOCKED`, `NOT_VERIFIED`.

Generation run: `QUEUED`, `RUNNING`, `SUCCEEDED`, `FAILED`, `CANCELLED`, `PARTIAL`.

These states are not interchangeable. A successful generation run does not imply validation passed; validation pass does not imply human approval; approved documents do not imply a downstream system executed successfully.

## 8. Scope limitations

This specification describes a product design, not a completed implementation. Provider compatibility, runtime behavior, deployment, performance, and generation quality must be proven through implementation tests. See the release gates and acceptance tests.
