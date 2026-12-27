# User, developer and operator guides

This file indexes the three audiences and covers what is new in the release package. Existing
detailed guides remain authoritative for the full product:
[../USER_GUIDE.md](../USER_GUIDE.md) (user guide, with illustrated PDF) and
[../PROVIDER_CONFIGURATION.md](../PROVIDER_CONFIGURATION.md) (all `LRP_*` settings).

## 1. User guide — the new destinations

Start the workbench (`install_and_launch.ps1`, or `legalresearch serve web`). The sidebar has
eight groups:

1. **Dashboard** → Dashboard / Command centre.
2. **Opportunities** → Opportunity centre, Qualification centre, Portfolio and opportunity
   tracking.
   - Opportunity centre: run profile discovery, register external items (JSON list, identifier
     required) or own intake. A candidate is not a project; type the candidate title and commit
     as a named person only after assessment.
   - Qualification centre: inspect the rubric (9 criteria, 8 gates, 6 ECI components), load a
     candidate id, insert the template (no scores in it), run assessment, then record your
     review. Ranking shows stability across sensitivity scenarios.
   - Portfolio: add items, verify with a reference, record typed value estimates.
3. **Projects** → Projects, New research intake, Project research workspace (launcher lists all
   18 tabs and links into each project).
4. **Research Intelligence** → Literature library (search/import + external tool register),
   Source access centre (access cases, rights per version kind, action enforcement, attempts),
   Legal authority explorer (as-of snapshots with UNKNOWN commencement preserved, contrary
   authority reports), Research cycle console (charter, iterations, change requests, stale
   outputs).
5. **Manuscripts & Publication** → Manuscript studio (footnote maps, venue adaptation, 10-pass
   readiness), Publication / CFP centre (16-artifact manifest, package assembly, human approval
   with package code, CFP list).
6. **Approvals** → Approval centre (all pending gates; a named actor is required).
7. **Operations** → Operations centre.
8. **Settings** → Settings, Environment configuration (typed allowlist form; no raw `.env`).

Set your actor name in the header before making any human decision; the name is kept in
`localStorage`. The header also tells you whether the backend, database, providers and local AI
are up, and whether paid APIs are blocked.

## 2. Developer guide

- Requirements: Python 3.11 (`.venv`), Node 24 for the frontend, SQLite (bundled).
- Backend: `PYTHONPATH=src python -m legalresearch.cli init` creates/upgrades the schema
  additively; run tests with `.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_ui.py`
  and `tests/test_ui.py` separately.
- Frontend: `cd frontend`, `npm install`, `npm run dev` (Vite proxy), `npx tsc -b`,
  `npx vitest run`, `npm run build` (writes `frontend/dist`, served by `serve web`).
- Adding an API call: extend `frontend/src/api/client.ts` (`api` or `api.growth`), consume via
  `useApi`, render with UI primitives from `@/components/ui`.
- Navigation: edit `frontend/src/navigation.ts`; the 8-group/16-destination test enforces counts
  and unique routes.
- Schema changes: add a new `Migration` step in `db/migrations.py` with additive SQL only; add
  models and let `sync_additions` reconcile; never edit applied migrations.
- Docs truth: `tests/test_truthful_claims.py` pins README counts and links. Update README and
  tests together if counts change.
- Optional dependencies: `pip install .[dev]` for tests, `.[local-llm]` for Ollama client,
  `.[legacy-ui]` for the deprecated Streamlit dashboard, `.[agpl-pdf]` only after accepting the
  AGPL licence.

## 3. Operator guide

- Configuration lives in `.env` (template `.env.example`) or the environment; edit through
  **Settings → Environment configuration** where possible. Secrets are write-only.
- Bind policy: loopback by default. Exposing beyond loopback requires an API key; the CLI warns
  and refuses unsafe binds.
- Offline mode (`LRP_OFFLINE_MODE=true`) disables network providers; paid APIs stay blocked
  unless explicitly enabled with a budget.
- Database: SQLite WAL under `data/` (or `%LOCALAPPDATA%\LexResearch AI` for the desktop build).
  Back up before upgrades; migrations are additive.
- Legacy UI: `legalresearch serve ui` prints a deprecation message and exits 1 if the
  `legacy-ui` extra is absent. Use `serve web`.
- PDF export: requires `agpl-pdf` extra after licence acceptance; DOCX/Markdown always available.
- Logs: `logs/` (or `%LOCALAPPDATA%\LexResearch AI\logs\desktop.log`).
- Release verification: run the commands in `14_TEST_REPORT.md`; the packaged verdict is in
  `README.md` (this folder).
