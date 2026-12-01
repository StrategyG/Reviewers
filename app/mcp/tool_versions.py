"""MCP tool versioning (P7, docs/MCP_ROADMAP.md Track B).

Every MCP tool carries a semantic version in its FastMCP ``meta``
(``mcp.types.Tool`` has no ``version`` field, so the version rides in
``meta`` — see ``tool_meta``). The registry below is the single source
of truth: a tool added to ``app/mcp/server.py`` without a registry
entry fails fast at import (``tool_meta`` raises ``KeyError``), and
the test suite asserts the registry matches the live tool list
exactly, so the two can never drift silently.

Versioning policy (see ``docs/MCP_TOOL_VERSIONS.md``):

- ``1.0.0`` is the baseline stamped on every tool when versioning
  landed (P7). A backwards-compatible change (new optional parameter,
  new tool, clarified description) bumps the changed tool's MINOR
  version; a breaking change (removed/renamed parameter, changed
  semantics, removed tool) bumps MAJOR and must first spend one
  release as ``deprecated`` with ``replaced_by`` set.
- Clients pin by reading ``meta.tool_version`` from ``list_tools``
  (or the ``get_tool_versions`` tool) and recording the versions they
  were built against. The server never rejects a call for a version
  mismatch — pinning is a client-side compatibility check, because
  the MCP protocol has no tool-version negotiation. ``is_compatible``
  implements that check: same MAJOR, actual >= pinned.
- A deprecated tool keeps working until its ``removal_version``;
  removal itself is a MAJOR bump announced one release ahead.
"""

from __future__ import annotations

import re

# Baseline version stamped on every tool when P7 landed. New tools
# start here too; bump per-tool from here following the policy above.
MCP_TOOL_VERSION = "1.0.0"

_SEMVER_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def _entry(version: str = MCP_TOOL_VERSION, status: str = "stable",
           deprecated_since: str | None = None,
           replaced_by: str | None = None,
           removal_version: str | None = None) -> dict:
    entry = {"version": version, "status": status}
    if deprecated_since is not None:
        entry["deprecated_since"] = deprecated_since
    if replaced_by is not None:
        entry["replaced_by"] = replaced_by
    if removal_version is not None:
        entry["removal_version"] = removal_version
    return entry


