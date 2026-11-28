# 08 — Dynamic Document Architecture Engine

## 1. Responsibility

Propose and manage a project-specific document tree. This engine decides *what documents should exist and why*; it does not author full document content.

## 2. Inputs

- approved brief revision;
- atomic requirement set;
- source register and authority labels;
- intended readers/downstream consumers;
- deliverable formats;
- acceptance criteria;
- workspace/project document-type registry;
- templates and schemas available to the project.

## 3. Planning algorithm

### Step 1 — Deliverable decomposition
Identify the primary output and supporting deliverables. Separate required, optional, conditional, and inferred deliverables.

### Step 2 — Document boundary
For each deliverable, decide whether it should be a separate document or a section. Create a separate document only when it has a distinct purpose, reader, lifecycle, dependency, approval gate, or output format.

### Step 3 — Canonical ownership
Identify data/facts that would otherwise be duplicated. Assign one canonical record/document as owner and make other documents reference it.

### Step 4 — Blueprint construction
Build complete document nodes using `06_DOCUMENT_METAMODEL.md`.

### Step 5 — Dependency graph
Add directed edges only when one document genuinely requires another's approved information. Label edge type and mandatory/optional conditions.

### Step 6 — Generation ordering
Topologically sort mandatory dependencies. If a cycle exists, report it; do not arbitrarily break it. If an iterative design is required, model it as explicit review/revision rounds rather than a circular dependency.

### Step 7 — Coverage analysis
Map every mandatory requirement to at least one document/section/check. Identify requirements not covered and documents that do not map to a requirement or useful support role.

### Step 8 — Complexity review
Identify over-fragmentation, duplicated purpose, giant overloaded documents, missing control documents, and unnecessary structured formats.

### Step 9 — User approval
Present tree, rationale, dependency graph, assumptions, and unknowns. The plan remains `DRAFT` until owner approval.

## 4. Plan quality rules

- Minimal complete tree, not maximal tree.
- Every node has a distinct purpose and reader.
- Every required deliverable is covered.
- Every node has measurable acceptance criteria.
- Optional inferred nodes are clearly labeled.
- Every dependency resolves.
- No accidental duplicate paths or IDs.
- No dependency cycles.
- Each output format has a clear reason.
- Shared canonical facts have a single authority owner.

## 5. Change impact

A brief or plan change creates a proposed new plan version. The engine compares old/new nodes and classifies each as `UNCHANGED`, `MODIFIED`, `ADDED`, `REMOVED`, or `REQUIRES_REVIEW`. Removing a node with approved revisions requires explicit handling; do not delete historical revisions.

## 6. Plan output

The plan output must include:
- plan metadata/version;
- tree paths;
- document nodes;
- requirement coverage matrix;
- source requirements;
- dependency matrix and graph;
- generation order;
- optional/inferred deliverables;
- exclusions;
- ambiguities/assumptions;
- plan validation findings;
- approval state.

## 7. Plan validation

A plan is structurally valid only if all node contracts pass, dependencies resolve, cycles are absent, paths are unique/safe, required requirements are covered, and the plan's mandatory acceptance criteria exist. Structural validity does not itself approve the plan.
