# Master Build Prompt

Implement a domain-neutral Universal Document Generation MCP server from this repository specification.

## Non-negotiable principles
- MCP host/client/server separation; no assumptions about a specific host or chat product.
- Audit repository before implementation and report baseline evidence.
- Preserve existing behavior; work on a separate branch; do not overwrite main without explicit review.
- Agent/model output is not authority, truth, validator or approval.
- Durable state, explicit IDs, provenance, immutable revisions and idempotency.
- Do not claim success without actual tests/evidence. Use PASS, FAIL, BLOCKED, NOT_VERIFIED.
- No secrets in repository; no unrestricted provider calls; no autonomous approval.

## Build order
1. Audit and traceability.
2. MCP protocol and persistent domain foundation.
3. Sources and requirement traceability.
4. Dynamic document plan engine.
5. Generation modes and context/provenance.
6. Deterministic validation and advisory review.
7. Revision, dependency and approval workflow.
8. Immutable release/export and checksum verification.
9. Security, compatibility and recovery testing.

## Acceptance
Every phase must have implementation evidence, tests and explicit limitations. Specifications, endpoints, mock output or successful compilation alone do not prove end-to-end completion.
