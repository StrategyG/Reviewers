# Universal Document Generation MCP

A domain-neutral MCP server specification for dynamic, structured, traceable document generation and lifecycle management.

## Scope
- Brief intake and requirements traceability
- Dynamic document architecture and dependency planning
- Generation modes: SERVER_MODEL, HOST_ASSISTED, DETERMINISTIC_ONLY
- Context bundles, provenance, revisions and validation
- Approval gates and immutable releases
- Markdown, JSON, CSV, TXT and ZIP export contracts

## Status
MVP document-generation workflows are implemented in part. The repository is not production-ready; see [Status](docs/STATUS.md) for evidence and known gaps.

## Optional UUAB browser runtime
An initial opt-in, read-only Playwright runtime is available for trusted single-user stdio use. It requires an exact HTTPS hostname allowlist and is not a cloud-deployed service. See [Cloud Browser Runtime](docs/CLOUD_BROWSER_RUNTIME.md).

## Documents
- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Core invariants](docs/INVARIANTS.md)
- [MCP interface](docs/MCP_INTERFACE.md)
- [Master implementation prompt](docs/MASTER_BUILD_PROMPT.md)
- [Status](docs/STATUS.md)
