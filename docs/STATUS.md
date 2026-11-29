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


## V2 execution audit update (2026-11-28)
- Added initial group-level evidence traceability audit: `docs/specification_v2/IMPLEMENTATION_TRACEABILITY_AUDIT.md`.
- Added execution batch plan: `docs/EXECUTION_PLAN.md`.
- Audit found a plan MCP resource defect: `get_document_plan` was referenced by the resource handler but not imported into the MCP server module. The import was corrected and a regression test added for reading the exact plan snapshot.
- Regression CI run 46166435104 completed successfully: MCP import check and pytest suite passed. This is evidence for the plan-resource regression fix only, not for the full V2 system.
- Full V2 implementation and production readiness remain **NOT VERIFIED**.


## Continued execution — Batch 2
- Added operational traceability matrix `docs/specification_v2/GRANULAR_TRACEABILITY_BATCH2.md` (26 grouped requirements; this is not yet one-to-one traceability for every detailed spec requirement).
- Expanded `docs/EXECUTION_PLAN.md` with implementation batches covering security, lifecycle, validation, revision impact, providers, reliability and evaluation.
- Added preliminary `docs/SECURITY_BASELINE.md` threat model and proposed role-permission matrix.
- Security baseline is design-only. Authentication/RBAC, isolation, and other listed controls are not asserted as implemented.
- Production readiness remains **NOT VERIFIED**.


## V12 roadmap continuation — Batch 0
- Added `docs/V12_ROADMAP.md` defining autonomous workstreams, gates, autonomy modes, sequence, and production gate.
- Added `docs/V12_EXECUTION_PLAN.md` with batch order and guardrails.
- Added `docs/V12_BATCH0_TRACEABILITY.md` mapping 27 numbered spec areas and supplemental schemas/contracts to implementation surfaces, evidence expectations, conservative status, and next actions.
- B0 documentation deliverables: **COMPLETE**.
- Atomic requirement mapping and code/test verification: **IN PROGRESS / NOT VERIFIED**.
- Test suite not executed during this documentation batch; no new code implementation is claimed.
- Autonomous execution and production readiness: **NOT VERIFIED**.


## Autonomous AI-agent execution readiness roadmap added
- Added `docs/AGENT_EXECUTION_READINESS_ROADMAP.md` with AR-01…AR-12 capability contracts and acceptance tests.
- Linked the twelve capabilities into `docs/V12_ROADMAP.md`, the general `docs/ROADMAP.md`, and `docs/V12_EXECUTION_PLAN.md`.
- Covered executable dependency-aware planning, real worker execution, deterministic non-AI operations, mandatory validation, bounded retries, checkpoint recovery, revision repair, dependency-aware consistency, persisted evidence, critical-action approval, audit history, and evidence-derived completion.
- This is a roadmap/backlog update only. No capability is newly claimed as implemented by this documentation change.
- Autonomous execution readiness: **NOT VERIFIED**.
- Production readiness: **NOT VERIFIED / NO-GO**.


## Updated baseline and engine grouping
- Recorded current baseline distinctions: deterministic operations and basic validation exist in part; retry/recovery are NOT VERIFIED; revision/dependency/provenance/audit/approval are PARTIAL; evidence-derived completion is NOT IMPLEMENTED / NOT VERIFIED.
- Grouped the capability backlog into seven engines: Executable Planning; Worker Execution; Validation & Deterministic; Retry & Recovery; Revision & Consistency; Evidence & Audit; Approval & Completion.
- Added grouping and baseline assessment to `docs/AGENT_EXECUTION_READINESS_ROADMAP.md`.
- No code implementation is claimed in this update. Autonomous readiness and production remain NOT VERIFIED / NO-GO.


## Universal Agent Connection / Cloud Browser Bridge roadmap added
- Added UACE and UUAB roadmap targets for native protocol and browser UI connection pathways.
- Includes scoped browser sessions, session revocation, policy checks, UI-state detection, task handoff, evidence, artifact verification, recovery, security/privacy, human intervention and site-specific qualification.
- Documentation update only; UACE/UUAB implementation status is NOT VERIFIED.

