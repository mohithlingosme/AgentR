# LexResearch AI — Legal Research & Publication Automation Platform

A working, modular research platform for one person (or a small legal-research team) on
Windows: it collects academic literature and primary Indian legal material from free sources,
keeps every claim tied to the evidence that supports it, drafts and checks a manuscript,
shortlists journals, and counts every rupee spent — while refusing, by construction, to submit
a paper, pay a fee, verify a fact as a machine, or issue an originality certificate.

Version 1.3.0. Python 3.11 on Windows 11. SQLite, no external services required.

Operations and usage: [docs/USER_GUIDE.md](docs/USER_GUIDE.md) ·
[docs/PROVIDER_CONFIGURATION.md](docs/PROVIDER_CONFIGURATION.md) ·
[docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md](docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md) ·
[docs/FULL_STACK_GAP_ANALYSIS_AND_PLAN.md](docs/FULL_STACK_GAP_ANALYSIS_AND_PLAN.md).

Automation and performance: [docs/AUTOMATION_AUDIT.md](docs/AUTOMATION_AUDIT.md) ·
[docs/AUTOMATION_ARCHITECTURE.md](docs/AUTOMATION_ARCHITECTURE.md) ·
[docs/PERFORMANCE_BASELINE.md](docs/PERFORMANCE_BASELINE.md) ·
[docs/PERFORMANCE_RESULTS.md](docs/PERFORMANCE_RESULTS.md) ·
[docs/END_TO_END_TEST_REPORT.md](docs/END_TO_END_TEST_REPORT.md).

Release evidence (2026-12-17, verdict `READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`):
[docs/release/README.md](docs/release/README.md) — 18 deliverables, screenshots, test report,
security model, known limitations and Windows upgrade notes.

---

## Run it

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

That single command creates `.venv`, installs the dependencies, copies `.env.example` to
`.env`, builds the schema, seeds nothing, and builds the React workbench, and opens
`http://127.0.0.1:8030` — one origin also serves `/api/v1` and `/api/v1/docs`. Options and
troubleshooting: [docs/USER_GUIDE.md](docs/USER_GUIDE.md).

### Desktop app (Windows)

Install the icon once:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_desktop_shortcut.ps1
```

This adds **LexResearch AI** to the Desktop and Start Menu. Launching it starts the local
server and opens the workbench in a native WebView2 window — no browser tab, no console
window. Closing the window stops the server. If the app is already running it attaches to
that instance; otherwise it takes the next free port from 8030. Add `-Remove` to remove the
shortcuts, or `-Launch` to start the app immediately after installing.

#### Standalone executable

`dist_app\LexResearchAI.exe` is a single-file Windows application: Python, the backend and
the built web client are inside it, so the target machine needs no virtual environment.
Copy it anywhere and double-click it. The first launch extracts the bundle and takes a few
seconds longer than later ones. This delivery also places a copy at
`C:\Users\mohit\Desktop\LexResearch AI.exe`; `dist_app\LexResearchAI.exe` remains the build
artifact.

- Writable data lives in `%LOCALAPPDATA%\LexResearch AI` — `data\legalresearch.sqlite3`,
  uploads, cache, backups, `outputs\`, `logs\desktop.log` and the WebView profile. The
  executable itself never writes beside itself, so it can sit in a read-only folder.
- Set `LRP_HOME` to move that folder, or place a `.env` in it to override individual
  settings. An explicit environment variable always wins.
- Closing the window stops the local server. The app reuses an already-running instance on
  the same port rather than opening a second database writer.
- The build is unsigned, so Windows SmartScreen may ask for confirmation on first run.
  The source, the PyInstaller recipe in `packaging\LexResearchAI.spec` and the exact
  dependency versions are in this repository; a signed installer is a release task, not a
  claim made here.

Rebuild the executable after changing the backend or the web client:

```powershell
npm --prefix frontend run build
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean `
  --distpath dist_app --workpath build_exe packaging\LexResearchAI.spec
```

Already have an environment? Then:

```powershell
$env:PYTHONPATH = "src"
python -m legalresearch.cli init            # directories, tables, full-text indexes
python -m legalresearch.cli seed            # the labelled sample project (see below)
python -m legalresearch.cli status PRJ-SAMPLE-AGAI-DL
python -m legalresearch.cli run   PRJ-SAMPLE-AGAI-DL --yes --max-steps 12 --actor "your name"
python -m legalresearch.cli serve web       # the workbench; also: serve api (serve ui is deprecated)
```

## What is in it

