# Canonical Invariants

- Every project belongs to a workspace and has an immutable brief revision before planning.
- Requirements inferred by the system remain proposals until owner acceptance where material.
- Each plan version has unique document codes and normalized paths.
- Mandatory dependency graph is acyclic; dependencies resolve to pinned versions or declared policies.
- Document identity and document revision are distinct. Revisions are immutable.
- Generation run references explicit project, plan version, node, mode and context bundle.
- A completed generation run is not the same as validated, approved or released content.
- Approval binds to an exact revision or release ID.
- Validation findings retain rule, evidence/locator, severity, status and ruleset version.
- AI semantic review is advisory and cannot replace authorization or deterministic checks.
- Release manifests pin revisions and exports cannot mutate approved bodies.
- Tool calls validate authorization, arguments, state, concurrency and idempotency.
- Resources are read-oriented; prompts cannot bypass server enforcement.
- Use statuses consistently: PASS, FAIL, BLOCKED, NOT_VERIFIED, SUCCEEDED, APPROVED, RELEASED.
