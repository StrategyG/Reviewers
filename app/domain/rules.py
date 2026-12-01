"""Deterministic plan rules (spec section 6) — pure functions, no DB.

Two parts:
1. ``validate_plan`` — the plan validation engine used at propose,
   edit, and before approve. Returns structured findings; a plan is
   valid only when no finding has status FAIL.
2. ``propose_plan_nodes`` — the deterministic proposal algorithm
   (parse brief -> classify -> primary + supporting documents -> tree
   with full node definitions + rationale). This is a rule algorithm,
   NOT an AI provider call: Fase 3 adds provider adapters; Fase 2
   proposals must be reproducible from the same brief + parameters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Ruleset version stamped on every validation result.
PLAN_RULESET_VERSION = "plan-ruleset-1.0"

# Fragmentation warning threshold (spec 6 step 6: excessive
# fragmentation). Above this many nodes the plan is flagged, not failed.
MAX_NODES_BEFORE_FRAGMENTATION_WARNING = 20


@dataclass
class PlanFinding:
    rule_id: str
    severity: str  # CRITICAL / MAJOR / MODERATE / MINOR / INFO
    status: str  # PASS / FAIL (warnings are FAIL=False with severity)
    target: str | None  # node_id / path / "plan"
    message: str
    evidence: str = ""
    expected: str = ""
    recommended_action: str = ""
    # "error" (blocks approval) or "warning" (advisory, does not block).
    level: str = "error"

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "status": self.status,
            "level": self.level,
            "target": self.target,
            "message": self.message,
            "evidence": self.evidence,
            "expected": self.expected,
            "recommended_action": self.recommended_action,
        }


@dataclass
class NodeInput:
    """One node as plain data, so validation works on API payloads and
    on ORM rows alike (callers convert with ``node_to_input``)."""

    node_id: str
    document_id: str
    path: str
    title: str
    node_type: str = "OTHER"
    purpose: str = ""
    intended_reader: str = ""
    format: str = "markdown"
    required: bool = True
    required_sections: list[str] = field(default_factory=list)
    # R2.6 (prompt engine): verbatim-clause contract of the node.
    required_clauses: list[str] = field(default_factory=list)
    forbidden_clauses: list[str] = field(default_factory=list)
    optional_sections: list[str] = field(default_factory=list)
    acceptance_criteria: list[str] = field(default_factory=list)
    parent_node_id: str | None = None


@dataclass
class DependencyInput:
    source_node_id: str
    target_node_id: str
    type: str = "REQUIRES"  # DependencyType value
    mandatory: bool = True
    direction: str = "DEPENDS_ON"


def _fail(rule_id, severity, target, message, evidence="", expected="", action=""):
    return PlanFinding(rule_id, severity, "FAIL", target, message, evidence, expected, action)


def _warn(rule_id, severity, target, message, evidence="", expected="", action=""):
    # Warnings keep status PASS (they do not block approval) but are
    # marked level="warning" so clients can surface them.
    return PlanFinding(rule_id, severity, "PASS", target, message, evidence, expected, action, level="warning")


def validate_plan(
    nodes: list[NodeInput],
    dependencies: list[DependencyInput],
    requested_deliverables: list[str] | None = None,
) -> list[PlanFinding]:
    """Validate a plan tree. Returns findings; plan is valid iff no
    finding has status FAIL."""
    findings: list[PlanFinding] = []
    requested = requested_deliverables or []
    by_id: dict[str, NodeInput] = {}

    # --- Unique IDs / document IDs / paths (spec 6 plan validation) ---
    seen_ids: dict[str, NodeInput] = {}
    seen_doc_ids: dict[str, NodeInput] = {}
    seen_paths: dict[str, NodeInput] = {}
    for node in nodes:
        if node.node_id in seen_ids:
            findings.append(_fail(
                "PLAN-DUP-ID", "CRITICAL", node.node_id,
                f"Duplicate node ID '{node.node_id}'.",
                evidence=f"node_id '{node.node_id}' used by '{seen_ids[node.node_id].title}' and '{node.title}'",
                expected="Every node ID is unique within the plan.",
                action="Rename one of the duplicate node IDs.",
            ))
        else:
            seen_ids[node.node_id] = node
        if node.document_id in seen_doc_ids:
            findings.append(_fail(
                "PLAN-DUP-DOCID", "CRITICAL", node.node_id,
                f"Duplicate document ID '{node.document_id}'.",
                evidence=f"document_id '{node.document_id}' used by '{seen_doc_ids[node.document_id].title}' and '{node.title}'",
                expected="Every document ID is unique within the plan.",
                action="Rename one of the duplicate document IDs.",
            ))
        else:
            seen_doc_ids[node.document_id] = node
        if node.path in seen_paths:
            findings.append(_fail(
                "PLAN-DUP-PATH", "CRITICAL", node.node_id,
                f"Duplicate path '{node.path}'.",
                evidence=f"path '{node.path}' used by '{seen_paths[node.path].title}' and '{node.title}'",
                expected="Every document path is unique within the plan.",
                action="Change one of the duplicate paths.",
            ))
        else:
            seen_paths[node.path] = node
        by_id[node.node_id] = node

    if not nodes:
        findings.append(_fail(
            "PLAN-EMPTY", "CRITICAL", "plan",
            "Plan contains no documents.",
            expected="At least one document node is required.",
            action="Add at least one document node to the plan.",
        ))
        return findings

    # --- Required per-node fields (spec 6 plan validation) ---
    for node in nodes:
        if not node.purpose.strip():
            findings.append(_fail(
                "PLAN-MISSING-PURPOSE", "MAJOR", node.node_id,
                f"Node '{node.node_id}' ('{node.title}') has no purpose.",
                expected="Every document has a distinct purpose.",
                action="Write a purpose stating what this document is for.",
            ))
        if not node.intended_reader.strip():
            findings.append(_fail(
                "PLAN-MISSING-READER", "MAJOR", node.node_id,
                f"Node '{node.node_id}' ('{node.title}') has no intended reader.",
                expected="Every document names its intended reader.",
                action="Set the intended reader for this document.",
            ))
        if not node.format.strip():
            findings.append(_fail(
                "PLAN-MISSING-FORMAT", "MAJOR", node.node_id,
                f"Node '{node.node_id}' ('{node.title}') has no format.",
                expected="Every document declares its format (e.g. markdown).",
                action="Set the document format.",
            ))
        if not node.required_sections:
            findings.append(_fail(
                "PLAN-MISSING-SECTIONS", "MAJOR", node.node_id,
                f"Node '{node.node_id}' ('{node.title}') has no required sections.",
                expected="Every document lists its required sections.",
                action="Add at least one required section.",
            ))
        if not node.acceptance_criteria:
            findings.append(_fail(
                "PLAN-MISSING-ACCEPTANCE", "MAJOR", node.node_id,
                f"Node '{node.node_id}' ('{node.title}') has no testable acceptance criteria.",
                expected="Every document has testable acceptance criteria.",
                action="Add at least one acceptance criterion.",
            ))
        if node.parent_node_id is not None and node.parent_node_id not in by_id:
            findings.append(_fail(
                "PLAN-DANGLING-PARENT", "MAJOR", node.node_id,
                f"Node '{node.node_id}' has parent '{node.parent_node_id}' which does not exist.",
                expected="Every parent reference resolves to a node in the plan.",
                action="Point the node at an existing parent or make it a root node.",
            ))
        if node.parent_node_id == node.node_id:
            findings.append(_fail(
                "PLAN-SELF-PARENT", "MAJOR", node.node_id,
                f"Node '{node.node_id}' is its own parent.",
                expected="A node cannot be its own parent.",
                action="Remove the self parent reference.",
            ))

    # --- Dependencies: dangling + cycles (spec 6 step 6) ---
    graph: dict[str, list[str]] = {n.node_id: [] for n in nodes}
    edge_types: dict[tuple[str, str], str] = {}
    for dep in dependencies:
        if dep.source_node_id not in by_id:
            findings.append(_fail(
                "PLAN-DANGLING-DEP", "CRITICAL", dep.source_node_id,
                f"Dependency source '{dep.source_node_id}' does not exist in the plan.",
                evidence=f"{dep.source_node_id} -> {dep.target_node_id} ({dep.type})",
                expected="Every dependency source resolves to a node in the plan.",
                action="Remove the dependency or fix its source node ID.",
            ))
            continue
        if dep.target_node_id not in by_id:
            if dep.mandatory:
                findings.append(_fail(
                    "PLAN-DANGLING-DEP", "CRITICAL", dep.source_node_id,
                    f"Mandatory dependency of '{dep.source_node_id}' on "
                    f"'{dep.target_node_id}' does not resolve to a node in the plan.",
                    evidence=f"{dep.source_node_id} -> {dep.target_node_id} ({dep.type}, mandatory)",
                    expected="All mandatory dependencies resolve to existing nodes.",
                    action="Add the missing node or remove the dependency.",
                ))
            else:
                findings.append(_warn(
                    "PLAN-DANGLING-DEP-OPTIONAL", "MODERATE", dep.source_node_id,
                    f"Optional dependency of '{dep.source_node_id}' on "
                    f"'{dep.target_node_id}' does not resolve to a node in the plan.",
                    evidence=f"{dep.source_node_id} -> {dep.target_node_id} ({dep.type}, optional)",
                    expected="Optional dependencies should resolve, or be removed.",
                    action="Add the missing node or remove the dependency.",
                ))
            continue
        # Resolve the edge direction: DEPENDS_ON means source needs
        # target first (edge target -> source in execution order);
        # REQUIRED_BY means source is needed by target (edge source ->
        # target). For cycle detection the underlying undirected cycle
        # is the same either way, so record the dependency direction.
        if dep.direction == "REQUIRED_BY":
            graph[dep.source_node_id].append(dep.target_node_id)
            edge_types[(dep.source_node_id, dep.target_node_id)] = dep.type
        else:
            graph[dep.target_node_id].append(dep.source_node_id)
            edge_types[(dep.target_node_id, dep.source_node_id)] = dep.type

    # Cycle detection (DFS, iterative to avoid recursion limits).
    cycles = _find_cycles(graph)
    for cycle in cycles:
        cycle_edges = [
            edge_types.get((cycle[i], cycle[(i + 1) % len(cycle)]), "REQUIRES")
            for i in range(len(cycle))
        ]
        if cycle_edges and all(t == "ITERATIVE" for t in cycle_edges):
            findings.append(_warn(
                "PLAN-CYCLE-ITERATIVE", "MODERATE", cycle[0],
                f"Iterative dependency cycle explicitly declared: {' -> '.join(cycle)} -> {cycle[0]}.",
                evidence="All edges in the cycle are type ITERATIVE.",
                expected="Iterative cycles are allowed only when explicitly declared.",
                action="Confirm the iteration loop is intended; otherwise break the cycle.",
            ))
        else:
            findings.append(_fail(
                "PLAN-CYCLE", "CRITICAL", cycle[0],
                f"Dependency cycle detected: {' -> '.join(cycle)} -> {cycle[0]}.",
                evidence=f"cycle nodes: {', '.join(cycle)}",
                expected="Dependencies form a directed acyclic graph (except explicitly declared ITERATIVE loops).",
                action="Remove or re-type one dependency in the cycle.",
            ))

    # --- Coverage of explicitly requested deliverables (spec 6) ---
    for deliverable in requested:
        needle = _normalize(deliverable)
        if not needle:
            continue
        covered = any(
            needle in _normalize(n.title) or needle in _normalize(n.path)
            or needle in _normalize(n.document_id) or _normalize(n.title) in needle
            for n in nodes
        )
        if not covered:
            findings.append(_fail(
                "PLAN-MISSING-DELIVERABLE", "CRITICAL", "plan",
                f"Requested deliverable '{deliverable}' is not covered by any planned document.",
                evidence=f"requested: '{deliverable}'; planned titles: {', '.join(n.title for n in nodes)}",
                expected="The plan covers every explicitly requested deliverable.",
                action=f"Add a document for '{deliverable}' or remove it from the request.",
            ))

    # --- Warnings: fragmentation + orphan nodes (spec 6 step 6) ---
    if len(nodes) > MAX_NODES_BEFORE_FRAGMENTATION_WARNING:
        findings.append(_warn(
            "PLAN-FRAGMENTATION", "MINOR", "plan",
            f"Plan has {len(nodes)} documents, above the fragmentation "
            f"threshold of {MAX_NODES_BEFORE_FRAGMENTATION_WARNING}.",
            evidence=f"{len(nodes)} nodes",
            expected="Only genuinely necessary documents; no filler to look comprehensive.",
            action="Consider merging documents that share one purpose and reader.",
        ))
    if len(nodes) > 1:
        linked: set[str] = set()
        for dep in dependencies:
            linked.add(dep.source_node_id)
            linked.add(dep.target_node_id)
        for node in nodes:
            if node.node_id not in linked and node.parent_node_id is None:
                findings.append(_warn(
                    "PLAN-ORPHAN-NODE", "MINOR", node.node_id,
                    f"Node '{node.node_id}' ('{node.title}') has no dependencies "
                    "and no parent in a multi-document plan.",
                    expected="Every document is connected to the plan tree or a dependency.",
                    action="Attach the document to a parent or add its dependencies.",
                ))

    return findings


def plan_is_valid(findings: list[PlanFinding]) -> bool:
    return not any(f.status == "FAIL" for f in findings)


def _find_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    """Return each simple cycle found (as node lists, without repeating
    the start node at the end)."""
    cycles: list[list[str]] = []
    WHITE, GREY, BLACK = 0, 1, 2
    color = {n: WHITE for n in graph}
    stack: list[str] = []

    def dfs(start: str) -> None:
        # Iterative DFS with explicit stack of (node, child_index).
        call_stack: list[tuple[str, int]] = [(start, 0)]
        color[start] = GREY
        stack.append(start)
        while call_stack:
            node, idx = call_stack[-1]
            neighbours = graph.get(node, [])
            if idx < len(neighbours):
                call_stack[-1] = (node, idx + 1)
                nxt = neighbours[idx]
                if color.get(nxt, WHITE) == WHITE:
                    color[nxt] = GREY
                    stack.append(nxt)
                    call_stack.append((nxt, 0))
                elif color.get(nxt) == GREY and nxt in stack:
                    at = stack.index(nxt)
                    cycles.append(list(stack[at:]))
            else:
                call_stack.pop()
                stack.pop()
                color[node] = BLACK

    for node in graph:
        if color[node] == WHITE:
            dfs(node)
    return cycles


def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug or "document"


# ---------------------------------------------------------------------------
# Deterministic proposal algorithm (spec 6 steps 1-5, 7)
# ---------------------------------------------------------------------------

_CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "technical": ["api", "system", "software", "architecture", "technical", "engineering", "implementation", "protocol", "specification", "code", "database"],
    "operational": ["process", "procedure", "operations", "workflow", "manual", "guide", "how to", "operations", "checklist", "runbook", "standard operating"],
    "analytical": ["analysis", "report", "research", "evaluation", "assessment", "market", "data", "findings", "survey"],
    "policy": ["policy", "regulation", "compliance", "legal", "governance", "standard", "rules", "guideline"],
    "creative": ["story", "narrative", "creative", "script", "novel", "film", "brand", "campaign"],
    "explanatory": ["guide", "introduction", "overview", "explainer", "tutorial", "handbook", "primer", "about"],
}

# Category -> (supporting node templates) used when the brief names no
# explicit deliverables. Each template: (title suffix, node type,
# required sections, purpose template).
_CATEGORY_TEMPLATES: dict[str, list[tuple[str, str, list[str], str]]] = {
    "technical": [
        ("Technical Specification", "SPECIFICATION", ["Overview", "Requirements", "Architecture", "Interfaces", "Constraints"], "Define the technical requirements and architecture."),
        ("Implementation Guide", "GUIDE", ["Prerequisites", "Setup", "Steps", "Verification"], "Describe how to implement the system step by step."),
        ("Reference", "REFERENCE", ["Glossary", "Endpoints", "Data Model"], "Collect the reference facts other documents rely on."),
    ],
    "operational": [
        ("Operations Manual", "GUIDE", ["Purpose", "Roles", "Procedures", "Checklists"], "Describe the operational procedures and responsibilities."),
        ("Process Reference", "REFERENCE", ["Process Map", "Inputs", "Outputs", "Exceptions"], "Record the process inputs, outputs and exception handling."),
    ],
    "analytical": [
        ("Analysis Report", "REPORT", ["Executive Summary", "Method", "Findings", "Conclusions", "Recommendations"], "Present the analysis, findings and recommendations."),
        ("Evidence Register", "REFERENCE", ["Sources", "Data Tables", "Notes"], "Collect the evidence the report relies on."),
    ],
    "policy": [
        ("Policy Document", "POLICY", ["Purpose", "Scope", "Rules", "Responsibilities", "Enforcement"], "State the binding rules and who must follow them."),
        ("Compliance Checklist", "GUIDE", ["Requirements", "Checks", "Evidence"], "List the checks that prove compliance with the policy."),
    ],
    "creative": [
        ("Creative Treatment", "GUIDE", ["Concept", "Audience", "Structure", "Style"], "Present the creative concept, audience and structure."),
        ("Production Notes", "REFERENCE", ["Assets", "Timeline", "Decisions"], "Record the production decisions and assets."),
    ],
    "explanatory": [
        ("User Guide", "GUIDE", ["Introduction", "Getting Started", "Core Concepts", "Examples", "FAQ"], "Explain the subject to its intended reader."),
        ("FAQ", "REFERENCE", ["Questions", "Answers"], "Answer the questions readers ask most often."),
    ],
    "mixed": [
        ("Main Guide", "GUIDE", ["Introduction", "Core Concepts", "Procedures", "Examples"], "Explain the subject and how to use it."),
        ("Reference", "REFERENCE", ["Glossary", "Sources", "Notes"], "Collect the reference facts other documents rely on."),
    ],
}


def classify_brief(text: str) -> str:
    """Advisory classification (spec 6 step 2). Scores keyword hits;
    'mixed' when two categories tie or none matches."""
    haystack = _normalize(text)
    scores = {
        cat: sum(1 for kw in kws if _normalize(kw) in haystack)
        for cat, kws in _CATEGORY_KEYWORDS.items()
    }
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    if ranked[0][1] == 0:
        return "mixed"
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return "mixed"
    return ranked[0][0]


@dataclass
class ProposedNode:
    node_id: str
    document_id: str
    path: str
    title: str
    node_type: str
    purpose: str
    intended_reader: str
    format: str
    required: bool
    required_sections: list[str]
    optional_sections: list[str]
    inputs: list[str]
    source_requirements: list[str]
    approval_required: bool
    acceptance_criteria: list[str]
    rationale: str
    inferred: bool
    parent_node_id: str | None = None
    # R2.6: exact clauses the generated output must contain verbatim
    # (VAL-REQUIRED-TEXT) and must not contain (VAL-FORBIDDEN-TEXT).
    # The deterministic proposer does not infer clauses — they are
    # set per node via add_node/update_node. Defaults must sit after
    # all non-default fields (dataclass ordering).
    required_clauses: list[str] = field(default_factory=list)
    forbidden_clauses: list[str] = field(default_factory=list)


@dataclass
class ProposedDependency:
    source_node_id: str
    target_node_id: str
    type: str = "REQUIRES"
    mandatory: bool = True
    direction: str = "DEPENDS_ON"
    reason: str = ""


def propose_plan_nodes(
    *,
    brief_snapshot: dict,
    category: str | None = None,
    format_preferences: list[str] | None = None,
    requested_deliverables: list[str] | None = None,
    source_summaries: list[str] | None = None,
) -> tuple[str, list[ProposedNode], list[ProposedDependency]]:
    """Deterministic proposal from a brief snapshot.

    Returns ``(category, nodes, dependencies)``. The overview node is
    always first (primary deliverable, spec 6 step 3); every explicitly
    requested deliverable becomes a required node; when none are
    requested, category templates supply the supporting documents.
    """
    snapshot = brief_snapshot or {}
    text_parts = [
        str(snapshot.get(k) or "")
        for k in ("free_text", "purpose", "background", "scope", "project_name")
    ] + [str(x) for x in (snapshot.get("required_deliverables") or [])]
    combined = "\n".join(text_parts)
    chosen_category = (category or "").strip().lower() or classify_brief(combined)
    if chosen_category not in _CATEGORY_TEMPLATES:
        chosen_category = "mixed"

    formats = [f.strip().lower() for f in (format_preferences or snapshot.get("formats") or []) if f and str(f).strip()]
    fmt = formats[0] if formats else "markdown"
    ext = {"markdown": "md", "json": "json", "csv": "csv", "txt": "txt"}.get(fmt, "md")
    audience = (snapshot.get("audience") or "Project team").strip()
    brief_criteria = [str(c) for c in (snapshot.get("acceptance_criteria") or []) if str(c).strip()]
    sources = source_summaries or []

    requested = list(dict.fromkeys(
        [str(d).strip() for d in (requested_deliverables or snapshot.get("required_deliverables") or []) if str(d).strip()]
    ))

    nodes: list[ProposedNode] = []
    deps: list[ProposedDependency] = []

    def criteria_for(title: str) -> list[str]:
        base = [
            f"All required sections of '{title}' are present and in order.",
            f"'{title}' states its purpose and intended reader.",
        ]
        return base + brief_criteria

    def inputs_for() -> list[str]:
        inputs = ["Approved brief revision"]
        if sources:
            inputs.append("Source inventory (authority labels)")
        return inputs

    # Primary deliverable: project overview (spec 6 step 3).
    overview = ProposedNode(
        node_id="N001", document_id="DOC-001",
        path=f"00_PACKAGE_CONTROL/PROJECT_OVERVIEW.{ext}",
        title="Project Overview", node_type="OVERVIEW",
        purpose="Introduce the project, its purpose, scope and how to navigate the document package.",
        intended_reader=audience, format=fmt, required=True,
        required_sections=["Purpose", "Scope", "Audience", "Document Map"],
        optional_sections=["Background", "Assumptions"],
        inputs=inputs_for(), source_requirements=sources,
        approval_required=True, acceptance_criteria=criteria_for("Project Overview"),
        rationale="Primary deliverable: every package needs one entry point that states purpose, scope and navigation.",
        inferred=False, parent_node_id=None,
    )
    nodes.append(overview)

    if requested:
        for i, deliverable in enumerate(requested, start=2):
            node_id = f"N{i:03d}"
            doc_id = f"DOC-{i:03d}"
            title = deliverable.strip()
            slug = _slug(title)
            nodes.append(ProposedNode(
                node_id=node_id, document_id=doc_id,
                path=f"01_CORE_DOCUMENTS/{slug}.{ext}",
                title=title, node_type="OTHER",
                purpose=f"Deliver the explicitly requested document: {title}.",
                intended_reader=audience, format=fmt, required=True,
                required_sections=["Purpose", "Content", "Summary"],
                optional_sections=["Appendix"],
                inputs=inputs_for(), source_requirements=sources,
                approval_required=True, acceptance_criteria=criteria_for(title),
                rationale=f"Explicitly requested in the brief; covers deliverable '{title}'.",
                inferred=False, parent_node_id="N001",
            ))
            deps.append(ProposedDependency(
                source_node_id=node_id, target_node_id="N001",
                type="REQUIRES", mandatory=True,
                reason="The overview defines the scope and terminology this document follows.",
            ))
    else:
        for i, (title, ntype, sections, purpose) in enumerate(
            _CATEGORY_TEMPLATES[chosen_category], start=2
        ):
            node_id = f"N{i:03d}"
            doc_id = f"DOC-{i:03d}"
            slug = _slug(title)
            nodes.append(ProposedNode(
                node_id=node_id, document_id=doc_id,
                path=f"01_CORE_DOCUMENTS/{slug}.{ext}",
                title=title, node_type=ntype,
                purpose=purpose,
                intended_reader=audience, format=fmt, required=True,
                required_sections=sections,
                optional_sections=["Appendix"],
                inputs=inputs_for(), source_requirements=sources,
                approval_required=True, acceptance_criteria=criteria_for(title),
                rationale=f"Inferred supporting document for a {chosen_category} brief: {purpose}",
                inferred=True, parent_node_id="N001",
            ))
            deps.append(ProposedDependency(
                source_node_id=node_id, target_node_id="N001",
                type="REQUIRES", mandatory=True,
                reason="The overview defines the scope and terminology this document follows.",
            ))
        # Supporting documents build on each other in order.
        for j in range(2, len(nodes)):
            deps.append(ProposedDependency(
                source_node_id=nodes[j].node_id, target_node_id=nodes[j - 1].node_id,
                type="INFORMS", mandatory=False,
                reason=f"'{nodes[j].title}' reuses the canonical facts defined in '{nodes[j-1].title}'.",
            ))

    return chosen_category, nodes, deps
