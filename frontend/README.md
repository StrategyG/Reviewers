# Frontend — Generative Document Engine

Status: **Dependencies installed in Fase 2 (28 Nov 2026). No UI built yet.**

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
- UI routes (plan editor, §12) are not built yet; that work starts in
  Fase 3. `npm run dev` has not been run.

```bash
cd frontend
npm run dev   # http://localhost:3000
```

The frontend talks to the backend only via `http://localhost:8000/api/v1/`
— it must never call AI providers directly and never receive secrets
(spec §4 architecture constraints).
