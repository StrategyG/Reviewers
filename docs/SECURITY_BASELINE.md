# Security Baseline and Threat Model — V2

## Scope
Universal Document Generation MCP; current implementation baseline and planned HTTP-capable deployment. This is a preliminary threat model, not a completed security review.

## Trust boundaries
1. MCP client ↔ server/transport.
2. User-supplied brief/source documents ↔ parsing and planning.
3. Project database ↔ service layer.
4. Generated document content ↔ validator and release exporter.
5. Model/provider adapter ↔ external provider.
6. Local filesystem/export path ↔ runtime process.

## Threats and mitigations

| Threat | Impact | Required mitigation | Current evidence/status |
|---|---|---|---|
| Unauthenticated tool invocation in network deployment | data exposure/unauthorized mutation | transport authentication and deny-by-default authorization | NOT IMPLEMENTED / NOT VERIFIED |
| Actor identity supplied as arbitrary tool argument | privilege spoofing | actor identity from authenticated context; never trust raw actor parameter | NOT VERIFIED |
| Cross-project access by guessed IDs | unauthorized data access | service-level authorization and isolation tests | NOT VERIFIED |
| Prompt injection in imported documents | tool misuse, unsafe instructions | treat source text as data; isolate planning/model instructions; no privileged execution | PARTIAL |
| Path traversal in artifact/export paths | overwrite/read arbitrary files | path canonicalization, allowlisted root, safe filenames, tests | PARTIAL / NOT VERIFIED |
| Malicious/oversized source payload | resource exhaustion | size limits, parser isolation, timeout, quotas | NOT VERIFIED |
| Secrets leakage through logs | credential exposure | redaction, secret store/env, log scanning | NOT VERIFIED |
| Provider abuse/cost runaway | financial/resource loss | explicit opt-in, quotas, rate limiting, timeout, circuit breaker | NOT IMPLEMENTED |
| ZIP export traversal (Zip Slip) | extraction overwrite | validate archive entries; safe extraction; tests | NOT VERIFIED |
| DB injection/unsafe queries | data integrity | parameterized queries; test and review | PARTIAL |
| Release integrity drift | untrusted/modified deliverable | manifest hashes, immutable revision, validation snapshot | PARTIAL |
| Repeated task submission | duplicate work/data | idempotency keys and transaction-safe state transition | NOT VERIFIED |
| Concurrent updates | lost revision/update | optimistic concurrency or transactional serialization | NOT VERIFIED |
| Approval bypass | unauthorized release | enforced approval gates in service layer | NOT VERIFIED |

## Actor-role-permission baseline (proposed)

| Role | Read project | Write source/brief | Propose plan | Submit/approve plan | Generate/revise | Validate | Release/export | Admin/security |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Viewer | yes | no | no | no | no | read | read approved | no |
| Editor | yes | yes | yes | submit only | yes | request/run | no | no |
| Reviewer | yes | no | no | approve plan if assigned | no | review | approve release if assigned | no |
| Release manager | yes | no | no | no | no | review | release/export | no |
| Admin | configurable | configurable | configurable | configurable | configurable | configurable | configurable | manage access/config |

## Mandatory design rules
- Enforce permissions at the service/database boundary, not merely hide tools.
- Default deny for network-exposed deployments.
- Local stdio mode must explicitly document its trust assumptions.
- Separate authentication from authorization.
- Avoid trusting actor IDs provided in user-controlled request fields.
- Use audit events for authorization-sensitive mutations and approval/release events.
- Secrets must never be committed, included in generated artifacts, or logged.
- Imported content is untrusted and cannot change security policy.
- Do not claim security controls are implemented until tests demonstrate enforcement.

## Security implementation sequence
1. Confirm transport/deployment threat boundary and current authentication context.
2. Add service-level authorization primitives and project ownership/tenant mapping.
3. Apply permission checks to mutation, approval, release and export operations.
4. Add isolation/denial tests.
5. Add size limits, path controls, secret redaction and archive safety.
6. Run dependency/security scans and document unresolved risks.

## Status
**PRELIMINARY DESIGN ONLY — NOT IMPLEMENTED, NOT SECURITY CERTIFIED.**