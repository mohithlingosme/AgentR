# 44 — Performance and Benchmark Plan

**Status:** plan only; no new benchmark was run for this document.
**Existing baseline:** `PERFORMANCE_REPORT.md` (Windows 11 build 26300, Python 3.11, SQLite
WAL/FTS5, Ollama `qwen2.5:7b-instruct`, 2026-12-12). It already establishes that model latency,
not SQLite, dominates user-visible time.
**Purpose:** measure the new queue and multi-project path without inventing numbers, and prevent
"it feels faster" claims.

---

## 1. What the existing report already proves (do not redo blindly)

| Measurement | Recorded value |
| --- | --- |
| `GET /health` | p50 15.7 ms / p95 18.9 ms |
| `GET /projects` | p50 26.6 ms / p95 31.7 ms |
| `GET /sources?limit=50` | p50 55.1 ms / p95 60.9 ms |
| `GET /ops/diagnostics` | p50 138.5 ms / p95 141.0 ms |
| FTS5 query at 6,333 chunks | ~0.01 ms at SQL layer |
| Warm local model, 35 output tokens | p50 7.0 s |
| Cold model load | ~33.7 s (~23.1 s model load) |
| 156,920-word manuscript assembly | 0.48 s, 14.3 MB peak |
| DOCX export of that draft | 1.03 s, 44,436 bytes, 2,441 paragraphs |
| Frontend production build | 3.76 s; 287 kB main + 445 kB charts |
| Backend working set | ~141 MB |

The report honestly states it did not run a soak, concurrent load, or multi-process test. That is
exactly the gap the queue work creates, so this plan covers it.

---

## 2. Questions the benchmarks must answer

1. What is the cost of an atomic claim and lease update on this SQLite file?
2. Does adding a queue slow a single-project run measurably versus the current in-process path?
3. What happens with 2 workers, 3 projects, and 1,000 queued items?
4. Does reclaim after a kill leave duplicate or lost work?
5. Does the API return promptly when work is enqueued instead of executed?
6. Does the queue introduce lock errors under realistic write volume?
7. Do DOCX footnotes and a Unicode PDF materially change export time?
8. Does the app stay within a reasonable memory footprint with a 10k-source library?

---

## 3. Workloads

All workloads use fake handlers and fake providers unless marked live. Fake I/O sleeps a fixed
latency so the measurement is about the platform, not the network.

| ID | Workload | Shape | Purpose |
| --- | --- | --- | --- |
| W1 | Single project, 47 steps | deterministic fake handlers, 10 ms each; 2 gates auto-approved by a test actor | queue overhead vs baseline |
| W2 | Three projects, 10 steps each | interleaved claims, one worker | fairness and head-of-line blocking |
| W3 | 1,000 queued items | 10 ms handler; one worker | throughput, claim latency, memory |
| W4 | Two workers, 200 items | one process killed mid-run | reclaim, duplicates, recovery time |
| W5 | 10,000 sources / 50,000 chunks | seeded SQLite | list/search/diagnostics latency |
| W6 | 20-page manuscript, 50 notes | real renderers, fake citations | DOCX footnotes vs endnotes, PDF |
| W7 | API enqueue burst | 100 `POST /pipeline/run` in 10 s | response latency, queue depth, lock errors |
| W8 | Startup | cold and warm | API ready time, desktop window time |
| W9 | Offline journey | no network | no accidental sockets; refusal latency |
| W10 | 1,000 opportunities / 200 outputs / 5,000 metric rows | seeded SQLite | portfolio dashboard, register filter and CV render latency |
| W11 | Acquisition: 600 metadata records, 200 resolver candidates, 1,000 RIS rows | fake gateways, temp DB and asset dir; mixed OA/restricted/failed/duplicate | normalisation, dedup, resolver and import cost; DB and disk growth |
| W12 | Vision: one-button start, 200 monitoring items, 3-project command centre, 50k provision versions | fake providers, seeded SQLite, fake scheduler tick | start latency, monitoring fairness, read-model cost, date lookup |

Use `scripts/benchmark_discovery.py` as the style precedent: fake `requests.get`, per-run temp
DB and cache, cache measured separately, JSON output.

Proposed script: `scripts/benchmark_queue.py` with `--workload W1..W12`, `--workers N`,
`--items N`, `--json out.json`. It must never touch a real data directory or provider.

---

## 4. Metrics

