// Minimal API client for the Generative Document Engine backend.
//
// The browser never talks to an AI provider directly (spec section 4):
// all generation goes through the backend's /api/v1 endpoints, which
// enforce server-side authorization. The JWT is stored in localStorage
// only (MVP; no secret other than the user's own session token).

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem("gde_token");
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem("gde_token", token);
  else window.localStorage.removeItem("gde_token");
}

export class ApiError extends Error {
  status: number;
  jobId?: string;
  constructor(status: number, message: string, jobId?: string) {
    super(message);
    this.status = status;
    this.jobId = jobId;
  }
}

export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const token = getToken();
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}),
    },
  });
  const text = await res.text();
  let data: Record<string, unknown> = {};
  try {
    data = text ? (JSON.parse(text) as Record<string, unknown>) : {};
  } catch {
    data = { error: { message: text || res.statusText } };
  }
  if (!res.ok) {
    const err = (data.error as { message?: string } | undefined) || {};
    throw new ApiError(
      res.status,
      err.message || `Request failed (${res.status})`,
      typeof data.job_id === "string" ? data.job_id : undefined,
    );
  }
  return data as T;
}

export interface Project {
  id: string;
  name: string;
  description: string | null;
  state: string;
  created_at: string;
}

export interface PlanNode {
  node_id: string;
  document_id: string;
  path: string;
  title: string;
  purpose: string;
  required_sections: string[];
}

export interface Plan {
  id: string;
  version: number;
  status: string;
  title: string;
  nodes: PlanNode[];
  dependencies: { source_node_id: string; target_node_id: string; type: string }[];
}

export interface DocumentRevision {
  id: string;
  version: number;
  status: string;
  generation_mode: string;
  generation_engine: string;
  content: string;
  template_version: number | null;
  created_at: string;
}

export interface GdeDocument {
  id: string;
  node_id: string;
  document_id: string;
  title: string;
  status: string;
  current_revision: DocumentRevision | null;
}

export interface JobItem {
  node_id: string;
  document_id: string;
  status: string;
  revision_version: number | null;
  error: string | null;
}

export interface ValidationFinding {
  id: string;
  run_id: string;
  document_id: string;
  section: string | null;
  locator: string | null;
  layer: string;
  rule_id: string;
  ruleset_version: string;
  severity: string;
  status: string;
  level: string;
  advisory: boolean;
  message: string;
  evidence: Record<string, unknown>;
  expected: string;
  explanation: string;
  recommended_action: string;
  disposition: { status: string; note?: string } | null;
  waived_by_waiver_id: string | null;
}

export interface ValidationRun {
  id: string;
  project_id: string;
  document_id: string;
  target_revision_id: string;
  target_revision_version: number;
  ruleset_version: string;
  semantic_mode: string;
  status: string;
  summary: Record<string, number>;
  limitations: string[];
  created_at: string;
  findings: ValidationFinding[] | null;
}

export interface ReadinessBlocker {
  type: string;
  severity: string;
  document_id: string | null;
  node_id: string | null;
  message: string;
  rule_id?: string | null;
}

export interface ProjectReadiness {
  ready: boolean;
  blockers: ReadinessBlocker[];
  documents: { node_id: string; title: string; document_id: string | null; ready: boolean; blockers: string[] }[];
  plan_version?: number | null;
}

export interface Review {
  id: string;
  project_id: string;
  document_id: string;
  revision_id: string;
  revision_version: number;
  reviewer_id: string;
  assigned_by_id: string;
  status: string;
  decision: string | null;
  comment: string | null;
  decided_by_id: string | null;
  decided_at: string | null;
  created_at: string;
}

export interface Approval {
  id: string;
  document_id: string | null;
  revision_id: string | null;
  revision_version: number | null;
  approver_id: string;
  review_id: string | null;
  comment: string | null;
  created_at: string;
  is_current: boolean;
}

export interface Waiver {
  id: string;
  scope_type: string;
  scope_rule_id: string | null;
  scope_document_id: string | null;
  scope_finding_id: string | null;
  reason: string;
  approver_id: string;
  created_at: string;
}

export interface ExportDocumentEntry {
  document_id: string;
  document_code: string;
  node_id: string;
  title: string;
  path: string;
  format: string;
  revision_id: string;
  revision_version: number;
  status: string;
  sha256: string;
  size_bytes: number;
}

export interface ExportPackage {
  id: string;
  project_id: string;
  plan_id: string | null;
  plan_version: number | null;
  version: number;
  status: string;
  integrity_status: string;
  file_name: string;
  size_bytes: number;
  sha256: string;
  app_version: string;
  validation_status: string;
  documents: ExportDocumentEntry[];
  excluded_documents: { document_code?: string; title?: string; reason?: string }[];
  warnings: { document_code?: string; rule_id: string; severity: string; message: string }[];
  waivers: { waiver_id: string; scope_type: string; reason: string; approver_id: string }[];
  created_by_id: string;
  created_at: string;
  manifest: Record<string, unknown> | null;
  tree: string[];
}

export interface OpsStatus {
  app_version: string;
  database: string;
  projects: number;
  documents: number;
  exports: number;
  jobs: Record<string, number>;
  queue_depth: number;
  storage: { root: string; bytes_used: number; files: number };
}

export interface GenerationJob {
  id: string;
  kind: string;
  mode: string;
  status: string;
  engine: string;
  node_ids: string[];
  items: JobItem[];
  attempts: number;
  error_code: string | null;
  error_message: string | null;
}
