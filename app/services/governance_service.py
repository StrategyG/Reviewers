"""R5: Learning & governance — finding/waiver analytics, approval-latency escalation,
one-click audit export (JSON/CSV), and template lifecycle management.

Hard invariants:
- R5.1 suggestions are strictly advisory (advisory_only=True, auto_applied=False);
  humans decide and apply template revisions.
- R5.2 escalations never auto-approve stuck reviews; they notify the project owner.
"""
from __future__ import annotations

import csv
import io
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from app.domain.enums import TemplateLifecycleState


# --- R5.1: Finding & waiver analytics ----------------------------------------

@dataclass(frozen=True)
class TemplateImprovementSuggestion:
    rule_id: str
    section: str
    finding_count: int
    waiver_count: int
    suggestion: str
    advisory_only: bool = True
    auto_applied: bool = False


def analyze_findings_and_waivers(
    findings: Iterable[dict[str, Any]],
    waivers: Iterable[dict[str, Any]] = (),
    *,
    recurrence_threshold: int = 2,
) -> dict[str, Any]:
    """Aggregate recurring findings/waivers and propose advisory template improvements."""
    finding_counts: Counter[tuple[str, str]] = Counter()
    waiver_counts: Counter[tuple[str, str]] = Counter()

    for f in findings:
        rule_id = str(f.get("rule_id") or "UNKNOWN")
        section = str(f.get("section") or "general")
        finding_counts[(rule_id, section)] += 1

    for w in waivers:
        rule_id = str(w.get("rule_id") or "UNKNOWN")
        section = str(w.get("section") or "general")
        waiver_counts[(rule_id, section)] += 1

    suggestions: list[TemplateImprovementSuggestion] = []
    all_keys = sorted(set(finding_counts.keys()) | set(waiver_counts.keys()))
    for rule_id, section in all_keys:
        fc = finding_counts[(rule_id, section)]
        wc = waiver_counts[(rule_id, section)]
        if fc >= recurrence_threshold or wc >= recurrence_threshold:
            if wc >= recurrence_threshold:
                msg = (
                    f"Rule '{rule_id}' in section '{section}' was waived {wc} time(s); "
                    "consider relaxing or clarifying the rule in a new template revision."
                )
            else:
                msg = (
                    f"Rule '{rule_id}' in section '{section}' failed {fc} time(s); "
                    "consider adding explicit prompt/template scaffolding for this section."
                )
            suggestions.append(
                TemplateImprovementSuggestion(
                    rule_id=rule_id,
                    section=section,
                    finding_count=fc,
                    waiver_count=wc,
                    suggestion=msg,
                )
            )

    return {
        "total_findings": sum(finding_counts.values()),
        "total_waivers": sum(waiver_counts.values()),
        "advisory_only": True,
        "auto_applied": False,
        "suggestions": [asdict(s) for s in suggestions],
    }


# --- R5.2: Approval-latency metrics + escalation -----------------------------

