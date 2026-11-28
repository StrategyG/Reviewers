"use client";

// Validation workspace (Fase 4, spec sections 9, 12): run validation on
// a document, list persisted runs with filterable findings, and show
// the project release-threshold (readiness) blockers. Every finding
// shows evidence, expected result, explanation, and recommended action.
// Advisory (semantic) findings are labelled as such and never shown
// as a deterministic PASS.

import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  api,
  type GdeDocument,
  type ProjectReadiness,
  type ValidationRun,
} from "@/lib/api";

export default function ValidationPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const [documents, setDocuments] = useState<GdeDocument[]>([]);
  const [runs, setRuns] = useState<ValidationRun[]>([]);
  const [readiness, setReadiness] = useState<ProjectReadiness | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [filterDoc, setFilterDoc] = useState("");
  const [filterSeverity, setFilterSeverity] = useState("");
  const [filterStatus, setFilterStatus] = useState("");
  const [filterRule, setFilterRule] = useState("");

  const refresh = useCallback(async () => {
    const query = new URLSearchParams();
    if (filterDoc) query.set("document_id", filterDoc);
    if (filterSeverity) query.set("severity", filterSeverity);
    if (filterStatus) query.set("status", filterStatus);
    if (filterRule) query.set("rule_id", filterRule);
    const [docs, rs, ready] = await Promise.all([
      api<GdeDocument[]>(`/api/v1/projects/${projectId}/documents`),
      api<ValidationRun[]>(`/api/v1/projects/${projectId}/validations?${query.toString()}`),
      api<ProjectReadiness>(`/api/v1/projects/${projectId}/readiness`),
    ]);
    setDocuments(docs);
    setRuns(rs);
    setReadiness(ready);
  }, [projectId, filterDoc, filterSeverity, filterStatus, filterRule]);

  useEffect(() => {
    refresh().catch((e: unknown) =>
      setError(e instanceof ApiError ? e.message : "Failed to load validation data"),
    );
  }, [refresh]);

  async function runValidation(documentId: string) {
    setBusy(documentId);
    setError(null);
    try {
      await api(`/api/v1/documents/${documentId}/validate`, {
        method: "POST",
        body: JSON.stringify({ semantic_mode: "advisory" }),
      });
      await refresh();
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : "Validation failed");
    } finally {
      setBusy(null);
    }
  }

  const docTitle = (id: string) =>
    documents.find((d) => d.id === id)?.title ?? id;

  return (
    <div style={{ marginTop: 24 }}>
      <p>
        <a href={`/projects/${projectId}`}>← Project</a>
      </p>
      <h1>Validation</h1>
      {error && <p style={{ color: "darkred" }}>{error}</p>}

      <section style={{ border: "1px solid #ccc", padding: 12, marginBottom: 16 }}>
        <h2>Release readiness</h2>
        {readiness && (
          <>
            <p>
              Status:{" "}
              <strong>{readiness.ready ? "READY" : "NOT READY"}</strong>
              {readiness.plan_version != null && ` (plan v${readiness.plan_version})`}
            </p>
            {readiness.blockers.length > 0 ? (
              <ul>
                {readiness.blockers.map((b, i) => (
                  <li key={i}>
                    [{b.severity}] {b.message}
                    {b.rule_id ? ` (${b.rule_id})` : ""}
                  </li>
                ))}
              </ul>
            ) : (
              <p>No blockers.</p>
            )}
          </>
        )}
      </section>

      <section style={{ marginBottom: 16 }}>
        <h2>Run validation</h2>
        {documents.length === 0 && <p>No documents yet.</p>}
        <ul>
          {documents.map((d) => (
            <li key={d.id} style={{ marginBottom: 6 }}>
              {d.title} ({d.document_id}) — {d.status}{" "}
              <button disabled={busy === d.id} onClick={() => runValidation(d.id)}>
                {busy === d.id ? "Validating…" : "Validate"}
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h2>Validation runs</h2>
        <div style={{ marginBottom: 12 }}>
          <select value={filterDoc} onChange={(e) => setFilterDoc(e.target.value)} style={{ marginRight: 8 }}>
            <option value="">All documents</option>
            {documents.map((d) => (
              <option key={d.id} value={d.id}>{d.title}</option>
            ))}
          </select>
          <select value={filterSeverity} onChange={(e) => setFilterSeverity(e.target.value)} style={{ marginRight: 8 }}>
            <option value="">All severities</option>
            {["CRITICAL", "MAJOR", "MODERATE", "MINOR", "INFO"].map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <select value={filterStatus} onChange={(e) => setFilterStatus(e.target.value)} style={{ marginRight: 8 }}>
            <option value="">All statuses</option>
            {["PASS", "FAIL", "BLOCKED", "NOT_VERIFIED"].map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <input
            value={filterRule}
            onChange={(e) => setFilterRule(e.target.value)}
            placeholder="Rule ID (e.g. VAL-PLACEHOLDER)"
            style={{ padding: 6, minWidth: 240 }}
          />
        </div>
        {runs.length === 0 && <p>No validation runs yet.</p>}
        {runs.map((run) => (
          <article key={run.id} style={{ border: "1px solid #ccc", padding: 12, marginBottom: 12 }}>
            <h3>
              {docTitle(run.document_id)} — revision v{run.target_revision_version} — {run.status}
            </h3>
            <p style={{ color: "#666" }}>
              {run.ruleset_version} · semantic: {run.semantic_mode} ·{" "}
              {new Date(run.created_at).toLocaleString()} ·{" "}
              {Object.entries(run.summary).map(([k, v]) => `${k}: ${v}`).join(", ")}
            </p>
            {run.limitations.map((lim, i) => (
              <p key={i} style={{ color: "#666", fontSize: 13 }}>Limitation: {lim}</p>
            ))}
            {(run.findings ?? []).length === 0 && <p>No findings match the filters.</p>}
            <ul>
              {(run.findings ?? []).map((f) => (
                <li key={f.id} style={{ marginBottom: 10 }}>
                  <strong>
                    [{f.severity}] {f.rule_id} — {f.status}
                  </strong>
                  {f.advisory && <em> (advisory — heuristic, not a deterministic result)</em>}
                  {f.waived_by_waiver_id && <em> (waived)</em>}
                  <br />
                  {f.message}
                  {f.section && <span> — section: {f.section}</span>}
                  <br />
                  <span style={{ color: "#333" }}>
                    Evidence: {JSON.stringify(f.evidence)}
                  </span>
                  <br />
                  Expected: {f.expected}
                  <br />
                  Explanation: {f.explanation}
                  <br />
                  Recommended action: {f.recommended_action || "—"}
                  {f.disposition && (
                    <>
                      <br />
                      Disposition: {f.disposition.status}
                      {f.disposition.note ? ` — ${f.disposition.note}` : ""}
                    </>
                  )}
                </li>
              ))}
            </ul>
          </article>
        ))}
      </section>
    </div>
  );
}
