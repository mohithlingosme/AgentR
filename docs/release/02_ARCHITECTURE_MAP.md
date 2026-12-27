# Architecture map

Modular monolith. One Python process (optionally one queue worker thread/process) owns the
SQLite database and serves both the API and the built React client on a single origin.

```
React 19 workbench (frontend/, Vite build → frontend/dist)
   │  fetch /api/v1 only (api/client.ts)
   ▼
FastAPI app (src/legalresearch/api/app.py)  ── /api/v1/docs (OpenAPI, 322 operations / 286 paths)
   │  route modules in src/legalresearch/api/routes/
   ▼
Service layer (src/legalresearch/services/, manuscript/, qualification/, source_access/,
               research_control/, legal/, portfolio/, lifecycles/…)
   │  SQLAlchemy 2.0 ORM + domain modules
   ▼
SQLite (WAL, foreign keys on, FTS5 when available) — 87 declared tables
```

## Layers and responsibilities

| Layer | Path | Responsibility |
|---|---|---|
| API | `src/legalresearch/api/` | FastAPI routes under `/api/v1`, deps, error mapping, static serving of `frontend/dist` |
| Growth domain | `services/` modules + route files | profile versions, opportunity registry, qualification (ROQE), source access (SARRE), research control (ARCS), legal snapshots, publication manifest, portfolio |
| Orchestration | `src/legalresearch/orchestration/` | 47 steps over 16 stages, checkpoints, retries, 7 human gates, durable guided flow (`flow_runner`, `flow_runs`) |
| Providers | `src/legalresearch/providers/` | 21 adapters behind one HTTP gateway (cache, pacing, robots, SSRF guard, audit) |
| Research tools | `src/legalresearch/research_tools/` | external-tool registry, status model, method checks, capability snapshot, run ledger |
| Evidence / citation | `evidence/`, `citation/`, `extraction/` | claims ↔ sources with pinpoints, quote verification, human-only verification, PDF/DOCX/RIS/BibTeX intake |
| Legal model | `legal/` | statutes/provisions, in-force state, as-of snapshots, case analysis, comparative depth |
| Manuscript / publication | `manuscript/`, `journals/` | assembly, DOCX/Markdown (+ optional AGPL PDF), OOXML footnotes, venue adaptations, append-only venue-fit archive (`venue_assessments`), readiness, 16-artifact package |
| Agents | `llm/` | 12-role roster over one gateway (Ollama or OpenAI-compatible); every run records origin and has a deterministic fallback |
| Cost | `cost/` | INR budget controller estimate → commit → spend; paid APIs off by default |
| Persistence | `db/` | models, additive migrations 1–16, FTS5 mirrors, schema plan/repair |
| Ops | `ops/` | logging, backup, export/import, desktop launcher helpers |
| Interfaces | `frontend/`, `cli.py`, `ui/` (deprecated) | React workbench (canonical), `legalresearch` CLI, legacy Streamlit behind `legacy-ui` |

## Request flow for a human decision

1. UI collects a named actor (`getActor()` from the header / localStorage) and posts to a route.
2. Route → service validates the action against state (e.g. qualification must be `COMPUTED`,
   rights must permit the action, package code must match, actor must be human-shaped).
3. A machine-shaped actor is refused with `403`; computed fields sent by a caller are refused
   with `422`.
4. The service writes the record + audit/event rows in one transaction and returns the new state.
5. The UI reloads from the API (`useApi().reload()`); no client-side state invents a result.

## Frontend structure

- One shell/router (`App.tsx`), `Layout.tsx` renders the sidebar from `navigation.ts`.
- 8 nav groups, 16 primary destinations, plus Environment configuration as a Settings sub-page.
- Project workspace route `/projects/:ident/:tab` has its own 18-tab bar and stage track
  (`RESEARCH_NAV`); top-level new destinations live outside `/projects/:ident/...`.
- `api/client.ts` contains one typed `api` object including the `growth` namespace.
- Screens are lazy-loaded (`React.lazy`) and built into `frontend/dist`; the backend serves that
  directory when `LRP_WEB_DIR` is set (the `serve web` command sets it).

## Runtime topology

- `legalresearch serve web --port 8030`: uvicorn serving API + built client.
- `legalresearch serve api`: API only.
- Optional queue worker / scheduler thread inside the process when enabled.
- Desktop: PyInstaller one-file bundle + WebView2 launcher; data under `%LOCALAPPDATA%\LexResearch AI`.
- Offline mode (`LRP_OFFLINE_MODE=true`) disables network providers; the verification server for
  this package ran that way against a temp database.

## Data and state boundaries

- Every growth-spine capability has its own migration and tables (see
  `04_SCHEMA_AND_MIGRATIONS.md`); migrations are additive SQL only.
- Stale outputs are marked, never deleted.
- Refused artifacts (rights-blocked) are listed as `REFUSED_RIGHTS` in the manifest, not silently
  relabelled as `NOT_APPLICABLE`.
