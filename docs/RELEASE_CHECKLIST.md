# Release Checklist — Generative Document Engine

Run every item before a release (a merge to `main` that ships a
behaviour change). Any failure blocks the release — do not ship
with a failing gate. This checklist is the executable form of the
gates the roadmap states in prose (ROADMAP §4 R3.4, P8 acceptance);
it does not replace the per-PR verification the parent agent runs
independently (PR metadata, CI, tree, list-tools, full suite, live
smoke), it records the gates that must hold on the release itself.

## 1. Tests

- [ ] Full suite green on the release branch
      (`.venv/bin/python -m pytest -q -p no:cacheprovider` —
      0 failed; the skipped count is recorded, not assumed).
- [ ] CI 4/4 green on the PR head (test ×2 + docker ×2).

## 2. MCP surface

- [ ] `list_tools` (live, from the branch) returns the expected
      tool count, and `tools.json` in `custom.gde` matches `main`
      only AFTER the merge — never refresh the connector to a
      branch count (lesson of PR #32).
- [ ] New/changed tools are in the version registry
      (`app/mcp/tool_versions.py`); a version bump has a
      CHANGELOG.md entry (P7 policy, `docs/MCP_TOOL_VERSIONS.md`).

## 3. Backup & restore (R3.4)

- [ ] Restore drill passes on the release branch:
      `scripts/backup_db.sh` (fresh backup pair) then
      `scripts/backup_db.sh --test-restore` — expect
      `Restore test PASSED`. The drill restores into scratch DB
      `gde_restore_test` and verifies the storage snapshot; it
      never touches live `gde` or live `storage/`.
- [ ] The scheduled backup is installed and due:
      `systemctl is-enabled gde-backup.timer` (or the cron line
      from `scripts/schedule_backup.sh`) and
      `systemctl list-timers gde-backup.timer` shows a next elapse.
      A release that ships a backup-script change re-runs the drill
      by hand first (RUNBOOK §4).

## 4. Deployment (R3.1 / R3.5)

- [ ] `docker compose config -q` passes on the release branch.
- [ ] `docker compose up` was verified on a host that can run it
      (NOT this dev VM — see `docs/DEPLOYMENT.md` § "Sandboxed VM":
      the sandbox blocks bridge/nftables and registry blob
      downloads time out), OR the release notes record that the
      compose-up verification is still open and where it must run.
- [ ] `docs/DEPLOYMENT.md` + `docs/RUNBOOK.md` describe the
      shipped topology (no stale tool counts, no missing steps).

## 5. Docs & audit trail

- [ ] ROADMAP.md status lines, CHANGELOG.md, and
      IMPLEMENTATION_REPORT.md (addendum) updated in the same PR.
- [ ] No secret in the diff (keys, tokens, passwords, service
      account JSON). `.env` is never committed.

## 6. Merge rule (standing, user decision 2 Des 2026)

- [ ] Merge only on an explicit user order naming the PR
      ("Merge PR #N now" or an approval widget naming it). A bare
      "Ya" or "Lanjut" is NOT a merge approval. Merge-commit, not
      squash, unless the user says otherwise. After the merge:
      re-run the full suite on `main`, confirm the PR shows
      merged, and refresh the `custom.gde` connector to the new
      `main` tool count.
