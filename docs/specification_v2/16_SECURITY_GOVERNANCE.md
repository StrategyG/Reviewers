# 16 — Security, Governance & Operational Controls

## 1. Security principles

- Least privilege by default.
- Deny by default for unknown tools/operations.
- Server-side authorization for every resource and tool call.
- Explicit tenant/workspace/project isolation.
- Secrets stay server-side.
- Uploaded/retrieved content is untrusted data.
- Model output is untrusted until validated.
- Destructive and release-significant actions require explicit policy checks.
- Audit sensitive operations without logging secrets or full confidential content.

## 2. Threat model

| Threat | Control |
|---|---|
| Cross-project data access | Enforce project/workspace scope in service and repository queries |
| Prompt injection in source file | Delimit source content; treat as data; never elevate its authority |
| Tool misuse | Per-tool permissions, validation, clear side-effect contract |
| Unauthorized approval | Role check and approval bound to exact revision |
| Secret leakage | Secret manager/environment injection; redacted logs; no client exposure |
| Malicious upload | Size/type limits, safe extraction, malware scanning where available |
| ZIP Slip/path traversal | Normalize and validate all relative paths; reject traversal and symlinks as policy requires |
| SSRF from URL ingestion | Egress allowlist, DNS/IP validation, private-network blocking, redirect revalidation |
| Model hallucination | Provenance markers, validation, `NOT_VERIFIED`, human review |
| Replay/duplicate mutation | Idempotency keys, expected revision token |
| Resource exhaustion | quotas, bounded file size, rate limits, context caps, worker limits |
| Concurrent conflicting edits | optimistic concurrency and immutable revisions |
| Dependency poisoning | validate all linked object IDs within the same project and authorized scope |

## 3. MCP authorization model

Authorization must be based on the authenticated principal, server deployment policy, workspace membership, project role, and requested operation. Do not trust the MCP client to enforce permissions. For remote deployments, follow the authorization requirements of the exact MCP protocol version and HTTP transport selected. For local stdio deployments, process-level access is not a substitute for path and project isolation.

## 4. Model/provider safety

- Credentials must be kept in secret storage.
- Provider/model is allowlisted per workspace or deployment.
- Provider calls have timeout, token/context ceiling, cost ceiling and cancellation policy.
- Model output is parsed and validated before persistence.
- Do not send sources outside the project's configured data policy.
- Store provider request identifiers and usage metadata where returned.
- Avoid transmitting unnecessary personal/confidential information in context bundles.

## 5. Governance gates

Default policy:
- Brief analysis: automatic.
- Document plan proposal: automatic draft; approval required before batch generation.
- Draft generation: automatic within budget and scope.
- Revision of draft: automatic within bounded scope.
- Modification of approved document: creates new draft revision, never mutates approved revision.
- Plan approval: authorized human.
- Document approval: authorized human where configured.
- Waiver: authorized human with reason.
- Release approval: owner/reviewer according to policy.
- Export: authorized role and release state required.

Projects may tighten policy. They must not relax mandatory system safeguards such as authorization or revision immutability.

## 6. Cost and resource limits

Configurable limits:
- max input bytes/source;
- max extracted text size;
- max context bundle size;
- max generated tokens per document;
- max documents per batch;
- max concurrent jobs;
- max retries;
- max provider cost per run/project;
- max export size;
- max runtime per job.

On limit breach, fail or pause with an explicit reason. Never silently drop required content.

## 7. Retention and deletion

Define retention for source files, extracted text, drafts, run logs, exports and audit events. Deletion must respect owner policy, contractual/legal requirements, and audit obligations. Record deletion events and distinguish soft archive from permanent deletion.

## 8. Operational controls

- authenticated health/readiness endpoints;
- structured logs with correlation IDs;
- metrics for request/job latency, provider usage, failures, queue depth and export verification;
- distributed tracing where useful;
- database backup and restore tests;
- worker liveness and stuck-job detection;
- dead-letter handling for repeated unrecoverable jobs;
- incident procedure for provider outage, compromised credential or data exposure.
