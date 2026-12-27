# Release notes — v1.3.0 (2026-12-17) and Windows upgrade

## 1. What changed in this release

### Workbench navigation parity
- Sidebar now has **8 groups and 16 primary destinations** (Dashboard; Opportunities ×3;
  Projects ×3; Research Intelligence ×4; Manuscripts & Publication ×2; Approvals; Operations;
  Settings with Environment configuration as a sub-page).
- Ten new lazily-loaded pages: Opportunity centre, Qualification centre, Portfolio and
  opportunity tracking, Project research workspace launcher, Literature library, Source access
  centre, Legal authority explorer, Research cycle console, Manuscript studio,
  Publication / CFP centre. Existing pages (Dashboard, Projects, New intake, Approvals,
  Operations, Settings, Environment, project workspace with 18 tabs) are unchanged in route.
- `api.growth` client namespace covering profile versions, opportunities, qualification,
  source access, research tools, research control, legal snapshots, publication, portfolio and
  monitoring.
- Navigation test pins group labels, 16 destination routes and active-key mapping; page tests
  cover the new screens.

### Legacy Streamlit deprecation and licence hygiene
- `streamlit` and `pyarrow` moved from default dependencies to the `legacy-ui` extra.
- `pymupdf` moved from default dependencies to the `agpl-pdf` extra; `pdf_export.write_pdf`
  raises a clear explanatory error when absent (DOCX/Markdown unaffected).
- `legalresearch serve ui` explains the deprecation and points to `serve web` or the extra.
- README marks `ui/` deprecated and describes the new destinations and extras.

### Fixes
- Publication package assembly no longer relabels `REFUSED_RIGHTS` artifacts as `NOT_APPLICABLE`.
- Source access UI wording now matches the engine state vocabulary (`NOT_ALLOWED`, not
  `PROHIBITED`), waterfall rendered full width, bypass list beside the enforcement matrix.
- Qualification criteria "critical" column shows `yes`/`—` instead of a clipped pill.
- No schema migration was added in the pass above; the head has since moved to `16 of 16` with the
  additive step 16 `novelty_classification`, which puts two columns
  (`novelty_class`, `novelty_basis`) on `originality_reports` and creates no table.

### Documentation
- New release evidence package in `docs/release/` (18 deliverables, screenshots, test report,
  verdict `READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`).

## 2. Upgrade on Windows (additive, data-preserving)

Prerequisites: existing `.venv` (Python 3.11) and Node 24 for the web client.

1. **Back up** the database and data directories (copy, do not move):
   `data\legalresearch.sqlite3` (with `-wal`/`-shm` if present), `data\uploads`, `outputs`,
   and `%LOCALAPPDATA%\LexResearch AI\data\legalresearch.sqlite3` for the desktop build. Stop
   the running app first so the WAL is checkpointed.
2. Update dependencies without removing your existing environment data:
   ```powershell
   .venv\Scripts\python.exe -m pip install -e .
   ```
   Optional extras are now opt-in: `pip install -e ".[legacy-ui]"` for the old Streamlit
   dashboard, `pip install -e ".[agpl-pdf]"` only after accepting AGPL.
3. Rebuild the web client (required to see the new navigation):
   ```powershell
   npm --prefix frontend install
   npm --prefix frontend run build
   ```
4. Run the additive schema check/upgrade (idempotent; creates nothing if already at 16):
   ```powershell
   .venv\Scripts\python.exe -m legalresearch.cli init
   ```
   Confirm it reports `schema version: 16 of 16` and lists no destructive step. Never delete
   the database file to upgrade.
5. Verify:
   ```powershell
   .venv\Scripts\python.exe -m pytest -q --ignore=tests/test_ui.py
   .venv\Scripts\python.exe -m pytest tests/test_ui.py -q   # only if legacy-ui installed
   ```
6. Start the app: `install_and_launch.ps1` or
   `.venv\Scripts\python.exe -m legalresearch.cli serve web`. Open the new sidebar groups and
   confirm Settings → Environment configuration still shows your configured variables (secrets
   are never displayed).
7. Optional: rebuild the desktop bundle with the PyInstaller command in README if you use
   `dist_app\LexResearchAI.exe`.

### Rollback

- Restore the backed-up database file and reinstall the previous code version; no migration in
  this pass altered existing data. Do not restore a database over a running server.
- A database already at schema 16 is compatible with this build; one at 15 upgrades by adding the two
  `originality_reports` columns, and rows written before it read back as the stored default
  `UNCERTAIN` with no basis rather than as a novelty claim. Older builds may ignore the newer growth
  tables but should not be run against a newer schema without a backup.

## 3. Verification evidence for this release

- Full suite: 1431 collected across 56 modules = 1429 passed + 1 skipped + 1 xfailed, 0 failures,
  0 errors, 550.15 s (backend-only excluding 28 legacy UI cases: 1403); re-measured 2026-12-20
  after LRAI-TST-007 added the rights-lifecycle critical module (3 tests) and 3 prompt-injection
  channel cases and wired fail-closed rights into document/manuscript export, LLM transfer and
  package invalidation; the prior LRAI-TST-006 tree measured 1425 (LRAI-TST-006 added 3 concurrency/crash-recovery/idempotency tests), LRAI-REL-002 added 6 permanent end-to-end release journeys (E2E-01..06) and fixed a peer-review
  row serialization crash, LRAI-REL-001 added 3 release-gate tests, LRAI-PRD-008 added an
  honest-readiness test and LRAI-TST-002 added 13 deterministic domain/state-transition tests
  (1422 after LRAI-REL-002, 1416 after LRAI-REL-001, 1413 after LRAI-PRD-008,
  1412 after LRAI-TST-002, 1399 after LRAI-SEC-006,
  1388 after LRAI-SEC-004, 1380 after LRAI-OPS-002, 1376 after LRAI-ENG-005, 1368 after LRAI-ENG-004),
  replacing the earlier `.run/pytest-final.xml` figure of 1284 (2026-12-19 after LRAI-SEC-005),
  plus 28 legacy Streamlit UI tests and 42 frontend tests in 13 files.
- Legacy UI suite (optional): 28 passed (`.run/pytest-ui.xml`).
- Frontend: TypeScript clean, 42 tests passed across 13 files, Vite build succeeded.
- Browser pass: 18 screenshots in `docs/release/screenshots/`.
- Verdict: `READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS` (see `docs/release/README.md`).
