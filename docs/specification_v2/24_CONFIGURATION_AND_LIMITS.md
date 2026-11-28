# 24 — Configuration, Limits & Defaults

All limits are configurable per deployment/workspace/project where safe. Defaults below are starting values, not universal protocol requirements.

## 1. System configuration

| Setting | Purpose | Default policy |
|---|---|---|
| `MCP_PROTOCOL_VERSIONS` | Supported protocol versions | Pin only versions tested with selected SDK |
| `MCP_TRANSPORTS` | Enabled transports | `stdio` for local; Streamable HTTP for remote deployment |
| `GENERATION_MODES` | Enabled generation modes | Enable only configured/tested modes |
| `DEFAULT_MODEL_PROFILE` | Default provider profile | Null; do not invent provider config |
| `MAX_SOURCE_FILE_BYTES` | Upload size ceiling | Deployment-defined |
| `MAX_EXTRACTED_TEXT_BYTES` | Extraction ceiling | Deployment-defined |
| `MAX_CONTEXT_TOKENS` | Context ceiling | Provider profile-dependent |
| `MAX_OUTPUT_TOKENS` | Output ceiling | Provider profile-dependent |
| `MAX_DOCUMENTS_PER_BATCH` | Batch ceiling | Conservative configurable limit |
| `MAX_CONCURRENT_GENERATION_RUNS` | Worker concurrency | Deployment-defined |
| `MAX_RETRIES` | Transient retry ceiling | 2 by default |
| `MAX_EXPORT_BYTES` | Export size ceiling | Deployment-defined |
| `GENERATION_TIMEOUT_SECONDS` | Provider/job timeout | Provider profile-dependent |
| `IDEMPOTENCY_RETENTION_DAYS` | Duplicate protection window | Deployment-defined |
| `AUDIT_RETENTION_DAYS` | Audit record retention | Policy/legal-defined |

## 2. Project-level configuration

- project language and locale;
- default document format;
- accepted document types;
- mandatory approval gates;
- source authority policy;
- required provenance depth;
- maximum project generation budget;
- generation mode allowed;
- provider profile allowlist;
- output path naming convention;
- release validation ruleset;
- retention policy.

## 3. No silent defaults

Any default that affects output meaning, document scope, approval requirement, generation mode, provider selection, source authority, or release readiness must be visible to the project owner and stored with the relevant revision/run.

## 4. Limits behavior

When a limit is reached:
- stop or pause the affected operation;
- preserve completed work;
- record the exact limit and measured value;
- return a non-retryable or policy-retryable error as appropriate;
- provide a remediation path;
- do not silently truncate mandatory content.
