"""Generative Document Engine — FastAPI application entrypoint.

Fase 3: /health plus /api/v1 routers (auth, workspaces, projects,
briefs, sources, document plans, templates/schemas, documents,
generation jobs). Feature routers for reviews/exports land in Fase 4+.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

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
from app.core.config import settings, validate_production_secret
from app.core.errors import register_error_handlers
from app.infra.db.session import check_db_connection
from app.mcp.http import McpExactPathEndpoint, mcp_http_app, mcp_http_lifespan


@asynccontextmanager
async def lifespan(_app: FastAPI):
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
    """Liveness + database connectivity probe.

    Returns ``{"status": "ok", "database": "ok"}`` when the app boots and
    PostgreSQL answers SELECT 1; ``database`` is ``"error"`` (and the
    overall status ``"degraded"``) when the DB is unreachable.
    """
    db_ok = check_db_connection()
    return {"status": "ok" if db_ok else "degraded", "database": "ok" if db_ok else "error"}
