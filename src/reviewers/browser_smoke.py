"""Actual Chromium startup smoke test for the hardened browser container."""
from __future__ import annotations

import asyncio

from .browser_runtime import BrowserPolicy, BrowserRuntime


async def main() -> None:
    runtime = BrowserRuntime(BrowserPolicy.from_env())
    session = await runtime.create_session("container-smoke-test")
    try:
        if session.get("mode") != "READ_ONLY":
            raise RuntimeError("browser did not start in read-only mode")
        if not session.get("session_id"):
            raise RuntimeError("browser session did not return an ID")
        print("Chromium launch and isolated context creation: PASS")
    finally:
        await runtime.close_session(session["session_id"], "container-smoke-test")
        await runtime.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