| Layer | Where | What it does |
|---|---|---|
| Schema | `src/legalresearch/db/` | 87 declared tables plus FTS5 mirrors and shadow tables when available, SQLite in WAL mode, foreign keys on, FTS5 mirrors with LIKE fallback |
| Providers | `src/legalresearch/providers/` | 21 adapters (8 scholarly, 13 Indian/EU/Singapore legal), one HTTP gateway with cache, rate pacing, robots.txt, per-call audit |
| Research engine | `src/legalresearch/services/`, `dedup/`, `extraction/`, `citation/` | ingest, dedupe, metadata normalisation, PDF/DOCX/RIS/BibTeX intake, citation integrity |
| Legal model | `src/legalresearch/legal/` | statutes, provisions, in-force state, case analysis, comparative depth |
| Evidence | `src/legalresearch/evidence/` | claims ↔ sources with pinpoints, quote verification, human-only verification |
| Workflow | `src/legalresearch/orchestration/` | 47 steps over 16 stages, checkpoints, retries, 7 approval steps |
| Agents | `src/legalresearch/llm/` | research director + 11 specialised agents over one gateway (Ollama or an OpenAI-compatible endpoint); every output says whether a model or the code wrote it |
| Money | `src/legalresearch/cost/` | INR budget controller: estimate → commit → spend, paid APIs off by default |
| Manuscript | `src/legalresearch/manuscript/` | assembly, formatting, exports, originality assessment, posture reporting |
| Journals | `src/legalresearch/journals/` | venue records, legitimacy checks, shortlist, submission package — no submission |
| Interfaces | `frontend/`, `api/`, `cli.py`, `ui/` | React workbench (18 project tabs, served on 8030), FastAPI (`/api/v1`, 308 operations over 272 paths, including the one-button guided flow), `legalresearch` CLI, deprecated legacy Streamlit dashboard (13 tabs, optional `legacy-ui` extra) |
| Samples | `src/legalresearch/samples/` | the brief's §11 project, every row labelled as sample data |

Architecture, workflow and usage: [docs/AUTOMATION_ARCHITECTURE.md](docs/AUTOMATION_ARCHITECTURE.md) ·
[docs/USER_GUIDE.md](docs/USER_GUIDE.md) ·
[docs/AUTOMATION_AUDIT.md](docs/AUTOMATION_AUDIT.md) ·
[docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md](docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md).

Manifest-driven orchestration — what the declarative task manifest asks for, which of it the code
already enforces, and what is declared-unavailable rather than faked:
[docs/MANIFEST_ORCHESTRATION.md](docs/MANIFEST_ORCHESTRATION.md).

## The workbench

The canonical interface is the React app in `frontend/`, built into `frontend/dist` and served by
the same origin as the API. It calls only `/api/v1`: there is no second data source, no fixture file
and no page that renders a number the backend did not return.

A persistent header strip reads `/health`, `/settings`, `/system/model`, `/providers`, `/approvals`
and the current project's overview, and reports backend, database, local-AI, provider-count, offline,
paid-API, budget, gate-count and API-key state with the time it was read. Each of those loads
independently, so a machine with no Ollama running still shows its projects. The actor name that
signs human-only decisions is set there and kept in `localStorage`; an API key, when one is needed, is
held in memory for the tab and never written to disk.

The sidebar is organised into eight groups and sixteen primary destinations: Dashboard/Command
centre `/`; Opportunity centre `/opportunities`, Qualification centre `/qualification` and
Portfolio & opportunity tracking `/portfolio`; Projects `/projects`, New research intake
`/projects/new` and Project research workspace `/workspace`; Literature library `/library`, Source
access centre `/source-access`, Legal authority explorer `/legal` and Research cycle console
`/research-cycles`; Manuscript studio `/manuscript` and Publication/CFP centre `/publication`;
Approval centre `/approvals`; Operations centre `/operations`; and Settings `/platform` with
Environment configuration `/platform/environment` as its sub-page. The project workspace itself
lives at `/projects/{code}/{tab}`.

The Overview tab opens with the **guided research flow**: one start button over the existing
47 steps, through seven phases — topic → protocol → publication target → research → evidence
review → manuscript and peer review → publication package. It sequences real pipeline steps (it is
not a second pipeline), opens the real approval records, and stops at every human decision: topic
approval, protocol approval, the venue choice, each gate, and the evidence acknowledgement are all
signed by a named person and refused for a machine-shaped actor. The final panel states the
boundary: no manuscript was submitted, no editor was emailed and no fee was paid.

Since the master implementation the flow is a **durable run** (`flow_runs`): a backend thread
advances it, a duplicate START returns the same run (`created=false`), a process restart marks it
`PAUSED` with *"interrupted by a process restart; resume to continue"*, and approving a gate
resumes it automatically. The console renders status, phase, steps, heartbeat and the pending
approval from the database, not from the page. The Publication tab now opens with the
**best/second/third venue recommendation** (eight weighted factors, twelve due-diligence
dimensions, active CFPs, integrity blocks), and the Manuscript tab shows a machine **readiness**
level (BLOCKING/WARNING/INFORMATION/CLEAR) that never pretends to be a human verification.

