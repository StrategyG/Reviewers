# APEX Cloud Browser MCP — PRD v2.1 Integration & P0/P1 Status

- **Target Protocol:** MCP `2026-07-28` (Streamable HTTP stateless)
- **Implementation Phase in `StrategyG/Reviewers`:** P1 Control Plane (`app/cloud_browser_mcp/`) + Mock Provider (`MockBrowserProvider`) + Security/Contract Test Suite (`tests/test_cloud_browser_mcp.py`)
- **Production Readiness Status:** **NOT PRODUCTION READY** — P0 Discovery & Due Diligence, real Cloud Browser Provider PoC (connect-time egress proof), external WORM retention store, and Independent Audit Verifier sign-off are still required before real accounts/data.

## Implemented Components (`app/cloud_browser_mcp/`)

| Module | Responsibilities | PRD v2.1 Coverage |
| --- | --- | --- |
| `contracts.py` | 23 strict MCP Tool schemas (`additionalProperties: false`), `RiskTier` (`R0`–`R4`), `BrowserSessionState`, `JobState`, `HealthStatus`, `PrincipalContext`, SHA-256 `ToolSchemaRegistry` | Sections 8, 9, 10, 11, FR-001–FR-022 |
| `security.py` | `OAuthTransportGuard` (PKCE S256, exact redirect, issuer/audience/Origin), `EgressGuard` (connect-time IPv4/IPv6/metadata SSRF block), `ActionClassifier` (fail-closed `AMBIGUOUS_ACTION`), `ApprovalBroker` (canonical digest, trusted UI isolation, SoD, one-time nonce), `SecretBroker` (`secret_ref`), `DownloadQuarantine`, `redact_secrets` | Sections 8.4, 10.3, 11.6, 12, 14, FR-023–FR-032 |
| `engine.py` | `CloudBrowserControlPlane` (all 23 tools), `AuditLedger` (append-only hash chain, outbox, DLQ, WORM lock, fail-closed), `IndependentAuditVerifier`, `BrowserProviderAdapter`, `MockBrowserProvider`, `/live`, `/ready`, `/health/dependencies`, `register_cloud_browser_tools` | Sections 11, 15, 16, 17, 19.4, FR-027–FR-036 |
| `tests/test_cloud_browser_mcp.py` | Automated unit, contract, and negative security tests mapping mandatory scenarios `T-01`–`T-50` | Section 19.2 |

## Non-Goals & Anti-Regression Guardrails (Enforced)
- No stealth mode, fingerprint spoofing, CAPTCHA/MFA bypass, proxy rotation evasion, arbitrary JS/eval, or raw CDP passthrough.
- No blind retry on external write timeouts (`UNKNOWN_OUTCOME` + reconciliation required).
- `R3` high-impact actions disabled by default; `R4` actions denied by policy.

## Open Decisions Required Before Pilot/Production (P0 Exit Gate)
1. **ADR-001:** Cloud Browser Provider selection, runtime region, and verified pricing model (must pass Section 14.7 connect-time egress hard gates).
2. **ADR-002:** MCP SDK version pin and host compatibility profile (`2026-07-28`).
3. **ADR-003:** Production OAuth issuer allowlist, registered exact redirect URIs, scopes, and resource audience.
4. **ADR-004:** Browser worker sandbox isolation, egress proxy topology, and network quotas.
5. **ADR-005:** Managed PostgreSQL HA, Redis/outbox queue, private object store, and KMS/Vault separation.
6. **ADR-006:** Data residency, DPA, subprocessor list, retention TTLs, and deletion propagation workflow.
7. **ADR-007:** Pilot SLO baseline, 5-session concurrency cap, budget hard cap, and RTO/RPO drill schedule.
