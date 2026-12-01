# MCP Tool Versioning (P7)

How GDE versions its MCP tools, how clients pin them, and how a
breaking change ships. The registry is `app/mcp/tool_versions.py`;
the manifest is the `get_tool_versions` MCP tool.

## Why versions ride in `meta`

The MCP protocol (`mcp==1.21.0`, `mcp.types.Tool`) has **no
`version` field** on tools and no version negotiation. FastMCP
1.21 does accept `meta: dict` on `@mcp.tool()` (verified from the
decorator signature), so every tool carries:

```json
{"tool_version": "1.0.0", "status": "stable"}
```

in its `meta`, visible to any client via `list_tools`. A deprecated
tool additionally carries `deprecated_since`, `replaced_by` and
`removal_version`. There is no server-side enforcement of a pin —
pinning is a client-side compatibility check (see below), because
the protocol gives the server no way to know which version a
client was built against.

## Baseline

`1.0.0` is stamped on all 68 tools (47 at P7, PR #25, + 3 dead-letter tools in R1.5-MCP, PR #6, + 2 progress/cancellation tools in M8, PR #18, + 1 bulk job operations tool in R1.8, PR #23, + 7 governance tools in R1.4+R5, PR #24, + 2 priority-queue / DAG tools in R1.2+R1.3, PR #21, + 2 template-impact tools in R2.3, PR #28, + 2 revision-task tools in R2.5, PR #29, + 2 cost-tracking tools in Fase 4, PR pending).
`MCP_TOOL_VERSION` in `app/mcp/tool_versions.py` is that baseline.
New tools start at the current baseline version.

## Rules

| Change | Version bump | Announcement |
|---|---|---|
| New optional parameter, new tool, clarified description, bug fix with identical I/O | MINOR on the changed tool(s) | CHANGELOG entry |
| Removed/renamed parameter, changed semantics or return shape, removed tool | MAJOR on the changed tool(s) | One release as `deprecated` first (see below), CHANGELOG entry, docs update in the same PR |
| Server-wide behaviour change affecting all tools | `MCP_TOOL_VERSION` bump + per-tool bumps as above | As above |

- The registry is the single source of truth. A tool added to
  `app/mcp/server.py` without a registry entry fails fast at import
  (`tool_meta` raises `KeyError`); the test suite asserts the
  registry matches the live tool list exactly.
- A breaking change is announced **one release ahead**: the old
  tool is marked `deprecated` (with `replaced_by` and
  `removal_version`), keeps working until that version, and is
  removed only in the announced major release. Removal itself is
  never silent — it ships with a CHANGELOG entry and a docs update.
- Never auto-release, auto-approve, or weaken the §0 invariants
  to "make versioning easier" (ROADMAP.md §9).

## How clients pin

1. Call `list_tools` (or `get_tool_versions`) and record each
   tool's `meta.tool_version` the client was built/tested against.
2. Before a write, check `is_compatible(pinned, actual)`:
   same MAJOR and actual >= pinned means the pinned calls keep
   working. A major bump, or a server older than the pin, is
   incompatible — warn the user (or refuse the write) and point
   them at `CHANGELOG.md` before proceeding.
3. The `custom.gde` connector records the server's versions in
   `tools.json` at connector-update time; a mismatch between
   `tools.json` and the live server is a signal to refresh the
   connector, not to guess.

## Compatibility matrix (current release)

| Server tools | Client pinned to | Result |
|---|---|---|
| all `1.0.0` | `1.0.0` | Compatible |
| all `1.x.y` (x ≥ 0) | `1.0.0` | Compatible (minor bumps only) |
| any `2.0.0` | `1.0.0` | **Incompatible** — read the changelog, update the client |
| any `0.x.y` | `1.0.0` | Incompatible (server older than the pin) |

## Changelog

Tool-version history lives in `CHANGELOG.md` (top of the repo).
Every version bump — per tool or server-wide — gets one entry
there, in the same PR as the change.
