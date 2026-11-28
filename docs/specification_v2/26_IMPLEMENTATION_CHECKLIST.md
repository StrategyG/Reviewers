# 26 — Implementation Checklist

All items begin as `NOT_STARTED`. Change to `PASS` only with code/test evidence.

## Protocol and MCP
- [ ] MCP server identity and version configured
- [ ] Protocol version negotiation tested
- [ ] Supported transport(s) tested
- [ ] Tools registered with input schemas and clear descriptions
- [ ] Resources registered and read authorization tested
- [ ] Prompts registered (if enabled)
- [ ] Capabilities accurately advertised
- [ ] Tool listing deterministic for stable authorization scope
- [ ] Explicit IDs used for stateful operations

## Domain foundation
- [ ] Project/workspace/principal model
- [ ] Brief revisions
- [ ] Source registry and extraction state
- [ ] Requirement registry and traceability
- [ ] Canonical facts registry
- [ ] Document plan and plan versions
- [ ] Document metamodel
- [ ] Immutable document revisions

## Generation and context
- [ ] SERVER_MODEL mode
- [ ] HOST_ASSISTED mode
- [ ] DETERMINISTIC_ONLY mode
- [ ] Model provider adapter interface
- [ ] Context bundle persistence and provenance
- [ ] Template/schema registry
- [ ] Single document generation
- [ ] Section regeneration
- [ ] Dependency-ordered batch generation
- [ ] Durable run state and bounded retry

## Validation and revision
- [ ] File/syntax/schema validation
- [ ] Document structure validation
- [ ] Requirement coverage validation
- [ ] Reference/dependency validation
- [ ] Canonical fact validation
- [ ] Semantic advisory review label
- [ ] Cross-document defect report
- [ ] Revision diff and optimistic concurrency
- [ ] Impact analysis
- [ ] Approval tied to exact revision

## Release and export
- [ ] Release candidate composition
- [ ] Mandatory gate enforcement
- [ ] Dynamic package tree
- [ ] Document index
- [ ] Requirement/source/dependency registers
- [ ] Validation report
- [ ] Manifest from actual files
- [ ] Actual SHA-256 calculation and verification
- [ ] ZIP integrity and safe extraction check
- [ ] Immutable export record

## Security and operations
- [ ] Project/workspace isolation
- [ ] Server-side role enforcement
- [ ] Provider secret isolation
- [ ] Prompt-injection treatment for sources
- [ ] Upload/path/ZIP safety
- [ ] Idempotency and concurrency tests
- [ ] Structured logs and correlation IDs
- [ ] Worker recovery and cancellation
- [ ] Backup and restore test
- [ ] Compatibility test with at least two MCP clients where practical
