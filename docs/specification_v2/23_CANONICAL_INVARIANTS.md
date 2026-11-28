# 23 — Canonical Invariants & Cross-Subsystem Rules

This file is the authoritative list of invariants. A subsystem may add constraints but must not contradict these rules.

## 1. Project and brief invariants

- Every project belongs to exactly one workspace.
- Every project has at least one brief revision before a document plan is proposed.
- A brief revision is immutable once submitted for approval.
- Every approved brief revision identifies unresolved questions and assumptions.
- Requirements derived from inference remain proposed until owner acceptance.

## 2. Plan invariants

- Every plan version belongs to one project.
- Every document node has a unique node ID, document code and normalized output path within that plan version.
- Every required document has a purpose, reader, format, required sections (which may be an explicit empty list only for structured tables), and acceptance criteria.
- Every dependency references an existing node in the same plan version unless an explicitly supported external dependency type is used.
- Mandatory dependencies form a directed acyclic graph.
- Plan approval applies to one exact plan version.

## 3. Document invariants

- A document is a logical identity; a revision is immutable content.
- Every revision belongs to exactly one document and one project.
- Revision numbers increase monotonically within a document.
- Every generated revision links to one generation run and one immutable context bundle.
- A manual revision records its human actor and change request.
- A revision cannot be approved if a mandatory dependency is unresolved or stale.
- `APPROVED` revisions cannot be mutated.

## 4. Generation invariants

- Every generation run references explicit project, plan version, document node, mode, and context bundle.
- `SERVER_MODEL` requires an active provider profile.
- `HOST_ASSISTED` requires a prepared task and explicit submitted output.
- `DETERMINISTIC_ONLY` may use only declared deterministic transformation/template logic.
- A generation run's mode cannot change after it begins.
- A completed generation run is not equivalent to a validated document.
- Identical idempotency key + identical request returns the original run/result; same key + different request returns conflict.

## 5. Validation invariants

- Every validation run targets exact revisions or an exact plan/release version.
- Every finding has a rule ID, ruleset version, status, severity and evidence/locator or an explicit reason evidence is unavailable.
- Semantic AI review is labeled advisory.
- A validator does not alter the target content.
- A waiver does not erase the finding; it adds an authorized exception record.

## 6. Dependency and impact invariants

- All dependencies have declared type, direction, version policy and mandatory flag.
- A dependency graph is cycle-free for mandatory generation order.
- `PINNED_REVISION` dependencies never float to newer revisions.
- `APPROVED_CURRENT` dependencies can make downstream documents stale when upstream approval changes.
- Impact analysis must identify direct and transitive downstream items.
- Impact analysis proposes actions; it does not silently rewrite documents.

## 7. Approval and release invariants

- Approval binds to exact target and version/revision ID.
- The approver must have permission at decision time.
- Waiver requires reason, scope and authorization.
- Release items point to exact document revision IDs.
- Export packages are immutable snapshots.
- Export cannot alter approved document bodies.

## 8. MCP invariants

- Each tool call validates principal, arguments, project scope, domain state and concurrency/idempotency.
- State is resolved by explicit IDs from persistent storage.
- Resources are read-only.
- Prompts do not bypass server-side enforcement.
- Tool discovery is deterministic for a stable authorization scope.
- Advertised capabilities match implemented and tested behavior.

## 9. Universal status rules

- `PASS` = named check ran and passed.
- `FAIL` = named check ran and failed.
- `BLOCKED` = check/action could not proceed due to a prerequisite or policy gate.
- `NOT_VERIFIED` = evidence is insufficient or check was not run.
- `SUCCEEDED` = operation completed according to its operation contract; it does not imply QA/approval.
- `APPROVED` = authorized human approved an exact version/revision.
- `RELEASED` = a release has passed the defined release gate.

These terms must be used consistently across tools, resources, database, UI, and exports.
