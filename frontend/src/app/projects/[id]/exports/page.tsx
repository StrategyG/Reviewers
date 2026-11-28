"use client";

// Export workspace (Fase 5, spec sections 11, 12): select the release
// candidate (documents that are ready for export), choose the package
// format (ZIP only in this version), preview the dynamic tree,
// inspect blockers and waivers, create an immutable ZIP, and download
// the package. Creating an export is a server-side, role-checked
// operation (EXPORTER / OWNER / ADMIN); the UI never decides access.

import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  api,
  getToken,
  type ExportPackage,
  type GdeDocument,
  type ProjectReadiness,
} from "@/lib/api";

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

async function downloadPackage(pkg: ExportPackage): Promise<void> {
  const token = getToken();
  const res = await fetch(`${API_BASE}/api/v1/exports/${pkg.id}/download`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    const data = (await res.json().catch(() => ({}))) as {
      error?: { message?: string };
    };
    throw new Error(data.error?.message || `Download failed (${res.status})`);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = pkg.file_name;
  a.click();
  URL.revokeObjectURL(url);
}

export default function ExportsPage() {
  const params = useParams<{ id: string }>();
  const projectId = params.id;
  const router = useRouter();
  const [documents, setDocuments] = useState<GdeDocument[]>([]);
  const [readiness, setReadiness] = useState<ProjectReadiness | null>(null);
  const [exports, setExports] = useState<ExportPackage[]>([]);
  const [selected, setSelected] = useState<ExportPackage | null>(null);
  const [format, setFormat] = useState("zip");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    const [docs, ready, pkgs] = await Promise.all([
      api<GdeDocument[]>(`/api/v1/projects/${projectId}/documents`),
      api<ProjectReadiness>(`/api/v1/projects/${projectId}/readiness`),
      api<ExportPackage[]>(`/api/v1/projects/${projectId}/exports`),
    ]);
    setDocuments(docs);
    setReadiness(ready);
    setExports(pkgs);
  }, [projectId]);

  useEffect(() => {
    if (!getToken()) {
      router.push("/");
      return;
    }
    refresh().catch((e: unknown) =>
      setError(e instanceof ApiError ? e.message : "Failed to load exports"),
    );
  }, [refresh, router]);

  const readyDocs = documents.filter((d) =>
    ["APPROVED", "READY_FOR_EXPORT", "EXPORTED"].includes(d.status),
  );

  async function createExport() {
    setBusy(true);
    setError(null);
    try {
      const pkg = await api<ExportPackage>(
        `/api/v1/projects/${projectId}/exports`,
        {
          method: "POST",
          body: JSON.stringify({
            package_format: format,
            idempotency_key: `ui-${Date.now()}`,
          }),
        },
      );
      setSelected(pkg);
      await refresh();
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : "Export failed");
    } finally {
      setBusy(false);
    }
  }

  async function openExport(pkg: ExportPackage) {
    setError(null);
    try {
      const full = await api<ExportPackage>(`/api/v1/exports/${pkg.id}`);
      setSelected(full);
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : "Failed to load export");
    }
  }

  async function deleteExport(pkg: ExportPackage) {
    if (!window.confirm(`Delete export v${pkg.version} (${pkg.file_name})? The file and record are removed; the audit event is retained.`)) {
      return;
    }
    setError(null);
    try {
      await api(`/api/v1/exports/${pkg.id}`, { method: "DELETE" });
      if (selected?.id === pkg.id) setSelected(null);
      await refresh();
    } catch (e: unknown) {
      setError(e instanceof ApiError ? e.message : "Delete failed");
    }
  }

  return (
    <main style={{ padding: 24, maxWidth: 960, margin: "0 auto" }}>
      <p>
        <a href={`/projects/${projectId}`}>← Project</a>
      </p>
      <h1>Exports</h1>
      {error && <p style={{ color: "darkred" }}>{error}</p>}

      <section>
        <h2>Release candidate</h2>
        {readiness && (
          <p>
            Project readiness:{" "}
            <strong>{readiness.ready ? "READY" : "NOT READY"}</strong>
            {!readiness.ready && (
              <>
                {" — "}
                {readiness.blockers.map((b) => b.message).join("; ")}
              </>
            )}
          </p>
        )}
        <ul>
          {documents.map((d) => (
            <li key={d.id}>
              {d.document_id} — {d.title} — {d.status}
              {d.current_revision
                ? ` (revision v${d.current_revision.version})`
                : " (no revision)"}
            </li>
          ))}
        </ul>
        <p>
          Exportable now: {readyDocs.length} of {documents.length} documents
          (APPROVED / READY_FOR_EXPORT / EXPORTED with a valid approval on
          the exact current revision). Unapproved revisions are never
          exported.
        </p>
        <label>
          Package format:{" "}
          <select value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="zip">ZIP (.zip)</option>
          </select>
        </label>{" "}
        <button
          type="button"
          onClick={createExport}
          disabled={busy || !readiness?.ready}
          title={readiness?.ready ? undefined : "Resolve the readiness blockers first"}
        >
          {busy ? "Building package…" : "Create immutable ZIP"}
        </button>
        {!readiness?.ready && (
          <p style={{ color: "#666" }}>
            The create button is disabled until the project is ready for
            export. The server enforces the same gate.
          </p>
        )}
      </section>

      <section>
        <h2>Packages</h2>
        {exports.length === 0 && <p>No exports yet.</p>}
        <ul>
          {exports.map((pkg) => (
            <li key={pkg.id}>
              v{pkg.version} — {pkg.file_name} —{" "}
              {(pkg.size_bytes / 1024).toFixed(1)} KB — SHA-256{" "}
              <code>{pkg.sha256.slice(0, 16)}…</code> — integrity{" "}
              {pkg.integrity_status} — validation {pkg.validation_status}{" "}
              <button type="button" onClick={() => openExport(pkg)}>
                Details
              </button>{" "}
              <button
                type="button"
                onClick={() => downloadPackage(pkg).catch((e: unknown) =>
                  setError(e instanceof Error ? e.message : "Download failed"),
                )}
              >
                Download
              </button>{" "}
              <button type="button" onClick={() => deleteExport(pkg)}>
                Delete
              </button>
            </li>
          ))}
        </ul>
      </section>

      {selected && (
        <section>
          <h2>Package v{selected.version} — details</h2>
          <p>
            Created {selected.created_at} · app {selected.app_version} ·
            plan v{selected.plan_version} · integrity{" "}
            {selected.integrity_status}
          </p>
          <h3>Tree preview</h3>
          <pre style={{ whiteSpace: "pre-wrap" }}>
            {selected.tree.join("\n")}
          </pre>
          <h3>Documents</h3>
          <ul>
            {selected.documents.map((d) => (
              <li key={d.document_id}>
                {d.document_code} — {d.title} — revision v
                {d.revision_version} ({d.status}) —{" "}
                <code>{d.sha256.slice(0, 16)}…</code>
              </li>
            ))}
          </ul>
          {selected.excluded_documents.length > 0 && (
            <>
              <h3>Excluded documents</h3>
              <ul>
                {selected.excluded_documents.map((d, i) => (
                  <li key={i}>
                    {d.document_code ?? d.title} — {d.reason}
                  </li>
                ))}
              </ul>
            </>
          )}
          <h3>Warnings</h3>
          {selected.warnings.length === 0 ? (
            <p>None.</p>
          ) : (
            <ul>
              {selected.warnings.map((w, i) => (
                <li key={i}>
                  {w.document_code}: {w.rule_id} ({w.severity}) — {w.message}
                </li>
              ))}
            </ul>
          )}
          <h3>Waivers</h3>
          {selected.waivers.length === 0 ? (
            <p>None.</p>
          ) : (
            <ul>
              {selected.waivers.map((w) => (
                <li key={w.waiver_id}>
                  {w.scope_type} — {w.reason} (approver {w.approver_id})
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </main>
  );
}
