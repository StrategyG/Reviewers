# Universal Agent Connection Engine (UACE) & Universal UI Agent Bridge (UUAB)

**Product:** Reviewers — Universal Document Generation MCP  
**Target branch:** `spec-v2-universal-document-mcp`  
**Workstream:** External agent and web-application connectivity  
**Roadmap classification:** ADOPTED — formal Phase 13 / V12 Workstream W16 / Execution Batch B17.  
**Implementation status:** PARTIALLY IMPLEMENTED — initial read-only browser runtime and authenticated HTTP MCP resource-server code exist; NOT CLOUD-DEPLOYED / NOT SITE-QUALIFIED.


## Roadmap adoption

UACE/UUAB is an adopted product roadmap workstream, formally included in:
- `docs/ROADMAP.md` — Phase 13.
- `docs/V12_ROADMAP.md` — Workstream W16.
- `docs/V12_EXECUTION_PLAN.md` — Execution Batch B17.

This specification is the authoritative design and acceptance reference for that workstream. It is not a draft proposal. Its implementation status is tracked separately from roadmap adoption. Initial runtime code exists, but the workstream remains incomplete until all code, tests, operational evidence and site qualification satisfy its exit criteria.

## 1. Objective

Enable a compatible MCP client (including ChatGPT Free where that client/account supports connecting to the Reviewers MCP server) to request work that Reviewers performs through its own controlled execution infrastructure.

Reviewers must support two distinct connection modes:

1. **Native Agent/Protocol Connection (UACE):** connect to external agents or services through an explicitly supported API, A2A endpoint, MCP server, or other documented protocol.
2. **Universal UI Agent Bridge (UUAB):** interact with a user-authorized web application through a Reviewers-owned isolated browser session when no suitable API/protocol is available and the site's rules permit the automation.

**Important boundary:** this feature does not expose or control ChatGPT's internal Cloud Browser. Reviewers runs and owns its own browser runtime. ChatGPT acts as the requesting MCP client; Reviewers authenticates the caller, authorizes the task, executes it, validates artifacts and returns evidence. A web UI driven by automation is not a native A2A endpoint and must be reported as a UI-automation integration.

## 2. Target architecture

```text
CHATGPT / OTHER COMPATIBLE MCP CLIENT
                 |
                 | MCP tools/resources
                 v
        REVIEWERS MCP GATEWAY
                 |
        AUTHN / AUTHZ / POLICY
                 |
        UACE CONNECTION MANAGER
          /                 \
         /                   \
 NATIVE PROTOCOL PATH     UNIVERSAL UI PATH
 API / A2A / MCP          Browser Task Contract
 Agent Cards              Domain / Action Policy
 Protocol Adapter         UI State Detector
         |                    |
 External Agent/API       BROWSER SESSION MANAGER
         |                    |
         |               ISOLATED BROWSER POOL
         |               (Reviewers-owned)
         |                    |
         |                SITE ADAPTER
         |                    |
         +---------+----------+
                   |
          TASK LIFECYCLE ENGINE
                   |
       ARTIFACT COLLECTOR / STORE
                   |
       CONTRACT + CONTENT VALIDATOR
                   |
         EVIDENCE / AUDIT LEDGER
                   |
        MCP RESULT / STATUS RESOURCE
                   |
          REQUESTING MCP CLIENT
```

Reviewers remains the system of record. External agents and browser pages are untrusted execution counterparts, not authorities over Reviewers project state.

## 3. Functional modules

| Module | Responsibility | Required controls |
|---|---|---|
| UACE Connection Manager | Create, update, test, disable and revoke connection profiles | Owner, scope, status, version, audit |
| Agent/Service Registry | Store identity, protocol, endpoint, capabilities and trust metadata | Verified endpoint, capability allowlist |
| Protocol Adapter Registry | Select API/A2A/MCP adapter by declared protocol | Versioned contract and compatibility tests |
| Agent Capability Router | Select eligible external agent by capability and policy | Required-skill threshold, health, permission |
| UUAB Browser Runtime | Allocate Reviewers-owned browser worker and isolated context | Per-task isolation, resource limits |
| Browser Session Manager | Create, resume, expire and revoke authorized sessions | Consent, encryption, opaque session IDs |
| Site Adapter | Implement UI selectors/actions for one tested site/workflow | Versioned selectors, site-specific tests |
| UI State Detector | Identify login, ready, loading, generating, error, result and unknown states | Fail-closed on unknown state |
| Browser Task Executor | Perform only approved actions from a task contract | Domain/action allowlists, timeout |
| Artifact Collector | Capture/download files that the user is authorized to obtain | Download allowlist, safe filenames |
| Artifact Verifier | Verify file existence, type, size, hash and association to task | Never infer success from UI text alone |
| Task Return Channel | Return status, artifact references and evidence to the calling client | Authenticated task ownership |
| Policy and Audit Service | Enforce policy, approvals and event recording | Least privilege, trace/correlation IDs |

