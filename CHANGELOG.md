# Changelog

All amounts are INR. "Verified" in this file means verified by running the code on this
workstation, not asserted from a design document.


## Desktop executable and interface refinement (2026-12-13)

### Added

- `packaging/LexResearchAI.spec` and `packaging/version_info.txt` — a PyInstaller one-file,
  windowed build (`dist_app\LexResearchAI.exe`) with the web client bundled under `web/`.
  The frozen launcher places the database, uploads, cache, backups, outputs and logs under
  `%LOCALAPPDATA%\LexResearch AI` (or `LRP_HOME`) and reads an optional `.env` there before
  importing settings, so the executable never writes beside itself.
- The dashboard now opens with a labelled command-centre header, a filled-navy primary
  action, an explicit single-column grid track at narrow widths, readiness meters, and
  chart summaries exposed to assistive technology.
- The home start panel is sentence-case with one dominant action (“Start research”); the
  project workspace gained a stage rail with passed/current states, `aria-current` tabs and
  a navy active section; every page header uses the same eyebrow/title/lede hierarchy.
- The approval banner uses a darker amber that reaches 4.9:1 on its own tint; the ledger's
  importance filter has an accessible name; scrollable tables are keyboard-reachable
  groups; action columns carry headers.
- README, user guide, changelog and known-limitations now document the executable, its data
  folder and the fact that the repository shortcut and the executable use separate stores.

### Verified

- `npm run typecheck` and `npm run build` are clean.
- axe-core 4.10.2 (WCAG 2.0/2.1 A+AA plus best-practice rules) reports zero violations on
  `/`, `/projects`, `/projects/new`, project overview, evidence ledger, `/approvals`,
  `/platform` and `/operations`.
- The document width equals the viewport at 390, 768 and 1440 CSS px on all of those
  routes; wide tables and the 17-section tab strip scroll inside their own regions.
- Screenshots at 1440×1200 and 390 CSS px were reviewed for hierarchy, contrast and
  responsive wrapping.
- Desktop screenshots are in `.run/ui/final-dashboard-1440.png`,
  `.run/ui/final-workspace-1440.png` and `.run/ui/final-workspace-390.png`.
- The frozen executable bootstrapped headless on port 8040 (database up, 57 tables, FTS),
  opened its native window in probe mode on 8041, and launched from
  `C:\Users\mohit\Desktop\LexResearch AI.exe` on 8042 with the window loaded and the server
  stopped on close; all three runs exited 0. Data went to `%LOCALAPPDATA%\LexResearch AI`.
- A copy of the build is on the Desktop; `dist_app\LexResearchAI.exe` is the build artifact.
  Details are in `docs/END_TO_END_TEST_REPORT.md`.



## Desktop application (2026-12-13)

### Added

- `desktop/desktop_app.py` — runs the existing FastAPI server in-process (serving the API
  and `frontend/dist` from one origin) and opens the workbench in a native WebView2 window.
  It reuses an already-running instance, scans upward for a free port, stops the server when
  the window closes, and falls back to an Edge app window if WebView2 is unavailable.
- `scripts/install_desktop_shortcut.ps1` — creates **LexResearch AI** shortcuts on the
  Desktop and Start Menu, pointing at `pythonw.exe` so no console appears. Supports
  `-Remove` and `-Launch`, and installs `pywebview` into `.venv` if missing.
- `desktop/lexresearch.ico` (16–256 px) and `desktop/lexresearch-icon.png`, built from
  `vibe_images/` by `scripts/build_desktop_icon.py`.
- `pywebview>=5.4,<7.0` added to `requirements.txt`; `LRP_DESKTOP_PORT` sets the preferred port.

### Verified

- Headless run on port 8037: health `ok`, database reachable, FTS available.
- Native window probe: window rendered the workbench (title *LexResearch AI — legal research
  workspace*; project header and tabs present).
- Launching from the Desktop shortcut: server became healthy on 8030 and stopped when the
  app process was closed.
- `logs/desktop.log` records startup and window-load events.



## Performance and resilience pass (2026-12-13)

### Changed

- **Discovery runs providers concurrently.** `run_discovery` plans every (query, provider)
  pair, runs one worker thread per provider (`LRP_DISCOVERY_WORKERS`, default 4) with a
  session-less `HttpGateway`, and ingests/persists on the main session in plan order. The
  report shape, checkpoint keys and audit rows are unchanged.
- **Enrichment fans out DOI lookups** the same way, applying records in provider order.
- **Retries now back off for real.** Step retries record a jittered `retry_at`;
  `Orchestrator.ready()` defers the step until then and `Orchestrator.run()` waits for the
  earliest retry instead of retrying immediately. Chunk retries in the flow runner are jittered.
- **Host pacing no longer serialises different providers.** A host slot is reserved under the
  lock and the sleep happens outside it; an explicit `0` ms interval now means zero.
- **The per-run request ceiling is shared** across worker gateways (`CallCounter`); a deferred
  stop is not checkpointed, so resume retries only what was not reached.
- **Failed pairs are not checkpointed.** A provider error is reported in the round, and the
  next round retries that pair instead of treating a transient outage as done.
- Per-search commits are batched (8) when a caller requests commits, so SQLite fsync stops
  dominating a round on Windows.

### Added

- `tests/test_discovery_concurrency.py` — parallel overlap, deterministic order, usage-row
  persistence, failure isolation/retry, ceiling deferral, sequential fallback, paid-class session guard (6 tests).
- `scripts/benchmark_discovery.py` — reproducible simulated-latency benchmark.
- `docs/AUTOMATION_AUDIT.md`, `docs/AUTOMATION_ARCHITECTURE.md`,
  `docs/PERFORMANCE_BASELINE.md`, `docs/PERFORMANCE_RESULTS.md`,
  `docs/END_TO_END_TEST_REPORT.md`, `docs/PROVIDER_CONFIGURATION.md`, `docs/USER_GUIDE.md`.
- `LRP_DISCOVERY_WORKERS` documented in `.env.example`.

### Measured

12 searches across 4 simulated providers at 250 ms/request: **3.148 s sequential → 0.809 s
concurrent (3.89×)**; warm cache 0.080 s with 12/12 cache hits. See
`docs/PERFORMANCE_RESULTS.md`.


## Master implementation — one-button autonomous research and publication (2026-12-13)

### Added

- **Durable autonomous run.** `flow_runs` table, daemon worker (`orchestration/flow_runner.py`),
  `POST /flow/start` (duplicate start returns the same run), `/flow/resume`, `/flow/cancel`,
  `/flow/run`, `/flow/runs`. One active slot per project; bounded chunks, per-step retries,
  heartbeat, restart recovery that pauses with an explicit reason.
- **Automatic resume on human approval.** Every decision route calls
  `resume_after_decision(project_id)`; the run continues without a manual Continue press.
- **CFP subsystem** (`src/legalresearch/cfp/`): multi-type opportunities, RSS/Atom and official
  page adapters, robots/rate limits, structured extraction with evidence and unknowns,
  scheduler-driven monitoring and deadlines, deterministic matching. Routes under
  `/projects/{ident}/cfp`. Never auto-approves or contacts.
- **Eight-factor publication recommendation** (`journals/recommendation.py`) with twelve
  due-diligence dimensions, integrity blocks that cannot be overridden, best/second/third,
  active CFPs, and a `never_claimed` list.
- **Publication recommendation UI** in the Publication tab: picks with score and rationale,
  expandable eight factors and twelve dimensions, alternatives, blocked venues, active CFPs.
- **Manuscript readiness levels** (BLOCKING/WARNING/INFORMATION/CLEAR) in
  `GET /manuscript/integrity`, rendered in Manuscript Studio; unresolved markers force
  BLOCKING; the note states that machine findings are not human verification.
- **Gate inbox evidence**: the target gate payload now carries recommendation, sources,
  limitations and per-candidate rationale; the approval UI renders them.
