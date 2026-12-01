"""Control-plane driver (R4.4): an external autonomous executor that
holds its records in GDE and drives it through MCP tools only.

Public surface: :func:`run_driver` + :class:`DriverConfig` /
:class:`DriverResult` / :class:`DriverStatus` from
:mod:`app.control_plane.driver`, and :class:`StdioMcpClient` from
:mod:`app.control_plane.stdio_client` (the production transport).
"""

from __future__ import annotations

from app.control_plane.driver import (
    ALLOWED_TOOLS,
    FORBIDDEN_TOOLS,
    ControlPlaneDriver,
    ControlPlaneToolError,
    DriverBudgetError,
    DriverConfig,
    DriverResult,
    DriverStatus,
    ForbiddenToolError,
    Stage,
    run_driver,
)
from app.control_plane.stdio_client import StdioMcpClient, StdioMcpError

__all__ = [
    "ALLOWED_TOOLS",
    "FORBIDDEN_TOOLS",
    "ControlPlaneDriver",
    "ControlPlaneToolError",
    "DriverBudgetError",
    "DriverConfig",
    "DriverResult",
    "DriverStatus",
    "ForbiddenToolError",
    "Stage",
    "StdioMcpClient",
    "StdioMcpError",
    "run_driver",
]
