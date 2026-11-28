# 18 — Testing & Acceptance Specification

## 1. Test layers

- Unit tests: domain rules, schemas, state transitions, normalizers, renderers.
- Service tests: project/brief/document workflows with repositories.
- MCP protocol tests: initialize/discovery, listing, calls, resource reads, prompt retrieval where implemented, error handling, authorization.
- Integration tests: database, storage, queue, provider adapter.
- Security tests: project isolation, prompt injection, file/ZIP safety, secret exposure, SSRF if URL ingestion exists.
- End-to-end tests: brief → plan → generate → validate → revise → approve → export.
- Compatibility tests: selected independent MCP clients and supported transports.

## 2. Required test scenarios

### MCP protocol
1. Initialize and negotiate only supported protocol versions.
2. Advertise only implemented server capabilities.
3. `tools/list` is deterministic for unchanged authorization scope.
4. `resources/list/read` enforces access and resolves exact revision resources.
5. `prompts/list/get` returns configured prompts where enabled.
6. Tool calls with invalid schema inputs fail cleanly.
7. Reconnect/restart does not lose persisted project/job state.
8. Requests with unknown project IDs or unauthorized project IDs are denied without leaking existence where policy requires.

### Intake and architecture
9. Save incomplete brief as DRAFT.
10. Normalize atomic requirements with source locators.
11. Mark blocking ambiguity rather than inventing answer.
12. Propose dynamic document plan from a brief.
13. Detect duplicate paths, duplicate document codes, missing nodes and dependency cycles.
14. Require plan approval before batch generation.

### Generation
15. SERVER_MODEL fails explicitly when provider is not configured.
16. HOST_ASSISTED task includes exact context/schema and requires explicit submission.
17. DETERMINISTIC_ONLY produces only from supplied structured data/templates.
18. Provider timeout creates retryable failure without duplicate revisions.
19. Schema-invalid response is not persisted as approved or complete output.
20. Batch partial success preserves successful documents and reports PARTIAL.
21. Context bundle is immutable and tied to the run.

### Validation and revision
22. Validate Markdown front matter and required sections.
23. Validate JSON schema and CSV column contract.
24. Detect unresolved references and stale dependencies.
25. Detect known canonical fact conflicts.
26. Semantic review is marked advisory, not deterministic PASS.
27. Revision uses exact base revision and rejects stale concurrent update.
28. Approved revision remains immutable; new revision requires new approval.
29. Change impact identifies direct and transitive dependent documents.

### Release/export
30. Release cannot proceed with unresolved mandatory critical blockers.
31. Approval binds to exact revisions.
32. Export manifest is generated from actual output files.
33. Every SHA-256 hash verifies against packaged bytes.
34. ZIP integrity and safe extraction test pass.
35. Export package can be understood without server access.
36. No false `GENERATIVE_READY` status is issued when required checks are `NOT_VERIFIED`.

## 3. Minimum end-to-end acceptance scenario

Use a synthetic domain-neutral project brief requiring at least three interdependent documents. The scenario must:
1. create project and brief;
2. register at least two sources with different authority labels;
3. extract at least five atomic requirements;
4. propose a document plan with at least three dependent nodes;
5. approve the plan;
6. generate three documents using one supported generation mode;
7. seed one known defect (e.g. unresolved reference or conflicting defined term);
8. detect the defect with deterministic validation;
9. revise the affected document without altering unrelated revisions;
10. rerun validation;
11. obtain human approval for exact revisions;
12. create release and export ZIP;
13. verify manifest, source/dependency registers, hashes, and ZIP integrity.

## 4. Acceptance thresholds

- 100% of mandatory schema and state-transition tests pass.
- 100% of seeded critical defects are detected by the intended deterministic rules.
- No cross-project data leakage in authorization tests.
- No approved revision is mutated.
- 100% of manifest file hashes verify.
- 100% of exported paths pass traversal/symlink policy.
- Every non-tested criterion is reported `NOT_VERIFIED`, not silently skipped.

Semantic quality thresholds must be set per project and evaluated with human review or a documented labeled evaluation; do not claim universal semantic accuracy from a small test set.