| Metric | How measured | Why |
| --- | --- | --- |
| Claim latency | time from poll to claimed row | detects lock contention |
| Claim contention | failed conditional updates / attempts | detects thundering herd |
| Queue throughput | completed items / minute | capacity planning for one user |
| Time-to-first-step | enqueue → first handler start | user-perceived responsiveness |
| Step overhead | queue wall time − handler time | must stay small |
| Duplicate executions | count of handler invocations per idempotency key | correctness, not speed |
| Reclaim time | kill → re-claim | recovery UX |
| API p50/p95 | 20+ requests per endpoint | regression vs baseline |
| SQLite lock errors | `database is locked` count | must be zero in W1–W4 |
| DB size growth | bytes per 1,000 sources/chunks | backup and disk planning |
| Peak RSS | `tracemalloc` or Windows working set | desktop footprint |
| DOCX/PDF time | per 20-page / 50-note fixture | export regression |
| Startup time | process start → `/health` 200 | desktop UX |
| Model latency | separate, unchanged | avoid blaming the queue |
| Network calls | count by host, offline mode | privacy and budget |

Record p50 and p95 over ≥ 20 iterations (W1–W2) or the full run (W3–W4). Report min/max only as
context, never as the headline.

---

## 5. Proposed budgets (targets, not current facts)

These are engineering guardrails for a single-user Windows workstation with an SSD. They must be
confirmed by the first run; if the first run is worse, fix or renegotiate the budget explicitly.

| Metric | Target | Hard fail |
| --- | --- | --- |
| Claim latency p95, no contention | < 20 ms | > 100 ms |
| Claim latency p95, 2 workers | < 50 ms | > 200 ms |
| Queue overhead per 10 ms handler | < 5 ms | > 20 ms |
| Time-to-first-step after enqueue | < 500 ms | > 2 s |
| API enqueue (`POST /pipeline/run`) p95 | < 200 ms | > 1 s |
| Duplicate executions in W1–W4 | 0 | any |
| SQLite lock errors in W1–W4 | 0 | any |
| Reclaim after kill | < 2× lease check interval | > 2 min |
| DB size, 10k sources + 50k chunks | < 500 MB | > 2 GB without review |
| Backend RSS, idle | < 250 MB | > 500 MB |
| Backend RSS, W3 | < 400 MB | > 800 MB |
| DOCX, 20 pages / 50 notes | < 5 s | > 15 s |
| PDF, 20 pages | < 10 s | > 30 s |
| API startup to healthy | < 5 s warm | > 15 s |
| Desktop window visible | < 8 s warm | > 20 s |
| Frontend initial route (local) | < 3 s | > 6 s |
| Offline refusal | < 50 ms | > 500 ms |
| Portfolio dashboard, W10 | < 300 ms p95 | > 1 s |
| Opportunity register filter, 1,000 rows | < 200 ms p95 | > 800 ms |
| CV render, 200 entries | < 1 s | > 3 s |
| Metadata discovery, 600 records, 3 fake providers | < 30 s | > 2 min |
| Resolver decisions, 200 candidates | < 90 s fake | > 5 min |
| RIS import, 1,000 records | < 5 s | > 20 s |
| Dedup against 5,000 works | < 2 s | > 10 s |
| DB growth per 1,000 works | < 10 MB | > 50 MB without review |
| Peak RSS during crawl | < 400 MB | > 800 MB |
| One-button start (project + S01 claim) p95 | < 500 ms | > 2 s |
| Command centre, 3 projects / 1,000 rows | < 500 ms p95 | > 1.5 s |
| Provision lookup at 50k version rows | < 50 ms | > 250 ms |

Model latency is excluded from these budgets; it is measured separately and remains the dominant
cost (7 s warm for 35 tokens in the existing report).

---

## 6. Method

1. **Freeze the environment.** Record Windows build, CPU, RAM, disk type, Python, SQLite,
   Node, model. Run with the laptop on AC power and no other heavy process.
2. **Fresh DB per workload**, except W5 which is seeded once and copied.
3. **Warm-up** one iteration, then measure.
4. **Fake time, not empty work.** Handlers sleep 10 ms so overhead is visible; do not benchmark
   no-op handlers.
5. **One variable at a time.** Baseline (current in-process path) vs queue; 1 vs 2 workers;
   endnotes vs footnotes; Latin-1 vs Unicode PDF.
6. **Count work, not just time.** Assert handler invocation counts and duplicate counts; a fast
   run that executes twice is a failure.
7. **Capture SQL.** Enable SQLAlchemy echo in a separate diagnostic run to count statements per
   claim; do not leave echo on for timing runs.
8. **Repeat on a second machine** if available; report both, never average across hardware.
9. **No network** except an explicitly approved live-provider run recorded separately.

---

## 7. Scenario acceptance

### W1 — single project
- All 47 steps complete; 0 duplicates; 0 lock errors.
- Queue overhead per step within budget.
- Gate steps park and resume correctly; resume does not re-run completed steps.
- Compare total time to the current in-process baseline on the same machine; a regression
  > 15% needs an explanation.

