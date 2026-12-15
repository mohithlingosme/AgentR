# Release Notes

## 1.3.0 — 2026-12-12

This entry records the Phase 13 deployment-hardening work on top of the 1.3.0 guided-flow release.
There is no schema/API contract change, so the version remains 1.3.0. "Verified" means run on the
actual Windows workstation described in [WINDOWS_INSTALLATION_GUIDE.md](WINDOWS_INSTALLATION_GUIDE.md);
it does not mean an external audit.

### Deployment and operations

- One-command lifecycle verified through `install_and_launch.ps1`: start, stop, restart, status,
  diagnose, backup and update. Dependency installation and the frontend build are hash-keyed, so a
  normal start does not reinstall or rebuild unnecessarily.
- Single process serves the API and built React client on `127.0.0.1:8030`; no second terminal.
- Pending migrations trigger a verified pre-migration backup and stop the launch if it fails.
- `.env`, the database, uploads, exports and manuscripts are preserved across restarts and
  updates.

### Backup and disaster recovery

- SQLite online backup API used, never a live-file copy. Each bundle has a manifest, database
  SHA-256, table counts and a redacted configuration snapshot.
- Restore requires `RESTORE` plus a named human, creates a pre-restore safety backup, verifies the
  chosen bundle, and never overwrites existing uploads.
- Backup verification through the API is confined to the configured backup directory; absolute
  paths and traversal are refused. Regression tests added.
- Recovery reconciliation marks a stale run `FAILED` without deleting checkpoints or re-deciding
  gates. Verified on an isolated copy: 1 stale run reconciled, 4 current checkpoints preserved,
  no foreign-key violations.

### Project portability

- Fixed a real import defect: the importer compared a foreign key against the **current** table's
  map instead of maps for already-imported parent tables. Bundles containing required parent
  links (for example `academic_papers.source_id → research_sources`) were wrongly rejected as
  "ordered later". The importer now resolves completed parent tables first, defers true cycles,
  and refuses a missing parent explicitly.
- Added a regression test with a source and an academic paper.
- Verified on the real 13.6 MB bundle: 432 sources, 381 papers, 6,333 chunks, 162 citations, 47
  tasks, 5 approval records and 814 usage rows imported into an independent database; project code
  became `AGENTIC-AI-DIGITAL-LENDING-IMP`, `paid_api_approved` was false, scheduled jobs were
  disabled, and `foreign_key_check` was clean.
- Bundle manifest and every file checksum verified (`ok: true`, no problems).

### Security and dependency fixes

- `lxml` raised to `>=6.1,<7.0`; installed 6.2.1 fixes PYSEC-2026-87 / CVE-2026-41066.
- API backup verification no longer accepts an unconfined absolute path.
- Request audit writes now share the request's SQLite session/savepoint, removing a second-writer
  lock wait; the audit row is committed with the request (regression test).
- `pip-audit -r requirements.txt`: no known vulnerabilities. `npm audit --omit=dev`: 0
  vulnerabilities.
- Live checks: loopback-only bind, no CORS header for a hostile Origin, traversal `409`.

### Observability and UI

- Operations page reports backend, database, schema, model, providers, scheduler, active/failed
  runs, approvals, spend, storage, database size and backup status; diagnostic export is
  secret-free.
- Fixed Operations "next step" rendering, which showed `[object Object]` for recovery actions.
  It now shows priority, action and detail. Verified in the built frontend on 8030.
- Frontend production build completed; Operations and the workspace header were loaded from the
  built client.

### Performance and storage

- Profiled before any architecture change; no Redis/PostgreSQL/Celery/cloud added.
- Measured: health p50 15.7 ms, diagnostics p50 138.5 ms, source list p50 55.1 ms, backend
  ~141 MB working set, warm inference p50 7.0 s for 35 tokens.
- 156,920-word manuscript: assembly 0.48 s / 14.3 MB peak; DOCX 1.03 s; Markdown 942 KB.
- Cache cleanup: dry run found one old file, unconfirmed apply was refused with
  `confirmation_required`, confirmed apply removed one file and left all 8 upload files.

### Documentation

Added [PRODUCTION_DEPLOYMENT_GUIDE.md](PRODUCTION_DEPLOYMENT_GUIDE.md),
[WINDOWS_INSTALLATION_GUIDE.md](WINDOWS_INSTALLATION_GUIDE.md),
[BACKUP_AND_RESTORE.md](BACKUP_AND_RESTORE.md),
[SECURITY_HARDENING_REPORT.md](SECURITY_HARDENING_REPORT.md),
[PERFORMANCE_REPORT.md](PERFORMANCE_REPORT.md),
[DISASTER_RECOVERY_GUIDE.md](DISASTER_RECOVERY_GUIDE.md),
[MAINTENANCE_GUIDE.md](MAINTENANCE_GUIDE.md) and these release notes; README links updated.

### Verification

- Full test suite: **640 passed, 2 xfailed** (see the two known defects below), 0 failures.
  The suite includes API, ops, scheduler, directed flow, recovery, import/export, upload and
  cost-policy tests.
- Live UAT: launcher restart after restore (health in 4 s), backup create/verify/restore with
  safety backup, isolated import, migration on a copy, stale-run reconciliation, cache cleanup,
  large manuscript, frontend build and Operations load, security probes.
- The research boundary still holds: no submission, no editor contact, no payment, no machine
  verification, no machine approval, no originality certificate.

### Known limitations and residual risks

1. **No user login.** The API is loopback-only and actor names are self-declared. Enable
   `LRP_API_REQUIRE_KEY` if another local process/person can reach the port. Do not expose it to a
   network.
2. **No automatic CFP deadline monitoring.** Journal records do not carry a verified deadline
   field in 1.3.0. Scheduling `S33-journal-discovery` refreshes opportunities; deadline dates must
   be read from the stored, sourced record. No date is inferred from a snippet.
3. **Two xfailed tests** document known, bounded defects: an estimate row starts settled so the
   estimate-vs-actual annotation can be lost (it still counts against the envelope), and
   `normalise_doi` returns a lowercased non-DOI string instead of `""` (downstream callers gate on
   `is_valid_doi`). Neither causes overspend or a corrupted DOI link today.
4. **No public-internet readiness claim.** A public deployment needs authentication, TLS, request
   throttling and a separate review not included here.
5. **External providers and remote models** remain opt-in and require deliberate authorization;
   unpublished manuscript text is not sent externally by default.
6. **Audit is point-in-time.** Re-run dependency audits and the restore drill periodically.

### Upgrade / install

Follow [WINDOWS_INSTALLATION_GUIDE.md](WINDOWS_INSTALLATION_GUIDE.md). For an existing install:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Update
```

The update backs up before a pending migration. Confirm schema, project counts, model presence and
a fresh verified backup afterwards.
