"""MCP server entry point (stdio transport).

Usage:
    GDE_MCP_USER_EMAIL=you@example.com python -m app.mcp_server

The server speaks MCP over stdio (stdout is the protocol stream —
all diagnostics go to stderr). It fails fast at startup when
``GDE_MCP_USER_EMAIL`` is unset or the user does not exist in the
database. See ``docs/MCP.md``.
"""

from __future__ import annotations

import sys

from app.core.logging import configure_json_logging
from app.infra.db.session import SessionLocal
from app.mcp.auth import McpConfigError, resolve_mcp_user
from app.mcp.server import mcp


def main() -> int:
    # P5: structured JSON logs on stderr (stdout is the protocol
    # stream — all diagnostics go to stderr, as before).
    configure_json_logging()
    db = SessionLocal()
    try:
        user = resolve_mcp_user(db)
    except McpConfigError as exc:
        print(f"gde-mcp: configuration error: {exc}", file=sys.stderr)
        return 2
    finally:
        db.close()
    print(
        f"gde-mcp: running as {user.email} (user {user.id})",
        file=sys.stderr,
    )
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