## 4. Connection modes and selection policy

| Mode | Use when | Example | Limitation |
|---|---|---|---|
| API adapter | A supported, authorized API exists | Generation or document service API | API entitlement, quota and scope apply |
| A2A adapter | External agent publishes a compatible A2A endpoint | Specialist research or QA agent | Protocol compatibility and authentication required |
| MCP adapter | External system provides an MCP server | External tool server | MCP tools are not necessarily autonomous agents |
| UI browser adapter | No supported API/protocol is available, but UI automation is allowed | Google Flow web UI | UI changes, login, CAPTCHA, quota and site rules may block automation |
| Manual handoff | Automation is not allowed, unsafe or ambiguous | Login approval, CAPTCHA, ambiguous final submission | Requires user action |

The router must not silently fall back from an API to UI automation when policy or permissions disallow it. The user-visible execution mode must be explicit in the task record.

## 5. Connection profile contract

A connection profile stores configuration, not raw passwords or long-lived secrets.

Example:

```json
{
  "connection_id": "conn_google_flow_ui",
  "display_name": "Google Flow UI",
  "connection_type": "UI_BROWSER",
  "protocol": "REVIEWERS_UUAB_V1",
  "site_origin": "https://labs.google",
  "adapter_id": "google_flow_ui",
  "adapter_version": "0.1.0",
  "capabilities": [
    "video_generation_ui",
    "result_download_ui"
  ],
  "allowed_domains": [
    "labs.google"
  ],
  "allowed_actions": [
    "navigate",
    "inspect_state",
    "fill_generation_prompt",
    "select_supported_options",
    "start_generation",
    "capture_result",
    "download_user_authorized_result"
  ],
  "requires_user_session": true,
  "persistent_session_allowed": false,
  "status": "UNVERIFIED"
}
```

This is an illustrative profile only. The origin, supported actions, site selectors and capabilities must be verified against the actual product UI before an adapter is labeled qualified. Credentials must use a secret/session store and must never be embedded in this JSON, task prompts or logs.

## 6. Browser task contract

Every browser action is bounded by a persisted task contract.

Required fields:
- `task_id`, `project_id`, `requester_identity`, `connection_id`.
- `task_type`, `execution_mode`, `adapter_version`.
- Exact input artifact IDs/hashes and prompt/content payload references.
- Allowed domains and allowed actions.
- Expected UI state transitions.
- Expected output artifact type/count/constraints.
- Timeout, resource limit, retry classification and attempt cap.
- Human approval requirements and interruption policy.
- Evidence requirements and artifact validation contract.

The worker must reject a task with missing fields, unknown adapter version, unapproved domain/action, invalid input references or missing authorization.

## 7. Task and session lifecycle

### Browser session states

`NEW → PROVISIONING → AUTH_REQUIRED / READY → IN_USE → IDLE → EXPIRED / REVOKED / FAILED`

- `AUTH_REQUIRED` means the user must complete a sign-in handoff in the approved isolated browser.
- Session cookies/tokens must be encrypted at rest, scoped to a user/tenant and revocable.
- Persistent sessions are disabled by default; opt-in requires explicit user consent and retention policy.
- A session must not be shared between unrelated users or tasks unless an explicit, tested policy allows it.

### UI task states

`CREATED → POLICY_CHECK → READY → RUNNING → RESULT_DETECTED → ARTIFACT_CAPTURED → VERIFYING → SUCCEEDED`

Terminal/interrupt states:
- `BLOCKED`: policy, permission, CAPTCHA, authentication or unknown UI state requires intervention.
- `RETRYABLE`: classified transient failure and retry budget remains.
- `FAILED`: permanent error or retry budget exhausted.
- `CANCELLED`: explicit cancellation confirmed.
- `NOT_VERIFIED`: output or success cannot be proven.

A browser worker's UI success message is not equivalent to task success. The task is successful only after required artifact verification and validation pass.

## 8. ChatGPT client → Reviewers → Google Flow example

