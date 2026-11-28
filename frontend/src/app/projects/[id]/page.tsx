"use client";

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  api,
  getToken,
  type GdeDocument,
  type GenerationJob,
  type Plan,
  type Project,
} from "@/lib/api";

interface BriefState {
  status: string;
  current_revision: {
    version: number;
    snapshot: Record<string, unknown>;
  } | null;
}

export default function ProjectDetailPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const router = useRouter();
  const [project, setProject] = useState<Project | null>(null);
  const [brief, setBrief] = useState<BriefState | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [documents, setDocuments] = useState<GdeDocument[]>([]);
  const [jobs, setJobs] = useState<GenerationJob[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [openContent, setOpenContent] = useState<string | null>(null);
  const [instruction, setInstruction] = useState("");
  const [briefForm, setBriefForm] = useState({
    free_text: "",
    purpose: "",
    audience: "",
    scope: "",
    required_deliverables: "",
  });
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const refresh = useCallback(async () => {
    const [p, pl, docs, jb] = await Promise.all([
      api<Project>(`/api/v1/projects/${projectId}`),
      api<Plan[]>(`/api/v1/projects/${projectId}/document-plans`),
      api<GdeDocument[]>(`/api/v1/projects/${projectId}/documents`),
      api<GenerationJob[]>(`/api/v1/projects/${projectId}/jobs`),
    ]);
    setProject(p);
    setPlans(pl);
    setDocuments(docs);
    setJobs(jb);
    try {
      const b = await api<BriefState>(`/api/v1/projects/${projectId}/brief`);
      setBrief(b);
      const snap = (b.current_revision?.snapshot ?? {}) as Record<string, unknown>;
      setBriefForm({
        free_text: String(snap.free_text ?? ""),
        purpose: String(snap.purpose ?? ""),
        audience: String(snap.audience ?? ""),
        scope: String(snap.scope ?? ""),
        required_deliverables: ((snap.required_deliverables as string[]) ?? []).join(", "),
      });
    } catch {
      setBrief(null);
    }
  }, [projectId]);

  useEffect(() => {
    if (!getToken()) {
      router.push("/");
      return;
    }
    refresh().catch((e: Error) => setError(e.message));
  }, [refresh, router]);

  // Poll the active job until it reaches a terminal state.
  useEffect(() => {
    if (!activeJobId) return;
    const poll = async () => {
      try {
        const job = await api<GenerationJob>(`/api/v1/jobs/${activeJobId}`);
        setJobs((prev) => [job, ...prev.filter((j) => j.id !== job.id)].slice(0, 10));
        if (["SUCCEEDED", "FAILED", "CANCELLED", "PAUSED"].includes(job.status)) {
          if (pollRef.current) clearInterval(pollRef.current);
          pollRef.current = null;
          setActiveJobId(null);
          await refresh();
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Job poll failed");
      }
    };
    void poll();
    pollRef.current = setInterval(poll, 2000);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [activeJobId, refresh]);

  async function run(label: string, fn: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      await fn();
      await refresh();
    } catch (e) {
      if (e instanceof ApiError) {
        setError(`${e.message}${e.jobId ? ` (job ${e.jobId})` : ""}`);
        if (e.jobId) setActiveJobId(e.jobId);
      } else {
        setError(e instanceof Error ? e.message : "Request failed");
      }
    } finally {
      setBusy(null);
    }
  }

  const latestPlan = plans.length > 0 ? plans[plans.length - 1] : null;
  const activeJob = jobs.find((j) => j.id === activeJobId) ?? jobs[0] ?? null;

  return (
    <div style={{ marginTop: 24 }}>
      <p>
        <a href="/projects">← Projects</a>
      </p>
      <h1>{project?.name ?? "Project"}</h1>
      {project && <p style={{ color: "#666" }}>State: {project.state}</p>}
      <p>
        <a href={`/projects/${projectId}/validation`}>Validation</a>
        {" · "}
        <a href={`/projects/${projectId}/reviews`}>Reviews &amp; Approvals</a>
        {" · "}
        <a href={`/projects/${projectId}/exports`}>Exports</a>
      </p>
      {error && <p style={{ color: "darkred" }}>{error}</p>}

      <section>
        <h2>Brief {brief ? `— ${brief.status}` : "(none yet)"}</h2>
        <textarea
          value={briefForm.free_text}
          onChange={(e) => setBriefForm({ ...briefForm, free_text: e.target.value })}
          placeholder="Free-form brief…"
          rows={4}
          style={{ display: "block", width: "100%", padding: 8, marginBottom: 8 }}
        />
        <input
          value={briefForm.purpose}
          onChange={(e) => setBriefForm({ ...briefForm, purpose: e.target.value })}
          placeholder="Purpose"
          style={{ padding: 8, marginRight: 8, marginBottom: 8, minWidth: 260 }}
        />
        <input
          value={briefForm.audience}
          onChange={(e) => setBriefForm({ ...briefForm, audience: e.target.value })}
          placeholder="Audience"
          style={{ padding: 8, marginRight: 8, marginBottom: 8, minWidth: 200 }}
        />
        <input
          value={briefForm.scope}
          onChange={(e) => setBriefForm({ ...briefForm, scope: e.target.value })}
          placeholder="Scope"
          style={{ padding: 8, marginRight: 8, marginBottom: 8, minWidth: 260 }}
        />
        <input
          value={briefForm.required_deliverables}
          onChange={(e) => setBriefForm({ ...briefForm, required_deliverables: e.target.value })}
          placeholder="Required deliverables (comma-separated)"
          style={{ padding: 8, marginRight: 8, marginBottom: 8, minWidth: 320 }}
        />
        <div>
          <button
            disabled={busy !== null}
            onClick={() =>
              run("brief", () =>
                api(`/api/v1/projects/${projectId}/brief`, {
                  method: "POST",
                  body: JSON.stringify({
                    ...briefForm,
                    required_deliverables: briefForm.required_deliverables
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  }),
                }),
              )
            }
            style={{ padding: "8px 16px", marginRight: 8 }}
          >
            Save brief (new revision)
          </button>
          <button
            disabled={busy !== null}
            onClick={() =>
              run("complete", () =>
                api(`/api/v1/projects/${projectId}/brief/complete`, { method: "POST", body: "{}" }),
              )
            }
            style={{ padding: "8px 16px" }}
          >
            Mark brief COMPLETE
          </button>
        </div>
      </section>

      <section>
        <h2>Document plan {latestPlan ? `— v${latestPlan.version} ${latestPlan.status}` : "(none yet)"}</h2>
        <button
          disabled={busy !== null}
          onClick={() =>
            run("propose", () =>
              api(`/api/v1/projects/${projectId}/document-plans/propose`, {
                method: "POST",
                body: JSON.stringify({}),
              }),
            )
          }
          style={{ padding: "8px 16px", marginRight: 8 }}
        >
          Propose plan from brief
        </button>
        {latestPlan && latestPlan.status === "DRAFT" && (
          <button
            disabled={busy !== null}
            onClick={() =>
              run("approve", () =>
                api(`/api/v1/document-plans/${latestPlan.id}/approve`, {
                  method: "POST",
                  body: JSON.stringify({}),
                }),
              )
            }
            style={{ padding: "8px 16px" }}
          >
            Approve plan v{latestPlan.version}
          </button>
        )}
        {latestPlan && (
          <ul>
            {latestPlan.nodes.map((n) => (
              <li key={n.node_id}>
                <strong>{n.node_id}</strong> {n.title} ({n.document_id}) — {n.path}
                <br />
                <span style={{ color: "#555" }}>{n.purpose}</span>
              </li>
            ))}
          </ul>
        )}
        {latestPlan && latestPlan.dependencies.length > 0 && (
          <p style={{ color: "#555" }}>
            Dependencies:{" "}
            {latestPlan.dependencies.map((d) => `${d.source_node_id} → ${d.target_node_id} (${d.type})`).join("; ")}
          </p>
        )}
      </section>

      <section>
        <h2>Documents</h2>
        <p style={{ color: "#555" }}>
          Generation uses the local template-draft engine by default
          (engine=TEMPLATE). Provider generation (engine=PROVIDER) fails
          with a clear error until a provider is configured.
        </p>
        <input
          value={instruction}
          onChange={(e) => setInstruction(e.target.value)}
          placeholder="Revision instruction (used by Revise)"
          style={{ padding: 8, marginRight: 8, marginBottom: 8, minWidth: 420 }}
        />
        <button
          disabled={busy !== null || !latestPlan}
          onClick={() =>
            run("batch", async () => {
              const job = await api<GenerationJob>(
                `/api/v1/document-plans/${latestPlan?.id}/generate-batch`,
                { method: "POST", body: JSON.stringify({}) },
              );
              setActiveJobId(job.id);
            })
          }
          style={{ padding: "8px 16px", marginBottom: 12 }}
        >
          Generate batch (dependency order)
        </button>
        {documents.length === 0 ? (
          <p style={{ color: "#555" }}>
            No documents yet. Generate a batch, or generate one document
            from a plan node below.
          </p>
        ) : (
          <ul>
            {documents.map((d) => (
              <li key={d.id} style={{ marginBottom: 12 }}>
                <strong>{d.document_id}</strong> {d.title} — {d.status}
                {d.current_revision && (
                  <>
                    {" "}
                    · rev v{d.current_revision.version} · {d.current_revision.generation_engine} ·{" "}
                    {d.current_revision.generation_mode}
                    <button
                      style={{ marginLeft: 8 }}
                      onClick={() => setOpenContent(openContent === d.id ? null : d.id)}
                    >
                      {openContent === d.id ? "Hide content" : "Show content"}
                    </button>
                  </>
                )}
                <br />
                <button
                  disabled={busy !== null}
                  onClick={() =>
                    run(`gen-${d.id}`, async () => {
                      const res = await api<{ job: GenerationJob }>(
                        `/api/v1/documents/${d.id}/generate`,
                        { method: "POST", body: JSON.stringify({}) },
                      );
                      setActiveJobId(res.job.id);
                    })
                  }
                  style={{ marginRight: 8, marginTop: 4 }}
                >
                  Generate
                </button>
                <button
                  disabled={busy !== null || !instruction.trim()}
                  onClick={() =>
                    run(`rev-${d.id}`, async () => {
                      const res = await api<{ job: GenerationJob }>(
                        `/api/v1/documents/${d.id}/revise`,
                        {
                          method: "POST",
                          body: JSON.stringify({ instruction }),
                        },
                      );
                      setActiveJobId(res.job.id);
                    })
                  }
                  style={{ marginTop: 4 }}
                >
                  Revise
                </button>
                {openContent === d.id && d.current_revision && (
                  <pre
                    style={{
                      whiteSpace: "pre-wrap",
                      background: "#f6f6f6",
                      padding: 12,
                      marginTop: 8,
                      maxHeight: 400,
                      overflow: "auto",
                    }}
                  >
                    {d.current_revision.content}
                  </pre>
                )}
              </li>
            ))}
          </ul>
        )}
        {latestPlan && documents.length === 0 && (
          <div>
            {latestPlan.nodes.map((n) => (
              <button
                key={n.node_id}
                disabled={busy !== null}
                onClick={() =>
                  run(`doc-${n.node_id}`, () =>
                    api(
                      `/api/v1/document-plans/${latestPlan.id}/nodes/${n.node_id}/documents`,
                      { method: "POST" },
                    ),
                  )
                }
                style={{ marginRight: 8, marginBottom: 8 }}
              >
                Create document: {n.title}
              </button>
            ))}
          </div>
        )}
      </section>

      <section>
        <h2>Generation jobs</h2>
        {activeJob ? (
          <div style={{ border: "1px solid #ccc", padding: 12, marginBottom: 12 }}>
            <strong>Job {activeJob.id.slice(0, 8)}…</strong> — {activeJob.kind} ·{" "}
            {activeJob.engine} · <strong>{activeJob.status}</strong> · attempts{" "}
            {activeJob.attempts}
            {activeJob.error_message && (
              <p style={{ color: "darkred" }}>
                {activeJob.error_code}: {activeJob.error_message}
              </p>
            )}
            <ul>
              {activeJob.items.map((it) => (
                <li key={it.node_id}>
                  {it.node_id} ({it.document_id}): {it.status}
                  {it.revision_version ? ` · rev v${it.revision_version}` : ""}
                  {it.error ? ` — ${it.error}` : ""}
                </li>
              ))}
            </ul>
            {activeJob.status === "PAUSED" && (
              <button
                onClick={() =>
                  run("resume", () =>
                    api(`/api/v1/jobs/${activeJob.id}/resume`, { method: "POST", body: "{}" }),
                  )
                }
                style={{ marginRight: 8 }}
              >
                Resume
              </button>
            )}
            {["RUNNING", "QUEUED", "PAUSED"].includes(activeJob.status) && (
              <button
                onClick={() =>
                  run("cancel", () =>
                    api(`/api/v1/jobs/${activeJob.id}/cancel`, { method: "POST", body: "{}" }),
                  )
                }
              >
                Cancel
              </button>
            )}
          </div>
        ) : (
          <p style={{ color: "#555" }}>No generation jobs yet.</p>
        )}
        {jobs.length > 1 && (
          <ul>
            {jobs.slice(1, 6).map((j) => (
              <li key={j.id}>
                {j.id.slice(0, 8)}… — {j.kind} · {j.status}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
