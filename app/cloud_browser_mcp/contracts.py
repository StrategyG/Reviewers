"""Core contracts, enums, 23 MCP tool schemas, and SHA-256 schema registry (PRD v2.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
from typing import Any

TARGET_MCP_PROTOCOL_VERSION = "2026-07-28"


class RiskTier(str, Enum):
    R0 = "R0"  # Read-only / preview / status
    R1 = "R1"  # Low-risk / reversible interaction
    R2 = "R2"  # External state-changing (approval required on pilot)
    R3 = "R3"  # High-impact / destructive (disabled by default in initial release)
    R4 = "R4"  # Forbidden by policy (stealth, CAPTCHA bypass, credential theft)


class BrowserSessionState(str, Enum):
    CREATING = "CREATING"
    ACTIVE = "ACTIVE"
    PAUSED_FOR_HANDOFF = "PAUSED_FOR_HANDOFF"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"
    FAILED = "FAILED"
    DEGRADED = "DEGRADED"


class JobState(str, Enum):
    SUBMITTED = "SUBMITTED"
    AUTHORIZED = "AUTHORIZED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    COMMITTING = "COMMITTING"
    VERIFYING = "VERIFYING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    UNKNOWN_OUTCOME = "UNKNOWN_OUTCOME"
    QUARANTINED = "QUARANTINED"


class HealthStatus(str, Enum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    UNREADY = "UNREADY"
    UNHEALTHY = "UNHEALTHY"


class ControlPlaneError(Exception):
    """Structured error aligned with PRD v2.1 error taxonomy."""

    def __init__(self, code: str, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


@dataclass(frozen=True)
class PrincipalContext:
    """Trusted identity derived exclusively from auth middleware/OAuth token (FR-002)."""

    tenant_id: str
    principal_id: str
    issuer: str
    audience: str
    roles: tuple[str, ...]
    scopes: tuple[str, ...]
    policy_version: str = "v2.1"


def _strict_schema(
    properties: dict[str, Any],
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required or [],
    }


_STR = {"type": "string", "minLength": 1, "maxLength": 2048}
_OPT_STR = {"type": "string", "maxLength": 2048}
_OBJ = {"type": "object"}

# 23 MCP Tools per PRD v2.1 Section 10 & 10.4 (strict schemas, no raw eval/CDP/CSS).
TOOL_CATALOG: dict[str, dict[str, Any]] = {
    "browser.session.create": {
        "title": "Create Browser Session",
        "description": "Create an isolated tenant-scoped cloud browser session.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:session:create",
        "inputSchema": _strict_schema(
            {"request_id": _STR, "domain": _STR, "profile_id": _OPT_STR, "consent_ref": _OPT_STR},
            ["request_id", "domain"],
        ),
        "outputSchema": _strict_schema({"session_id": _STR, "status": _STR, "fencing_token": {"type": "integer"}}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.session.get": {
        "title": "Get Browser Session",
        "description": "Read status, expiry, and provider health for a tenant session.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:session:read",
        "inputSchema": _strict_schema({"request_id": _STR, "session_id": _STR}, ["request_id", "session_id"]),
        "outputSchema": _strict_schema({"session_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.session.close": {
        "title": "Close Browser Session",
        "description": "Close an active session and release its worker lease (idempotent).",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:session:close",
        "inputSchema": _strict_schema({"request_id": _STR, "session_id": _STR}, ["request_id", "session_id"]),
        "outputSchema": _strict_schema({"session_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.session.list": {
        "title": "List Browser Sessions",
        "description": "List sessions belonging only to the authenticated tenant.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:session:read",
        "inputSchema": _strict_schema({"request_id": _STR}, ["request_id"]),
        "outputSchema": _strict_schema({"sessions": {"type": "array"}}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.session.revoke": {
        "title": "Revoke Browser Session",
        "description": "Revoke compromised or unauthorized session, lease, and profile refs.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:session:close",
        "inputSchema": _strict_schema(
            {"request_id": _STR, "session_id": _STR, "reason": _STR},
            ["request_id", "session_id", "reason"],
        ),
        "outputSchema": _strict_schema({"session_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": True},
    },
    "browser.navigate": {
        "title": "Navigate Browser",
        "description": "Navigate to an allowlisted HTTPS URL with egress enforcement.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {"request_id": _STR, "session_id": _STR, "url": _STR, "fencing_token": {"type": "integer"}},
            ["request_id", "session_id", "url"],
        ),
        "outputSchema": _strict_schema({"url": _STR, "page_revision": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.page.inspect": {
        "title": "Inspect Page",
        "description": "Extract bounded untrusted page metadata and opaque element_ref handles.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:page:read",
        "inputSchema": _strict_schema({"request_id": _STR, "session_id": _STR}, ["request_id", "session_id"]),
        "outputSchema": _strict_schema({"untrusted_content": _OBJ, "page_revision": _STR}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.element.click": {
        "title": "Click Element",
        "description": "Click a validated element_ref with intent classification and postcondition.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {
                "request_id": _STR,
                "session_id": _STR,
                "element_ref": _STR,
                "page_revision": _STR,
                "idempotency_key": _STR,
                "expected_postcondition": _OPT_STR,
                "fencing_token": {"type": "integer"},
            },
            ["request_id", "session_id", "element_ref", "page_revision", "idempotency_key"],
        ),
        "outputSchema": _strict_schema({"job_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.element.fill": {
        "title": "Fill Element",
        "description": "Fill a form field; secrets must use single-use secret_ref.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {
                "request_id": _STR,
                "session_id": _STR,
                "element_ref": _STR,
                "page_revision": _STR,
                "idempotency_key": _STR,
                "value": _OPT_STR,
                "secret_ref": _OPT_STR,
                "fencing_token": {"type": "integer"},
            },
            ["request_id", "session_id", "element_ref", "page_revision", "idempotency_key"],
        ),
        "outputSchema": _strict_schema({"job_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.element.select": {
        "title": "Select Option",
        "description": "Select a validated option on a select control.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {
                "request_id": _STR,
                "session_id": _STR,
                "element_ref": _STR,
                "page_revision": _STR,
                "option": _STR,
                "idempotency_key": _STR,
            },
            ["request_id", "session_id", "element_ref", "page_revision", "option", "idempotency_key"],
        ),
        "outputSchema": _strict_schema({"job_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.element.press": {
        "title": "Press Key",
        "description": "Press an allowlisted key without OS-level dangerous shortcuts.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {
                "request_id": _STR,
                "session_id": _STR,
                "element_ref": _STR,
                "page_revision": _STR,
                "key": _STR,
                "idempotency_key": _STR,
            },
            ["request_id", "session_id", "element_ref", "page_revision", "key", "idempotency_key"],
        ),
        "outputSchema": _strict_schema({"job_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.page.screenshot": {
        "title": "Capture Screenshot",
        "description": "Capture a redacted screenshot returned as a TTL-bound artifact reference.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:page:read",
        "inputSchema": _strict_schema({"request_id": _STR, "session_id": _STR}, ["request_id", "session_id"]),
        "outputSchema": _strict_schema({"artifact_ref": _STR, "ttl_seconds": {"type": "integer"}}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.download.request": {
        "title": "Request Download",
        "description": "Download a file from an allowlisted origin with quarantine and magic-byte scan.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {"request_id": _STR, "session_id": _STR, "url": _STR, "filename": _STR},
            ["request_id", "session_id", "url", "filename"],
        ),
        "outputSchema": _strict_schema({"artifact_ref": _STR, "scan_status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.job.get": {
        "title": "Get Job",
        "description": "Read tenant-scoped job state and safe result.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:session:read",
        "inputSchema": _strict_schema({"request_id": _STR, "job_id": _STR}, ["request_id", "job_id"]),
        "outputSchema": _strict_schema({"job_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.job.cancel": {
        "title": "Cancel Job",
        "description": "Cancel an uncommitted job without claiming rollback of committed writes.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:action:request",
        "inputSchema": _strict_schema({"request_id": _STR, "job_id": _STR}, ["request_id", "job_id"]),
        "outputSchema": _strict_schema({"job_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.action.preview": {
        "title": "Preview Canonical Action",
        "description": "Build a read-only server-side canonical preview before approval/commit.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:action:request",
        "inputSchema": _strict_schema(
            {
                "request_id": _STR,
                "session_id": _STR,
                "tool_name": _STR,
                "element_ref": _STR,
                "page_revision": _STR,
                "args": _OBJ,
                "expected_postcondition": _STR,
            },
            ["request_id", "session_id", "tool_name", "element_ref", "page_revision", "args", "expected_postcondition"],
        ),
        "outputSchema": _strict_schema({"proposal_id": _STR, "digest": _STR, "risk_tier": _STR}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.approval.request": {
        "title": "Request Action Approval",
        "description": "Create an immutable approval digest for a classified state-changing action.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:action:request",
        "inputSchema": _strict_schema(
            {"request_id": _STR, "proposal_id": _STR, "idempotency_key": _STR},
            ["request_id", "proposal_id", "idempotency_key"],
        ),
        "outputSchema": _strict_schema({"approval_id": _STR, "digest": _STR, "nonce": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.approval.commit": {
        "title": "Commit Approved Action",
        "description": "Execute a single approved action after digest, nonce, lock, and state checks.",
        "risk_default": RiskTier.R2.value,
        "required_scope": "browser:action:commit",
        "inputSchema": _strict_schema(
            {
                "request_id": _STR,
                "approval_id": _STR,
                "nonce": _STR,
                "idempotency_key": _STR,
                "fencing_token": {"type": "integer"},
            },
            ["request_id", "approval_id", "nonce", "idempotency_key"],
        ),
        "outputSchema": _strict_schema({"job_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.handoff.create": {
        "title": "Create Human Handoff",
        "description": "Pause worker and request human action for login/MFA/CAPTCHA/challenge.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {"request_id": _STR, "session_id": _STR, "reason": _STR},
            ["request_id", "session_id", "reason"],
        ),
        "outputSchema": _strict_schema({"handoff_id": _STR, "resume_token": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.handoff.resume": {
        "title": "Resume Human Handoff",
        "description": "Resume a paused session after verified manual human completion.",
        "risk_default": RiskTier.R1.value,
        "required_scope": "browser:page:interact",
        "inputSchema": _strict_schema(
            {"request_id": _STR, "session_id": _STR, "handoff_id": _STR, "resume_token": _STR},
            ["request_id", "session_id", "handoff_id", "resume_token"],
        ),
        "outputSchema": _strict_schema({"session_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    "browser.audit.query": {
        "title": "Query Audit Ledger",
        "description": "Read redacted tenant-scoped audit events for authorized auditors.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:audit:read",
        "inputSchema": _strict_schema({"request_id": _STR, "limit": {"type": "integer"}}, ["request_id"]),
        "outputSchema": _strict_schema({"events": {"type": "array"}}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.audit.verify": {
        "title": "Verify Audit Chain",
        "description": "Read-only verification of audit hash chain and immutable store sync.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:audit:read",
        "inputSchema": _strict_schema({"request_id": _STR}, ["request_id"]),
        "outputSchema": _strict_schema({"valid": {"type": "boolean"}, "checked_events": {"type": "integer"}}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    "browser.provider.health": {
        "title": "Provider Health",
        "description": "Read sanitized provider/adapter health without exposing credentials.",
        "risk_default": RiskTier.R0.value,
        "required_scope": "browser:session:read",
        "inputSchema": _strict_schema({"request_id": _STR}, ["request_id"]),
        "outputSchema": _strict_schema({"provider_id": _STR, "status": _STR}),
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
}


def compute_tool_schema_hash(tool_name: str, definition: dict[str, Any]) -> str:
    """Compute SHA-256 over canonicalized full tool definition (Section 8.3)."""
    canonical_payload = {
        "name": tool_name,
        "title": definition["title"],
        "description": definition["description"],
        "inputSchema": definition["inputSchema"],
        "outputSchema": definition["outputSchema"],
        "annotations": definition["annotations"],
    }
    encoded = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class ToolSchemaRegistry:
    """Immutable-per-release tool registry with schema drift detection (FR-022, T-12, T-34)."""

    build_id: str
    policy_version: str
    definitions: dict[str, dict[str, Any]] = field(default_factory=lambda: dict(TOOL_CATALOG))
    hashes: dict[str, str] = field(init=False)

    def __post_init__(self) -> None:
        self.hashes = {
            name: compute_tool_schema_hash(name, defn)
            for name, defn in sorted(self.definitions.items())
        }

    def list_tools_for_scopes(self, scopes: tuple[str, ...]) -> list[dict[str, Any]]:
        """Deterministic tools/list filtered by principal scopes (Section 8.1)."""
        allowed = set(scopes)
        result = []
        for name in sorted(self.definitions):
            defn = self.definitions[name]
            if "mcp:tools" in allowed and (
                defn["required_scope"] in allowed or "browser:admin" in allowed
            ):
                result.append({"name": name, "schema_hash": self.hashes[name], **defn})
        return result

    def verify_no_drift(self, current_definitions: dict[str, dict[str, Any]]) -> list[str]:
        """Return tool names whose canonical schema hash drifted from the pinned build."""
        drifted: list[str] = []
        all_names = sorted(set(self.hashes) | set(current_definitions))
        for name in all_names:
            if name not in self.hashes or name not in current_definitions:
                drifted.append(name)
                continue
            if compute_tool_schema_hash(name, current_definitions[name]) != self.hashes[name]:
                drifted.append(name)
        return drifted

    def validate_input(self, tool_name: str, payload: dict[str, Any]) -> None:
        """Enforce strict additionalProperties=False and required fields without $ref."""
        if tool_name not in self.definitions:
            raise ControlPlaneError("UNKNOWN_TOOL", f"Tool '{tool_name}' is not registered.", 404)
        schema = self.definitions[tool_name]["inputSchema"]
        allowed_keys = set(schema["properties"].keys())
        extra_keys = set(payload.keys()) - allowed_keys
        if extra_keys:
            raise ControlPlaneError(
                "SCHEMA_VALIDATION_ERROR",
                f"Unexpected properties rejected: {sorted(extra_keys)}",
                400,
            )
        missing = [k for k in schema.get("required", []) if k not in payload or payload[k] in (None, "")]
        if missing:
            raise ControlPlaneError(
                "SCHEMA_VALIDATION_ERROR",
                f"Missing required properties: {missing}",
                400,
            )
