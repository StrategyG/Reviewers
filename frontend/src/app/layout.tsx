import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Generative Document Engine",
  description:
    "Domain-neutral workspace that turns briefs and sources into validated, versioned text-document packages.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body
        style={{
          fontFamily: "system-ui, sans-serif",
          margin: 0,
          padding: "0 24px 48px",
          maxWidth: 1100,
        }}
      >
        <header style={{ padding: "16px 0", borderBottom: "1px solid #ccc" }}>
          <strong>Generative Document Engine</strong>{" "}
          <span style={{ color: "#666" }}>
            — briefs → approved plan → generated drafts → review
          </span>
        </header>
        <main>{children}</main>
      </body>
    </html>
  );
}
