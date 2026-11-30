# Universal Document Generation MCP

A domain-neutral MCP server specification for dynamic, structured, traceable document generation and lifecycle management.

## Scope
- Brief intake and requirements traceability
- Dynamic document architecture and dependency planning
- Generation modes: SERVER_MODEL, HOST_ASSISTED, DETERMINISTIC_ONLY
- Persisted generation runs and dependency-aware multi-document batches
- Deterministic templates/JSON/CSV plus provider-neutral server-model adapter contract
- Context bundles, provenance, revisions and validation
- Approval gates and immutable releases
- Markdown, JSON, CSV, TXT and ZIP export contracts
- Visual Storyboard & Start/End Keyframe Editor (adopted roadmap scope; planned, not implemented)

## Status
MVP document-generation workflows are implemented in part. The repository is not production-ready; see [Status](docs/STATUS.md) for evidence and known gaps.

## Optional UUAB browser runtime
An initial opt-in, read-only Playwright runtime is available. Local stdio tools are for a trusted single-user process. A separate `reviewers-browser-mcp` entry point supports authenticated Streamable HTTP as an OAuth resource server using an external identity provider; it is not an OAuth issuer or a deployed cloud service. Both modes require an exact HTTPS hostname allowlist. See [Cloud Browser Runtime](docs/CLOUD_BROWSER_RUNTIME.md).

## Documents
- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Core invariants](docs/INVARIANTS.md)
- [MCP interface](docs/MCP_INTERFACE.md)
- [Master implementation prompt](docs/MASTER_BUILD_PROMPT.md)
- [Generation Engine Implementation](docs/GENERATION_ENGINE_IMPLEMENTATION.md)
- [Visual Storyboard & Keyframe Editor Roadmap](docs/KEYFRAME_EDITOR_ROADMAP.md)
- [Status](docs/STATUS.md)