- **Hosted model path made usable.** `LRP_OPENAI_COMPATIBLE_FREE_TIER` declares a no-cost
  hosted key, so the cost controller admits it as `FREE_KEY_REQUIRED` instead of refusing an
  `OPTIONAL_PAID` call while paid APIs are off; zero cost is booked. Paid endpoints keep the
  three locks. `scripts/check_web_ai.py` proves a hosted endpoint answers with inert prompts
  and refuses any endpoint not declared free. Manuscript upload gating is unchanged.
- Reports: [FINAL_IMPLEMENTATION_REPORT.md](FINAL_IMPLEMENTATION_REPORT.md),
  [FINAL_RESEARCH_WORKFLOW_REPORT.md](FINAL_RESEARCH_WORKFLOW_REPORT.md),
  [PUBLICATION_RECOMMENDATION_REPORT.md](PUBLICATION_RECOMMENDATION_REPORT.md),
  [MANUSCRIPT_QUALITY_REPORT.md](MANUSCRIPT_QUALITY_REPORT.md),
  [SECURITY_AND_PRIVACY_REPORT.md](SECURITY_AND_PRIVACY_REPORT.md),
  [USER_OPERATING_GUIDE.md](USER_OPERATING_GUIDE.md).

### Fixed

- **SQLite write lock held across long model calls.** `Orchestrator.execute` flushed the
  RUNNING marker inside the open transaction, so while a handler waited on the local model
  every other writer (seed, approvals) failed with *"database is locked"*. The RUNNING marker
  is now committed before the handler; regression test added.
- **Manuscript Studio white screen.** The page read `marker_scan.unresolved.length`, but the API
  returns `unresolved_markers` and `counts`. Fixed JSX and types; page verified live.
- **Recommendation GET wrote on read.** `GET /publication-recommendation` persisted match
  scores, which collided with the live run on SQLite. Read paths now score with
  `persist=False` and write nothing; verified with five 200 responses while a step was RUNNING.
- `ruff` cleanups (unused imports/locals) in CFP, journals and manuscript tests.

### Verified

- Restart recovery observed four times: backend killed mid-step → run `PAUSED` with
  *"interrupted by a process restart; resume to continue"* → Resume continues, the interrupted
  step re-runs from PENDING with attempts incremented, no gate approved.
- Live pilot `FLOW-19b7dfb161`: topics, protocol and target approved by a named human; research
  phase entered; recommendation panel rendered with real data (score, rationale, weights,
  budget) and no browser console errors.
- Full-suite counts: see [FINAL_TEST_REPORT.md](FINAL_TEST_REPORT.md).

### Carried forward

- CPU-only inference caps each model call at 600 s; the run falls back deterministically and
  records the timeout. A complete one-session gate-to-package run was not observed on this
  hardware.
- Legal-source depth, claim extraction at scale, the complete §12 package manifest, a dedicated
  CFP management UI and a private-IP SSRF guard remain open. See
  [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).


## Phase 16 — final consolidation and operational handover (2026-12-12)

Documentation, verification and lint cleanup; no research feature was added and no schema or
API contract changed.

### Verified

- Full suite: **640 passed, 2 xfailed, 0 failed** (642 collected) with the same two recorded
  defects as 1.3.0. Exact run and duration: [FINAL_TEST_REPORT.md](FINAL_TEST_REPORT.md).
- `ruff check src/legalresearch tests scripts` passes after the cleanup below.
- Phase 17 pilot Stage 1 on this machine: 10 topic candidates, 3 model-written questions,
  29 scholarly records, 46 legal authority records from 75 sources, RBI RAAI Guidance read
  directly, INR 0.00 spent. `S13`'s model call timed out at 600 s and the step fell back to
  deterministic classification; recorded as a task limitation.
- No hardcoded credentials: see [FINAL_SECURITY_REPORT.md](FINAL_SECURITY_REPORT.md).

### Added (documentation)

