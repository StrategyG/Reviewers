"""Generative Document Engine — FastAPI application entrypoint.

Fase 3: /health plus /api/v1 routers (auth, workspaces, projects,
briefs, sources, document plans, templates/schemas, documents,
generation jobs). Feature routers for reviews/exports land in Fase 4+.
"""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import PlainTextResponse

from app.api.v1 import (
    auth,
    briefs,
    documents,
    exports,
    jobs,
    ops,
    plans,
    projects,
    reviews,
    sources,
    templates,
    validation,
    workspaces,
)
from app.api.v1.deps import get_current_user
from app.core.config import settings, validate_production_secret
from app.core.errors import register_error_handlers
from app.core.logging import RequestIdMiddleware, configure_json_logging
from app.core.metrics import render_prometheus
from app.infra.db.session import check_db_connection
from app.mcp.http import McpExactPathEndpoint, mcp_http_app, mcp_http_lifespan
from app.services import job_queue


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Structured JSON logs from the first request on (P5).
    configure_json_logging()
    # Fail fast at startup (M1): never serve production traffic with
    # the default / too-short signing key. Settings construction
    # already validates this; the lifespan re-checks so a key rotated
    # (or weakened) after import is still caught before serving.
    if settings.app_env.strip().lower() == "production":
        validate_production_secret(settings.jwt_key)
    # Own the MCP streamable-HTTP session manager for this lifespan
    # (builds a fresh one per entry: run() may only be entered once
    # per instance, and TestClient cycles lifespan on every `with`).
    async with mcp_http_lifespan():
        yield


app = FastAPI(
    title="Generative Document Engine",
    description="Domain-neutral workspace that turns briefs and sources into "
    "structured, validated, versioned text-document packages.",
    version="0.5.0",
    lifespan=lifespan,
)

register_error_handlers(app)

# One request id per HTTP request (P5): bound to the log context and
# echoed back as the x-request-id response header. Pure ASGI, no
# body buffering, so the /mcp SSE streams pass through untouched.
app.add_middleware(RequestIdMiddleware)

app.include_router(auth.router, prefix="/api/v1")
app.include_router(workspaces.router, prefix="/api/v1")
app.include_router(projects.router, prefix="/api/v1")
app.include_router(briefs.router, prefix="/api/v1")
app.include_router(sources.router, prefix="/api/v1")
app.include_router(plans.router, prefix="/api/v1")
app.include_router(templates.router, prefix="/api/v1")
app.include_router(documents.router, prefix="/api/v1")
app.include_router(jobs.router, prefix="/api/v1")
app.include_router(validation.router, prefix="/api/v1")
app.include_router(reviews.router, prefix="/api/v1")
app.include_router(exports.router, prefix="/api/v1")
app.include_router(ops.router, prefix="/api/v1")

# MCP streamable-HTTP transport (same FastMCP server as the stdio
# entrypoint, app/mcp/server.py). Per-request JWT auth is enforced
# by the middleware inside app/mcp/http.py — no token, no MCP.
app.mount("/mcp", mcp_http_app)
# Bare "/mcp" (no trailing slash) never reaches the mount above —
# Starlette answers 307 to "/mcp/" instead, which breaks clients
# that do not follow redirects and corrupts SSE bodies for those
# that do. This exact-path route sends bare "/mcp" straight to the
# same ASGI app; "/mcp/" keeps working through the mount.
app.add_route(
    "/mcp", McpExactPathEndpoint,
    methods=["GET", "POST", "DELETE"], include_in_schema=False,
)


@app.get("/health")
def health():
    """Liveness + dependency probe (P5: extended).

    Returns ``{"status": "ok", "database": "ok"}`` when the app boots and
    PostgreSQL answers SELECT 1; ``database`` is ``"error"`` (and the
    overall status ``"degraded"``) when the DB is unreachable. Also
    reports the Redis queue state (``"ok"`` / ``"error"`` /
    ``"unavailable"`` when REDIS_URL is unset), the queue mode and
    depth, and the application version. The ``status`` field keeps
    its original meaning (database only) so existing checks keep
    working; Redis health is reported, not folded in.
    """
    db_ok = check_db_connection()
    redis_client = job_queue.get_redis_client()
    if redis_client is None:
        redis_status = "unavailable"
        redis_depth = None
    else:
        try:
            redis_client.ping()
            redis_status = "ok"
        except Exception:
            redis_status = "error"
        redis_depth = job_queue.queue_depth()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "ok" if db_ok else "error",
        "redis": redis_status,
        "queue_mode": "redis" if redis_depth is not None else "in-process",
        "redis_queue_depth": redis_depth,
        "version": settings.app_version,
    }


@app.get("/metrics", response_class=PlainTextResponse)
def metrics_endpoint(_user=Depends(get_current_user)):
    """Prometheus text exposition (P5).

    In-process counters + histograms: MCP tool calls by tool/status,
    tool-call latency, provider calls/tokens by provider/model.
    Operator-authenticated (same JWT as ``/api/v1/ops/status``);
    numbers are per-process — a scraper sums across processes.
    """
    return PlainTextResponse(
        render_prometheus(), media_type="text/plain; version=0.0.4"
    )
