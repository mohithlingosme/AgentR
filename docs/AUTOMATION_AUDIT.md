# Automation audit

Date: 2026-12-13. Scope: the existing LexResearch AI codebase, audited against the
MASTER ENGINEERING DIRECTIVE (one START action → complete research workflow). "Verified"
below means a test or a measured run on this workstation, not a design claim.

## 1. Entry points and the Start → manuscript trace

| Layer | Where |
|---|---|
| One-click START (UI) | `frontend/src` → Overview tab → `POST /api/v1/projects/{ident}/flow/start` |
| Durable run row | `flow_runs` (`orchestration/flow_runner.py`), one active slot per project |
| Phase machine | `orchestration/directed.py` (7 phases, 16 stages, 47 steps) |
| Step engine | `orchestration/engine.py` (`Orchestrator`, retries, gates, budget) |
| Steps | `orchestration/workflow.py` S01–S38, S11b, A01–A08 |
| Handlers | `orchestration/handlers.py` (registered per step code) |
| Collection | `services/discovery.py`, `providers/*` via `providers/http.py` |
| Manuscript/package | `manuscript/*`, `services/export.py`, `journals/*` |
| Windows launch | `install_and_launch.ps1` (port 8030) |

The trace START → package is exercised end-to-end by
`tests/test_directed_flow.py::test_the_whole_flow_runs_steps_and_stops_at_every_human_gate`
(offline providers; human gates approved as a named person). It is not a live-network test.

## 2. Feature classification

### Verified (tests exist and pass)

- Durable run lifecycle: start, duplicate-start suppression, pause/resume, cancel, restart
  recovery (`interrupted by a process restart; resume to continue`).
- Automatic resume after a human gate decision (`resume_after_decision`).
- Human-gate enforcement: a machine actor is refused (`human_actor_required`); no
  machine-approved gate exists.
- Budget control: ₹200 default ceiling, paid APIs off at ₹0, prechecks before requests.
- Dedup ingest (DOI/title), search logs, audit trail.
- Citation-integrity and evidence-ledger gates, manuscript exports (DOCX/PDF/MD), package.
- Directed 7-phase flow runs to `complete` with every phase done (offline).
- Discovery concurrency, ordering, usage-row persistence, ceiling deferral, retry of failed
  pairs (new, `tests/test_discovery_concurrency.py`).
- Step retry backoff is recorded **and now enforced** with jitter (see §3).

### Implemented and integrated, but only partially hardened

- **S08 enrichment** now fans out DOI lookups across providers (`_enrich_one`), but has no
  dedicated test (no cheap fixture existed for sources with DOIs and gaps).
- **Retry pacing**: engine retries now honour a jittered `retry_at`; the run loop waits for
  it inside `Orchestrator.run`. Chunk-level retries in the flow runner are jittered too.
- **Per-run request ceiling** is shared across workers via `CallCounter`; a deferred stop is
  not checkpointed, so resume retries only what was not reached.

### Partial / not done (honest gaps)

- **Per-step timeouts**: there is no orchestration-level wall-clock limit for a step. Network
  calls have HTTP/Ollama timeouts; a handler that loops without one is not bounded.
- **Heartbeats** are written per chunk, not per stage-fraction.
- **SSE/WebSocket progress**: the UI polls with `usePoll(reload, live, 4000)` only while a
  run is live. Bounded polling was judged adequate; no SSE channel exists.
- **CPU generation exclusion**: `LRP_FLOW_CONCURRENCY` (default 2) bounds concurrent runs,
  but there is no dedicated mutex that serialises two projects' local-model generations.
- **Mid-round durable checkpoints**: handlers pass `commit=False`; `run_discovery` batches
  commits only when the caller asks for them (the API does). A crash mid-step can re-run
  searches (idempotent through dedup) rather than resume from the exact query.
- **S11 citation harvest / S11b full-text** remain sequential per paper.
- **Live network E2E** is not demonstrated in this cycle: no provider keys and no hosted
  model key exist on this machine. Deterministic/offline fallbacks are exercised instead.
- **CPU-only LLM throughput** remains ~4.8 tok/s (previously measured); full manuscript
  generation by the local model is impractical in one sitting.

### Mock / fabricated content

None found in the pipeline: providers return real shapes or an explicit OFFLINE/ERROR status;
local-AI fallbacks are labelled deterministic. Test fixtures are clearly test-only.

## 3. Changes made in this cycle

1. `providers/http.py`
   - thread-safe `CallCounter`; session-less gateways capture `ApiUsage` rows in `usage_log`;
   - `ProviderUnavailable(deferred=True)` marks ceiling stops so they are not checkpointed;
   - host pacing reserves slots under a lock and sleeps outside it, so different providers no
     longer queue behind one host's politeness delay; explicit `0` ms now means zero.
2. `services/discovery.py`
   - `run_discovery` runs one worker per provider (`LRP_DISCOVERY_WORKERS`, default 4), each
     with a session-less gateway; the main session persists usage rows and ingests responses
     in plan order, preserving the exact report shape;
   - failed (query, provider) pairs are reported but not checkpointed, so the next round
     retries them;
   - per-search commits are batched (8) when the caller requests commits;
   - `enrich_library` fans out DOI lookups the same way.
3. `orchestration/engine.py` — jittered exponential backoff with an enforced `retry_at`;
   `Orchestrator.run` waits out a deferred retry instead of busy-looping or retrying at once.
4. `orchestration/flow_runner.py` — chunk-retry backoff jittered.
5. `config.py` / `.env.example` — `LRP_DISCOVERY_WORKERS` documented.
6. New tests: `tests/test_discovery_concurrency.py` (6 tests) and a benchmark script
   `scripts/benchmark_discovery.py` (measured results in `docs/PERFORMANCE_RESULTS.md`).

## 4. Requirement ↔ status summary

| Directive area | Status |
|---|---|
| Central orchestrator, Start action | Implemented, verified offline |
| Durable state, leases, recovery | Implemented, verified for restart/recovery |
| Automatic retries + backoff + jitter | Implemented now, verified by unit tests |
| Bounded concurrency, provider pacing | Implemented now, measured (3.9×) |
| Caching | Existing HTTP cache + LLM cache; measured 100% hit on warm re-run |
| Deterministic non-LLM steps | Already the design (validate/normalise/dedup/format in Python) |
| Integrity gates | Implemented, verified by tests |
| ₹200 ceiling / ₹0 paid | Implemented, verified by tests |
| Failure isolation/fallback | Provider errors reported, siblings unaffected (new test) |
| Project isolation | Existing per-project scoping; duplicate start prevented |
| Full E2E without manual stage starts | Verified offline with pre-approved gates; live network not demonstrated |
| Manuscript revision loop | Implemented (S31/S32) and exercised in the offline walk |
