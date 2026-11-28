# MCP Resource Contracts

Resources are read-oriented snapshots. The server must check authorization on each read and must not mutate state when serving a resource.

| URI template | Content | Required query/identity rule |
|---|---|---|
| `udg://projects/{project_id}/overview` | Project summary, state and current plan | Explicit project ID |
| `udg://projects/{project_id}/brief/{brief_revision_id}` | Exact brief revision | Exact revision ID |
| `udg://projects/{project_id}/requirements` | Requirement list and coverage status | Pagination for large sets |
| `udg://projects/{project_id}/sources` | Source register metadata | Do not expose unauthorized file content |
| `udg://projects/{project_id}/plans/{plan_version_id}` | Exact plan version and nodes | Exact plan version |
| `udg://projects/{project_id}/documents` | Document index | Pagination/filtering |
| `udg://projects/{project_id}/documents/{document_id}/revisions/{revision_id}` | Exact document revision | Exact immutable revision |
| `udg://projects/{project_id}/validation/{validation_run_id}` | Exact validation report | Exact run ID |
| `udg://projects/{project_id}/releases/{release_id}/manifest` | Frozen release manifest | Exact release ID |

## Resource response requirements

Where supported by the SDK/protocol version, set the correct MIME type. Large content must be split into bounded resources or exposed through paginated tools. The URI must not imply that `latest` is immutable; when exposing a current pointer, return the resolved revision ID in the resource metadata/body.

## Snapshot rule

A resource read returns one internally consistent snapshot. Do not compose a response from mixed revisions while a concurrent update is in progress. Use transaction snapshots or resolve exact revision IDs before rendering.