## UACE / UUAB roadmap addition
- Added `docs/UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md` covering native API/A2A/MCP adapters and a Reviewers-owned cloud browser / UI agent bridge.
- Scope includes connection registry, capability discovery, isolated browser runtime, session/login handoff, site adapters, UI state detection, task lifecycle, artifact capture/verification, security, evidence, and site-specific qualification.
- ChatGPT Free is considered only as a compatible MCP client where the actual client/account supports the connection. This does not grant access to ChatGPT's internal Cloud Browser.
- Google Flow is a candidate site workflow only; no live connection or compatibility is claimed. Site automation remains conditional on technical feasibility, authorization and applicable site policy.
- Feature status: **PLANNED / NOT IMPLEMENTED / NOT SITE-QUALIFIED**.
- Production readiness remains **NOT VERIFIED / NO-GO**.

- Added proposed UACE/UUAB MCP tools and read-resource contracts to `docs/MCP_INTERFACE.md`; these are interface proposals, not registered runtime tools yet.



## UACE / UUAB formally adopted into the roadmap

- UACE/UUAB is formally adopted as Phase 13 in `docs/ROADMAP.md`, Workstream W16 in `docs/V12_ROADMAP.md`, and Execution Batch B17 in `docs/V12_EXECUTION_PLAN.md`.
- Scope includes native API/A2A/MCP connection adapters and a separate Reviewers-owned cloud-browser/UI automation path.
- The browser runtime does not expose ChatGPT's internal Cloud Browser. Google Flow remains a candidate only; no site compatibility is claimed.

## UUAB browser runtime — initial code delivery (2026-11-29)
- Added `src/reviewers/browser_runtime.py`: opt-in Playwright Chromium runtime with one ephemeral browser process/context per session, explicit exact-host HTTPS allowlist, blocked off-allowlist HTTP(S) subresource requests, session owner scoping, idle TTL, concurrency cap, per-session action cap and explicit shutdown.
- Added read-only MCP tools: `uuab_create_browser_session`, `uuab_browser_navigate`, `uuab_browser_snapshot`, `uuab_browser_screenshot`, `uuab_close_browser_session`.
- Added optional `browser` dependency group and `docs/CLOUD_BROWSER_RUNTIME.md` deployment/configuration notes.
- Added fake-Playwright unit tests for domain policy, navigation, session ownership, snapshots, screenshot hash, network route blocking, capacity and action limits.
- Browser is disabled by default. Exact domains must be set in `REVIEWERS_BROWSER_ALLOWED_DOMAINS`.
- **Implemented scope is partial and read-only.** No click/fill/submit, downloads, persistent login, human handoff, queue/worker recovery, artifact verification or site adapter qualification.
- Existing project IDs provide only local namespace scoping; they are not authenticated caller identities. Current tools are appropriate only for the trusted single-user stdio deployment. Remote/public exposure is BLOCKED pending authentication, RBAC, tenant isolation and network egress controls.
- Unit tests use a fake browser backend. Actual Chromium launch, Docker isolation, cloud deployment, egress firewall, remote MCP transport and real-site compatibility are **NOT VERIFIED**.
- UACE overall remains PARTIAL / NOT PRODUCTION READY.

- UACE/UUAB is formally adopted as **Phase 13** in `docs/ROADMAP.md`, **Workstream W16** in `docs/V12_ROADMAP.md`, and **Execution Batch B17** in `docs/V12_EXECUTION_PLAN.md`.
- `docs/UNIVERSAL_AGENT_CONNECTION_ENGINE_ROADMAP.md` is the authoritative architecture and acceptance reference for this committed roadmap workstream, not a draft proposal.
- Scope includes native API/A2A/MCP connection adapters and a separate Reviewers-owned cloud-browser/UI automation path, including isolated sessions, worker execution, site adapters, human handoff, artifact verification, evidence, recovery, security and site-specific qualification.
- Implementation status: **PLANNED / NOT IMPLEMENTED / NOT SITE-QUALIFIED**. Roadmap adoption does not mean runtime capability exists.
- The browser runtime is owned by Reviewers and does not expose ChatGPT's internal Cloud Browser. Any Google Flow adapter requires separate feasibility, authorization, site-policy and end-to-end qualification.
