# 22 — Architecture Decision Records

These decisions are baseline design constraints. An implementation may change them only through a documented decision record with rationale and migration impact.

## ADR-001 — Domain-neutral document model
**Decision:** Use a generic document metamodel and dynamic document plan rather than hardcoded industry templates.  
**Reason:** The product must support different project types without code changes to core orchestration.  
**Consequence:** More upfront schema and blueprint design; project-specific richness belongs in templates, schemas, and registries.

## ADR-002 — MCP is a protocol boundary, not the model runtime
**Decision:** The server exposes tools/resources/prompts and does not assume access to an MCP host's internal model or conversation.  
**Reason:** MCP separates host/client/server responsibilities and standardizes context/capability exchange.  
**Consequence:** Provide explicit server-model and host-assisted generation modes.

## ADR-003 — Persistent application state uses explicit IDs
**Decision:** All project and job state is stored persistently and referenced through explicit identifiers.  
**Reason:** MCP requests must not depend on implicit connection-local state.  
**Consequence:** Each follow-on tool call includes IDs such as `project_id` and `generation_run_id`.

## ADR-004 — Modular monolith first
**Decision:** Begin with a modular monolith and durable workers.  
**Reason:** It minimizes distributed-system complexity while preserving module boundaries.  
**Consequence:** Services may be extracted only when operational evidence justifies it.

## ADR-005 — Database is canonical source of truth
**Decision:** Document files are rendered artifacts from revisioned canonical data.  
**Reason:** Prevents drift between app state and exported files.  
**Consequence:** Direct edits to exported files must be re-imported as controlled revisions.

## ADR-006 — Immutable revisions and exact approvals
**Decision:** Never modify approved revisions in place; approvals bind exact revision IDs.  
**Reason:** Traceability, reproducibility and accountability.  
**Consequence:** Every material edit creates a new revision and may invalidate downstream approvals.

## ADR-007 — Deterministic checks are separate from semantic review
**Decision:** Schema/format/reference/state checks are code-based; LLM review is advisory.  
**Reason:** Model judgment is probabilistic and must not be confused with deterministic enforcement.  
**Consequence:** Findings include layer, method, ruleset and evidence.

## ADR-008 — Output tree is dynamic
**Decision:** Default packaging conventions do not mandate a fixed document tree.  
**Reason:** A small project may need few documents; a complex project may need many.  
**Consequence:** Architecture planning and acceptance coverage determine the output.

## ADR-009 — Export is an immutable release snapshot
**Decision:** An export references exact document revisions and actual file hashes.  
**Reason:** Reproducibility and integrity.  
**Consequence:** Any subsequent change creates a new release/export.
