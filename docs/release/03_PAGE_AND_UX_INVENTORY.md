# Page and UX inventory

Verified in a real browser: headless Microsoft Edge (Chromium, 1440×1100, `--virtual-time-budget=6000`)
against a disposable server (`legalresearch serve web --port 8123`) using a temporary directory
and SQLite file under `%TEMP%` (`lrpx-ui-GgTysb`), offline mode on, seeded sample project
`PRJ-SAMPLE-AGAI-DL`. Screenshots are in `docs/release/screenshots/`.

The header strip on every screen reports backend, database, local AI, providers, offline, paid
APIs, gates waiting, API-key state and time read. The sidebar renders the 8 groups and 16
destinations from `frontend/src/navigation.ts`; a Playwright-free unit test pins the group
labels, destination count and routes (`frontend/src/navigation.test.ts`).

## Navigation groups and destinations

| Group | Destination | Route | Page component | Screenshot |
|---|---|---|---|---|
| Dashboard | Dashboard / Command centre | `/` | `Dashboard.tsx` | `01-dashboard.png` |
| Opportunities | Opportunity centre | `/opportunities` | `OpportunityCentre.tsx` | `02-opportunity-centre.png` |
| Opportunities | Qualification centre | `/qualification` | `QualificationCentre.tsx` | `03-qualification-centre.png` |
| Opportunities | Portfolio and opportunity tracking | `/portfolio` | `PortfolioPage.tsx` | `04-portfolio.png` |
| Projects | Projects | `/projects` | `Projects.tsx` | `05-projects.png` |
| Projects | New research intake | `/projects/new` | `NewProject.tsx` | `06-new-intake.png` |
| Projects | Project research workspace | `/workspace` | `WorkspaceLauncher.tsx` (launcher) + `/projects/{code}/{tab}` | `07-workspace-launcher.png`, `18-project-overview.png` |
| Research Intelligence | Literature library | `/library` | `LibraryPage.tsx` | `08-library.png` |
| Research Intelligence | Source access centre | `/source-access` | `SourceAccessCentre.tsx` | `09-source-access.png` |
| Research Intelligence | Legal authority explorer | `/legal` | `LegalAuthorityExplorer.tsx` | `10-legal-authority.png` |
| Research Intelligence | Research cycle console | `/research-cycles` | `ResearchCycleConsole.tsx` | `11-research-cycles.png` |
| Manuscripts & Publication | Manuscript studio | `/manuscript` | `ManuscriptStudio.tsx` | `12-manuscript-studio.png` |
| Manuscripts & Publication | Publication / CFP centre | `/publication` | `PublicationCentre.tsx` | `13-publication-cfp.png` |
| Approvals | Approval centre | `/approvals` | `Approvals.tsx` | `14-approvals.png` |
| Operations | Operations centre | `/operations` | `Operations.tsx` | `15-operations.png` |
| Settings | Settings | `/platform` | `PlatformSettings.tsx` | `16-settings.png` |
| Settings (sub-page) | Environment configuration | `/platform/environment` | `EnvironmentSettings.tsx` | `17-environment.png` |

Project workspace tabs (18, unchanged): Overview · Topic discovery · Research protocol · Research
questions · Literature · Legal authorities · Case law · Comparative research · Research gaps ·
Evidence ledger · Research synthesis · AI agent monitor · Manuscript · Peer review · Journal
discovery · Publication · Readiness & gates · Project settings. The workspace route
`/projects/PRJ-SAMPLE-AGAI-DL/overview` was captured with the seeded sample project
(`18-project-overview.png`): header facts, stage track (16 stages), metric cards (sources, claims,
gates, spend, readiness), tab bar and the guided research flow.

## What each new page does (all calls go to `/api/v1`)

### Opportunity centre (`/opportunities`)
- **Engine A** — "run discovery" posts `{actor}` to profile discovery and refreshes the register.
- **Engine B** — JSON list of external items (title, url, identifier); items without an identifier
  are refused by the backend.
- **Engine C** — user intake form (title, type from the allowed enum, description); registers an
  opportunity and a candidate, creates no project.
- **Opportunity register / Candidates** tables; **human qualification decision** and **human
  commit** panels. Commit requires typing the candidate title to confirm; a machine actor is
  refused with 403 by the backend.

### Qualification centre (`/qualification`)
- Loads `GET /qualification/rubric`: rubric version, thresholds version, engine version, merit
  floor (85), ECI floor (80).
- Three tables: nine weighted criteria (weights 12/18/18/14/8/10/8/7/5 with "critical" flags),
  eight non-compensatory gates G1–G8, six ECI components (25/25/15/15/10/10).
- "insert template" fills a JSON request with gates PASS, criterion rating 4, ECI 82 — crucially
  **no** `merit_score` or `outcome`; the page states that a caller-supplied score is refused with
  422. The UI unit test asserts those keys are absent.
