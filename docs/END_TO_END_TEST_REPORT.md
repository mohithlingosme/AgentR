# End-to-end test report

Date: 2026-12-13. Workstation: Windows, Python 3.11, CPU-only, SQLite WAL.
"Executed" means the command below was run here and the named test passed. "Not demonstrated"
means it was **not** run and is not claimed.

## Commands

```powershell
.venv\Scripts\python -m pytest -q --junitxml=.run/pytest-final.xml
.venv\Scripts\python -m pytest tests\test_discovery_concurrency.py -q
.venv\Scripts\python scripts\benchmark_discovery.py
cd frontend; npm run typecheck; npm run build
```

## Suite result

| Metric | Value |
|---|---|
| Collected | 679 |
| Passed | 677 |
| Failed / errors | 0 / 0 |
| xfailed (expected) | 2 |
| Duration | 135.65 s |
| Exit code | 0 |
| JUnit | `.run/pytest-final.xml` |

Artifact: `.run/pytest-final.xml`. The 2 expected failures are `xfail`-marked and unchanged
from the previous baseline.

## Acceptance criteria → evidence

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
| Independent providers run concurrently; report order deterministic | `test_discovery_concurrency.py::test_providers_search_in_parallel_and_report_in_plan_order` | Passed |
| Usage rows survive worker hand-off; completed pairs are not re-searched | `::test_worker_usage_rows_and_checkpoints_land_on_the_main_session` | Passed |
| One provider failing does not sink the others; the pair is retried next round; credentials masked | `::test_one_failing_provider_leaves_the_other_intact_and_is_retried` | Passed |
| Request ceiling defers without checkpointing; resume runs only the remainder | `::test_the_per_run_ceiling_defers_without_losing_or_checkpointing` | Passed |
| Paid-capable providers keep the session spend precheck | `::test_a_paid_capable_provider_forces_the_session_checked_path` | Passed |
| `workers=1` keeps the sequential path | `::test_a_single_worker_keeps_the_original_sequential_path` | Passed |
| Failed step waits out jittered backoff before becoming ready | `test_workflow.py::test_a_failed_step_waits_out_its_jittered_backoff_before_being_ready` | Passed |
| Paid calls refused while paid APIs are off; ₹200 ceiling enforced | `test_costs.py` (31 tests) | Passed |
| Dedup across providers | `test_dedup.py` | Passed |
| Citation integrity / no unsupported claims | `test_citations.py`, `test_evidence.py` | Passed |
| Exports and package files exist and are readable | manuscript/export suites (`test_manuscript_completeness.py`, API area tests) | Passed |
| Frontend typecheck and production build | `npm run typecheck`, `npm run build` | Passed |
| Clean source export | `scripts/export_source.py` | Passed — 328 files, 1.5 MB, no `.env`/DB/cache/deps |

## Measured performance (separate from correctness)

`scripts/benchmark_discovery.py` (4 providers × 3 queries, 250 ms simulated latency):

- sequential **3.148 s**, concurrent (4 workers) **0.809 s** → **3.89×**;
- warm cache **0.080 s**, 12/12 cache hits.

Details: `docs/PERFORMANCE_RESULTS.md`.

## Not demonstrated (do not read this report as claiming otherwise)

1. **Live-network research run.** No provider runs were executed against Crossref/OpenAlex/etc.
   in this cycle; the workflow was exercised offline. Provider behaviour under live rate limits
   is unit-tested with recorded shapes, not proven live.
2. **Hosted model.** No API key exists on this machine; `scripts/check_web_ai.py` correctly
   refuses the current configuration. Local Ollama was previously measured at ~4.8 tok/s.
3. **Browser E2E automation.** The UI was typechecked and built; a scripted browser walk was
   not executed in this cycle.
4. **Windows installer run.** `install_and_launch.ps1` was not re-executed here; the app was
   exercised through the real FastAPI app in tests.

## Desktop launcher verification (2026-12-13)

Executed directly on this workstation; these checks are outside the 679-test suite.

| Check | Command | Result |
|---|---|---|
| Server bootstrap | `python desktop/desktop_app.py --no-window --port 8037` | `{"status":"ok","database_reachable":true,"fts":true}`; server stopped on exit |
| Native window | `python desktop/desktop_app.py --port 8039 --probe-window` | Window loaded; `document.title` = *LexResearch AI — legal research workspace*; workbench header and tabs rendered |
| Desktop icon | `scripts/install_desktop_shortcut.ps1`, then launch `LexResearch AI.lnk` | Health on 8030 from the shortcut; `window loaded` logged under `pythonw.exe`; server down after closing the app |

Not verified in this cycle: first run on a machine without WebView2/pywebview (fallback path
exists), and a signed build (the standalone executable below is unsigned).

## Standalone executable verification (2026-12-13)

Built with PyInstaller from `packaging/LexResearchAI.spec`; artifact
`dist_app\LexResearchAI.exe` (127,334,416 bytes). Executed on this workstation:

| Check | Command | Result |
|---|---|---|
| Headless bootstrap | `dist_app\LexResearchAI.exe --no-window --port 8040` | exit 0; log `ready: http://127.0.0.1:8040/ (database=up)`; schema `57 tables, fts=True`; app home `%LOCALAPPDATA%\LexResearch AI` created with `data`, `logs`, `outputs` |
| Native window | `dist_app\LexResearchAI.exe --probe-window --window-seconds 20 --port 8041` | exit 0; log `window loaded: title='LexResearch AI — legal research workspace'` |
| Desktop copy | `C:\Users\mohit\Desktop\LexResearch AI.exe --window-seconds 25 --port 8042` | exit 0; window loaded; server stopped when the window closed |

The executable keeps writable data in `%LOCALAPPDATA%\LexResearch AI` and never writes beside
itself. The build is unsigned, so SmartScreen may prompt once. Not verified: first run on a
machine without the Edge WebView2 runtime, and code signing.

## Verdict

- Single-start workflow, durable execution, restart recovery, automatic resume, gate
  enforcement, bounded concurrency, retry backoff with jitter, budget refusal, dedup and
  packaging: **executed and passing** in the suites above.
- A full live research-to-package run against real providers/LLM: **not demonstrated here**;
  the honest blockers are absent keys and CPU-only model speed, not an unimplemented path.
