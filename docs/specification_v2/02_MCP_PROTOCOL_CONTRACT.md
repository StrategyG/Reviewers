# 02 — MCP Protocol Contract

## 1. Protocol role

UDG-MCP is an MCP **server**. A compatible AI application is the **host**; the host's MCP client communicates with this server. The server exposes specialized document-generation capabilities and project resources. It does not assume a particular host, model, chat UI, or client runtime.

MCP standardizes protocol communication and capability exposure; it does not prescribe how a host uses an LLM or orchestrates its own model. The server must not assume it can inspect hidden host conversation state. [MCP architecture and scope](https://modelcontextprotocol.io/specification/2026-07-28/architecture).

## 2. Protocol baseline

For this design, target the official MCP specification version `2026-07-28` as the initial protocol baseline. The implementation must verify supported versions against the selected official SDK at build time and negotiate only versions it actually implements. Do not claim compatibility with an extension or feature merely because it appears in a newer draft.

The protocol uses JSON-RPC messages and separates data-layer primitives from transport. The current specification describes a stateless request model, version/capability metadata, and server features including tools, resources and prompts. [Specification overview](https://modelcontextprotocol.io/specification/2026-07-28) · [Architecture](https://modelcontextprotocol.io/specification/2026-07-28/architecture).

## 3. MCP primitives exposed

### Tools

Use tools for operations that perform an action or return a computed result. Examples: create a project, propose a document plan, generate a draft, validate a revision, approve a plan, export a release.

Tool requirements:
- stable, descriptive `snake_case` names;
- one main operation per tool;
- JSON Schema input contract;
- structured output where supported by the SDK/protocol version;
- explicit error codes and user-readable messages;
- explicit mutation/side-effect description;
- server-side authorization;
- idempotency for repeatable mutation calls where appropriate;
- deterministic tool listing order;
- no hidden state dependence on prior tool calls.

The tool list may be restricted by authorization scopes, but not change unpredictably as a side effect of an unrelated request. Tool hints/annotations are advisory metadata; authorization and safety checks must be enforced in application code. See [MCP Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools).

### Resources

Use resources for read-oriented project context: project overview, brief, document plan, document revisions, validation findings, source register, and release manifests.

Resource requirements:
- stable, documented URI scheme;
- explicit project/document/revision identifiers;
- read authorization on every request;
- pagination or bounded reads for large content;
- resource metadata including MIME type where applicable;
- no implicit mutation on read;
- return a current snapshot or explicit revision, not an ambiguous mixture.

Suggested URI patterns:
- `udg://projects/{project_id}/overview`
- `udg://projects/{project_id}/brief/{brief_revision_id}`
- `udg://projects/{project_id}/plan/{plan_version_id}`
- `udg://projects/{project_id}/documents/{document_id}`
- `udg://projects/{project_id}/documents/{document_id}/revisions/{revision_id}`
- `udg://projects/{project_id}/validation/{validation_run_id}`
- `udg://projects/{project_id}/releases/{release_id}/manifest`

### Prompts

Use MCP prompts for reusable user-invoked workflows, such as analyzing a brief or reviewing a document package. Prompts are convenience templates, not the authoritative policy engine. Their arguments must be explicit, and generated instructions must not supersede server authorization or project state rules.

## 4. Stateless protocol, persistent domain state

MCP protocol calls must be treated as independently resolvable requests. The application domain is persistent, but protocol connections are not the source of workflow memory.

Every state-dependent tool call must carry all required handles explicitly, e.g.:
- `project_id`;
- `brief_revision_id`;
- `document_plan_id` and `plan_version_id`;
- `document_id` and `base_revision_id`;
- `generation_run_id`;
- `validation_run_id`;
- `release_id`.

Never rely on “the project we were discussing earlier” unless the host supplies the explicit identifier or the authenticated user has an unambiguous selected-project context maintained by the application (and the tool contract makes that behavior explicit).

## 5. Long-running operations

Document batches may take longer than a normal tool response. Implement an application-level durable job model that works without optional protocol extensions:
1. `start_generation_run` returns `generation_run_id` and initial status.
2. `get_generation_run` returns current status and completed/failed document tasks.
3. `cancel_generation_run` requests cancellation.
4. `resume_generation_run` resumes eligible jobs.

If the negotiated MCP version and both parties support an appropriate Tasks extension, the implementation may expose it as an optimization. It must remain optional; core workflow durability cannot depend on extension support. Progress notifications may be used where available, but persistent status must be queryable by ID.

## 6. Transports

- `stdio`: recommended for local single-user integrations where the host launches the server process.
- `Streamable HTTP`: recommended for remotely hosted or multi-client deployments, with the authentication and transport requirements of the selected MCP specification version.

Do not build a custom transport in place of MCP. Do not assume every client supports every transport. Provide a deployment-specific compatibility matrix.

## 7. Authentication and authorization

- Local stdio deployments may use process-level trust and local configuration, but still enforce filesystem/project boundaries.
- Remote HTTP deployments must implement the authorization/security requirements for the selected MCP version and deployment model.
- Authenticate the principal and authorize every tool/resource operation.
- Scope access to workspace/project IDs.
- Never trust an ID supplied by the client without checking ownership/permission.

## 8. Error contract

Use protocol-level errors for invalid protocol operations and application-level structured errors for domain failures. Include stable error code, safe message, retryability, and correlation ID. Do not leak secrets, stack traces, full sensitive source text, or internal credentials.

Canonical application error shape:

```json
{
  "code": "DEPENDENCY_NOT_APPROVED",
  "message": "A required upstream document revision is not approved.",
  "retryable": false,
  "correlation_id": "req_...",
  "details": {
    "dependency_id": "dep_...",
    "required_revision_id": "rev_..."
  }
}
```

## 9. Capability disclosure

At initialization/discovery, advertise only features actually implemented. Do not claim support for resources subscriptions, notifications, elicitation, tasks, sampling, or extensions unless the server and deployment implement and test them. A capability may be disabled without breaking core document operations.

## 10. Protocol test requirements

Test initialize/discovery and version negotiation, tools/list, tools/call, resources/list/read, prompts/list/get where implemented, malformed JSON Schema arguments, authorization denial, stable ordering, explicit ID behavior across reconnects, cancellation, progress behavior, and compatibility with at least two independent MCP clients when practical.
