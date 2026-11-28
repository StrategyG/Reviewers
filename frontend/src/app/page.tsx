"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, setToken } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(mode: "login" | "register") {
    setBusy(true);
    setError(null);
    try {
      const data = await api<{ access_token: string }>(
        `/api/v1/auth/${mode}`,
        { method: "POST", body: JSON.stringify({ email, password }) },
      );
      setToken(data.access_token);
      router.push("/projects");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ maxWidth: 420, marginTop: 48 }}>
      <h1>Sign in</h1>
      <p style={{ color: "#555" }}>
        The backend must be running at{" "}
        <code>{process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000"}</code>.
        No AI provider is required: generation uses the local
        template-draft engine unless a provider is configured.
      </p>
      <label style={{ display: "block", marginBottom: 8 }}>
        Email
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          style={{ display: "block", width: "100%", padding: 8, marginTop: 4 }}
        />
      </label>
      <label style={{ display: "block", marginBottom: 16 }}>
        Password
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          style={{ display: "block", width: "100%", padding: 8, marginTop: 4 }}
        />
      </label>
      {error && <p style={{ color: "darkred" }}>{error}</p>}
      <button disabled={busy} onClick={() => submit("login")} style={{ padding: "8px 16px", marginRight: 8 }}>
        Log in
      </button>
      <button disabled={busy} onClick={() => submit("register")} style={{ padding: "8px 16px" }}>
        Register
      </button>
    </div>
  );
}
