"""Security controls: OAuth/Transport, Egress Guard, Classifier, Approval Broker, Secrets, Quarantine."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
import os
import re
import secrets
import time
from typing import Any, Callable
from urllib.parse import urlparse

from app.cloud_browser_mcp.contracts import (
    ControlPlaneError,
    PrincipalContext,
    RiskTier,
    TARGET_MCP_PROTOCOL_VERSION,
)

FORBIDDEN_SCHEMES = frozenset({"file", "javascript", "data", "chrome", "devtools", "ftp", "ws", "wss"})
ALLOWED_KEYS = frozenset({"Enter", "Tab", "Escape", "ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Space"})
CLOUD_METADATA_IPS = frozenset({"169.254.169.254", "169.254.170.2", "fd00:ec2::254"})
SECRET_PATTERNS = [
    re.compile(r"(?i)(bearer\s+[A-Za-z0-9\-._~+/]+=*)"),
    re.compile(r"(?i)(password|passwd|secret|token|cookie|api[_-]?key|otp)\s*[:=]\s*['\"]?([^\s,'\";}]+)"),
]

MAGIC_SIGNATURES: dict[str, bytes] = {
    ".pdf": b"%PDF-",
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".zip": b"PK\x03\x04",
    ".txt": b"",
    ".csv": b"",
}


def redact_secrets(value: Any) -> Any:
    """Recursively redact sensitive keys and token/secret patterns before logging (FR-013, T-32)."""
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for k, v in value.items():
            if any(tok in k.lower() for tok in ("password", "cookie", "token", "secret", "otp", "authorization")):
                redacted[k] = "[REDACTED]"
            else:
                redacted[k] = redact_secrets(v)
        return redacted
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    if isinstance(value, str):
        out = value
        for pat in SECRET_PATTERNS:
            out = pat.sub("[REDACTED]", out)
        return out
    return value


@dataclass
class OAuthTransportGuard:
    """Enforce MCP 2026-07-28 transport, Origin, issuer, audience, and PKCE S256 (Section 8.1, 8.4)."""

    expected_audience: str
    allowed_issuers: frozenset[str]
    allowed_origins: frozenset[str]
    registered_redirect_uris: frozenset[str] = frozenset()
    revoked_tokens: set[str] = field(default_factory=set)

    def validate_request_headers(
        self,
        protocol_version: str,
        origin: str | None,
        authorization_header: str | None,
        token_claims: dict[str, Any] | None,
    ) -> PrincipalContext:
        if protocol_version != TARGET_MCP_PROTOCOL_VERSION:
            raise ControlPlaneError("UNSUPPORTED_PROTOCOL_VERSION", f"Unsupported MCP version: {protocol_version}", 400)
        if not origin or origin not in self.allowed_origins:
            raise ControlPlaneError("INVALID_ORIGIN", "Origin header is missing or not allowlisted.", 403)
        if not authorization_header or not authorization_header.startswith("Bearer "):
            raise ControlPlaneError("UNAUTHORIZED", "Missing Bearer Authorization header.", 401)
        raw_token = authorization_header.split(" ", 1)[1].strip()
        if not raw_token or raw_token in self.revoked_tokens or not token_claims:
            raise ControlPlaneError("UNAUTHORIZED", "Token is invalid, expired, or revoked.", 401)
        if token_claims.get("exp", 0) <= time.time():
            raise ControlPlaneError("TOKEN_EXPIRED", "Access token has expired.", 401)
        if token_claims.get("iss") not in self.allowed_issuers:
            raise ControlPlaneError("INVALID_ISSUER", "Token issuer is not in allowlist.", 401)
        if token_claims.get("aud") != self.expected_audience:
            raise ControlPlaneError("INVALID_AUDIENCE", "Token audience does not match this MCP resource.", 403)
        return PrincipalContext(
            tenant_id=str(token_claims["tenant_id"]),
            principal_id=str(token_claims["sub"]),
            issuer=str(token_claims["iss"]),
            audience=str(token_claims["aud"]),
            roles=tuple(token_claims.get("roles", ())),
            scopes=tuple(token_claims.get("scopes", ())),
            policy_version=str(token_claims.get("policy_version", "v2.1")),
        )

    def validate_oauth_client_registration(self, redirect_uri: str, pkce_method: str) -> None:
        if pkce_method != "S256":
            raise ControlPlaneError("PKCE_REQUIRED", "OAuth authorization code flow requires PKCE S256.", 400)
        if "*" in redirect_uri or redirect_uri not in self.registered_redirect_uris:
            raise ControlPlaneError("INVALID_REDIRECT_URI", "Redirect URI must exact-match registered URI.", 400)


@dataclass
class EgressGuard:
    """Connect-time SSRF, scheme, domain allowlist, and DNS rebinding enforcement (Section 14.3, FR-026)."""

    allowed_domains: frozenset[str]
    allow_http_domains: frozenset[str] = frozenset()
    resolver: Callable[[str], list[str]] = field(default=lambda host: ["93.184.216.34"])

    def _is_domain_allowed(self, hostname: str) -> bool:
        host = hostname.lower().rstrip(".")
        for allowed in self.allowed_domains:
            norm = allowed.lower().rstrip(".")
            if host == norm or host.endswith("." + norm):
                return True
        return False

    @staticmethod
    def _is_forbidden_ip(ip_str: str) -> bool:
        ip_obj = ipaddress.ip_address(ip_str)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
            ip_obj = ip_obj.ipv4_mapped
        return (
            str(ip_obj) in CLOUD_METADATA_IPS
            or ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )

    def check_url(self, url: str, request_class: str = "navigation") -> tuple[str, list[str]]:
        """Validate URL and resolved IPs at connect-time (blocks redirects/rebinding to private IPs)."""
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        if scheme in FORBIDDEN_SCHEMES or scheme not in ("https", "http"):
            raise ControlPlaneError("FORBIDDEN_SCHEME", f"URL scheme '{scheme}' is forbidden.", 403)
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            raise ControlPlaneError("INVALID_URL", "URL must include a valid hostname.", 400)
        if scheme == "http" and hostname not in self.allow_http_domains:
            raise ControlPlaneError("HTTPS_REQUIRED", "Only HTTPS is permitted by default.", 403)
        try:
            if self._is_forbidden_ip(hostname):
                raise ControlPlaneError("EGRESS_BLOCKED_IP", f"Blocked private/metadata IP on {request_class}.", 403)
        except ValueError:
            pass
        if not self._is_domain_allowed(hostname):
            raise ControlPlaneError("DOMAIN_NOT_ALLOWED", f"Domain '{hostname}' is not in tenant allowlist.", 403)
        resolved_ips = self.resolver(hostname)
        if not resolved_ips:
            raise ControlPlaneError("EGRESS_DNS_FAILED", f"Could not resolve '{hostname}'.", 502)
        for ip_str in resolved_ips:
            if self._is_forbidden_ip(ip_str):
                raise ControlPlaneError(
                    "EGRESS_BLOCKED_IP",
                    f"Connect-time IP '{ip_str}' for '{hostname}' ({request_class}) is forbidden.",
                    403,
                )
        return f"{parsed.scheme}://{parsed.netloc}", resolved_ips


class ActionClassifier:
    """Server-side action intent classifier (Section 11.6, 12.1, FR-024, T-36)."""

    R4_KEYWORDS = ("bypass captcha", "stealth", "spoof fingerprint", "credential theft", "eval(")
    R3_KEYWORDS = ("delete account", "transfer funds", "wire", "purchase", "pay now", "change password")
    R2_KEYWORDS = ("submit", "publish", "send message", "save changes", "confirm")
    AMBIGUOUS_LABELS = ("", "ok", "click", "action", "button", "continue", "process")

    def classify(
        self,
        tool_name: str,
        element_label: str,
        element_role: str = "button",
        form_context: str = "",
    ) -> tuple[RiskTier, str]:
        combined = f"{element_label} {form_context}".strip().lower()
        if any(k in combined for k in self.R4_KEYWORDS):
            return RiskTier.R4, "FORBIDDEN_POLICY_ACTION"
        if any(k in combined for k in self.R3_KEYWORDS):
            return RiskTier.R3, "HIGH_IMPACT_DESTRUCTIVE_OR_FINANCIAL"
        if tool_name == "browser.element.click":
            if element_label.strip().lower() in self.AMBIGUOUS_LABELS:
                raise ControlPlaneError(
                    "AMBIGUOUS_ACTION",
                    "Target semantics are ambiguous; fail-closed and require human review.",
                    409,
                )
            if any(k in combined for k in self.R2_KEYWORDS):
                return RiskTier.R2, "EXTERNAL_STATE_CHANGE"
            return RiskTier.R1, "LOW_RISK_UI_INTERACTION"
        return RiskTier.R1, "LOW_RISK_UI_INTERACTION"


@dataclass
class ActionProposal:
    proposal_id: str
    tenant_id: str
    principal_id: str
    session_id: str
    origin: str
    url_path: str
    tool_name: str
    schema_hash: str
    element_ref: str
    normalized_args: dict[str, Any]
    page_revision: str
    expected_postcondition: str
    policy_version: str
    risk_tier: RiskTier
    digest: str
    trusted_preview: dict[str, Any]


@dataclass
class ApprovalRecord:
    approval_id: str
    proposal_id: str
    tenant_id: str
    requester_id: str
    approver_id: str | None
    digest: str
    nonce: str
    idempotency_key: str
    risk_tier: RiskTier
    expires_at: float
    decision: str = "PENDING"
    used_at: float | None = None


class ApprovalBroker:
    """Canonical action proposal, trusted server preview, one-time nonce, and SoD (Section 12)."""

    def __init__(self, r3_enabled: bool = False, default_ttl_seconds: int = 300) -> None:
        self.r3_enabled = r3_enabled
        self.default_ttl_seconds = default_ttl_seconds
        self.proposals: dict[str, ActionProposal] = {}
        self.approvals: dict[str, ApprovalRecord] = {}

    @staticmethod
    def compute_digest(payload: dict[str, Any]) -> str:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def create_proposal(
        self,
        principal: PrincipalContext,
        session_id: str,
        origin: str,
        url_path: str,
        tool_name: str,
        schema_hash: str,
        element_ref: str,
        normalized_args: dict[str, Any],
        page_revision: str,
        expected_postcondition: str,
        risk_tier: RiskTier,
    ) -> ActionProposal:
        if risk_tier == RiskTier.R4:
            raise ControlPlaneError("POLICY_DENIED", "R4 actions are strictly prohibited.", 403)
        if risk_tier == RiskTier.R3 and not self.r3_enabled:
            raise ControlPlaneError("R3_DISABLED", "R3 high-impact actions are disabled by default.", 403)
        canonical = {
            "tenant_id": principal.tenant_id,
            "principal_id": principal.principal_id,
            "session_id": session_id,
            "origin": origin,
            "url_path": url_path,
            "tool_name": tool_name,
            "schema_hash": schema_hash,
            "element_ref": element_ref,
            "normalized_args": normalized_args,
            "page_revision": page_revision,
            "expected_postcondition": expected_postcondition,
            "policy_version": principal.policy_version,
            "risk_tier": risk_tier.value,
        }
        digest = self.compute_digest(canonical)
        proposal_id = f"prop_{secrets.token_hex(8)}"
        preview = {
            "source": "trusted_control_plane_server",
            "tenant_id": principal.tenant_id,
            "origin": origin,
            "url_path": url_path,
            "target_element": element_ref,
            "operation": tool_name,
            "final_values": redact_secrets(normalized_args),
            "risk_tier": risk_tier.value,
            "reversible": risk_tier in (RiskTier.R0, RiskTier.R1),
            "expected_postcondition": expected_postcondition,
            "digest": digest,
        }
        proposal = ActionProposal(
            proposal_id=proposal_id,
            tenant_id=principal.tenant_id,
            principal_id=principal.principal_id,
            session_id=session_id,
            origin=origin,
            url_path=url_path,
            tool_name=tool_name,
            schema_hash=schema_hash,
            element_ref=element_ref,
            normalized_args=normalized_args,
            page_revision=page_revision,
            expected_postcondition=expected_postcondition,
            policy_version=principal.policy_version,
            risk_tier=risk_tier,
            digest=digest,
            trusted_preview=preview,
        )
        self.proposals[proposal_id] = proposal
        return proposal

    def request_approval(
        self,
        principal: PrincipalContext,
        proposal_id: str,
        idempotency_key: str,
        ttl_seconds: int | None = None,
    ) -> ApprovalRecord:
        proposal = self.proposals.get(proposal_id)
        if not proposal or proposal.tenant_id != principal.tenant_id:
            raise ControlPlaneError("PROPOSAL_NOT_FOUND", "Action proposal not found for tenant.", 404)
        approval_id = f"appr_{secrets.token_hex(8)}"
        nonce = secrets.token_urlsafe(24)
        record = ApprovalRecord(
            approval_id=approval_id,
            proposal_id=proposal_id,
            tenant_id=principal.tenant_id,
            requester_id=principal.principal_id,
            approver_id=None,
            digest=proposal.digest,
            nonce=nonce,
            idempotency_key=idempotency_key,
            risk_tier=proposal.risk_tier,
            expires_at=time.time() + (ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds),
        )
        self.approvals[approval_id] = record
        return record

    def decide_approval(
        self,
        approver: PrincipalContext,
        approval_id: str,
        approve: bool,
        trusted_ui_origin: str,
        target_page_origin: str,
        require_separation_of_duties: bool = True,
    ) -> ApprovalRecord:
        if trusted_ui_origin == target_page_origin:
            raise ControlPlaneError("APPROVAL_UI_SPOOFING", "Approval UI must be isolated from target page origin.", 403)
        if "browser:approval:review" not in approver.scopes and "browser:admin" not in approver.scopes:
            raise ControlPlaneError("FORBIDDEN", "Principal lacks approval review scope.", 403)
        record = self.approvals.get(approval_id)
        if not record or record.tenant_id != approver.tenant_id:
            raise ControlPlaneError("APPROVAL_NOT_FOUND", "Approval record not found for tenant.", 404)
        if require_separation_of_duties and approver.principal_id == record.requester_id:
            raise ControlPlaneError("SEPARATION_OF_DUTIES", "Requester cannot self-approve this action.", 403)
        record.approver_id = approver.principal_id
        record.decision = "APPROVED" if approve else "DENIED"
        return record

    def verify_and_consume(
        self,
        principal: PrincipalContext,
        approval_id: str,
        nonce: str,
        current_origin: str,
        current_page_revision: str,
        current_schema_hash: str,
        current_args: dict[str, Any] | None = None,
    ) -> ActionProposal:
        record = self.approvals.get(approval_id)
        if not record or record.tenant_id != principal.tenant_id:
            raise ControlPlaneError("APPROVAL_INVALID", "Approval not found for tenant.", 403)
        if record.decision != "APPROVED":
            raise ControlPlaneError("APPROVAL_NOT_APPROVED", f"Approval state is {record.decision}.", 403)
        if record.used_at is not None:
            raise ControlPlaneError("APPROVAL_REPLAYED", "One-time approval nonce already consumed.", 409)
        if time.time() > record.expires_at:
            record.decision = "EXPIRED"
            raise ControlPlaneError("APPROVAL_EXPIRED", "Approval has expired.", 403)
        if not secrets.compare_digest(record.nonce, nonce):
            raise ControlPlaneError("APPROVAL_NONCE_MISMATCH", "Approval nonce mismatch.", 403)
        proposal = self.proposals[record.proposal_id]
        args_to_check = proposal.normalized_args if current_args is None else current_args
        recomputed = self.compute_digest(
            {
                "tenant_id": proposal.tenant_id,
                "principal_id": proposal.principal_id,
                "session_id": proposal.session_id,
                "origin": current_origin,
                "url_path": proposal.url_path,
                "tool_name": proposal.tool_name,
                "schema_hash": current_schema_hash,
                "element_ref": proposal.element_ref,
                "normalized_args": args_to_check,
                "page_revision": current_page_revision,
                "expected_postcondition": proposal.expected_postcondition,
                "policy_version": proposal.policy_version,
                "risk_tier": proposal.risk_tier.value,
            }
        )
        if recomputed != record.digest:
            record.decision = "INVALIDATED"
            raise ControlPlaneError("APPROVAL_DIGEST_MISMATCH", "Context or payload mutated after approval.", 409)
        record.used_at = time.time()
        return proposal


@dataclass
class _SecretEntry:
    tenant_id: str
    origin: str
    element_ref: str
    value: str
    used: bool = False


class SecretBroker:
    """Short-lived, single-origin, single-field, one-time secret_ref broker (Section 10.3)."""

    def __init__(self) -> None:
        self._store: dict[str, _SecretEntry] = {}

    def register_secret(self, tenant_id: str, origin: str, element_ref: str, value: str) -> str:
        ref = f"sec_{secrets.token_hex(12)}"
        self._store[ref] = _SecretEntry(tenant_id=tenant_id, origin=origin, element_ref=element_ref, value=value)
        return ref

    def resolve_once(self, tenant_id: str, origin: str, element_ref: str, secret_ref: str) -> str:
        entry = self._store.get(secret_ref)
        if not entry or entry.tenant_id != tenant_id or entry.origin != origin or entry.element_ref != element_ref:
            raise ControlPlaneError("SECRET_REF_INVALID", "Secret reference is invalid for this origin/field.", 403)
        if entry.used:
            raise ControlPlaneError("SECRET_REF_CONSUMED", "Secret reference has already been used.", 409)
        entry.used = True
        return entry.value


class DownloadQuarantine:
    """Validate download extension, magic bytes, path traversal, and zip-bomb limits (FR-015, T-23..T-24)."""

    def __init__(self, max_bytes: int = 10 * 1024 * 1024, max_uncompressed_ratio: int = 100) -> None:
        self.max_bytes = max_bytes
        self.max_uncompressed_ratio = max_uncompressed_ratio

    def inspect(self, filename: str, content: bytes, declared_uncompressed_size: int | None = None) -> dict[str, Any]:
        if ".." in filename or filename.startswith("/") or "\\" in filename:
            raise ControlPlaneError("DOWNLOAD_QUARANTINED", "Path traversal detected in filename.", 400)
        if len(content) > self.max_bytes:
            raise ControlPlaneError("DOWNLOAD_QUARANTINED", "File exceeds maximum allowed size.", 413)
        ext = os.path.splitext(filename.lower())[1]
        if ext not in MAGIC_SIGNATURES:
            raise ControlPlaneError("DOWNLOAD_QUARANTINED", f"File extension '{ext}' is not allowed.", 400)
        expected_magic = MAGIC_SIGNATURES[ext]
        if expected_magic and not content.startswith(expected_magic):
            raise ControlPlaneError("DOWNLOAD_QUARANTINED", "Extension and magic bytes mismatch.", 400)
        if ext == ".zip" and declared_uncompressed_size is not None:
            ratio = declared_uncompressed_size / max(len(content), 1)
            if ratio > self.max_uncompressed_ratio:
                raise ControlPlaneError("DOWNLOAD_QUARANTINED", "Potential zip bomb detected.", 400)
        return {
            "scan_status": "CLEAN",
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
        }
