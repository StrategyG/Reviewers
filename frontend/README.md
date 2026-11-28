# Frontend — Generative Document Engine

Status: **Dependencies installed in Fase 2 (28 Nov 2026). UI Fase 3–5
built (`/`, `/projects`, `/projects/[id]` + validation/reviews/exports).
`npm run dev`, `npm run build`, dan `npm start` terverifikasi live
29 Nov 2026 (Item C, lihat `IMPLEMENTATION_REPORT.md` addendum Roadmap):
dev Ready 3,1 dtk, 6/6 route HTTP 200; build ~51 dtk, 0 error, 7 route;
`npm start` Ready 1,1 dtk, 3 halaman utama HTTP 200. Jalankan dengan
`NODE_OPTIONS=--max-old-space-size=256` (RAM ketat: `next-server` dev
~515 MB peak, produksi ~123 MB). Backend harus jalan di
`http://127.0.0.1:8000` (atau set `NEXT_PUBLIC_API_URL`) dan butuh
PostgreSQL — migrasi Alembic tidak jalan di SQLite.

- Stack (per spec §4): React / Next.js + TypeScript.
- `npm install --prefer-offline --no-audit --no-fund` completed in 27 s
  (35 packages; `node_modules/next`, `node_modules/react`,
  `node_modules/.bin/next` present; `package-lock.json` generated).
  Run with `NODE_OPTIONS=--max-old-space-size=256` (RAM is tight).
- Pin fix in Fase 2: `typescript@5.7.0` was never published as a stable
  release (registry lists only `5.7.0-beta` / `5.7.0-dev.*`), so the pin
  was corrected to `5.7.2`, the actual 5.7 stable release. The first
  install attempt failed with `ETARGET` on that pin; the second attempt
  (after the pin fix) succeeded — no OOM occurred.
- UI routes: `/` (login), `/projects`, `/projects/[id]` (+
  `validation`, `reviews`, `exports`). Semua route terverifikasi
  HTTP 200 di `next dev` (Item C, 29 Nov 2026).

```bash
cd frontend
npm run dev   # http://localhost:3000
```

The frontend talks to the backend only via `http://localhost:8000/api/v1/`
— it must never call AI providers directly and never receive secrets
(spec §4 architecture constraints).