1. A compatible ChatGPT MCP client calls Reviewers with an approved video-generation request.
2. Reviewers authenticates the MCP caller and checks project/task permissions.
3. Planner creates a task with exact prompt, source/lock references, output contract and allowed browser actions.
4. UACE checks the connection profile and adapter qualification.
5. UUAB allocates an isolated Reviewers-owned browser session.
6. If sign-in is required, the task pauses at `AUTH_REQUIRED` for the user to authenticate directly; Reviewers must not ask the user to paste passwords into chat.
7. Browser worker checks the UI state and performs only allowed actions.
8. If CAPTCHA, access denial, unexpected UI or policy restriction appears, the task enters `BLOCKED` and asks for manual intervention; no bypass is attempted.
9. When a result is available, collector retrieves only user-authorized output files.
10. Verifier checks file existence, MIME/type, size, hash, metadata and task association; additional media QC can verify duration/resolution when available.
11. Reviewers persists evidence, artifact references and task state.
12. MCP client receives task status and verified artifact references. A successful UI click or generation submission is never reported as a completed video.

## 9. MCP surface proposal

Tool names are proposed contracts; implementation and naming must be confirmed during API design.

| Tool | Purpose |
|---|---|
| `uace_list_connections` | List caller-authorized connection profiles |
| `uace_create_connection` | Create a scoped connection profile |
| `uace_test_connection` | Test endpoint/site availability and adapter capability |
| `uace_revoke_connection` | Disable/revoke a connection and its sessions |
| `uace_discover_capabilities` | Read verified capabilities and trust metadata |
| `uuab_create_task` | Submit a bounded browser task |
| `uuab_get_task_status` | Read state, progress, blockers and attempt count |
| `uuab_request_user_handoff` | Pause and request user sign-in/approval/manual action |
| `uuab_cancel_task` | Cancel a running or queued browser task |
| `uuab_get_artifact` | Retrieve authorized artifact metadata/reference |
| `uuab_get_evidence` | Read task-bound execution evidence |

Read resources should expose connection health, task snapshots and evidence using explicit IDs. They must never return session cookies, passwords or secret values.

## 10. Security, privacy and policy requirements

- Authenticate every MCP caller and authorize every connection, task, artifact and session operation.
- Enforce user/tenant/project scoping in the service layer.
- Use least privilege and per-task browser contexts; block cross-session data access.
- Never request, store in prompts, expose or log raw passwords, cookies, access tokens or recovery codes.
- Use explicit user-controlled login handoff; never scrape credentials or reuse a browser profile without consent.
- Do not bypass CAPTCHA, MFA, paywalls, access controls, rate limits or site restrictions.
- Confirm target site's terms/policies and user authorization before enabling an adapter.
- Treat page content, downloaded files and DOM text as untrusted input; prompt-injection attempts cannot change task scope or policies.
- Apply allowlists for domains, navigation, downloads and browser actions; deny unknown actions by default.
- Require human approval for purchases, public submissions, destructive actions, account changes or other consequential external operations.
- Apply timeouts, concurrency caps, resource limits, malware/file scanning where appropriate and safe file handling.
- Minimize screenshots/DOM evidence; redact personal and secret data and enforce retention/deletion rules.
- Audit connection lifecycle, session handoff, browser actions, downloads, artifact verification and user approvals.

## 11. Reliability and acceleration

- Use the existing task DAG and worker orchestration; browser tasks are first-class tasks with explicit dependencies.
- Support queue priority, bounded concurrency, provider/site rate-limit awareness and backpressure.
- Use idempotency keys for task creation and safe action replay only where the site operation is known to be idempotent.
- Persist checkpoints for task state, last verified UI state and captured artifacts; do not blindly replay a non-idempotent submit action after crash.
- Retry only classified transient failures; unknown UI states and authentication/CAPTCHA barriers must block rather than retry blindly.
- Cache verified, immutable artifacts by hash; never reuse a stale UI state or session-derived output as current.
- Track queue wait, execution latency, success/block/failure rates, retry count, artifact verification failures and per-site adapter health.

## 12. Implementation roadmap

