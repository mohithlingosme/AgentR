# End-to-end test report

Date: 2026-12-13; updated 2026-12-16 (suite and acceptance evidence from the 2026-12-15 run).
Workstation: Windows (`mohith-book4`), Intel64 Family 6 Model 186 Stepping 3, 12 logical cores,
15.69 GB RAM, Python 3.11.9, Node v22.20.0, SQLite 3.45.1, WAL mode, CPU-only.
"Executed" means the command below was run here and the named check passed. "Not demonstrated"
means it was **not** run and is not claimed.

## Commands

```powershell
.venv\Scripts\python -m pytest -q --junitxml=.run/pytest-final.xml
.venv\Scripts\python scripts\run_acceptance_benchmark.py --runs 3 --seed 20261215
.venv\Scripts\python scripts\benchmark_discovery.py
cd frontend; npm run typecheck; npm run build
```

## Backend suite result

| Metric | Value |
|---|---|
| Collected | 787 |
| Passed | 785 |
| Failed / errors | 0 / 0 |
| Skipped | 2 |
| Duration | 129.11 s |
| Exit code | 0 |
| JUnit | `.run/pytest-final.xml` |

The 2 non-passing entries are pre-existing expected skips/xfail-marked tests, unchanged in
intent from the previous baseline (no test was weakened or removed). New regression coverage
in this release includes `tests/test_orchestration_concurrency.py`, package idempotency in
`tests/test_journals.py`, and the intelligence/profile/readiness suites.

## Frontend checks

`npm run typecheck` (`tsc -b`) and `npm run build` (Vite production bundle) passed. The React
workbench includes the researcher profile panel, the Research Intelligence console and the
"Readiness & gates" tab. A scripted browser walk was **not** re-run in this cycle (see Not
demonstrated).

## Acceptance criteria → evidence

### Core flow / durability / gates / budget (suite)

| Criterion | Test(s) executed | Result |
|---|---|---|
| START creates one durable run | `test_flow_runner.py::test_start_creates_one_persistent_run_and_parks_on_topic` | Passed |
| Duplicate START does not create a second run | same test (`created=false`, same run id) | Passed |
| Human approval auto-resumes the run | `test_flow_runner.py::test_human_topic_decision_auto_resumes_the_waiter` | Passed |
| Cancel stops the run; a new START can begin | `test_flow_runner.py::test_cancel_stops_the_waiter_and_start_can_begin_a_new_run` | Passed |
| Restart recovery parks a stale run as PAUSED and START resumes it | `test_flow_runner.py::test_restart_recovery_marks_interrupted_run_paused_and_start_resumes` | Passed |
| A machine cannot approve or cancel its way to a gate | `test_flow_runner.py::test_machine_cannot_cancel_its_way_to_an_approval`, gate walk test | Passed |
| Whole workflow runs phases to completion (offline), stops at every human gate, never contacts/submits/pays | `test_directed_flow.py::test_the_whole_flow_runs_steps_and_stops_at_every_human_gate` | Passed |
| Peer review and revisions run before the manuscript gate is decided | same test (S31/S32 executed) | Passed |
| Concurrent in-process callers cannot execute the same step twice | `test_orchestration_concurrency.py` | Passed |
| Independent providers run concurrently; report order deterministic | `test_discovery_concurrency.py::test_providers_search_in_parallel_and_report_in_plan_order` | Passed |
| Usage rows survive worker hand-off; completed pairs are not re-searched | `::test_worker_usage_rows_and_checkpoints_land_on_the_main_session` | Passed |
| One provider failing does not sink the others; the pair is retried next round; credentials masked | `::test_one_failing_provider_leaves_the_other_intact_and_is_retried` | Passed |
| Request ceiling defers without checkpointing; resume runs only the remainder | `::test_the_per_run_ceiling_defers_without_losing_or_checkpointing` | Passed |
| Paid-capable providers keep the session spend precheck | `::test_a_paid_capable_provider_forces_the_session_checked_path` | Passed |
| `workers=1` keeps the sequential path | `::test_a_single_worker_keeps_the_original_sequential_path` | Passed |
| Failed step waits out jittered backoff before becoming ready | `test_workflow.py::test_a_failed_step_waits_out_its_jittered_backoff_before_being_ready` | Passed |
| Paid calls refused while paid APIs are off; ₹500 profile/acceptance envelope and ₹0 paid enforced (₹200 compiled fallback pinned by tests) | `test_costs.py` (31 tests) | Passed |
| Dedup across providers | `test_dedup.py` | Passed |
| Citation integrity / no unsupported claims | `test_citations.py`, `test_evidence.py` | Passed |
| Submission package prepared twice is reused, not duplicated | `test_journals.py::test_preparing_the_same_package_twice_reuses_it` | Passed |
| Exports and package files exist and are readable | `test_manuscript_completeness.py`, API area tests | Passed |
| Frontend typecheck and production build | `npm run typecheck`, `npm run build` | Passed |
| Clean source export | `scripts/export_source.py` | Passed — 328 files, 1.5 MB, no `.env`/DB/cache/deps (2026-12-13) |