### W2 — three projects
- Every project makes progress; no project waits for another to finish all steps.
- Claim order is explainable (priority/oldest-first).
- No project starves for more than 2× the fair share window.

### W3 — 1,000 items
- Drain rate recorded; memory within budget; no duplicate execution.
- Claim query uses the partial unique index (check query plan with `EXPLAIN QUERY PLAN`).

### W4 — kill/reclaim
- Kill one worker with `taskkill /F`; the surviving worker reclaims expired leases.
- Exactly one completion per item; total completions = items.
- Record reclaim latency and any failed claims.

### W5 — 10k sources
- `GET /sources`, FTS search, diagnostics within the API budgets.
- DB size recorded; backup time recorded (relevant to pre-migration backup).
- If FTS degrades, profile before changing storage; do not add a search service by reflex.

### W6 — manuscript
- DOCX footnotes and PDF times within budget; page/note counts correct.
- Memory peak recorded; no duplicate body copy.

### W7 — enqueue burst
- 100 enqueues succeed or fail fast with a clear error; no 30 s request.
- Queue depth grows, then drains; API stays responsive.

### W8 — startup
- Cold and warm API startup recorded; desktop window time recorded on E2.
- Startup reconciliation time with 1,000 queued items recorded.

### W9 — offline
- Zero outbound sockets; refusals fast; UI shows offline state.

### W10 — portfolio read model
- Dashboard, register filter and CV render within §5 budgets at 1,000 opportunities,
  200 outputs and 5,000 metric rows.
- Confirmed and estimated states are separated without an N+1 query per row; record the query plan.
- No write transaction is held while rendering.

### W11 — acquisition
- 600 metadata records normalise into canonical works within budget; identifier dedup is exact;
  no title-only merge.
- Resolver classifies 200 candidates into OA, restricted, failed and duplicate without a
  second retrieval for the same work; every decision has an audit row.
- 1,000 RIS records import within budget; DB growth and peak RSS recorded.
- `EXPLAIN QUERY PLAN` confirms `ux_identifier` and `ux_work_canonical` are used; no full scan
  on 5,000 works.
- No file is downloaded during the metadata phase; asset bytes are counted separately.

### W12 — vision workloads (`VIS-01/02/04/10`)
- One-button start returns within the §5 API budget while the project row and S01 claim are
  committed; no research step runs inside the request.
- A monitoring tick with 200 candidate items enqueues and writes candidates within budget and
  does not delay a concurrently claimed research step beyond its normal claim wait.
- The command-centre read model renders at 3 projects, 1,000 topics/sources and 500 approvals
  without N+1 queries; actual/pending/estimate counts match the rows.
- A point-in-time provision lookup at 50,000 version rows uses the `(provision_id, version_label)`
  index and returns `UNKNOWN` without scanning.
- No benchmark disables the lease, budget or URL-validation checks to hit a target.

---

## 8. Regression protocol

- Keep a JSON result per run under `.run/benchmarks/<date>-<machine>.json`.
- A release compares against the previous same-machine run; cross-machine comparisons are
  labelled as such.
- Any metric > 20% worse (or over a hard fail) blocks release unless a written decision accepts
  it.
- Do not tune by disabling safety checks (budget, URL validation, lease) to hit a number.

---

## 9. Reporting template

```
Machine: <CPU / RAM / SSD|HDD / Windows build>
Runtime: Python <x>, SQLite <x>, Node <x>, model <name or none>
Workload: W<n> — <description>
Workers: <n>   Items: <n>   Warm-up: <n>
Results (p50 / p95 / max):
  claim latency: ...
  time-to-first-step: ...
  throughput: ...
  duplicates: 0
  lock errors: 0
  peak RSS: ...
Notes: <what changed since last run>
Not measured: <explicit list>
```

---

## 10. What this plan will not claim

- No throughput claim for multiple simultaneous human users; the product is a single-user
  desktop application.
- No claim that the queue reduces model latency; it improves durability and coordination.
- No claim based on a single run or a warm cache.
- No "production scale" claim from 1,000 synthetic items; it is a regression harness, not a
  capacity certification.

---

## 11. Backlog tie-in: PERF-01

`PERF-01` (file 40 §4A; wave 2 in file 41) implements this plan as
`scripts/benchmark_queue.py`: one JSON record per scenario in §7, three repeats minimum, with
the hardware/runtime fields in §2 and the explicit `Not measured` list from §9. It measures the
real enqueue → claim → execute path with fake providers, not a synthetic loop. Acceptance is
repeatable numbers with the machine recorded (40 §4A), not a speed claim; the script is not a
release gate and cannot be cited as one.