def _parse_iso(ts: datetime | str) -> datetime:
    if isinstance(ts, datetime):
        return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def compute_approval_latency(
    reviews: Iterable[dict[str, Any]],
    *,
    sla_hours: float = 48.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute time-in-review per document and escalate stuck reviews to project owners."""
    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    per_document: list[dict[str, Any]] = []
    escalations: list[dict[str, Any]] = []
    completed_hours: list[float] = []

    for r in reviews:
        submitted = _parse_iso(r["submitted_at"])
        decided_raw = r.get("decided_at")
        is_pending = decided_raw is None
        end_time = ref_now if is_pending else _parse_iso(decided_raw)
        hours = round(max(0.0, (end_time - submitted).total_seconds() / 3600.0), 2)
        if not is_pending:
            completed_hours.append(hours)

        entry = {
            "document_id": str(r["document_id"]),
            "project_id": str(r.get("project_id") or ""),
            "owner_id": str(r.get("owner_id") or ""),
            "status": "PENDING" if is_pending else str(r.get("status") or "DECIDED"),
            "hours_in_review": hours,
            "exceeds_sla": is_pending and hours > sla_hours,
        }
        per_document.append(entry)

        if entry["exceeds_sla"]:
            escalations.append(
                {
                    "document_id": entry["document_id"],
                    "project_id": entry["project_id"],
                    "escalated_to_owner_id": entry["owner_id"],
                    "hours_pending": hours,
                    "sla_hours": sla_hours,
                    "auto_approved": False,
                    "reason": (
                        f"Review pending for {hours:.2f}h exceeds {sla_hours:.2f}h SLA; "
                        "escalated to project owner."
                    ),
                }
            )

    avg_hours = round(sum(completed_hours) / len(completed_hours), 2) if completed_hours else 0.0
    return {
        "sla_hours": sla_hours,
        "average_completed_hours": avg_hours,
        "pending_count": sum(1 for d in per_document if d["status"] == "PENDING"),
        "escalation_count": len(escalations),
        "escalations": escalations,
        "documents": per_document,
    }


# --- R5.3: One-click audit export (JSON / CSV) -------------------------------

_AUDIT_CSV_FIELDS = (
    "event_id",
    "timestamp",
    "event_type",
    "actor_id",
    "entity_type",
    "entity_id",
    "detail",
)


def export_audit_trail_json(
    project_id: str,
    events: Iterable[dict[str, Any]],
) -> str:
    """Export a project's full audit trail as formatted JSON for compliance."""
    event_list = list(events)
    payload = {
        "project_id": str(project_id),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "event_count": len(event_list),
        "events": event_list,
    }
    return json.dumps(payload, indent=2, default=str)


def export_audit_trail_csv(events: Iterable[dict[str, Any]]) -> str:
    """Export a project's full audit trail as RFC-4180 CSV for compliance."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_AUDIT_CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for ev in events:
        row = dict(ev)
        if isinstance(row.get("detail"), (dict, list)):
            row["detail"] = json.dumps(row["detail"], sort_keys=True, default=str)
        writer.writerow({k: row.get(k, "") for k in _AUDIT_CSV_FIELDS})
    return buf.getvalue()


# --- R5.4: Template lifecycle (versioning, deprecation, migration) -----------

@dataclass(frozen=True)
class TemplateVersionRecord:
    template_id: str
    version: str
    state: TemplateLifecycleState
    replaced_by_version: str | None = None
    migration_guide: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["state"] = self.state.value
        return data


class TemplateLifecycleRegistry:
    """Manages template versioning, deprecation workflows, and migration guides."""

    def __init__(self) -> None:
        self._records: dict[tuple[str, str], TemplateVersionRecord] = {}

    def register_version(self, template_id: str, version: str) -> TemplateVersionRecord:
        key = (str(template_id).strip(), str(version).strip())
        if not key[0] or not key[1]:
            raise ValueError("template_id and version must not be empty")
        if key in self._records:
            raise ValueError(f"template version already registered: {key[0]}@{key[1]}")
        rec = TemplateVersionRecord(
            template_id=key[0],
            version=key[1],
            state=TemplateLifecycleState.ACTIVE,
        )
        self._records[key] = rec
        return rec

    def restore_record(
        self, template_id: str, version: str, *,
        state: TemplateLifecycleState,
        replaced_by_version: str | None = None,
        migration_guide: str | None = None,
    ) -> TemplateVersionRecord:
        """Restore a record previously persisted (R5.4 wiring).

        The MCP server is spawned fresh per stdio call, so the
        registry cannot hold state between calls — the DB-backed
        lifecycle service hydrates a registry from
        ``template_lifecycle`` rows with this method, then applies
        ``deprecate_version`` / ``retire_version`` so the transition
        rules stay in exactly one place. Unlike ``register_version``
        this never raises for an already-known version: restoring
        overwrites the in-memory record with the stored state.
        """
        key = (str(template_id).strip(), str(version).strip())
        if not key[0] or not key[1]:
            raise ValueError("template_id and version must not be empty")
        rec = TemplateVersionRecord(
            template_id=key[0],
            version=key[1],
            state=state,
            replaced_by_version=(replaced_by_version or None),
            migration_guide=(migration_guide or None),
        )
        self._records[key] = rec
        return rec

    def deprecate_version(
        self,
        template_id: str,
        version: str,
        *,
        replaced_by_version: str,
        migration_guide: str,
    ) -> TemplateVersionRecord:
        key = (str(template_id).strip(), str(version).strip())
        if key not in self._records:
            raise KeyError(f"unknown template version: {key[0]}@{key[1]}")
        if not (replaced_by_version or "").strip():
            raise ValueError("replaced_by_version is required when deprecating a template")
        if not (migration_guide or "").strip():
            raise ValueError("migration_guide is required when deprecating a template")
        rec = TemplateVersionRecord(
            template_id=key[0],
            version=key[1],
            state=TemplateLifecycleState.DEPRECATED,
            replaced_by_version=replaced_by_version.strip(),
            migration_guide=migration_guide.strip(),
        )
        self._records[key] = rec
        return rec

    def retire_version(self, template_id: str, version: str) -> TemplateVersionRecord:
        key = (str(template_id).strip(), str(version).strip())
        existing = self._records.get(key)
        if existing is None:
            raise KeyError(f"unknown template version: {key[0]}@{key[1]}")
        if existing.state != TemplateLifecycleState.DEPRECATED:
            raise ValueError("template version must be DEPRECATED before retirement")
        rec = TemplateVersionRecord(
            template_id=existing.template_id,
            version=existing.version,
            state=TemplateLifecycleState.RETIRED,
            replaced_by_version=existing.replaced_by_version,
            migration_guide=existing.migration_guide,
        )
        self._records[key] = rec
        return rec

    def get_migration_guide(self, template_id: str, version: str) -> dict[str, Any]:
        key = (str(template_id).strip(), str(version).strip())
        rec = self._records.get(key)
        if rec is None:
            raise KeyError(f"unknown template version: {key[0]}@{key[1]}")
        return rec.to_dict()
