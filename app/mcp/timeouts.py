"""P3: Tool call timeouts and recoverable async batch fallback for MCP generations."""
from __future__ import annotations

import concurrent.futures
import os
from typing import Any, Callable, TypeVar

T = TypeVar("T")

DEFAULT_TOOL_TIMEOUT_SECONDS = 30.0
DEFAULT_GENERATION_TIMEOUT_SECONDS = 60.0


class McpToolTimeoutError(TimeoutError):
    """Raised when an MCP tool call exceeds its configured timeout."""

    def __init__(
        self,
        tool_name: str,
        timeout_seconds: float,
        *,
        recoverable_job_id: str | None = None,
    ) -> None:
        self.code = "tool_timeout"
        self.tool_name = tool_name
        self.timeout_seconds = float(timeout_seconds)
        self.recoverable_job_id = recoverable_job_id
        suffix = (
            f" (recoverable job_id={recoverable_job_id})"
            if recoverable_job_id
            else ""
        )
        super().__init__(
            f"[tool_timeout] Tool '{tool_name}' exceeded {self.timeout_seconds:.2f}s timeout{suffix}"
        )


def configured_tool_timeout(default: float = DEFAULT_TOOL_TIMEOUT_SECONDS) -> float:
    raw = os.environ.get("MCP_TOOL_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return default


def configured_generation_timeout(
    default: float = DEFAULT_GENERATION_TIMEOUT_SECONDS,
) -> float:
    raw = os.environ.get("MCP_GENERATION_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return default


def run_with_timeout(
    fn: Callable[..., T],
    *args: Any,
    timeout_seconds: float | None = None,
    tool_name: str = "mcp_tool",
    **kwargs: Any,
) -> T:
    """Execute ``fn`` without blocking the caller past ``timeout_seconds``."""
    limit = float(
        timeout_seconds if timeout_seconds is not None else configured_tool_timeout()
    )
    if limit <= 0:
        raise ValueError("timeout_seconds must be > 0")

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(fn, *args, **kwargs)
    try:
        return future.result(timeout=limit)
    except concurrent.futures.TimeoutError as exc:
        future.cancel()
        raise McpToolTimeoutError(tool_name, limit) from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def run_generation_with_async_fallback(
    fn: Callable[[], Any],
    *,
    on_timeout_enqueue: Callable[[], dict[str, Any]],
    timeout_seconds: float | None = None,
    tool_name: str = "generate_document",
) -> dict[str, Any]:
    """Run a generation with a timeout; on timeout convert it into a recoverable async job."""
    limit = float(
        timeout_seconds
        if timeout_seconds is not None
        else configured_generation_timeout()
    )
    try:
        result = run_with_timeout(fn, timeout_seconds=limit, tool_name=tool_name)
        return {
            "mode": "sync",
            "timed_out": False,
            "result": result,
        }
    except McpToolTimeoutError:
        job_payload = on_timeout_enqueue()
        job_id = str(
            job_payload.get("id")
            or job_payload.get("job_id")
            or (job_payload.get("job") or {}).get("id")
            or ""
        )
        return {
            "mode": "async_fallback",
            "timed_out": True,
            "timeout_seconds": limit,
            "recoverable": True,
            "job_id": job_id,
            "job": job_payload,
            "note": (
                f"Generation exceeded {limit:.2f}s sync timeout and was enqueued "
                "as a recoverable async batch job."
            ),
        }
