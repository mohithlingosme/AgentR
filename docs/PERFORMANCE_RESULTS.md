# Performance results

Date: 2026-12-13. All numbers below were produced by running code on this workstation;
none are estimated. Command:

```powershell
.venv\Scripts\python scripts\benchmark_discovery.py
```

Fixture: 4 providers × 3 queries = 12 searches, each simulated request 250 ms, one record
returned per search, fresh SQLite file per case.

## Discovery: before → after

| Case | Before (sequential) | After (4 workers) | Change |
|---|---|---|---|
| Cold cache, 12 searches | 3.148 s | **0.809 s** | **3.89× faster** |
| Throughput | 228.7 searches/min | **889.6 searches/min** | +289% |
| Warm cache, 12 searches | — | **0.080 s**, 12/12 cache hits | ~39× vs cold concurrent |

The concurrent floor is 3 × 250 ms (one provider's queries remain sequential) plus ingest;
the measured 0.809 s is within 8% of that floor.

## Correctness alongside the speed-up

`tests/test_discovery_concurrency.py` (6 tests, all passing):

1. two providers are provably in flight together (a barrier both workers must reach), while
   the report order remains spec-major/adapter-minor;
2. usage rows and record counts survive the worker hand-off (one row per request,
   `records_returned` stamped), and a second call with the same state performs zero searches;
3. one provider raising leaves the other's results intact, masks a credential-shaped URL in
   the error, and is **not** checkpointed (the next round retries it);
4. the per-run ceiling stops the round without checkpointing the deferred pair; resume with
   headroom searches exactly the remaining one;
5. `workers=1` keeps the original single-threaded path;
6. a paid-capable provider forces the whole round onto the session-owning sequential path,
   because a session-less worker gateway cannot run the spend precheck.

## Retry pacing

- Step retries now record a jittered `retry_at` and `Orchestrator.run` waits for it
  (`engine.py`). The nominal `next_retry_after_seconds` remains the base value pinned by
  `tests/test_workflow.py` (4 s for attempt 1).
- Chunk retries in the flow runner use `base/2 + uniform(0, base/2)` instead of a fixed sleep,
  so queued runs do not re-hit a failing provider in lockstep.

## Regression status

- Provider, workflow, directed-flow and dedup suites: passing after the changes.
- New concurrency tests: 6/6 passing.
- Full-suite figures: see `docs/END_TO_END_TEST_REPORT.md`.

## Not improved in this cycle

- S11 citation harvest and S11b full-text retrieval are still sequential per paper.
- No orchestration-level per-step timeout.
- No SSE channel (UI polling is conditional on a live run, 4 s interval).
- Local CPU model throughput is unchanged (~4.8 tok/s previously measured).
