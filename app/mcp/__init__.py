"""MCP (Model Context Protocol) server package.

Thin adapters over the existing service layer (``app/services/*``):
no business logic is duplicated here. The FastMCP application lives
in :mod:`app.mcp.server`; run it with ``python -m app.mcp_server``
(stdio transport). See ``docs/MCP.md``.
"""

from app.mcp.server import build_server, mcp

__all__ = ["build_server", "mcp"]