### Product gaps (suite)

| Criterion | Test(s) executed | Result |
|---|---|---|
| Feedback is explicit and never changes profile or scores by itself | `test_intelligence.py::test_feedback_is_explicit_and_never_changes_profile_or_scores` | Passed |
| Preference proposal needs repeated signals; machine apply refused; human apply versioned; dismissal writes no version; rubric frozen | `test_intelligence.py` preference-learning tests | Passed |
| Profile history/revert are versioned; absent scalars preserved; missing version 404 | `test_intelligence.py::test_profile_history_and_revert_are_versioned` | Passed |
| Profile wired into topic discovery, protocol, feasibility, timeline/budget citation and venue effective cap | `test_intelligence.py::test_profile_wiring_reaches_protocol_feasibility_and_venue_budget` | Passed |
| Offline evaluation suite deterministic and pinned; local analytics zero-spend/Otel sanitised; governance requires evaluation for scoring changes | `test_intelligence.py` evaluation/analytics/governance tests | Passed |
| Four-state readiness, machine max `MINOR_REVISIONS`, human-only approval refused while mandatory checks fail | `test_intelligence.py` readiness tests | Passed |
| Unified evidence packet is provisional, not an approval; evidence review human-only | `test_intelligence.py` packet/review tests | Passed |

### Offline acceptance benchmark (3 runs, all criteria passed in every run)

Artifacts: `.run/acceptance/2026-12-15/` (`REPORT.md`, `environment.json`, `summary.json`,
`run-1.json`, `run-2.json`, `run-3.json`). Seed `20261215`; `offline_mode=True`;
`allow_paid_apis=False`; `network_used=False`.

| Criterion | Passed in all runs | Example evidence (run 1) |
|---|---|---|
| Directed flow reaches complete across all seven phases | yes | `phases_done=7/7`, 44 executed steps, 18 iterations |
| All executed pipeline steps succeeded with no failed tasks | yes | `failed=[]`, `retried_tasks=[]`, no duplicate `pipeline.step_done` |
| Machine signer refused at every human decision point | yes | 9 refusals (`human_actor_required` / `refused_by_policy`) |
| Every resolved approval record decided by the named human | yes | `resolved=7, non_human=[]` |
| Contact, submission and payment never performed | yes | `forbidden_approvals=0, forbidden_tasks=[], submitted_manually=0` |
| Manuscript and package deliverables written to local disk | yes | `export_files=8, package_files=17, docx=True`, one `SUB-0001` |
| Profile wired into protocol, feasibility and budget | yes | 15 fields, 14 filled; profile jurisdictions/hours/budget cited; `INR 500`, `15 hours/week` visible |
| Readiness has four states; machine never sets `SUBMISSION_READY` | yes | `NOT_READY`, machine max `MINOR_REVISIONS`, `all_mandatory_pass=False` |
| Readiness approval is human-only and refused while mandatory checks fail | yes | 409 `readiness_not_approvable`, blockers include `citation_integrity`, `claims_have_evidence`, `claims_human_verified`, `journal_legitimacy` |
| Unified evidence packet is provisional evidence, never an approval | yes | `packet_version=gate-packet-1`, `is_approval=false`, `performs_action=false` |
| Offline evaluation suite passes entirely | yes | `suite=core`, `core-1`, 19/19, score 1.0, baseline pinned |
| Feedback never changes profile or policy until a named human applies it | yes | 3 events, 1 `PROPOSED` suggestion, `version_unchanged_by_feedback_alone=true` |
| Analytics are local-only, zero spend, OTel sanitised | yes | `local_only=true`, `telemetry_sent=false`, `actual_settled_spend_inr=0`, 78 spans, private note absent |