Workspace tabs, in this order: Overview · Topic discovery · Research protocol · Research questions ·
Literature · Legal authorities · Case law · Comparative research · Research gaps · Evidence ledger ·
Research synthesis · AI agent monitor · Manuscript · Peer review · Journal discovery · Publication ·
Readiness & gates · Project settings. The stage track on the workspace header uses the sixteen `StageId` values the
backend actually stores; the twelve sections in the sidebar are those stages grouped, with two
views (evidence assessment, critical review) derived from ledger state rather than from a stage.

`ui/` is the deprecated legacy Streamlit dashboard. Streamlit is no longer a default dependency;
it is kept only behind the optional `legacy-ui` extra (`pip install .[legacy-ui]`) and
`legalresearch serve ui` explains that when the extra is absent. The React workbench is the only
interface under parity on the sixteen destinations above, and the legacy dashboard is removed once
the extra is dropped. PyMuPDF is AGPL-licensed and is likewise not a default dependency: PDF export
is refused unless an operator installs the optional `agpl-pdf` extra after accepting the licence;
DOCX and Markdown export work without it.

## Environment configuration

**Settings → Environment configuration** (`/platform/environment`) is a typed form over the
backend's central schema of 93 supported `LRP_*` settings in eight groups: general application
settings, local LLM, AI provider credentials, academic research providers, legal research
providers, storage and directories, network and security, and budget and spending controls. It is
not a raw `.env` editor: there is no file upload, download or arbitrary path input, and unknown
or syntactically valid but unsupported variables are refused. Every setting shows its display
name, environment variable, description, input type, required/optional state, compiled default,
validation rules, restart-required flag, active source and current status (`Applied`,
`Saved — restart required`, `Validation failed`, `Not configured`).

The eight credential settings (OpenAlex, DOAJ, Semantic Scholar, CourtListener, Consensus, Zotero
and OpenAI-compatible API keys/tokens plus the API access key) are write-only. The API returns
configured/missing status and source only, never the value; inputs stay empty with no reveal
control; secrets are kept out of browser storage, URLs, logs, audit rows and errors. Saving a new
value replaces the existing one; clearing a saved `.env` entry requires explicit confirmation
with the variable name. A value supplied by the process environment takes precedence over `.env`
and is reported as pending until that variable is removed and the application restarted.

Writes validate before touching disk, reject traversal and symlink/reparse-point redirection,
preserve comments and unrelated lines, collapse duplicate keys deterministically, quote safely,
serialise concurrent writers with a lock, and replace the file atomically while preserving
existing permissions/ACLs. A malformed or invalid configuration is never overwritten. The running
process loads settings once at startup, so no setting is claimed live before a restart and there
is no in-app restart action. API: `GET /api/v1/environment-config`, `/schema`,
`/restart-status`; `POST /settings/{env_name}/validate`; `PUT` and `DELETE`
`/settings/{env_name}` (mutations require a named human actor and same-origin request). Details:
[docs/USER_GUIDE.md](docs/USER_GUIDE.md) §11 and
[docs/PROVIDER_CONFIGURATION.md](docs/PROVIDER_CONFIGURATION.md).

## The rules the code enforces, not just states

These are the interesting part of the project, because a promise a program cannot break is worth
more than a policy document. Each has a test in `tests/`.

- **Money.** `LRP_ALLOW_PAID_APIS=false`, project budget INR 500, paid-API allowance INR 0.
  A chargeable call is refused by the cost controller before the request is made and the refusal
  is written to `api_usage` with `blocked=True`. Manual costs need a named human. A subscription
  is not an API credit and nothing in the code assumes otherwise.
- **Verification.** `VERIFIED` and `PARTIALLY_VERIFIED` require `actor_kind == "USER"` plus, for
  a claim, an evidence source with captured text. A machine signer raises `VerificationDenied`;
  through the API that is a 403 with `human_actor_required`.
- **Submission.** `POST /projects/{p}/journals/{id}/submit` returns 409 `submission_not_automated`
  with the human steps. There is no code path that logs into a journal site or pays anything.
- **Fabrication.** Citations are resolved against records that exist. An unresolved marker is
  reported as unresolved; `Never invent footnotes` is implemented as a refusal, not a comment.
- **Originality.** The assessment returns a finding, the dimensions it compared, and the coverage
  it could not check. The word "certificate" appears only in the sentence saying none is issued.
- **Deletion.** One endpoint, `DELETE /api/v1/projects/{ident}`, and it requires the project code
  as `confirm_code`. `init_schema()` is additive; nothing drops a table.