- Assessment posts to `assessCandidate`, shows the computed merit score, ECI, outcome and
  `computed_by`; a separate human review panel posts `REVIEWED_CONFIRMED` / `REVIEWED_OVERRIDDEN`.
- Ranking/sensitivity panel shows leading candidate, outcome and stability.

### Portfolio and opportunity tracking (`/portfolio`)
- Value summary (realised and pipeline INR) and summary table.
- Add portfolio item; verify item with a verification reference (only verified items count as
  portfolio records).
- Add typed value estimate (ACTUAL / CONFIRMED / PENDING / ESTIMATED / HYPOTHETICAL) with basis,
  source reference and confidence; tables list portfolios, items, estimates.

### Literature library (`/library`)
- Search (`api.library.search`), manual record import by identifier (`api.library.ingest`),
  external tool register table (16 tools with honest statuses), tool runs table.
- Copy states identifier-first dedupe; agreement between tools is not corroboration.

### Source access centre (`/source-access`)
- SARRE policy panel: six right dimensions (`read, retrieve, process, tdm, retain, export`),
  ten-step access waterfall (full width), action → dimension enforcement matrix, forbidden bypass
  techniques.
- Create access case (rights start UNKNOWN); record rights per version kind (JSON);
  "check / enforce" an action; record access attempt; method check and capability snapshot;
  tool runs table.

### Legal authority explorer (`/legal`)
- Create as-of snapshot: instrument title, provision ref, jurisdiction, as-of date (default
  `2025-06-01`), optional enactment date, optional commencement date (blank stays UNKNOWN), source,
  amendments, repeal. Shows returned `in_force_state` in a state pill.
- Lookup by snapshot id; stored snapshots table.
- Contrary-authority report for a project code: proposition, authorities (citation, treatment,
  stance), search scope, limitations; lists that project's reports.

### Research cycle console (`/research-cycles`)
- Driven by project code; loads control overview, charter, iterations, change requests, stale
  outputs from `/research-control`.
- Charter panel + approval gate ("use latest" fills the version id).
- Propose a charter change (`research_question` + reason + affected outputs).
- Start / complete iteration (outcome from the fixed enum: CONTINUE, REFRAME_MINOR,
  CHANGE_REVIEW_REQUIRED, HOLD_CRITICAL_EVIDENCE, SUFFICIENT_WITH_LIMITATIONS, STOP_NO_GO,
  COMPLETED).
- Decide a change request (APPROVED marks affected outputs stale); stale-output table and
  clear-stale form (clears the mark only, never deletes the output).

### Manuscript studio (`/manuscript`)
- Footnote maps: list/create; link to `/api/v1/manuscript/footnote-maps/{id}/footnotes.xml` (true
  OOXML footnotes, not plain endnotes).
- Venue adaptation form (venue name, stage `FINAL_VENUE`, changes, body).
- Ten review passes with severity per pass (CLEAR / INFORMATION / WARNING / BLOCKING), posts
  `assessReadiness` and shows the resulting readiness state pill.

### Publication / CFP centre (`/publication`)
- 16-artifact manifest table (key, label, required, conditional, condition) from
  `GET /publication/spec`.
- Open a project code; assemble package with JSON contents (template button inserts required
  non-manifest artifacts with a status), rights-blocked tokens, and review passes initialised to
  CLEAR from the spec; shows package code, status, manifest table, readiness state.
- Human approval panel requires the assembled package code + note.
- Stored packages table and the project's CFP list (`GET /projects/{ident}/cfp`).

## Screenshot index

All files in `docs/release/screenshots/`:

`01-dashboard.png`, `02-opportunity-centre.png`, `03-qualification-centre.png`,
`04-portfolio.png`, `05-projects.png`, `06-new-intake.png`, `07-workspace-launcher.png`,
`08-library.png`, `09-source-access.png`, `10-legal-authority.png`, `11-research-cycles.png`,
`12-manuscript-studio.png`, `13-publication-cfp.png`, `14-approvals.png`, `15-operations.png`,
`16-settings.png`, `17-environment.png`, `18-project-overview.png`.

## UX observations from the browser pass

- Every route rendered without an error state and with its level-1 heading present.
- The header showed `backend up`, `database readable`, `offline on`, `paid APIs blocked`,
  `providers 0/21 on` (offline mode), `gates waiting 7` (from seeded sample data).
- Two layout defects found in the first capture were fixed and recaptured: the Source access
  waterfall table was squeezed into a half-width column (now full width with the bypass list
  beside the enforcement matrix), and the Qualification criteria table clipped its "critical" pill
  (now a text `yes`/`—` cell).
- Screens are read-and-act forms; there are no destructive controls on the new pages.