- [FINAL_PRODUCT_REPORT.md](FINAL_PRODUCT_REPORT.md), [FINAL_TEST_REPORT.md](FINAL_TEST_REPORT.md),
  [FEATURE_COMPLETION_MATRIX.md](FEATURE_COMPLETION_MATRIX.md),
  [FINAL_SECURITY_REPORT.md](FINAL_SECURITY_REPORT.md),
  [WINDOWS_QUICK_START.md](WINDOWS_QUICK_START.md), [USER_GUIDE.md](USER_GUIDE.md),
  [RESEARCH_OPERATING_PROCEDURE.md](RESEARCH_OPERATING_PROCEDURE.md),
  [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md),
  [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
- `outputs/PILOT-AGENTIC-AI-FS/STAGE1_TOPIC_DOSSIER.md`, including the `S13` timeout note.

### Fixed

- Ten unused imports/locals removed from `ops/backup.py`, `ops/export_project.py`,
  `ops/recovery.py` and `ops/storage.py`; no behaviour change.

### Carried forward

- CFP discovery, Phase 14 research intelligence, full Phase 15 publication lifecycle,
  per-comment revision management and machine-verifiable journal indexing do **not** exist.
  The feature matrix marks each; the final report does not claim them.

## 1.3.0 — 2026-12-12 — deployment hardening and continuous operations

Phase 13 work on the same release train; no schema or API contract change. Full evidence and
known limitations are in [RELEASE_NOTES.md](RELEASE_NOTES.md).

### Fixed

- **Project import rejected bundles with required parent links.** The importer compared a foreign
  key only against the current table's map, so `academic_papers.source_id → research_sources`
  looked like a forward reference even though sources were imported earlier. It now resolves
  completed parent tables, defers genuine cycles, and reports a missing parent explicitly. The
  real 13.6 MB bundle now imports all 432 sources, 381 papers, 6,333 chunks and linked history
  into a new `-IMP` project with paid-API approval reset and jobs disabled. Regression test added.
- **Operations "next step" showed `[object Object]`.** Recovery actions are now rendered as
  priority — action — detail. Verified in the built frontend.
- **Backup verify accepted an absolute path through the API.** The route now resolves the bundle
  name inside the configured backup directory first; traversal and absolute paths return 409.
  Regression tests added.
- **Request audit could wait on a second SQLite writer.** Audit rows now share the request session
  and a savepoint; a regression test proves the row is committed with the request.
- **`lxml` vulnerability.** Raised to `>=6.1,<7.0`; installed 6.2.1 fixes PYSEC-2026-87 /
  CVE-2026-41066.

### Verified

- Launcher restart after a verified restore; health reachable in 4 s.
- Backup create/verify, restore with `RESTORE`, pre-restore safety backup verified.
- Additive migration 3 → 4 on an isolated copy after a verified pre-migration backup.
- Stale-run reconciliation on an isolated copy; all checkpoints preserved.
- Bundle export/verification/import with counts and reset state checked.
- Cache cleanup dry run, refusal without confirmation, and applied removal with uploads preserved.
- 156,920-word manuscript assembly and DOCX/Markdown export.
- Security probes: loopback bind, no hostile CORS header, traversal 409.
- `pip-audit` no known vulnerabilities; `npm audit --omit=dev` 0.
- Full test suite result recorded in [RELEASE_NOTES.md](RELEASE_NOTES.md).

### Added

- Eight deployment/operations documents listed in the README: production deployment, Windows
  installation, backup/restore, security hardening, performance, disaster recovery, maintenance
  and release notes.

## 1.3.0 — 2026-12-12 — the one-button guided flow

The research brief's one-button flow — start once, decide at each gate — implemented over the
existing 47-step pipeline. No second pipeline, no new tables, no destructive migration. This
entry was written after the verification described at the bottom.

### Added

- **`orchestration/directed.py`** — the sequencer. Seven phases over the existing step codes:
  topics → protocol → publication target → research (`S01…S26`, `A01`, `A02`, `A03`) →
  evidence review → manuscript, peer review and revision (`S27`, `S28`, `S29`, `A04`, `S30`,
  `S31`, `S32`) → publication package (`S33`, `S34`, `S35`, `A05`, `S36`, `S37`, `S38`). It
  advances by running the normal engine (`plan(release_approved=True)`, capped at
  `MAX_STEPS_PER_ADVANCE = 40`), so every step result is committed and the flow resumes where it
  stopped. State lives in `settings_overrides["directed_flow"]`, pipeline state in
  `settings_overrides["pipeline"]`; nothing about the schema changes.
- **`api/routes/flow.py`** — four routes, registered in `routes/__init__.py`:
  `GET /projects/{id}/flow` (phases, progress, next action, chosen topic/protocol/venue,
  venue-scan provenance, ledger counts, policy), `POST …/flow/advance` (run the current phase),
  `POST …/flow/target` (choose a venue), `POST …/flow/evidence-review` (acknowledge the ledger).
  OpenAPI is now **147 operations over 135 paths**; the docs' 142/130 was already one short
  before this change, and per-tag counts were re-read from the live document rather than adjusted
  by arithmetic.
- **`frontend/src/components/DirectedFlow.tsx`** — the panel on the Overview tab: the seven-phase
  rail with per-phase step counts, the next action rendered for what it is (run, choose topic,
  approve protocol, choose venue, approve gate, review evidence, inspect failure, blocked,
  complete), and each human picker backed by an `ActionButton` with `humanOnly`. New client calls
  in `frontend/src/api/client.ts` under `flow`.
- **`tests/test_directed_flow.py`** — five tests, including one end-to-end walk that loops on
  `next_action` with an offline deterministic engine: machine gate decisions are refused
  (`403 human_actor_required`) and leave the task `WAITING_APPROVAL`, human decisions succeed,
  evidence review is human-only, `S31`/`S32` run while `A04` is pending, the package phase
  completes, `A06`/`A07`/`A08` never execute, and no submission or payment row is written.

### The guarantees the flow carries

- `/flow/advance` runs steps and opens gates only. The response states it, and `actor_kind` is
  reported; there is no code path from the flow into `decide_approval`.
- Choosing a venue and acknowledging the evidence ledger require a named human; a machine-shaped
  actor gets `403 human_actor_required` before anything is written.
- The venue scan reports `attempted`, `discovered`, `stored` and `ranked` separately, so "no
  candidates" can never be confused with "offline" or "the register refused".
- `A06` (contact editor), `A07` (submit) and `A08` (pay) are outside every phase subset.

### Verified

- **Tests.** `python -m pytest tests -q`: 631 collected, **629 passed, 2 xfailed, 0 skipped**,
  109 s, exit 0. The two xfails are the recorded defects described under 1.2.0. `ruff check
  src/legalresearch tests scripts` clean; `tsc --noEmit` clean; the production bundle was rebuilt
  and served by the same origin as the API.
- **Live UI.** On 8030, with a disposable project: the panel showed the seven phases; continue
  generated scored topic candidates from the project's own rows; the topic and protocol were
  approved by the named actor and the protocol version recorded as `v1 · approved`; the venue scan
  ran against the free registers live (`attempted: true, discovered: 20, stored: 20, ranked: 8`)
  and the eight candidates rendered with fit score, APC and ISSN; choosing one closed the
  `JOURNAL_SELECTION` record under the actor's name; research then executed `S01`–`S06` live
  (pilot search 34 records from Crossref/OpenAlex/DOAJ, originality reading
  `INSUFFICIENT_EVIDENCE`), parked at `FINAL_THESIS` and `ORIGINALITY_CONCLUSION`, and both were
  signed by the human actor. No journal was contacted and nothing was spent (INR 0.00).
- **Cleanup.** The disposable project was removed through `DELETE /api/v1/projects/{ident}` with
  its code as `confirm_code`; the existing live project was not touched.

### Limit found while verifying

The live discovery step against the government portals did not finish inside the observation
window, and while it was in flight a second write request from another client received
`database is locked` — the single-writer behaviour already documented in USER_MANUAL §8. The
abandoned call was stopped and the project deleted; the deterministic offline flow in the test
suite is the reproducible end-to-end evidence, and provider reachability remains a property of
the network, recorded per call in `api_usage`, not of the flow.


## 1.2.0 — 2026-12-12 — the workbench becomes the interface (Phase 3)

Phase 3 was a frontend, UX and workflow-integration pass: one canonical React workbench, no new
backend, no second data source. Every screen here reads `/api/v1`; nothing was mocked, and every
number quoted below was produced by loading the built app in a browser against the live server on
this machine. No credential value appears in this file — the workbench holds an optional API key in
memory for the tab and never writes it to disk, and the settings screens show whether a key is
configured rather than what it is.

### Changed

- **The dashboard** (`frontend/src/pages/Dashboard.tsx`) is now the installation-level view the brief
  asks for: project and gate counts, source and claim totals, spend against the INR 200 ceiling,
  readiness, the two charts — all read from `/projects`, `/health` and the overview endpoints — plus
  the two primary actions, *create a research project* and *explore a sample research project*. With
  no project on file the page becomes the onboarding screen instead of an empty table.
- **Five-step creation wizard** (`pages/NewProjectWizard.tsx`): brief → design → sources → AI
  configuration → review, with Back/Continue at every step. The provider table renders the registry's
  own keys (`label`, `cost_class`, `requires_key`, `key_configured`, `offline_mode`, `note`) and says
  plainly that reading the registry is not a reachability test — no row is shown as connected because
  a page loaded. Local AI and the INR 200 ceiling are the defaults, and the paid-API story states what
  is actually true: no switch on this screen enables spend. On success it navigates into the new
  workspace carrying `state.justCreated`, which is the only reason the app ever says "nothing has run
  in this project yet, here is the next thing".
- **Unified approval centre** (`pages/ApprovalCentre.tsx`): the fourteen catalogue gates and the open
  ones for any project, each with the human step it covers. Approving records a decision; the button
  cannot be made to perform the gated act, and the backend's refusal wording is printed in full.
- **Platform settings** (`pages/PlatformSettings.tsx`) is read-only by design and now honest about the
  payloads it renders: typed queries for settings, providers, schema and scheduler, the migration plan
  shown as counts plus the pending step names, and a `CURRENT`/`MIGRATION_PENDING` state pill instead
  of an object dumped into a cell.
- **Project workspace** (`pages/ProjectWorkspace.tsx` + `tabs/index.ts`): seventeen tabs over the
  sixteen `StageId` values the backend stores. The stage track uses the real enum, the sidebar groups
  those stages, and the two derived views (evidence assessment, critical review) come from ledger
  state rather than from a stage that does not exist.
- **Chrome** (`components/Layout.tsx`): a persistent nine-item status strip — backend, database, local
  AI, providers, offline, paid APIs, budget, waiting gates, API key — each loading independently and
  each stamped with the time it was read, so a machine with no Ollama still shows its projects. The
  actor name that signs human-only decisions lives here.
- **Shared primitives** (`components/ui.tsx`): colour carries verification meaning only (green is
  reserved for a state a named human confirmed); a refusal renders its `code`, `request_id` and the
  backend's own `human_steps` / `still_open` / `machine_may_not_set` lists rather than a paraphrase.
- `ActionButton`'s `humanOnly` prop now makes the control **inert** when no operator name is set
  (`frontend/src/components/Action.tsx:98`): the request would be refused with `human_actor_required` anyway, and a
  button that looks pressable but is not is worse than one that plainly waits for a name.
- **Bundle shape.** The seventeen tabs and the six pages are separate chunks, and recharts is split
  out of the entry script. First paint went from one 974 kB script to a 286 kB entry (91 kB gzip) plus
  only the code the route needs; `charts.js` loads when a page actually mounts a chart.

### Fixed

Nine defects, each one found by driving the built app in the browser rather than by reading the code:

- `ComparativeTab` read `project?.code`, which is empty until the overview resolves, so it fired
  `GET /api/v1/projects//legal/comparative` and rendered a 404 on every load. It now uses the `ident`
  from the URL.
- `PlatformSettings` printed `[object Object]` (the migration plan's `applied`/`pending` are object
  arrays, `missing_columns`/`missing_indexes` are dicts) and read provider keys that the API does not
  return (`name`, `kind`, `paid`, `reason`).
- Two clocks disagreed about one event (16:35:44 in a card, 11:05:44 in the log for the same row).
  Stored times are UTC, but SQLite's `DATETIME` drops the offset, so `formatTime` now appends `Z` to a
  bare ISO timestamp and leaves one that already carries an offset exactly as written.
- The sticky status strip and the seventeen-chip tab bar wrapped into a block taller than the viewport
  at narrow widths and **covered the content underneath** — a click landed on the header. Both are a
  single scrolling row below `md`.
- The actor popover's save button sat at x = −51 at 266 px: `w-80` became
  `w-[min(20rem,calc(100vw-1.5rem))]`.
- `ManuscriptTab` showed a red error and an empty state at once for `manuscript_not_found`, which is an
  absence, not a failure. That code now renders the empty state with the backend's own sentence quoted;
  a 500 or an unreachable backend is still an error.
- `AgentsTab` labelled a deterministic fallback with the wrong reason. It now says *the model was asked
  and did not answer* for `DETERMINISTIC_FALLBACK`, and *model answered* for `AI_INFERENCE` — the
  distinction the brief's §8 asks for, taken from the stored origin rather than inferred.
- `Dashboard.tsx` did not compile after the layout pass (a dangling `NewProject` reference), and the
  sample-project receipt vanished because seeding flips the panel branch that renders the button
  holding it; the result now renders once, below.
- **A confirmation gate no confirmation could open.** `ActionButton` disabled itself while a
  `confirm` word was un-armed (`disabled = … || (confirm && !armed)`), and arming happens *on click* —
  so every confirm-gated control in the workbench was permanently inert: delete a project, delete a
  research question, verify a claim in the evidence ledger, seed the sample. Found by driving the
  delete flow in the browser after the phase's last UI change; the term is gone and the two clicks
  (arm, then perform) work. This was a regression introduced during this phase, not a pre-existing one.
- The wizard's five steps were then walked end to end on this machine: brief → design → sources →
  AI configuration → review created `PRJ-BCEBCF`, the receipt named topic discovery as the next action
  rather than pretending the project had started, *open the workspace* landed on its overview with the
  "created a moment ago" banner, and the same browser deleted it again with the typed confirmation.
  Afterwards the project list holds one row and a read-only pass over all **33 tables that carry
  `project_id`** found no rows left behind — except `audit_logs`, which keeps exactly
  `project.created` / `api.project_created` / `project.deleted`. An audit trail that vanished with the
  thing it described would be the worse design, so that residue is the intended behaviour. The test
  project was removed; nothing else on this machine was touched.
- The tab sweep was re-run against a corrected scanner. The first version reported every tab clean, and
  it was wrong twice over: it matched `[object Object]` case-sensitively inside text the stylesheet
  renders in caps, and a re-attempt with regular expressions arrived at the page as
  `/[object Object]/` — a character class that matches almost any letter, because the backslashes were
  eaten by shell and JSON escaping on the way in. Scanning uppercased text for literal tokens with
  word boundaries now covers all seventeen tabs: no `[OBJECT OBJECT]`, `NaN`, `UNDEFINED`,
  `INVALID DATE`, `INFINITY` or raw JSON brace anywhere in the rendered text, no console errors, and no
  request above 399.
- `tests/test_local_ai.py` asserted the exact Linux/httpx wording for an unreachable runtime
  (`"no connection to"`); on Windows the same failure reads as `WinError 10061`. The assertion now
  checks the class of failure, which is what the product controls.

### Backend touch-ups, only where the audit found a lie rather than a gap

- `Settings.seed_sample_data_on_first_run` is **gone** (config, `.env`, `.env.example`, and the test
  that passed it). Nothing read the flag, so the setting promised an automatic first-run seed that no
  code performed, and `USER_MANUAL.md` §1 repeated that promise. The truth is now documented: `init`
  builds the schema and reports an empty corpus; the sample project is loaded only when a person asks
  for it, through the workbench (which requires typing the project code) or `cli seed`.
- `USER_MANUAL.md` §1–§2 are workbench-first. The seventeen tabs are listed where thirteen used to be,
  the wizard replaces *Sidebar ‣ New project*, and `ui/` is labelled the legacy Streamlit dashboard in
  the prose and in the two troubleshooting rows that still describe its grid fallback.
- `AuthorityWeight.PERSUASIVE_OBURITER` → `PERSUASIVE_OBITER`. The **value was already correct**
  (`"PERSUASIVE_OBITER"`), so this renames a misspelled Python identifier only: no data, no API
  payload and no migration is affected.
- The `/projects/{ident}` path parameter's OpenAPI description no longer names the demo project code.
- `README.md`'s recorded test line was stale (578 passed / 2 skipped). The suite is
  **624 passed, 2 xfailed, 0 skipped** in 116 s, exit code 0, with ruff clean. Zero skips because no
  test carries the `network` marker.
- `frontend/public/favicon.svg` (a section sign on the paper token) plus the `<link rel="icon">`.
  `/favicon.ico` was a 404 on every load because nothing declared an icon.
- The version is **1.2.0** in `src/legalresearch/__init__.py`, `pyproject.toml` and
  `frontend/package.json`, and README says so. `/api/v1/health` now reports 1.2.0; it had been
  answering 1.0.0 since before 1.1.0 was recorded here, which makes the running service the thing that
  was out of date rather than the changelog. **No migration**: nothing in this release adds a column, a
  table or an index, and `cli migrate --dry-run` still plans four additive no-ops.

### Deliberately not done

- **No frontend test runner.** §15 asks for automated tests of important journeys; the project has
  none, and adding vitest + testing-library is a new dependency the same section warns against. The
  journeys were instead driven by hand through the in-app browser: sixteen workspace tabs swept for
  `[object Object]`, `NaN`, `undefined`, `Invalid date` and `Infinity` in the rendered text (all clean),
  zero failed network requests across that sweep, and zero console errors. That is evidence, not a
  regression suite, and it is listed as an incomplete feature below.
- **Desktop screenshots are only half delivered.** Four pages are captured in
  `outputs/screenshots/` (`dashboard`, `workspace-overview`, `approvals`, `platform`, each
  `*-narrow.png`), and they are honest evidence of the narrow end of §16 — but the in-app browser panel
  on this machine is 266 CSS px wide and an agent cannot widen it, so they are not the desktop frames
  §17 asks for. Widening the Browser panel and re-capturing is a two-minute job for whoever is at the
  keyboard; nothing about the layout prevents it, since the same pages reflow to a single scrolling row
  below `md` and a multi-column grid above it.
- **Genuine model inference is still untested here**: Ollama is not installed, so `/system/model`
  reports `unreachable` and the eleven model-dependent steps record their fallback. Nothing in this
  release claims a model answered.
- No pipeline run, no migration applied (`migrate --dry-run` only: all four steps additive no-ops), no
  project created, and no existing row edited. The sample seed was attempted once and the backend
  refused it with 403 `refused_by_policy` because a non-sample project on this machine already carries
  the §11 title — a deliberate guard in `samples/seed.py`, not a bug, so the project was left alone
  rather than renamed to make a demo work.


## 1.1.0 — 2026-12-12 — local AI activation (Phase 2)

The model path is now configured, connected and executed rather than merely declared. Everything
below was measured by running the code; `ENV_SETUP_REPORT.md` carries the same results with the
commands to reproduce them. No credential value appears in this file or in any report written by
this phase.

### Changed

- `.env` was populated (and `.env.example` updated to match) with the local inference block —
  `LRP_LLM_BACKEND=ollama`, `LRP_OLLAMA_BASE_URL=http://127.0.0.1:11434`,
  `LRP_OLLAMA_MODEL=qwen2.5:7b-instruct`, `LRP_OLLAMA_TIMEOUT_SECONDS=600`,
  `LRP_LLM_MAX_OUTPUT_TOKENS=1400`, `LRP_LLM_TEMPERATURE=0.15`, `LRP_AUTO_RUN_LLM_TASKS=true`,
  `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=false` — and the money block, unchanged in
  substance: INR 200 per project, INR 0 paid-API default, `LRP_ALLOW_PAID_APIS=false`,
  `LRP_MAX_SINGLE_PAID_CALL_INR=0`, approval required for any paid call. Free scholarly and
  official legal providers stay enabled; Consensus, CourtListener, Zotero and the hosted model
  endpoint stay disabled with their credential fields empty. **Nothing was invented**: no key,
  token, account id or email address was created, and no existing value was overwritten.
- `LRP_AUTO_RUN_LLM_TASKS` was audited rather than assumed. It is not redundant: it governs
  *unattended* execution (pipeline steps, scheduler) and deliberately does not refuse a run that
  a named person started through the API, the CLI or the health check. Both halves are tested.

### Fixed

Six defects stood between "the settings say ollama" and "an agent actually inferred something".
Four of them were reachable only by real execution, which is why 578 passing tests did not see
them:

- `gateway._invoke` returned the 2-tuple its transport helpers produce where the caller expects
  `(text, usage, failure)` — **the first successful model reply in history crashed the call
  site**. Fixed; a reply now arrives with token counts attached.
- The prompt cache was consulted before the safety gates, so with `LRP_AUTO_RUN_LLM_TASKS=false`
  an unattended step could be handed cached model text while the log claimed no prompt was sent.
  The scheduling refusal now runs first; a cache hit is still model-derived text, and it is still
  labelled as one (`MODEL_CACHE_HIT`).
- `Agent.emit` reported a refused or timed-out model call as plain `DETERMINISTIC`, the same word
  used when no model is configured at all. Agents now remember the last call they made, so
  `model.origin` distinguishes `AI_INFERENCE`, `MODEL_CACHE_HIT`, `DETERMINISTIC_FALLBACK` and
  `DETERMINISTIC` — and a run that never asked says `NOT_CALLED` instead of implying it asked.
- `planning.topics.rank_candidates` put a Python `set` into the payload it returns
  (`existing_question_texts`), and that payload is written to a JSON column: the topic step would
  have failed at commit with every other sign of health intact. Now a sorted list, and all twelve
  agent outputs are asserted JSON-serialisable.
- `redact_endpoint_text` masked the *scheme word* in `Authorization: Bearer <token>` and left the
  token visible. The scheme is now consumed and the value behind it — including the single-quoted
  `dict`-repr shape some providers echo — is what gets masked.
- A refused connection was reported as a timeout, because `requests.ConnectTimeout` subclasses
  `Timeout`. "Nothing is listening on 127.0.0.1:11434" would have told the researcher to raise
  `LRP_OLLAMA_TIMEOUT_SECONDS`, the wrong knob entirely. Connection failures now report
  `UNREACHABLE` with the `ollama serve` hint; a genuine read timeout still reports `TIMEOUT`.
- `Settings.allow_upload_extensions` made a plain comma-separated `LRP_ALLOW_UPLOAD_EXTENSIONS`
  in `.env` a **startup crash**: pydantic-settings JSON-decodes a tuple field inside the dotenv
  source, before any validator can run. The field is now `Annotated[..., NoDecode]`, and the
  validator canonicalises each entry (case-folded, dot-prefixed, deduplicated, sorted) so
  `.pdf, .DOCX ,docx` yields `(".docx", ".pdf")`.
- `/api/v1/projects/{ident}/agents/run-all` returned 500 whenever any agent reported a status,
  because the origins tally fed a name→string mapping into a helper that expected the full output
  dict.
- `tests/test_providers_scholarly.py` still asserted a pre-Zotero registry (that every non-scholarly
  adapter is a legal portal), which the new `.env` exposed by making the suite stop reading it.

### Added

- `scripts/check_local_ai.py` — the operator-facing health check documented in `WINDOWS_SETUP.md`.
  Reads the real `.env`, then reports the settings in force, endpoint reachability, whether the
  configured model is installed (naming the exact `ollama pull` command if not), a **successful
  inference** against an inert prompt, whether a JSON-shaped request returns parsable JSON, whether
  an impossible timeout is reported as a timeout rather than an answer, which model name the
  provider answered with, that every URL the process touched is loopback, that
  `LRP_AUTO_RUN_LLM_TASKS=false` is honoured, that a real agent run through the application's own
  code produces model-derived output, and that no configured credential value appears anywhere in
  the report. It writes nothing to the research database and rolls its session back. Exit codes:
  `0` inference works, `1` configured but this machine lacks the runtime or the model, `2`
  configuration or a safety gate is wrong. The prompt is inert by design: a health check must not
  put unpublished manuscript text in front of a model.
- `ENV_SETUP_REPORT.md` — what `.env` says, which credential fields are empty, what was verified by
  execution, what could not be verified here, and the two commands left for the operator.
- `tests/test_local_ai.py` — 48 tests that run the real transport. A loopback HTTP server speaks
  Ollama's actual contract (`/api/generate`, `/api/tags`, `stream:false`, `prompt_eval_count`),
  `requests` does the talking, and the gateway's own parser reads the replies; nothing is
  monkeypatched below the transport. Covers the populated `.env` loading every mandated value,
  the money controls staying intact through a real call, the gates (unattended refusal, hosted
  refusal, manuscript-to-external refusal, offline sending nothing), timeout/unreachable/
  no-model/empty/malformed/prose-instead-of-JSON handling with the retry counted, the cache,
  invented record codes being fenced, and the health script being run as a subprocess against a
  server that answers.
- `tests/conftest.py` now neutralises the project `.env` and the shell's `LRP_*` at collection
  time (`pytest_configure`), which is earlier than any fixture: `config._env()` calls
  `load_dotenv` whenever a legacy lookup misses, and that happens during import. Before this, a
  developer's `.env` decided what unrelated tests asserted. `.env` loading is still covered — by
  `test_local_ai.py`, which asks for the file explicitly with `Settings(_env_file=...)`.
- The model log gained `prompt_chars` per call (size, never the text) and `/api/v1/projects/{ident}/settings`
  now reports `text_to_llm` with `backend`, `model`, `base_url`, `timeout_seconds`,
  `auto_run_llm_tasks` and `allow_manuscript_text_to_external_llm` — no key value, ever.

### Test report for this phase

```
python -m pytest -o addopts="" -q          578 passed, 2 skipped, 2 xfailed in 156.94s
python -m pytest -o addopts="" -q tests/test_local_ai.py
                                           48 passed in 30.76s
python -m ruff check src/legalresearch tests scripts
                                           All checks passed!
```

The two skips are the live-probe tests behind `--run-network`; the two xfails are the recorded
defects listed in `README.md`. No test reached a provider, spent INR 0.00 of the INR 200 envelope,
opened or closed an approval gate, or verified a claim.

### Not done on this machine

**Ollama is not installed here**, so `qwen2.5:7b-instruct` has not been pulled and genuine
end-to-end inference has not been demonstrated — the endpoint refuses connections and the
application reports that honestly as `UNREACHABLE` rather than substituting a different model or
pretending. What is demonstrated is that the application's own execution path reaches a model,
parses its reply, labels it as model-derived and hands it to dependent agents, proved against a
server speaking the real protocol. The operator's two remaining steps are `install Ollama` and
`ollama pull qwen2.5:7b-instruct`, then `python scripts\check_local_ai.py`.

### Measured counts, restated

The 1.0.0 entries below were written from the design at the time. Measured now, by executing the
code: **53** schema objects after `init_schema()` (38 declared tables plus FTS5 virtual tables and
their shadow tables), **21** provider adapters (8 scholarly including Zotero, 13 legal), **140**
OpenAPI operations over **128** paths across 15 tags, **12** agents, **47** steps across 16
stages (19 deterministic / 11 model-dependent / 10 external fetch / 7 approval), and **14**
gates in the vocabulary with **7** of them in the workflow.


### Corrected figures

The 1.0.0 entries below record what was believed at the time. Measured now by executing the code:
**53** tables after `init_schema()` (the API's own `/api/v1/schema` count, not 49), **21** provider
adapters (8 scholarly including Zotero + 13 legal, not 20), **140** operations over **128** paths
(not "~100" or "105"), **12** agents rather than 6, **14** gates in the vocabulary (not 12) with
**7** of them inside the workflow, step kinds **19 deterministic / 11 model-dependent / 10 external
fetch / 7 approval** (not 20/10), and **578 passed, 2 skipped, 2 xfailed** in place of
"458 passed, 2 xfailed". The sample project's code is `PRJ-SAMPLE-AGAI-DL`, which is what
`seed` writes; documents quoting `AGENTIC-AI-DIGITAL-LENDING` were wrong. The default interface is
the React workbench on **8030**, not Streamlit on 8501.


## 1.0.0 — 2026-12-11 — first complete build

The platform is implemented, tested and run. This release covers the whole brief: research
workflow, literature and legal collection, evidence ledger, manuscript assembly, originality
assessment, journal discovery, cost control, human approval gates, dashboard, HTTP API, CLI
and sample data.

### Added

**Foundation**
- `legalresearch.config.Settings` — one pydantic-settings object behind the `LRP_` environment
  prefix, with `.env` support and every path created on demand. Budget defaults are INR 200
  per project and INR 0 for paid APIs; `allow_paid_apis` is false.
- 49-table SQLAlchemy schema (`legalresearch.db`) on SQLite in WAL mode, with FTS5 mirrors and
  sync triggers for sources, claims and document chunks. `init_schema()` is additive: it
  creates what is missing and never drops or rewrites a table.
- Domain enums with explicit honesty states: verification status, provenance kind, cost class,
  authority weight, approval gate, retrieval access.

**Collection**
- 20 provider adapters, every one of them free or free-with-your-own-key: OpenAlex, Crossref,
  DOAJ, Semantic Scholar, arXiv, Internet Archive, SSRN (metadata-only), India Code, e-Gazette,
  RBI, SEBI, IBBI, MCA, MeitY, Supreme Court, High Court, EUR-Lex, Singapore Statutes Online,
  MAS, CourtListener. The registry refuses to load a paid adapter.
- HTTP gateway with an on-disk cache, per-provider minimum intervals, robots.txt respect,
  retry with backoff, a per-run request ceiling, and an audit row for every call.
- Legal-authority work: statute/provision capture, in-force status that stays `UNCONFIRMED`
  until a human confirms it, case-law analysis records, comparative-jurisdiction records.
- File ingestion for PDF, DOCX, TXT, CSV, RIS and BibTeX. PDF pages are real and addressable;
  DOCX deliberately produces no page numbers because the format has no reliable page model;
  scanned PDFs are flagged for OCR by the researcher rather than guessed at. Zip-bomb and
  extension checks happen before anything is written.

**Research engine**
- A 47-step workflow across 16 stages with a checkpointing orchestrator, per-step retries with
  recorded error history, resumable runs, and 7 human approval steps (over a vocabulary of 12
  gates) that park instead of proceeding.
- Agents (research director, literature, legal, analysis, peer review, editorial, journal
  scout) that run against a local model, an OpenAI-compatible endpoint, or not at all. With
  `LRP_LLM_BACKEND=none` — the default — every analytical step records that it was skipped
  rather than writing plausible-sounding analysis.
- Deduplication by DOI, title and bibliographic fingerprints, with near-duplicates flagged for
  human review instead of being auto-merged.
- Evidence ledger mapping each claim to its sources with pinpoints; quote verification against
  the captured text; `VerificationDenied` when a non-human actor tries to mark a claim or
  source verified.
- Citation integrity checks that report unresolved markers and never generate a footnote the
  corpus cannot support.
- Originality assessment that returns a bounded, calibrated finding with its coverage gaps, and
  states that no certificate is issued.

**Interfaces**
- Streamlit dashboard: the ten required metrics and a project workspace with the 13 specified
  tabs in order, plus document management for the six upload formats.
- FastAPI backend (`/api/v1`, ~100 endpoints) with request auditing, redacted error payloads,
  optional API-key gating, CORS off by default, and structured refusals.
- `legalresearch` CLI: `init`, `projects`, `seed`, `status`, `run`, `resume`, `pipeline`, `ledger`,
  `approvals`, `export`, `costs`, `workflow`, `serve`.
- `install_and_launch.ps1`: one PowerShell command that creates the virtual environment,
  installs dependencies, copies `.env`, builds the schema and opens the dashboard.

**Sample data**
- `legalresearch.samples` seeds the brief's §11 project (agentic AI in Indian digital lending) with
  21 library sources, 6 research questions, 13 legal authorities, 3 AI-extraction claims, a
  10-section manuscript skeleton, one illustrative journal candidate, 4 zero-value ledger rows,
  7 pending gates and the 47-step task graph. Every row is flagged `is_sample_data`, says
  "SAMPLE" in its own text, and re-seeding is a no-op.

### Fixed during verification

These are real defects that the test suite and the live runs found and that were corrected,
each one with the symptom a user would have seen:

- `CostController` rejected its own `receipt=` keyword (`TypeError: 'receipt' is an invalid
  keyword argument for CostEntry`), so **every** spend and manual-cost booking crashed. The
  ledger now maps it to the `receipt_or_reference` column.
- `legalresearch.manuscript.mdparse` called `clean_ws` without importing it, so word counting raised
  `NameError` and manuscript assembly silently fell back. Assembly now runs through the
  platform's own assembler.
- The orchestrator flushed but never committed, so a completed CLI run left **nothing** in the
  database — a workflow whose checkpoints vanish with the process is not a workflow. Step
  outcomes, failures, parked gates and checkpoints are now committed at step boundaries.
- Legal discovery read `IngestResult.source_ids`, which does not exist (the field is
  `paper_ids`), so S13 failed permanently on the first live run.
- The pilot-search and discovery steps sliced an integer error count as if it were a list
  (`TypeError: 'int' object is not subscriptable`) and lost the reason for each provider
  failure; both now report the count plus per-provider detail.
- `run_discovery`'s "no providers enabled" return lacked the keys its callers read, so a
  disabled-provider run raised instead of reporting the situation.
- Document upload stored a `WindowsPath` inside a JSON column, so **every** upload failed with
  `Object of type WindowsPath is not JSON serializable`.
- The chunker accepted an outline of bare strings as well as dicts (S28 `AttributeError`), and
  the run-report step read a budget key that had been renamed (`KeyError: 'calls'`).
- `search_in_documents` fell back to matching **any** query word, so a search for text that was
  absent returned confident-looking hits. The fallback now requires every word, matching the
  FTS path's AND semantics.
- `high_court` was referenced by the workflow but no adapter existed; a live-probed Delhi High
  Court adapter with an editable portal table now fills the gap, and the courts that could not
  be reached from this network report METADATA_ONLY with the human path.
- Test fixtures corrected: an unbalanced brace in `tests/test_journals.py`, a zip-bomb fixture
  that was below the guard's own threshold, a case-sensitive citation assertion, swapped
  arguments in the corrupt-payload test, and an assertion that looked for wording the product
  never used.
- Crossref contributed **zero** records on every live query: the adapter asked for `select`
  fields the `/works` route does not serve (`reference-count`, `language`), and Crossref answers
  HTTP 400 for the whole request when one is invalid. Found by probing the API rather than
  guessing; verified returning 200 and rows afterwards.
- DOAJ likewise failed every query with HTTP 400 ("Query contains disallowed Lucene features")
  because research questions carry `?`, `:` and stopwords that Lucene reads as operators.
  `safe_clause()` now strips operators, drops question words and caps the clause at 8 terms,
  while exact quoted phrases pass through untouched.
- The pipeline snapshot stored in `project.settings_overrides` had no `status`, so `cli status`
  reported 0 completed while the database held 6 finished steps. Each terminal step now mirrors
  its real outcome (status, headline, error, attempts) into the snapshot, and
  `workflow.recorded_states()` joins the task rows with that mirror for readers.
- Request audit rows were lost under SQLite write contention: middleware wrote while the route's
  own session still held the transaction, so the insert got "database is locked" and the row
  disappeared. The write now retries over a few hundred milliseconds and logs if it still fails.
- `requests` puts the failing URL — API key included — into its exception text, which this
  platform stores on `ApiUsage.error` and echoes in an API error body. `mask_text()` scrubs
  credential-shaped query values out of free text, and provider outcome details go through it.
- An unmatched path answered FastAPI's bare `{"detail": "Not Found"}` instead of the platform's
  one error envelope, because only `fastapi.HTTPException` was handled and routing raises the
  Starlette type. Both 404 and 405 now return `{error: {code, message, kind, request_id}}`.
- `decide_approval()` treated any all-digit actor name as a `users.id` and wrote it to a real
  foreign key, so a researcher identified by a staff number aborted with `IntegrityError` *after*
  the in-session record had been flipped to APPROVED. The link is now made only when the user row
  exists, and the signing name is stored on the approval payload (`decided_by_name`) so a decision
  is attributable even when the decider is not a `users` record.
- Two subsystems can open the same gate (the pipeline against the step, a domain service against
  its own record). Deciding one left the other PENDING, so the researcher was asked the same
  question twice and the report could disagree with the workflow. One decision now resolves the
  siblings, each with its own audit row naming the approval that carried it.
- e-Gazette is unreachable from this machine because the portal presents a leaf certificate with
  no intermediate chain (`unable to get local issuer certificate`; browsers chase it
  automatically, Python does not). Verification is **not** disabled. The failure now reads as a
  TLS chain problem with the operator workaround — download from the portal, upload the file —
  instead of a generic "the source did not answer".
- The `User` model docstring claimed `password_hash` held a PBKDF2 digest. No code hashes or
  verifies a password — there is no login in this platform — so the docstring now says what the
  column actually is, and SECURITY.md states the same.

### Fixed during the second verification pass

The first pass exercised the services. This pass drove the HTTP surface, the dashboard and a live
pipeline end to end, which found a different family of defects — code paths that had never been
called, and crash handlers that crashed:

- **Every mutating API call answered 500.** The audit middleware rebuilt the response body with an
  async comprehension inside `bytes.join`, raising `TypeError: can only join an iterable` after the
  route had already committed. Reading the body now accumulates chunks in a loop. This was a
  fixture-level failure: 28 tests fell over identically, which is what pointed at the middleware
  rather than at any route.
- The dashboard's cost preview unpacked three columns into two names
  (`ValueError: too many values to unpack`), and `common.guard` turned that into an error box
  replacing the whole page. Two calls to the non-existent `st.session.rollback()` in the same
  function would have raised next.
- Upload rejection was unreachable: `deps.refuse(415, "upload_rejected", …, code=…)` collided with
  `refuse`'s own `code` parameter, so a disallowed file produced `TypeError: got multiple values
  for argument 'code'` instead of the documented 415. The validator's code is now
  `rejection_code`, and its `ValidatedFile` is serialised through `as_dict()`.
- The upload and document-list responses read `document.char_count`, which is not a column; the
  `documents` table counts **words**. Both routes raised `AttributeError` on every success, and the
  field is now `word_count`.
- `IngestResult` never carried the source rows it wrote, so case discovery (S16) crashed on
  `result.source_ids`. The field exists now and is filled on both the new-record and the
  duplicate path — which also fixes the quieter bug behind it: a judgment that arrived as a
  duplicate of an existing row skipped the "no source URL" labelling entirely.
- The same step then read `LegalAuthority.case_id`, which does not exist (the link is
  `Case.authority_id`). The handler now selects authorities with no case row through a real query.
- Legal discovery serialised `FetchOutcome` dataclasses as if they were dicts
  (`'FetchOutcome' object has no attribute 'items'`), which is how S13 came to fail permanently on
  the first live run.
- Bundle export crashed on `TypeError: unhashable type: 'list'` while collecting citation codes, so
  no manuscript format could be exported.
- `GET /journals?project=` unpacked a two-column row into one name, so the journal list was
  unreadable.
- `detach_evidence` demanded a JSON body for a DELETE: an unlink with no actor answered 422 (a
  schema complaint) instead of the 403 that states the rule. The body is optional now, and the
  missing name is refused by the actor check that exists for the purpose.
- A gate signed by a machine returned the generic `refused_by_policy` envelope. The route names the
  control now (`human_actor_required`), as the other decision routes already did.
- **An automated caller could sign a human decision.** `agent-7`, `api-client` and `s07-discovery`
  were classified as people because the machine-name pattern only matched whole words. The pattern
  now matches separator-delimited suffixes, several routes derive the signature from the
  `X-Actor` header as well as the body, and `X-Actor-Kind` can downgrade a caller but never
  promote one.
- The CLI could not approve a gate: `approvals approve` signed `actor_kind="human"`, which the
  service compares against `USER`, so the researcher's own command raised `PermissionError`.
- `gates_in_workflow()` listed `blocks: []` for four of the seven approval steps without saying
  what that meant. Each gate now carries a `blocks_note`: the steps it stalls, or the plain
  statement that an unapproved decision stalls nothing and the act it covers is simply never
  performed by the platform.
- A step that used up its attempt budget was unretryable: every later run skipped it forever.
  Planning a run under a **new name** now resets exhausted steps to PENDING and records which ones
  in the run notes and the audit row; continuing the same run never refills the budget, so a retry
  stays a deliberate, named act.
- An adapter asking for JSON and receiving a web page reported `invalid JSON`. `get_json` says what
  actually arrived and what the researcher can do with it (open the portal, upload the document),
  which is the honest outcome for India Code and for portals that render results client-side.
- The dashboard leaked a database connection per script run. `common.release_session()` was
  written for exactly this and was never called: after a dozen views the pool answered
  `QueuePool limit of size 5 overflow 10 reached`, and the workspace's project selector went
  silently empty — a page that looks under-populated but is really starved. Each run now releases
  its connection in a `finally`.


### Fixed during the third verification pass

Driving the 47-step workflow to its human-gate boundary and reading the audit trail afterwards:

- **`api_usage.records_returned` was zero on all 814 audited calls.** The gateway counts bytes and
  the adapter counts records, so nobody ever handed the number back — an operator auditing a run
  through the Costs view or `/api/v1/.../costs` saw a column reading "every call returned nothing"
  while 432 sources sat in the database. `HttpGateway.note_records()` now stamps the row the call
  wrote, from the four places that parse a response (literature discovery, statute discovery, case
  discovery, DOI/title lookup). A row for a failed call is deliberately unreachable: stamping a
  4xx/5xx row would invent a count for a call that returned nothing.
- A test for that stamp then failed for the right reason and exposed the second half of the same
  bug: `_record` left the pointer on **every** row including errors, so a later legitimate count
  landed on an older failed call's row. The pointer is now set only for `OK` and `CACHE_HIT` rows
  and cleared by `_record_error`.
- `tests/test_ui.py` asserted the standing disclaimer ("it is not a finished manuscript") inside
  markdown/error/info and failed. The dashboard **does** show it, in the banner's caption; the
  assertion was not reading captions. The check now scans captions too — a test that cannot see a
  control is worse than no test, because it reports a missing safeguard as a defect.

### Live acceptance run (2026-12-11, `acceptance-run-8`)

`legalresearch run AGENTIC-AI-DIGITAL-LENDING --max-steps 30 --actor "mohit (researcher)"` on the real
network, with `LRP_LLM_BACKEND=none` and paid APIs disabled:

- **39 of 47 steps finished, 0 failed.** The remaining 8 are 4 approval gates parked at
  `WAITING_APPROVAL` (final thesis, originality conclusion, final manuscript, journal selection)
  and 4 steps downstream of them (`S36-package`, editor contact, submission, payment) which stay
  `PENDING` because the platform will not run them without a named human.
- One step is `SKIPPED` with its reason recorded: `S29-citation-integrity` — *"no manuscript version
  exists to check"*. `S28-draft` had completed honestly: with no evidence ledger entries it wrote
  zero sections and zero words and said why ("drafting would require fabricating citations").
  Checking citations that do not exist is not a step this platform invents a passing grade for.
- Corpus built by real collection: 432 sources (Crossref 196, OpenAlex 166, RBI 11, SEBI 19, IBBI
  20, Semantic Scholar 19), 51 legal authorities, 2 case records, 40 journal candidates, 162
  citation rows, 6 research questions, 1 originality report.
- **Every one of the 432 sources is `NOT_VERIFIED`.** That is the design working: verification is a
  human act with a name attached, and no collector marks its own output trustworthy.
- 814 gateway calls audited, 0 cost entries, **INR 0.00 spent** against the INR 200 envelope; paid
  APIs disabled throughout.
- Per-provider reachability from this machine, including the two portals that could not be reached
  and what a researcher does instead, is recorded in `API_INTEGRATION.md` §2b.




### Fixed during the fourth verification pass

The relationship suite (`tests/test_relationships.py`, brief §17 area "database relationships")
was rewritten to read the database rather than the session cache, and that is what surfaced the
two model defects below. Before the pass it reported 15 failures and 8 teardown errors; my earlier
"full suite green" line in this file and in README was read off a truncated log and was wrong —
the corrected tally is at the end of this section.

- **Deleting a source that any claim cited raised `IntegrityError` instead of removing the ledger
  links.** `claim_evidence.source_id` is NOT NULL with `ON DELETE CASCADE`, but
  `ResearchSource.evidences` declared no cascade, so the ORM — not the database — handled the
  delete and issued `UPDATE claim_evidence SET source_id=NULL`, which the column refuses. The
  relationship now declares `cascade="all, delete-orphan"` so the ORM does what the schema already
  promised. No route deletes a source today, so this was latent: it would have fired the first time
  a researcher pruned the library.
- **Deleting a researcher account deleted their research.** `User.projects` was `delete-orphan`,
  which overrode the `ON DELETE SET NULL` on `owner_id` whenever the collection had been loaded —
  the ORM's intent and the schema's intent disagreed, and the more destructive one won: sources,
  claims, the evidence ledger and the manuscript went with the account. The relationship now has no
  delete cascade and `passive_deletes=True`, so the database nulls `owner_id` and every project
  outlives the name that ran it. `test_deleting_the_owner_deletes_the_projects_they_cascade`
  asserted the old behaviour and has been replaced with
  `test_deleting_the_owner_leaves_the_research_behind`.
- Removing a project from an owner's list is now a real un-owning act. Under `delete-orphan` it
  destroyed the project, and writing `project.owner = None` while the collection was loaded looked
  like it worked and was not — the flush re-synced the column from the collection.
- `tests/conftest.py` did not exist although `pyproject.toml` pointed at one for the `network`
  marker. Network tests are now opt-in (`--run-network` or `LRP_RUN_NETWORK=1`) instead of
  unconditionally collected; no test carries the marker today, because every adapter test replays a
  captured payload through a fake gateway, so the default run cannot reach the network or spend
  against the envelope.
- Test-side repairs in the same file, none of which changed the product: children built before
  their parents were flushed (so a foreign key read `None`), cascade assertions reading objects the
  session still held instead of the row SQLite had just nulled, a `ResearchQuestion` that was never
  added to the session (the count below it tested nothing), a duplicate-authority probe aimed at a
  source that had no authority yet, a cost-row count that assumed four ledger rows where the graph
  builds one, and eight negative tests that left the session in a failed transaction so the fixture
  teardown raised `PendingRollbackError` on top of the real assertion.

- Every other relationship in the schema was then checked the same way instead of one delete at a
  time: for each NOT NULL foreign key, does the parent declare a relationship to the child, and if
  so does it cascade or defer to the database? 35 required links exist — 17 go through a
  relationship that cascades correctly, 18 are left to the DDL because the parent declares no
  relationship, and **none** is left in the state that broke source deletion. That check is now a
  test (`test_no_declared_relationship_nulls_a_required_foreign_key`), because the defect class is
  invisible until someone deletes a row.

### Fixed during the fifth pass (lint and dropped-value audit)

Ruff with its default rules found no configuration in the project to answer to, so the findings
were judged one by one. Most were clutter; three were not:

- **The peer-review agent could fail with `NameError` on its first real verdict.**
  `PeerReview._recommendation` tested `if integrity or minor:` when `minor` was not in scope. The
  early returns hid it (an unverified ledger returns before that line, which is why the acceptance
  run never reached it), but a project with verified claims, no blocking objections and no major
  items would have raised instead of returning a recommendation. The function now takes what it
  uses, and `tests/test_review_agent.py` pins the floor: no verified claim → `major_revisions`,
  blocking objection → `major_revisions`, otherwise `minor_revisions` — never `accept`.
- **A computed verdict was thrown away by a dead `if False`** in `POST /journals/{id}/legitimacy`
  (`verdict = deps.coerce_or_400(...) if False else None`). It never affected the response — the
  next line reads `body.verdict` — but dead branches that look like validation are worse than none.
- **The Task tab counted BLOCKED steps and never showed them.** The count is now its own metric;
  a run halted by a blocked step used to leave no visible trace in the run controls.
- Smaller dropped values with no behavioural claim: `suggest_retrieval_targets` built an entire
  citation network and discarded it before tallying from the raw edges; `_resumable`, the budget
  route, journal discovery's affordability scorer and the manual-cost form each computed a value
  nobody read. Removed, along with 58 unused imports and 3 placeholder-free f-strings.
- `src/pipeline.py` and `config/research.yaml`, `config/budget.yaml`, `config/official_sources.yaml`
  were **still on disk** although 0.2 below records them as removed. They are the superseded
  pre-build script (its own `requests.Session`, a `0.2-budget` user agent, an entry point nothing
  imports) and its orphaned inputs; `config/official_high_courts.yaml`, which the High Court
  adapter really reads, stays. `src/pipeline.py` was also the last E701 offender.
- Ambiguous single-letter names (`l`) in the Crossref, OpenAlex and SSRN parsers are now `link` /
  `links`; a loop variable in source merging no longer shadows `dataclasses.field`; forward
  references in the model split modules are declared in `TYPE_CHECKING` blocks so the annotations
  resolve without a runtime import cycle.

**Suite state after this pass (2026-12-12):** `python -m pytest tests` — **458 passed, 2 xfailed,
0 failed, 0 errors**, exit code 0; `python -m ruff check src tests` passes. The two `xfail`s are the recorded defects in README (§ what the
platform will not pretend): an estimate that is never reconciled against the spend replacing it, and
`normalise_doi` returning its argument for a non-DOI.



## 0.2 — 2026-12-11 — pre-build planning artefacts (superseded)

Initial documents describing the intended design: `BUDGET_PLAN.md`, `PIPELINE_DESIGN.md`,
`run_budget_mode.ps1`, a first `README.md` and a bare `requirements.txt`. These described a
project that did not exist yet, referenced a `src/pipeline.py` entry point that was never
built, and used environment names the application does not read. They have been removed in
favour of the documentation set in 1.0.0, which describes the code that is actually here.


## Notes for anyone reading this file later

- No version of this platform has ever submitted a paper, contacted an editor, paid a fee, or
  issued an originality certificate, and none of them can: the code paths refuse the act and
  the tests assert the refusal.
- Recorded operating cost of building and testing this release: INR 0.00.
