# 20 — Master Build Prompt for Coding Agent

You are implementing the **Universal Document Generation MCP Server (UDG-MCP)** from this specification directory. This is a domain-neutral MCP server for generating, validating, revising, versioning and exporting text-document packages. It is not tied to any host, chat application, industry, project, media-generation service or downstream platform.

## Execution rules

1. Inspect the existing repository and runtime before modifying files.
2. Read the complete specification directory, not only this prompt.
3. Create `REPOSITORY_AUDIT.md`, `REQUIREMENTS_TRACEABILITY.md`, and `IMPLEMENTATION_PLAN.md` before coding.
4. Implement a modular monolith with durable jobs; avoid premature microservices.
5. Keep the domain core independent of MCP SDK, web framework, provider SDK, and database session types.
6. Use MCP as the protocol boundary only. Do not assume the server can read the host's hidden model context or conversation history.
7. Implement explicit `SERVER_MODEL`, `HOST_ASSISTED`, and `DETERMINISTIC_ONLY` generation modes. Record the mode per generation run.
8. Make workflow state persistent and pass explicit IDs to every stateful tool. Never rely on connection-local state.
9. Implement tools/resources/prompts only when their contracts, authorization and tests are real.
10. Preserve immutable revisions, exact dependency versions, provenance and audit history.
11. Separate deterministic validation, semantic advisory review, human approval and export release.
12. Do not hardcode one document tree. Generate it from an approved project-specific document plan.
13. Never invent facts, IDs, citations, timestamps, hashes, approvals or test results.
14. Implement in roadmap order. Run tests after each phase. Fix defects before proceeding.
15. If a capability is not implemented or cannot be verified, expose `BLOCKED` or `NOT_VERIFIED`; do not simulate success.

## Required technical outcomes

- MCP server using supported protocol version/capabilities and at least one supported transport.
- Persistent projects, briefs, sources, requirements, document plans, documents, immutable revisions, generation runs, validation runs, approvals, releases and exports.
- Dynamic document architecture and document metamodel.
- Provider-neutral model gateway.
- Durable generation jobs with resumability and explicit run IDs.
- Source-aware bounded context assembly.
- Deterministic structural/schema/reference validation plus clearly labeled semantic review.
- Cross-document dependency and impact analysis.
- Human approval bound to exact revisions.
- Dynamic Markdown/JSON/CSV/TXT export and immutable ZIP package with manifest and SHA-256 checks.
- Protocol, unit, integration, security and end-to-end tests.

## First action

Start with Phase 0. Inspect the repository and this specification. Do not assume prior implementation exists. Produce a file-by-file plan and a requirement traceability matrix. Then implement the highest-priority missing phase and continue until the first usable end-to-end MVP or a genuine blocker is reached.

## Final report

Report exact files changed, architecture decisions, migrations, MCP tools/resources/prompts implemented, generation modes tested, tests and command results, export hash/ZIP verification, security findings, and all `PASS`, `FAIL`, `BLOCKED`, and `NOT_VERIFIED` items. Do not state that the application is production-ready unless the required gates have actually passed.
