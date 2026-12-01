"""Stdio MCP client for the control-plane driver (R4.4).

One persistent MCP session against a ``python -m app.mcp_server``
child process — the production transport for
:class:`app.control_plane.driver.ControlPlaneDriver`. The driver never
sees this module: it only needs the ``call_tool(name, arguments) ->
dict`` protocol, so the same driver runs over stdio live, over the
in-memory FastMCP session in tests, or over a fake client in unit
tests.

Auth mirrors the ``custom.gde`` connector client: the server acts as
the single configured user, resolved from ``GDE_MCP_USER_EMAIL``
(``GDE_ADMIN_EMAIL`` from the repo ``.env`` as fallback). No
credential is sent beyond that email identifier.

Usage::

    client = StdioMcpClient()
    try:
        result = run_driver(client, DriverConfig(...))
    finally:
        client.close()
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from pathlib import Path

__all__ = ["StdioMcpClient", "StdioMcpError"]

REPO = Path(__file__).resolve().parents[2]
PYTHON = REPO / ".venv" / "bin" / "python"


class StdioMcpError(RuntimeError):
    """Transport failure or a tool result carrying ``isError``."""


def _resolve_user_email() -> str:
    email = (os.environ.get("GDE_MCP_USER_EMAIL") or "").strip()
    if email:
        return email
    try:
        for line in (REPO / ".env").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("GDE_ADMIN_EMAIL="):
                email = line.split("=", 1)[1].strip().strip("\"'")
                if email:
                    return email
    except OSError:
        pass
    raise StdioMcpError(
        "GDE MCP user email not configured: set GDE_MCP_USER_EMAIL or "
        "GDE_ADMIN_EMAIL in the repo .env (the user must exist in the DB)")


class StdioMcpClient:
    """Synchronous wrapper around one persistent MCP stdio session.

    The ``mcp`` session lives on a background event loop thread;
    ``call_tool`` blocks the caller until the result arrives
    (``call_timeout_seconds``). ``close()`` is idempotent.
    """

    def __init__(self, *, email: str | None = None,
                 call_timeout_seconds: float = 120.0):
        self._email = email or _resolve_user_email()
        self._timeout = call_timeout_seconds
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever,
                                        name="gde-mcp-stdio", daemon=True)
        self._thread.start()
        self._session = None
        self._stdio_cm = None
        self._session_cm = None
        self._closed = False
        try:
            self._run(self._start())
        except Exception:
            self.close()
            raise

    # -- event-loop plumbing -----------------------------------------

    def _run(self, coro):
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=self._timeout + 30)

    async def _start(self) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        env = dict(os.environ)
        env["GDE_MCP_USER_EMAIL"] = self._email
        params = StdioServerParameters(
            command=str(PYTHON), args=["-m", "app.mcp_server"],
            env=env, cwd=str(REPO))
        self._stdio_cm = stdio_client(params)
        read, write = await self._stdio_cm.__aenter__()
        self._session_cm = ClientSession(read, write)
        self._session = await self._session_cm.__aenter__()
        await self._session.initialize()

    async def _stop(self) -> None:
        if self._session_cm is not None:
            await self._session_cm.__aexit__(None, None, None)
            self._session_cm = None
            self._session = None
        if self._stdio_cm is not None:
            await self._stdio_cm.__aexit__(None, None, None)
            self._stdio_cm = None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._session_cm is not None:
                fut = asyncio.run_coroutine_threadsafe(
                    self._stop(), self._loop)
                fut.result(timeout=30)
        except Exception:  # noqa: BLE001 - shutdown is best-effort
            pass
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=10)

    def __enter__(self) -> "StdioMcpClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- ControlPlaneClient protocol ---------------------------------

    async def _call(self, name: str, arguments: dict) -> dict:
        result = await self._session.call_tool(name, arguments)
        dumped = result.model_dump(mode="json")
        if dumped.get("isError"):
            text = ""
            content = dumped.get("content") or []
            if content and isinstance(content[0], dict):
                text = content[0].get("text", "")
            raise StdioMcpError(f"tool {name} returned isError: {text[:500]}")
        content = dumped.get("content") or []
        if not content or not isinstance(content[0], dict):
            raise StdioMcpError(f"tool {name} returned no text content")
        try:
            payload = json.loads(content[0].get("text", ""))
        except ValueError as exc:
            raise StdioMcpError(
                f"tool {name} returned non-JSON text: "
                f"{content[0].get('text', '')[:200]}") from exc
        if not isinstance(payload, dict):
            raise StdioMcpError(f"tool {name} returned a non-object payload")
        return payload

    def call_tool(self, name: str, arguments: dict) -> dict:
        if self._closed:
            raise StdioMcpError("stdio MCP client is closed")
        fut = asyncio.run_coroutine_threadsafe(
            self._call(name, arguments), self._loop)
        try:
            return fut.result(timeout=self._timeout)
        except asyncio.TimeoutError as exc:
            raise StdioMcpError(
                f"tool {name} timed out after {self._timeout}s") from exc

    def list_tools(self) -> list[dict]:
        """Tool names the live server offers (diagnostics)."""

        async def _list() -> list[dict]:
            result = await self._session.list_tools()
            return [t.model_dump(mode="json")
                    for t in result.tools]

        fut = asyncio.run_coroutine_threadsafe(_list(), self._loop)
        return fut.result(timeout=self._timeout)
