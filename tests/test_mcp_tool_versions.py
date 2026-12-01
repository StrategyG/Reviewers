"""MCP tool versioning (P7) — every tool carries a semantic version.

Uses the real FastMCP server object through
``create_connected_server_and_client_session`` — no HTTP, no stdio
subprocess. A live stdio end-to-end check runs separately (see
docs/MCP.md, "Verifikasi live").

What is proven here (and what is not):

- every registered tool exposes ``meta.tool_version`` (valid semver)
  and ``meta.status`` via ``list_tools``, and the set matches the
  ``TOOL_VERSIONS`` registry exactly — registry and server cannot
  drift silently;
- the ``get_tool_versions`` manifest returns the same versions;
- an old-shape call (only the originally required arguments) still
  works after the versioning change landed — the backwards-compat
  proof for this release, which itself added no parameter;
- the client-side pin check (``is_compatible``) accepts compatible
  bumps and rejects major bumps and older servers;
- a deprecated entry keeps its tool callable-shaped manifest fields
  (``deprecated_since`` / ``replaced_by`` / ``removal_version``) —
  exercised on a temporary registry copy, never on production data.
"""

from __future__ import annotations

import asyncio
import json
import re

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from app.core.config import settings
from app.mcp.server import mcp
from app.mcp.tool_versions import (
    MCP_TOOL_VERSION,
    TOOL_VERSIONS,
    build_manifest,
    is_compatible,
    parse_version,
    tool_meta,
)
from tests.test_mcp_server import _call, _run, _setup_users_and_project

SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def test_every_registered_tool_carries_semver_meta(monkeypatch):
    monkeypatch.setattr(settings, "mcp_user_email", "mcp-owner@example.com")

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            # Registry and live server agree exactly — a tool added
            # without a registry entry (or vice versa) fails here.
            assert names == set(TOOL_VERSIONS), (
                f"registry/server drift: only-registry={set(TOOL_VERSIONS) - names}, "
                f"only-server={names - set(TOOL_VERSIONS)}")
            assert len(tools.tools) == 66
            for tool in tools.tools:
                meta = tool.meta or {}
                assert SEMVER_RE.match(meta.get("tool_version", "")), (
                    f"{tool.name}: bad/missing meta.tool_version: {meta!r}")
                assert meta.get("status") in ("stable", "deprecated"), (
                    f"{tool.name}: bad meta.status: {meta!r}")
                assert meta["tool_version"] == TOOL_VERSIONS[tool.name]["version"]
                assert meta["status"] == TOOL_VERSIONS[tool.name]["status"]

    _run(_body())


def test_get_tool_versions_manifest_matches_registry(monkeypatch):
    ctx = _setup_users_and_project(monkeypatch)
    monkeypatch.setattr(settings, "mcp_user_email", ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            manifest = await _call(session, "get_tool_versions", {})
            assert manifest["mcp_tool_version"] == MCP_TOOL_VERSION
            assert manifest["tool_count"] == len(TOOL_VERSIONS) == 66
            assert manifest["policy"] == "docs/MCP_TOOL_VERSIONS.md"
            by_name = {t["name"]: t for t in manifest["tools"]}
            assert set(by_name) == set(TOOL_VERSIONS)
            for name, entry in TOOL_VERSIONS.items():
                assert by_name[name]["version"] == entry["version"]
                assert by_name[name]["status"] == entry["status"]

    _run(_body())


def test_old_shape_call_still_works_after_versioning(monkeypatch):
    """Backwards-compat proof for this release.

    Versioning itself changed no tool signature: a client built
    against the pre-P7 shapes (only the originally required
    arguments, no version fields anywhere) must still succeed.
    """
    ctx = _setup_users_and_project(monkeypatch)
    monkeypatch.setattr(settings, "mcp_user_email", ctx["owner_email"])

    async def _body():
        async with create_connected_server_and_client_session(mcp._mcp_server) as session:
            await session.initialize()
            # get_tool_versions takes no arguments at all.
            manifest = await _call(session, "get_tool_versions", {})
            assert manifest["tool_count"] == 66
            # list_projects takes no arguments; create_project only
            # the original required `name`.
            listed = await _call(session, "list_projects", {})
            assert any(p["id"] == ctx["project_id"] for p in listed["projects"])
            created = await _call(session, "create_project", {"name": "P7 Compat Project"})
            assert created["project"]["name"] == "P7 Compat Project"

    _run(_body())


def test_is_compatible_pin_check():
    assert is_compatible("1.0.0", "1.0.0") is True
    assert is_compatible("1.0.0", "1.2.3") is True   # compatible minor/patch bump
    assert is_compatible("1.2.0", "1.0.0") is False  # server older than the pin
    assert is_compatible("1.0.0", "2.0.0") is False  # major bump = breaking
    assert is_compatible("2.0.0", "2.1.0") is True
    assert is_compatible("1.0.0", "1.0.0") is True
    with pytest.raises(ValueError):
        is_compatible("1.0", "1.0.0")
    with pytest.raises(ValueError):
        is_compatible("1.0.0", "banana")
    assert parse_version("1.2.3") == (1, 2, 3)


def test_deprecated_entry_shape_is_advertised(monkeypatch):
    """Deprecation mechanics, on a temporary registry copy.

    A deprecated tool's manifest entry must carry the deprecation
    fields, and its list_tools meta must say so — while the tool
    itself stays registered (removal is a separate major bump).
    """
    fake = "list_projects"
    original = TOOL_VERSIONS[fake]
    TOOL_VERSIONS[fake] = {
        "version": "1.0.0", "status": "deprecated",
        "deprecated_since": "1.1.0", "replaced_by": "list_projects_v2",
        "removal_version": "2.0.0",
    }
    try:
        meta = tool_meta(fake)
        assert meta["status"] == "deprecated"
        assert meta["deprecated_since"] == "1.1.0"
        assert meta["replaced_by"] == "list_projects_v2"
        assert meta["removal_version"] == "2.0.0"
        manifest = build_manifest()
        entry = next(t for t in manifest["tools"] if t["name"] == fake)
        assert entry["status"] == "deprecated"
        assert entry["removal_version"] == "2.0.0"
        # A stable tool's manifest entry carries no deprecation fields.
        stable = next(t for t in manifest["tools"] if t["name"] == "get_job")
        assert "deprecated_since" not in stable
        assert "removal_version" not in stable
    finally:
        TOOL_VERSIONS[fake] = original


def test_tool_meta_fails_fast_on_unknown_tool():
    with pytest.raises(KeyError):
        tool_meta("no_such_tool")
