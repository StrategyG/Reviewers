# Status — MVP 0.5.1

- Repository: StrategyG/Reviewers
- Working branch: spec-v2-universal-document-mcp
- Product: universal, domain-neutral, text-document generation MCP server.
- Implemented: project persistence; text source registry; requirements; deterministic and host-assisted dynamic plan intake; MUST requirement coverage gate; plan validation and approval; source-selected immutable context bundles; host-assisted generation submission; immutable revisions; baseline format/blueprint validation; exact-revision approval; release candidate; ZIP export with source/dependency registers, manifest, per-file SHA-256 and archive SHA-256.
- Release/export integration tests: added.
- MCP SDK compatibility: dependency constrained to mcp>=1.0.0,<2.0.0 because this branch uses the FastMCP v1 API.
- GitHub Actions now checks MCP server import before running tests; latest result must be read from Actions.
- Server-side model provider gateway: NOT IMPLEMENTED.
- Full semantic planning/validation: NOT IMPLEMENTED.
- Authentication/role authorization and multi-tenant isolation: NOT IMPLEMENTED.
- Remote HTTP transport and production hardening: NOT IMPLEMENTED.
- MCP resources: overview, exact plan version, context bundle, and documents.
- MCP prompts: brief analysis, context-bound drafting, and exact-revision review.
- Production readiness: NOT VERIFIED.
