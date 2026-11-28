"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, getToken, setToken, type Project } from "@/lib/api";

export default function ProjectsPage() {
  const router = useRouter();
  const [projects, setProjects] = useState<Project[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!getToken()) {
      router.push("/");
      return;
    }
    api<Project[]>("/api/v1/projects")
      .then(setProjects)
      .catch((e: Error) => setError(e.message));
  }, [router]);

  async function createProject() {
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const project = await api<Project>("/api/v1/projects", {
        method: "POST",
        body: JSON.stringify({ name: name.trim() }),
      });
      setProjects((prev) => [project, ...prev]);
      setName("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ marginTop: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between" }}>
        <h1>Projects</h1>
        <button
          onClick={() => {
            setToken(null);
            router.push("/");
          }}
        >
          Log out
        </button>
      </div>
      {error && <p style={{ color: "darkred" }}>{error}</p>}
      <div style={{ marginBottom: 24 }}>
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="New project name"
          style={{ padding: 8, marginRight: 8, minWidth: 280 }}
        />
        <button disabled={busy} onClick={createProject} style={{ padding: "8px 16px" }}>
          Create project
        </button>
      </div>
      {projects.length === 0 ? (
        <p style={{ color: "#555" }}>No projects yet. Create one to start.</p>
      ) : (
        <ul>
          {projects.map((p) => (
            <li key={p.id} style={{ marginBottom: 8 }}>
              <Link href={`/projects/${p.id}`}>{p.name}</Link>{" "}
              <span style={{ color: "#666" }}>
                — {p.state} · {new Date(p.created_at).toLocaleString()}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
