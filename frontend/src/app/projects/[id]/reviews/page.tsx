"use client";

// Reviews & Approvals workspace (Fase 4, spec sections 10, 12):
// pending reviews with decisions (approve / request changes /
// comment), approval history (with is_current — an approval is valid
// only on the exact revision it was granted for), and waivers with
// approver, reason, scope, and timestamp.

import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  api,
  type Approval,
  type GdeDocument,
  type Review,
  type Waiver,
} from "@/lib/api";

export default function ReviewsPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const [documents, setDocuments] = useState<GdeDocument[]>([]);
  const [pending, setPending] = useState<Review[]>([]);
  const [allReviews, setAllReviews] = useState<Review[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [waivers, setWaivers] = useState<Waiver[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [comment, setComment] = useState<Record<string, string>>({});
  const [waiverForm, setWaiverForm] = useState({
    scope_type: "RULE",
    scope_rule_id: "",
    scope_document_id: "",
    reason: "",
  });

  const refresh = useCallback(async () => {
    const [docs, pend, all, appr, wv] = await Promise.all([
      api<GdeDocument[]>(`/api/v1/projects/${projectId}/documents`),
      api<Review[]>(`/api/v1/projects/${projectId}/reviews?pending_only=true`),
      api<Review[]>(`/api/v1/projects/${projectId}/reviews`),
      api<Approval[]>(`/api/v1/projects/${projectId}/approvals`),
      api<Waiver[]>(`/api/v1/projects/${projectId}/waivers`),
    ]);
    setDocuments(docs);
    setPending(pend);
    setAllReviews(all);
    setApprovals(appr);
    setWaivers(wv);
  }, [projectId]);

  useEffect(() => {
    refresh().catch((e: unknown) =>
      setError(e instanceof ApiError ? e.message : "Failed to load reviews"),
    );
  }, [refresh]);

  const docTitle = (id: string) =>
    documents.find((d) => d.id === id)?.title ?? id;

  async function decide(reviewId: string, decision: string) {
    setBusy(reviewId + decision);
    setError(null);
    try {
      await api(`/api/v1/reviews/${reviewId}/decision`, {
        method: "POST",
        body: JSON.stringify({ decision, comment: comment[reviewId] || undefined }),
      });
      await refresh();
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : "Decision failed");
    } finally {
      setBusy(null);
    }
  }

  async function createWaiver() {
    setBusy("waiver");
    setError(null);
    try {
      await api(`/api/v1/projects/${projectId}/waivers`, {
        method: "POST",
        body: JSON.stringify({
          scope_type: waiverForm.scope_type,
          scope_rule_id: waiverForm.scope_rule_id || undefined,
          scope_document_id: waiverForm.scope_document_id || undefined,
          reason: waiverForm.reason,
        }),
      });
      setWaiverForm({ scope_type: "RULE", scope_rule_id: "", scope_document_id: "", reason: "" });
      await refresh();
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : "Waiver failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div style={{ marginTop: 24 }}>
      <p>
        <a href={`/projects/${projectId}`}>← Project</a>
      </p>
      <h1>Reviews &amp; Approvals</h1>
      {error && <p style={{ color: "darkred" }}>{error}</p>}

      <section style={{ marginBottom: 16 }}>
        <h2>Pending reviews</h2>
        {pending.length === 0 && <p>No reviews waiting for a decision.</p>}
        <ul>
          {pending.map((r) => (
            <li key={r.id} style={{ border: "1px solid #ccc", padding: 10, marginBottom: 8 }}>
              <strong>{docTitle(r.document_id)}</strong> — revision v{r.revision_version}
              <br />
              Reviewer: {r.reviewer_id.slice(0, 8)}… · assigned{" "}
              {new Date(r.created_at).toLocaleString()}
              {r.comment && (
                <>
                  <br />
                  Note: {r.comment}
                </>
              )}
              <br />
              <input
                value={comment[r.id] ?? ""}
                onChange={(e) => setComment({ ...comment, [r.id]: e.target.value })}
                placeholder="Decision comment (optional)"
                style={{ padding: 6, minWidth: 320, marginTop: 6, marginRight: 8 }}
              />
              <button disabled={busy !== null} onClick={() => decide(r.id, "APPROVE")}>
                Approve
              </button>{" "}
              <button disabled={busy !== null} onClick={() => decide(r.id, "REQUEST_CHANGES")}>
                Request changes
              </button>{" "}
              <button disabled={busy !== null} onClick={() => decide(r.id, "COMMENT")}>
                Comment
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section style={{ marginBottom: 16 }}>
        <h2>Review history</h2>
        {allReviews.length === 0 && <p>No reviews yet.</p>}
        <ul>
          {allReviews.map((r) => (
            <li key={r.id}>
              {docTitle(r.document_id)} v{r.revision_version} — {r.status}
              {r.decision ? ` (${r.decision})` : ""}
              {r.decided_at ? ` · decided ${new Date(r.decided_at).toLocaleString()}` : ""}
            </li>
          ))}
        </ul>
      </section>

      <section style={{ marginBottom: 16 }}>
        <h2>Approvals</h2>
        {approvals.length === 0 && <p>No approvals yet.</p>}
        <ul>
          {approvals.map((a) => (
            <li key={a.id}>
              {a.document_id ? docTitle(a.document_id) : "plan"} — revision v{a.revision_version} —{" "}
              {a.is_current ? "valid (current revision)" : "stale (a newer revision exists)"} ·{" "}
              {new Date(a.created_at).toLocaleString()}
              {a.comment ? ` — ${a.comment}` : ""}
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h2>Waivers</h2>
        {waivers.length === 0 && <p>No waivers yet.</p>}
        <ul>
          {waivers.map((w) => (
            <li key={w.id}>
              [{w.scope_type}] {w.scope_rule_id ?? w.scope_document_id ?? w.scope_finding_id ?? ""} —{" "}
              {w.reason} · {new Date(w.created_at).toLocaleString()}
            </li>
          ))}
        </ul>
        <h3>Create waiver (OWNER/ADMIN)</h3>
        <div>
          <select
            value={waiverForm.scope_type}
            onChange={(e) => setWaiverForm({ ...waiverForm, scope_type: e.target.value })}
            style={{ marginRight: 8, padding: 6 }}
          >
            <option value="RULE">Rule</option>
            <option value="DOCUMENT">Document</option>
            <option value="FINDING">Finding</option>
          </select>
          <input
            value={waiverForm.scope_rule_id}
            onChange={(e) => setWaiverForm({ ...waiverForm, scope_rule_id: e.target.value })}
            placeholder="Rule ID (for RULE scope)"
            style={{ padding: 6, marginRight: 8, minWidth: 200 }}
          />
          <select
            value={waiverForm.scope_document_id}
            onChange={(e) => setWaiverForm({ ...waiverForm, scope_document_id: e.target.value })}
            style={{ marginRight: 8, padding: 6 }}
          >
            <option value="">(no document)</option>
            {documents.map((d) => (
              <option key={d.id} value={d.id}>{d.title}</option>
            ))}
          </select>
        </div>
        <div style={{ marginTop: 8 }}>
          <input
            value={waiverForm.reason}
            onChange={(e) => setWaiverForm({ ...waiverForm, reason: e.target.value })}
            placeholder="Reason (required)"
            style={{ padding: 6, minWidth: 420, marginRight: 8 }}
          />
          <button disabled={busy === "waiver" || !waiverForm.reason.trim()} onClick={createWaiver}>
            Create waiver
          </button>
        </div>
      </section>
    </div>
  );
}
