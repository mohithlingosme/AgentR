# Performance results

Date: 2026-12-13; acceptance benchmark added 2026-12-16 (run recorded 2026-12-15 UTC).
All numbers below were produced by running code on this workstation; none are estimated.

## Named hardware (acceptance benchmark)

- Host `mohith-book4`; OS `Windows-10-10.0.26300-SP0` (AMD64).
- CPU `Intel64 Family 6 Model 186 Stepping 3, GenuineIntel`, 12 logical cores; RAM 15.69 GB.
- Python 3.11.9; Node v22.20.0; SQLite 3.45.1; seed `20261215`; `PYTHONHASHSEED` not set.
- Git commit `b364cad8d4da46bda0e63e134310198e087030a0` (branch `main`, working tree dirty: 77
  entries at capture).
- Mode: `offline_mode=True`, `allow_paid_apis=False`, `network_used=False`; hosted model key
  environment presence all false (values never read).
- Artifacts: `.run/acceptance/2026-12-15/{REPORT.md,environment.json,run-1.json,run-2.json,run-3.json,summary.json}`.

Reproduce:

```powershell
.venv\Scripts\python scripts\run_acceptance_benchmark.py --runs 3 --seed 20261215
```

## Discovery: before → after (synthetic benchmark)

Command:

```powershell
.venv\Scripts\python scripts\benchmark_discovery.py
```

Fixture: 4 providers × 3 queries = 12 searches, each simulated request 250 ms, one record
returned per search, fresh SQLite file per case.

| Case | Before (sequential) | After (4 workers) | Change |
|---|---|---|---|
| Cold cache, 12 searches | 3.148 s | **0.809 s** | **3.89× faster** |
| Throughput | 228.7 searches/min | **889.6 searches/min** | +289% |
| Warm cache, 12 searches | — | **0.080 s**, 12/12 cache hits | ~39× vs cold concurrent |

The concurrent floor is 3 × 250 ms (one provider's queries remain sequential) plus ingest;
the measured 0.809 s is within 8% of that floor.

## Offline acceptance benchmark: 3/3 PASS

Each run performed the full directed flow from topic choice through protocol/abstract/thesis
approval, journal targeting, evidence review, manuscript and packaged deliverables, with
immediate human decisions in the harness. All 13 criteria passed in every run. Deterministic
offline fallbacks were used; no model or network call was made.

### Percentiles (seconds, nearest-rank, 3 runs)

| Metric | Min | P50 | P90 | P95 | Max | Mean |
|---|---|---|---|---|---|---|
| `flow_machine_active_seconds` | 1.143 | 1.215 | 1.222 | 1.222 | 1.222 | 1.193 |
| `flow_human_decision_api_seconds` | 0.126 | 0.130 | 0.195 | 0.195 | 0.195 | 0.150 |
| `flow_total_seconds` | 1.451 | 1.460 | 1.538 | 1.538 | 1.538 | 1.483 |
| `full_run_wall_seconds` | 2.024 | 2.065 | 2.220 | 2.220 | 2.220 | 2.103 |
| `evaluation_run_seconds` | 0.129 | 0.130 | 0.222 | 0.222 | 0.222 | 0.160 |
| `gate_recorded_human_wait_seconds_median` | 0.023 | 0.025 | 0.036 | 0.036 | 0.036 | 0.028 |
| `gate_recorded_human_wait_seconds_p90` | 0.036 | 0.037 | 0.071 | 0.071 | 0.071 | 0.048 |

`flow_machine_active_seconds` is time inside `flow/advance` calls.
`flow_human_decision_api_seconds` is time inside the harness's immediate human-decision HTTP
calls. Gate-recorded human wait (open → decided) is reported separately per run; real
deliberation outside the harness is never counted as machine time.

### Per-run results

| Run | Overall | Flow total | Machine active | Human decision API | Full wall | Readiness | Gates | Deliverables |
|---|---|---|---|---|---|---|---|---|
| 1 | PASS | 1.451 s | 1.143 s | 0.130 s | 2.220 s | NOT_READY | 3 | 8 export + 17 package files |
| 2 | PASS | 1.460 s | 1.215 s | 0.126 s | 2.024 s | NOT_READY | 3 | 8 export + 17 package files |
| 3 | PASS | 1.538 s | 1.222 s | 0.195 s | 2.065 s | NOT_READY | 3 | 8 export + 17 package files |

Per run: one `SUB-0001`, 18 flow iterations, 44 executed steps, 7/7 phases, `retried_tasks=[]`,
no duplicate `pipeline.step_done`, zero spend, 19/19 offline evaluation checks, policy version
`frozen-edf35a29caf6`, 78 local OTel spans, 9 machine refusals, 0 non-human resolved approvals,
0 forbidden contact/submission/payment actions.

### Readiness in the acceptance runs

`NOT_READY` in all three runs (machine max `MINOR_REVISIONS`): the thesis was recorded as one
CORE `NOT_VERIFIED` claim with no fabricated source; offline, claim/source and journal-index
verification could not be performed, so `citation_integrity`, `claims_have_evidence`,
`claims_human_verified` and `journal_legitimacy` fail and a human readiness approval attempt is
refused with 409 `readiness_not_approvable`. This is correctness, not a performance failure.

## Correctness alongside the speed-up

`tests/test_discovery_concurrency.py` (6 tests, all passing):

1. two providers are provably in flight together (a barrier both workers must reach), while
   report order remains spec-major/adapter-minor;
2. usage rows and record counts survive the worker hand-off (one row per request,
   `records_returned` stamped), and a second call with the same state performs zero searches;
3. one provider raising leaves the other's results intact, masks a credential-shaped URL in
   the error, and is **not** checkpointed (the next round retries it);
4. the per-run ceiling stops the round without checkpointing the deferred pair; resume with
   headroom searches exactly the remaining one;
5. `workers=1` keeps the original single-threaded path;
6. a paid-capable provider forces the whole round onto the session-owning sequential path,
   because a session-less worker gateway cannot run the spend precheck.

Orchestration/concurrency and packaging idempotency are covered by
`tests/test_orchestration_concurrency.py` and
`tests/test_journals.py::test_preparing_the_same_package_twice_reuses_it`; full suite status
is in `docs/END_TO_END_TEST_REPORT.md`.

## Retry pacing

- Step retries record a jittered `retry_at` and `Orchestrator.run` waits for it
  (`engine.py`). The nominal `next_retry_after_seconds` remains the base value pinned by
  `tests/test_workflow.py` (4 s for attempt 1).
- Chunk retries in the flow runner use `base/2 + uniform(0, base/2)` instead of a fixed sleep,
  so queued runs do not re-hit a failing provider in lockstep.

## Not measured / not improved in this cycle

- Live-network provider latency/rate limits: no external provider was contacted.
- Local CPU generative throughput: the ad-hoc probe earlier in development generated about 7
  tokens/s (~20 s for 84 tokens) with `qwen2.5:7b-instruct`; offline mode disables it inside
  the harness, and it was not re-measured here. Full multi-section prose on CPU remains
  impractical in one sitting.
- Hosted model latency: no hosted key exists on this machine.
- S11 citation harvest and S11b full-text retrieval remain sequential per paper.
- No orchestration-level per-step timeout; no SSE channel (UI polling is conditional on a live
  run, 4 s interval).
- Browser/desktop interaction timing is not automated here; see
  `docs/END_TO_END_TEST_REPORT.md` for desktop checks.
