# Architecture — Universal Document Generation MCP

## Design goal
Provide a universal, domain-neutral MCP server that converts a project brief, inputs and authorized sources into an approved dynamic document plan, generated document revisions, validation evidence and portable releases.

## Boundaries
MCP standardizes client/server capability exchange; this application's domain logic remains independent of any specific MCP host, chat product, downstream media platform or external agent.

## Core subsystems
1. Project/workspace and authorization
2. Brief revision and source registry
3. Requirement normalization and traceability
4. Dynamic document architecture engine
5. Document schema/template registry
6. Generation pipeline and provider gateway
7. Immutable context bundles and provenance
8. Validation/QA engine
9. Revision and dependency management
10. Approval and release management
11. Export/package renderer
12. Audit and observability

## Generation modes
- **SERVER_MODEL:** server calls a configured provider profile.
- **HOST_ASSISTED:** host/model creates content from an explicit task/context contract and submits output.
- **DETERMINISTIC_ONLY:** templates and deterministic transformations; no LLM inference.

## State and provenance
Each generation binds explicit project, plan-version, document-node, mode and context-bundle IDs. Drafts are immutable revisions. Runs, validation and approval are separate records and statuses.

## Dynamic planning
A plan consists of nodes with unique codes, output paths, purpose, intended reader, format, sections, source/requirement mapping, dependencies, acceptance criteria and approval policy. Mandatory dependency graph must be acyclic.

## Quality layers
File/syntax, schema, structure, requirement coverage, references/dependencies, canonical fact consistency and semantic advisory review. AI semantic review must not be represented as deterministic truth.

## Release
Release manifests pin exact revision IDs. Exports are immutable snapshots with generated manifests and SHA-256 checksums. Approval applies to exact revision/release IDs.