# One entry per MCP tool, keyed by tool name. Keep alphabetical-ish by
# area, mirroring the sections in app/mcp/server.py. ALL tools must be
# listed here, including get_tool_versions itself.
TOOL_VERSIONS: dict[str, dict] = {
    # Projects / members
    "list_projects": _entry(),
    "get_project": _entry(),
    "create_project": _entry(),
    "add_project_member": _entry(),
    "list_project_members": _entry(),
    "remove_project_member": _entry(),
    # Brief / sources
    "get_brief": _entry(),
    "update_brief": _entry(),
    "list_sources": _entry(),
    "add_source": _entry(),
    # Plans
    "propose_plan": _entry(),
    "get_plan": _entry(),
    "approve_plan": _entry(),
    "list_plan_validations": _entry(),
    # Glossary (M5)
    "list_glossary_terms": _entry(),
    "add_glossary_term": _entry(),
    "update_glossary_term": _entry(),
    "remove_glossary_term": _entry(),
    # Documents / generation
    "create_document": _entry(),
    "list_documents": _entry(),
    "get_document": _entry(),
    "generate_document": _entry(version="1.1.0"),  # R2.6: prompt_text + prompt_variant_key (optional)
    "revise_document": _entry(),
    "generate_batch": _entry(),
    "generate_long_document": _entry(),
    "resume_job": _entry(),
    # Validation / feedback
    "run_validation": _entry(),
    "run_self_validation": _entry(),
    "revise_with_provider_feedback": _entry(),
    "list_findings": _entry(),
    "mark_ready_for_export": _entry(),
    # Reviews / waivers
    "submit_review": _entry(),
    "decide_review": _entry(),
    "create_waiver": _entry(),
    # Exports / jobs
    "create_export": _entry(),
    "get_export": _entry(),
    "upload_export_to_drive": _entry(),
    "get_job": _entry(),
    # Progress + cancellation (M8)
    "get_progress": _entry(),
    "request_cancel": _entry(),
    # Dead-letter queue (R1.5-MCP)
    "list_dead_letters": _entry(),
    "requeue_dead_letter": _entry(),
    "reconcile_stale_running": _entry(),
    # Bulk job operations (R1.8)
    "bulk_job_action": _entry(),
    # Governance (R5.1-R5.4)
    "get_finding_analytics": _entry(),
    "get_approval_latency": _entry(),
    "export_audit_trail": _entry(),
    "get_template_lifecycle": _entry(),
    "deprecate_template_version": _entry(),
    "retire_template_version": _entry(),
    "get_template_migration_guide": _entry(),
    # Priority queues + Job DAG (R1.2+R1.3)
    "get_priority_queue_depths": _entry(),
    "get_job_dag": _entry(),
    # Template-change impact (R2.3)
    "revalidate_template_documents": _entry(),
    "get_template_impact": _entry(),
    # Batch orchestration / revision tasks (R2.5)
    "list_revision_tasks": _entry(),
    "resolve_revision_task": _entry(),
    # Prompt engine (R2.6)
    "render_prompt": _entry(),
    "submit_prompt_qc": _entry(),
    "list_prompt_variants": _entry(),
    "get_prompt_variant": _entry(),
    # Subscriptions (P2)
    "subscribe_to_job": _entry(),
    "subscribe_to_project": _entry(),
    "unsubscribe": _entry(),
    "list_subscriptions": _entry(),
    # Agent tokens (P6)
    "create_agent_token": _entry(),
    "list_agent_tokens": _entry(),
    "revoke_agent_token": _entry(),
    "rotate_agent_token": _entry(),
    # Tool versioning itself (P7)
    "get_tool_versions": _entry(),
}


def tool_meta(tool_name: str) -> dict:
    """FastMCP ``meta`` dict for one tool (fail fast on unknown tools).

    The ``meta`` payload is what ``list_tools`` returns, so clients
    see the version without calling anything else. ``tool_version``
    is the machine-readable pin; ``status`` is ``stable`` or
    ``deprecated``; deprecation fields appear only when set.
    """
    entry = TOOL_VERSIONS[tool_name]  # KeyError: tool missing from registry
    meta: dict = {
        "tool_version": entry["version"],
        "status": entry["status"],
    }
    for key in ("deprecated_since", "replaced_by", "removal_version"):
        if entry.get(key) is not None:
            meta[key] = entry[key]
    return meta


def parse_version(version: str) -> tuple[int, int, int]:
    """Parse ``MAJOR.MINOR.PATCH`` or raise ValueError (never guess)."""
    match = _SEMVER_RE.match(version or "")
    if match is None:
        raise ValueError(f"not a semantic version: {version!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_compatible(pinned: str, actual: str) -> bool:
    """Client-side pin check: same MAJOR and actual >= pinned.

    A client built against ``pinned`` keeps working against a server
    reporting ``actual`` when the major matches (no breaking change)
    and the server is at least as new as the pin. A major bump, or a
    server older than the pin, is incompatible — the client should
    warn (or refuse, for a write) and ask a human to review the
    changelog before proceeding.
    """
    pinned_v = parse_version(pinned)
    actual_v = parse_version(actual)
    return actual_v[0] == pinned_v[0] and actual_v >= pinned_v


def build_manifest() -> dict:
    """The ``get_tool_versions`` payload: one entry per tool."""
    tools = []
    for name in sorted(TOOL_VERSIONS):
        entry = TOOL_VERSIONS[name]
        item: dict = {
            "name": name,
            "version": entry["version"],
            "status": entry["status"],
        }
        for key in ("deprecated_since", "replaced_by", "removal_version"):
            if entry.get(key) is not None:
                item[key] = entry[key]
        tools.append(item)
    return {
        "mcp_tool_version": MCP_TOOL_VERSION,
        "tool_count": len(tools),
        "policy": "docs/MCP_TOOL_VERSIONS.md",
        "tools": tools,
    }