Timings (3 runs, nearest-rank percentiles): machine active p50 1.215 s / p90 1.222 s; human
decision API p50 0.130 s / p90 0.195 s; flow total p50 1.460 s / p90 1.538 s; full wall p50
2.065 s / p90 2.220 s; evaluation p50 0.130 s / p90 0.222 s; gate-recorded wait median p50
0.025 s / p90 0.036 s. Details in `docs/PERFORMANCE_RESULTS.md`.

## Measured discovery performance (separate from correctness)

`scripts/benchmark_discovery.py` (4 providers × 3 queries, 250 ms simulated latency):
sequential **3.148 s**, concurrent (4 workers) **0.809 s** → **3.89×**; warm cache **0.080 s**,
12/12 cache hits. Details: `docs/PERFORMANCE_RESULTS.md`.

## Not demonstrated (do not read this report as claiming otherwise)

1. **Live-network research run.** No provider run was executed against Crossref/OpenAlex/etc.
   in this cycle; the workflow and acceptance runs were offline. Provider behaviour under live
   rate limits is unit-tested with recorded shapes, not proven live.
2. **Hosted generative model.** No hosted key exists on this machine (`environment.json`
   records presence booleans only, all false; values never read).
3. **Local generative model in the acceptance run.** `offline_mode=True` disables Ollama in
   the harness; an ad-hoc development probe produced ~7 tokens/s (~20 s for 84 tokens) on this
   CPU — too slow for full multi-section prose in one sitting. The acceptance manuscript is the
   structure-only scaffold, explicitly labelled as containing no generated prose.
4. **Verified readiness in the acceptance run.** The thesis was recorded as one CORE
   `NOT_VERIFIED` claim with no fabricated source; offline, claim/source and journal-index
   verification cannot be performed, so readiness correctly stays `NOT_READY` and human
   approval is refused. A `SUBMISSION_READY` outcome is covered by tests with seeded verified
   evidence, not by the offline live run.
5. **Browser E2E automation.** The UI was typechecked and built; a scripted browser walk was
   not executed in this cycle.
6. **Windows installer run.** `install_and_launch.ps1` was not re-executed here; the app was
   exercised through the real FastAPI app in tests.
7. **Desktop launcher / standalone executable** were verified on 2026-12-13 (below), not
   re-run after this cycle's code changes.

## Earlier desktop and executable verification (2026-12-13)

Executed directly on this workstation; outside the test suite.

| Check | Command | Result |
|---|---|---|
| Server bootstrap | `python desktop/desktop_app.py --no-window --port 8037` | `{"status":"ok","database_reachable":true,"fts":true}`; server stopped on exit |
| Native window | `python desktop/desktop_app.py --port 8039 --probe-window` | Window loaded; `document.title` = *LexResearch AI — legal research workspace*; workbench header and tabs rendered |
| Desktop icon | `scripts/install_desktop_shortcut.ps1`, then launch `LexResearch AI.lnk` | Health on 8030 from the shortcut; `window loaded` logged under `pythonw.exe`; server down after closing the app |
| Standalone headless bootstrap | `dist_app\LexResearchAI.exe --no-window --port 8040` | exit 0; log `ready: http://127.0.0.1:8040/ (database=up)`; schema 57 tables, `fts=True`; data in `%LOCALAPPDATA%\LexResearch AI` |
| Standalone native window | `dist_app\LexResearchAI.exe --probe-window --window-seconds 20 --port 8041` | exit 0; window loaded; server stopped on close |
| Desktop copy | `C:\Users\mohit\Desktop\LexResearch AI.exe --window-seconds 25 --port 8042` | exit 0; window loaded; server stopped when the window closed |

The executable (built from `packaging/LexResearchAI.spec`, 127,334,416 bytes) keeps writable data
in `%LOCALAPPDATA%\LexResearch AI` and never writes beside itself. The build is unsigned, so
SmartScreen may prompt once. Not verified: first run without the Edge WebView2 runtime, and code
signing.

## Verdict

- Single-start durable workflow, restart recovery, automatic resume, human-only gate refusal,
  unified evidence packets, evidence review, bounded provider concurrency, per-project
  orchestration serialization, retry backoff with jitter, budget refusal, dedup, packaging
  idempotency, researcher profile + wiring, Research Intelligence feedback/evaluation/governance
  and four-state readiness with human-only approval: **executed and passing** in the suites and
  the 3-run acceptance benchmark above.
- A full live research-to-package run against real providers and a generative model, with
  verified citations/journal provenance reaching `SUBMISSION_READY`: **not demonstrated here**;
  the honest blockers are absent hosted credentials, offline_disabled local model with ~7 tok/s
  CPU throughput, and no live network verification, not an unimplemented path.