- **Secrets.** `.env` or the process environment only, no defaults in code, credential-shaped keys
  redacted in every response body, audit row and error message; provider URLs are masked before
  logging. The Settings page treats credentials as write-only and never returns them.

## Sample data

`python -m legalresearch.cli seed` loads *"From Model Governance to Autonomous Action: Legal
Attribution and Accountability for Agentic AI in India's Digital Lending Ecosystem."* — the
project described in the brief: 6 research questions, 21 library records, 13 legal authorities,
3 AI-extraction claims, a 10-section manuscript skeleton, one illustrative journal candidate,
4 zero-value ledger rows, 7 open approval gates and the 47-step task graph.

Every row is flagged `is_sample_data`, every text field says SAMPLE where it is synthetic, and
the sample manuscript is never marked final. Re-running the seed is a no-op. The seed exists to
show the interface with a realistic project in it; it is not evidence, and the dashboard says so.

The same dataset is reachable over the API, so the workbench does not need a terminal:
`GET /api/v1/projects/sample/exists` reports whether it is on file (read-only, writes nothing), and
`POST /api/v1/projects/sample` runs the seeder above on the live database — but only for a named
human actor repeating `PRJ-SAMPLE-AGAI-DL` in `confirm_code`, because creating a project is a
decision, not a page load. `force: true` rewrites the sample rows in place; it never touches
another project.

## Tests

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests -q                     # the whole suite; nothing here touches the network
python -m pytest tests -q --run-network      # only if a live provider probe has been added
```

The suite covers the thirteen areas the brief names: API adapters against mocked responses,
deduplication, metadata normalisation, DOI validation, PDF extraction, literature classification,
citation integrity, claim–evidence mapping, cost-limit enforcement, workflow checkpointing,
approval gates, database relationships, export functions — plus the HTTP surface route by route
and the dashboard's tab structure. Every adapter test replays a captured payload through a fake
gateway, so no test reaches the network and a test run cannot spend against the budget envelope.
`tests/conftest.py` makes the `network` marker opt-in (`--run-network` or `LRP_RUN_NETWORK=1`);
nothing carries it today — what the portals actually answered from this machine comes from real
pipeline runs, not from a test.

`ruff check src tests scripts desktop` is clean. Run `python -m pytest -q` for the current count
instead of trusting a number copied here, where it drifts; the dated evidence snapshot is
[docs/END_TO_END_TEST_REPORT.md](docs/END_TO_END_TEST_REPORT.md).
The two `xfail`s are recorded defects rather than skipped work, and each test's `reason` says what
breaks and why it is not dangerous today: `normalise_doi` keeps
its argument instead of returning `''` for a non-DOI (every caller gates on `is_valid_doi` first),
and a cost estimate is never reconciled against the spend that replaces it, because
`CostEntry.settled` defaults to `True` (`src/legalresearch/db/models_cost.py`).

## Limits worth knowing before you trust it

- Collection is only as good as the free sources. Google Scholar and Consensus have no API here;
  SSRN is metadata-only (it is enabled and never fetches full text); Singapore Statutes Online returns 403 to this
  client and says so rather than returning nothing silently.
- Without a model — `LRP_LLM_BACKEND=none`, or Ollama not running — the eleven model-dependent
  steps record that they fell back, and the deterministic floor is what you read. The platform will
  not produce fluent analysis in place of a model, on purpose. This machine now runs Ollama
  (`qwen2.5:7b-instruct` at `127.0.0.1:11434`) and genuine inference was exercised in the Phase 17
  pilot (`S03-problem`, `S05-originality`). The `S13-legal-discovery` agent call exceeded the
  600 s timeout, so that step's 46 authority records came from deterministic classification and
  the timeout is recorded as a task limitation; see [docs/USER_GUIDE.md](docs/USER_GUIDE.md).
- A hosted OpenAI-compatible model is supported when CPU inference is too slow. A no-cost key
  needs `LRP_OPENAI_COMPATIBLE_FREE_TIER=true` (books zero rupees; without it the call is a
  refused paid call). `python scripts/check_web_ai.py` proves the endpoint answers, and
  manuscript text still needs an explicit upload permission plus approval gate. Steps are in
  [docs/USER_GUIDE.md](docs/USER_GUIDE.md).
- Full-text of paywalled articles is not obtained, and PDFs with no text layer are flagged for
  your OCR rather than guessed at.
- Legal in-force status stays `UNKNOWN` with verification `NOT_VERIFIED` until you confirm it
  against the official source.
  Nothing here is legal advice.
- Originality coverage is bounded by the corpus the platform can actually reach, and it reports
  that bound on the face of the finding.
#   A - g e n - R  
 #   A - g e n - R  
 