| Phase | Scope | Deliverables | Exit criteria |
|---|---|---|---|
| UACE-00 | Feasibility and policy | Supported client connection assumptions, target-site policy review, threat model, browser isolation design | Approved architecture and no unresolved policy blocker |
| UACE-01 | Connection registry | Connection profile schema, CRUD, ownership, versioning, revoke | Registry contract tests and tenant-isolation tests pass |
| UACE-02 | Native protocol adapters | Adapter interface for API/A2A/MCP endpoints, capability discovery and health | Adapter contract tests; unsupported protocol fails explicitly |
| UACE-03 | Browser runtime | Isolated browser pool, ephemeral context, resource/network limits | Parallel isolation, cleanup and resource-limit tests pass |
| UACE-04 | Session and user handoff | Encrypted session management, login handoff, expiry/revocation | No secret leakage; explicit user-consent and revoke tests pass |
| UACE-05 | UI adapter framework | Site adapters, selectors, state detector, safe action contract | Mocked UI state-transition and unknown-state tests pass |
| UACE-06 | Task lifecycle and worker | Async task states, progress, cancel, timeout, checkpoints and reconciliation | Separate worker E2E and crash/recovery tests pass |
| UACE-07 | Artifact collection and evidence | Secure downloads, file verifier, hash and evidence records | Invalid/missing/wrong-task artifact tests fail closed |
| UACE-08 | Security and governance | RBAC, domain/action policies, prompt-injection defenses, approval gates and audit | Adversarial, authorization and audit tests pass |
| UACE-09 | First site qualification | One explicitly selected website/workflow adapter, initially a constrained Google Flow workflow if permitted and technically feasible | Recorded end-to-end test on supported UI version; qualified only for that workflow |
| UACE-10 | Operations and scaling | Metrics, queue backpressure, concurrency controls, retention and runbooks | Load, failure, recovery and privacy tests pass |
| UACE-11 | Multi-client qualification | Test compatible MCP clients and native A2A/API adapters | Client/adapter matrix published with limitations |

## 13. Acceptance and release gates

UACE/UUAB must not be labeled production-ready until all applicable conditions pass:
1. Authenticated caller can create, test, revoke and use only authorized connections.
2. Browser contexts are isolated across users and tasks; automated tests prove no cross-session leakage.
3. Domain and action allowlists deny unapproved navigation/actions.
4. Site-injected instructions cannot expand scope, reveal secrets or bypass Reviewers policy.
5. Login handoff, CAPTCHA, MFA and unexpected states pause safely for user action.
6. Worker performs a real task through an isolated browser process and persists exact state transitions.
7. Cancellation, timeout, worker crash/recovery, duplicate submission and retry exhaustion are tested.
8. Artifact collector cannot access arbitrary local paths or unauthorized files; artifact verifier rejects missing/malformed/wrong-task results.
9. Evidence binds requester, connection, task, adapter version, permitted actions, artifact hash, validation and final status.
10. Security, privacy, site-policy and operational reviews approve the specific deployment.
11. Each site adapter is qualified independently; no claim of universal compatibility is made.
12. The ChatGPT MCP client connection path is tested for the actual supported client/account configuration; no claim of access to ChatGPT internal Cloud Browser is made.

## 14. Explicit non-goals and limitations

- UACE does not expose ChatGPT's internal Cloud Browser to Free users or other plans.
- Reviewers-owned cloud browser execution is a separate service requiring hosting, compute, storage, authentication, network egress controls and operations.
- Not every site permits or supports browser automation; some sites may require manual interaction or prohibit automated use.
- UI automation is inherently more fragile than a supported API or native A2A protocol.
- A2A protocol support does not make an arbitrary browser UI an A2A agent.
- Browser execution does not guarantee a provider will generate a result, honor a requested duration/format, or expose a downloadable artifact.
- This roadmap does not assert that Google Flow has an accessible public automation API or a stable supported UI automation contract.
- The first qualified release must name the exact site, UI workflow, supported actions and tested version.

## Current status

**PARTIALLY IMPLEMENTED / NOT CLOUD-DEPLOYED / NOT SITE-QUALIFIED.** The initial read-only Playwright runtime is implemented in `src/reviewers/browser_runtime.py`, with opt-in domain policy, ephemeral scoped sessions, bounded snapshot/screenshot, GET/HEAD-only HTTP requests, WebSocket denial, and a heuristic fail-closed UI state detector for auth/MFA/CAPTCHA/access-denied/unknown barriers. A dedicated OAuth-protected Streamable HTTP resource-server entry point is implemented but not connected to a live identity provider or deployed. Broad RBAC, tenant isolation, network egress enforcement, login handoff, write-capable site adapters, durable tasks, artifact verification and target-site qualification remain NOT IMPLEMENTED / NOT VERIFIED. The remainder of this document remains the architecture and acceptance target; the initial read-only runtime slice does not satisfy the UACE/UUAB production release gates. ChatGPT Free can potentially act as a client of Reviewers where its MCP connection support is available; actual access depends on client/account support, Reviewers deployment, caller authorization and site policy. It is not access to OpenAI's internal Cloud Browser.
