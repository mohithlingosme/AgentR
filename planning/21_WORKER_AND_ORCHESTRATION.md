# 21 — Worker and Orchestration Plan

**Scope:** make execution durable and exactly-once at the step level without adding a broker. All work stays inside the existing FastAPI process plus SQLite.

---

## 1. What exists today (verified)

| Component | Evidence | Behaviour |
|---|---|---|
| Thread pool | [flow_runner.py:61-65](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/flow_runner.py#L61-L65) | `LRP_FLOW_CONCURRENCY` semaphore, default 2; `_THREADS` dict |
| Spawn guard | [flow_runner.py:120-134](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/flow_runner.py#L120-L134) | refusal is **per-process memory only** |
| Start/resume | [flow_runner.py:145-222](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/flow_runner.py#L145-L222) | unique `(project_id, active_slot)` prevents two active runs per project; resumes when local thread is gone |
| Chunk loop | [flow_runner.py:333-438](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/flow_runner.py#L333-L438) | `MAX_CHUNKS=300`, `MAX_RETRIES=3`, idle-stop after 3 no-progress chunks |
| Heartbeat | [flow_runner.py:63](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/flow_runner.py#L63), 402-403 | written after each chunk; **never read** |
| Recovery | [flow_runner.py:275-304](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/flow_runner.py#L275-L304) | startup marks non-local `QUEUED/RUNNING` rows `PAUSED`; no reclaim or continuation |
| Task execution | [engine.py:410-550](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/engine.py#L410-L550) | duplicate check only against `COMPLETED` with same idempotency key; then unconditional `RUNNING` |
| Workflow run | [engine.py:569-614](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/engine.py#L569-L614) | synchronous loop; sets workflow `RUNNING` without a claim |
| Sync route | [pipeline.py:177-205](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/routes/pipeline.py#L177-L205) | `/pipeline/run` executes inside the HTTP request |
| Task uniqueness | [models_core.py:221-222](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_core.py#L221-L222) | one `research_tasks` row per `(project_id, code)` shared by directed flow and `/pipeline/*` |
| Run uniqueness | [models_flow.py:49-50](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_flow.py#L49-L50) | one active `flow_runs` row per project |

### 1.1 Defects that follow directly

1. **No atomic claim.** `_spawn` is guarded by a process-local dict. A second app instance, a CLI invocation, or a desktop + browser-server pair can spawn a worker for the same run. Both `_loop` bodies set `RUNNING` and call `directed.advance`; both may execute the same `PENDING` task. The only duplicate control is the completed-key check at [engine.py:477-491](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/engine.py#L477-L491), which cannot see a task that is currently `RUNNING` in the other worker.
2. **Heartbeat is decorative.** No code compares `heartbeat_at` against a threshold. A hung handler leaves the row `RUNNING` forever; `recover_stale` only runs at startup and parks, never re-queues.
3. **Progress is not resumable mid-chunk.** A crash after a handler commits its output but before the chunk commit may replay the handler. Per-step idempotency covers only steps whose output is stored under a completed key.
4. **Thread death is not a state transition.** `_worker` marks `FAILED` only on an uncaught exception; a process kill leaves the row as-is until the next startup.
5. **Gate wake-up is best-effort.** `resume_after_decision` spawns a new thread after commit ([flow_runner.py:246-272](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/flow_runner.py#L246-L272)); if the spawn fails or the process exits, the row is left `RUNNING` with no worker.
6. **Two execution paths share rows.** `/pipeline/run` and the directed runner both mutate the same `research_tasks` rows; neither holds a claim. A manual run can race a flow run.
7. **No step timeout.** A provider or model call is bounded only by its own HTTP timeout; a parser loop or a local model can occupy a worker indefinitely.
8. **Fairness is incidental.** `_CONCURRENCY` limits total chunks but the OS schedules threads arbitrarily; one project can starve another.

These are **verified by code inspection**, not yet reproduced under a two-process test. The acceptance plan requires that reproduction.

---

## 2. Target execution model

### 2.1 One queue, one claim rule

The `RunCoordinator` component introduced in [file 20 §2.1](file:///C:/Users/mohit/Desktop/agent_r/planning/20_TARGET_ARCHITECTURE.md) owns this queue, the worker pool, leases, heartbeats and timeouts. New additive tables:

```sql
CREATE TABLE run_queue (
  id            INTEGER PRIMARY KEY,
  project_id    INTEGER NOT NULL REFERENCES research_projects(id),
  flow_run_id   INTEGER REFERENCES flow_runs(id),
  workflow_run_id INTEGER REFERENCES workflow_runs(id),
  step_code     TEXT NOT NULL,
  state         TEXT NOT NULL DEFAULT 'queued',   -- queued|claimed|done|failed|cancelled
  priority      INTEGER NOT NULL DEFAULT 0,
  available_at  REAL NOT NULL DEFAULT 0,
  owner         TEXT,
  lease_until   REAL,
  heartbeat_at  REAL,
  attempt       INTEGER NOT NULL DEFAULT 0,
  idempotency_key TEXT NOT NULL,
  payload_json  TEXT,
  created_at    REAL NOT NULL,
  updated_at    REAL NOT NULL
);
CREATE INDEX ix_run_queue_ready ON run_queue(state, available_at, priority);
CREATE UNIQUE INDEX ux_run_queue_idem ON run_queue(idempotency_key, state)
  WHERE state IN ('queued','claimed');   -- enqueue-side duplicate guard
```

`step_leases` is folded into `run_queue` (above) rather than added separately: the lease is
claimed, renewed and released on the same row, which keeps the hot-path transaction short.
A separate lease-history table is only justified if audit history must be queried per lease;
`run_events` covers that need today.

### 2.2 Claim algorithm (SQLite, no broker)

```python
with engine.begin() as conn:                     # BEGIN IMMEDIATE
    row = conn.execute(text("""
        SELECT id FROM run_queue
         WHERE state='queued' AND available_at <= :now
         ORDER BY priority DESC, created_at
         LIMIT 1"""), {"now": now}).first()
    if row is None:
        return None
    claimed = conn.execute(text("""
        UPDATE run_queue
           SET state='claimed', owner=:owner, lease_until=:lease,
               heartbeat_at=:now, attempt=attempt+1
         WHERE id=:id AND state='queued'"""),
        {"id": row.id, "owner": owner, "lease": now + LEASE_SECONDS, "now": now}).rowcount
```

- `conn.begin()` must be `BEGIN IMMEDIATE` (SQLAlchemy `isolation_level="IMMEDIATE"` or explicit `BEGIN IMMEDIATE`). SQLite serialises writers; the conditional `UPDATE ... WHERE state='queued'` makes the claim exactly-once.
- A handler is never executed while the claim transaction is open.
- The same transaction flips `research_tasks.status` from `PENDING` to `RUNNING` with `WHERE status='PENDING'`. If rowcount is 0, release the claim and continue: another worker owns the step.
- `engine.execute` must accept a pre-claimed task and skip its own `RUNNING` transition. A new `claim_task(task_id)` seam is required.

### 2.3 Lease, heartbeat, reclaim

| Parameter | Value | Rationale |
|---|---|---|
| `LEASE_SECONDS` | 600 | longer than the longest expected step |
| heartbeat interval | 30 s | 20 beats per lease |
| reclaim scan | every 30 s | worker loop or a dedicated maintenance thread |
| max attempts per step | existing `step.max_attempts` (default 3) | unchanged |
| backoff | `2**attempt * 2` + jitter, existing formula | reuse |

Reclaim uses the same conditional update:

```sql
UPDATE run_queue
   SET state='queued', owner=NULL, lease_until=NULL, available_at=:now
 WHERE state='claimed' AND lease_until < :now
```

The task row is then set back to `PENDING` only if it is `RUNNING` and its `run_queue` row is the one reclaimed. This prevents resetting a task that another worker legitimately owns.

**Exactly-once boundary:** the claim prevents concurrent execution; idempotency plus checkpointing prevents duplicated durable effects. Handler outputs that call external paid APIs must record a request key *before* the call and refuse a repeated key.

### 2.4 Worker lifecycle

```
startup
  → recover_stale()  (existing; keep, but base it on lease not thread liveness)
  → start N worker threads (N = LRP_FLOW_CONCURRENCY, default 2)
  → start maintenance thread (reclaim + heartbeat sweep + budget refresh every 30 s)
shutdown
  → set draining flag
  → workers finish current step, release claim as 'queued' if not complete
  → stop
```

- Workers are daemon threads but a graceful shutdown signal is added to the desktop shell.
- Each worker uses its own SQLAlchemy session per claim, closes it after the step, and never shares a session across threads.
- The API process and an optional `worker` process use the same code path; running both is safe because of the claim.

### 2.5 Chunk semantics

The current chunk is "advance the directed flow up to `max_steps`". Keep chunks, but make chunk boundaries the unit of lease renewal:

- a chunk acquires claims for individual steps as it goes (not one claim for the whole chunk);
- after each step, the chunk commits and renews its run-level heartbeat;
- `MAX_CHUNKS=300` remains a runaway guard, not a unit of work.

If chunk-level claiming is preferred for simplicity, the chunk's step set must be computed and enqueued atomically; partial-step claims inside a chunk still need the per-step guard. **Recommendation:** per-step claims. It gives crash recovery at step granularity and matches `research_tasks` rows.

### 2.6 Cancellation

| State | Action |
|---|---|
| queued | mark `cancelled`, never claim |
| claimed | set `cancel_requested`; worker checks between steps; current step is allowed to finish or is abandoned after timeout |
| waiting gate | mark `cancelled`, clear `active_slot` |
| done | no-op, return current state |

Cancellation must never mark a completed step as failed. The UI reports "cancelled after step X".

### 2.7 Gates

- A gate is a step whose handler returns `StepHalt(WAITING_APPROVAL)` (conditional gates) or whose declared kind is `HUMAN_APPROVAL` (declared gates).
- On parking, the queue row becomes `done` with an `outcome='waiting_approval'` field, or a dedicated `parked` state. Do not leave it `claimed`.
- The human decision route writes the approval record plus a `run_events` row (`gate_decided`), resolves the gate, then enqueues the successor steps in the same transaction. `resume_after_decision` remains as an idempotent fallback that only enqueues if no successor row exists.

### 2.8 Multiple projects

- Priority: default 0; a project with a nearer deadline may be raised, but only by explicit user action.
- Fairness: round-robin tiebreak by `last_claimed_at` per project (query join) is optional; with 2 workers and few projects, FIFO is acceptable. Do not build a scheduler complex enough to need its own tests unless contention is observed.
- Per-project serialisation stays: one active `flow_runs` row; steps from different projects run concurrently.

### 2.9 Cost accounting across threads

`HttpGateway` already supports a shared `CallCounter` and deferred usage rows ([http.py:165-191](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/providers/http.py#L165-L191)). The worker must:

- create a per-step `CostController` with the project id;
- precheck **before** enqueueing a paid step, not only at execution;
- persist usage rows in the step transaction while holding the claim;
- halt the queue for the project on `BUDGET_HALTED` rather than failing the step.

The 400-request per-gateway ceiling is per instance; a long run can create many gateways. The queue should carry a per-run request budget so the ceiling is not reset by object churn.

### 2.10 Vision workloads on this worker

The definitive-vision items in [46_DEFINITIVE_VISION_TRACEABILITY.md](46_DEFINITIVE_VISION_TRACEABILITY.md)
must not introduce a second worker, scheduler or process:

- **One-button start (`VIS-01`)** is an API action that creates the project row and enqueues S01
  through the same claim protocol; it never executes a step in the request.
- **Opportunity monitoring (`VIS-02`)** is a scheduler job (`monitor.feeds`) that enqueues one
  bounded work item per tick; the worker writes `TopicCandidate` rows with source URL and check
  date. Its contract: disabled by default and enabled per watchlist project; each configured URL
  must be an open court, legislature or regulator page — never a login-gated source; each item is
  deduplicated by stable external id or URL; an existing candidate with the same origin is updated
  in place with a new `origin_checked_at`, not duplicated; offline mode or a disabled switch makes
  zero requests and writes zero candidates; a failed fetch writes a run event, never a candidate;
  and it never selects a topic.
- **Crawl and acquisition jobs** are `run_queue` work kinds executed by this worker and bounded by
  the same per-run request and disk budgets.
- **Fairness (`RUN-08`)** applies to monitoring items as well; a background feed check must not
  starve an active project's research steps.

---

## 3. Step contract changes

| Contract | Current | Target |
|---|---|---|
| Inputs | `StepContext(engine, task, step)` | add `claim_owner`, `lease`, `run_queue_id` |
| Output | dict, compacted | unchanged; add optional `checkpoint` cursor for resumable loops |
| Halt | `StepHalt(status, reason, gate)` | unchanged; add `retry_after` |
| Timeout | none | `step.timeout_seconds` default 300, external 600 |
| Idempotency | `step.idempotency_key(payload)` | include project id, step code, input hash; store in queue |
| Provenance | task output payload | extend the existing `llm_calls` row with prompt fingerprint and output sha256 when an agent ran; no second agent-run table |

Handlers that loop over pages (providers, extraction) must persist a cursor in the task checkpoint so a reclaim resumes rather than restarts. Today some adapters cap pages; that cap is the cursor.

---

## 4. Recovery matrix

| Failure | Detection | Recovery |
|---|---|---|
| Process killed | lease expiry | reclaim, reset task to `PENDING`, attempt++ |
| Worker thread exception | catch in worker | release claim, mark task `FAILED` or retry per policy |
| Step hangs | lease not renewed | reclaim after lease expiry; handler may still run, so handlers must be interruptible or idempotent |
| SQLite busy | `busy_timeout` | retry claim; never retry a handler on `busy` |
| Gate approved but crash before enqueue | startup reconciliation | scan gates approved with no successor; enqueue |
| Run row `RUNNING`, no queue rows | startup reconciliation | park `PAUSED` with a clear reason; never fabricate completion |
| Disk full | write failure | mark run `FAILED`, preserve existing data, surface diagnostics |
| Model backend down | provider error | retry per step policy; after max attempts, `FAILED` with reason |

Startup reconciliation is a new `repair_consistency()` that runs after `recover_stale()` and is idempotent.

---

## 5. What not to build

- no Redis, Celery, RQ, Dramatiq, Kafka;
- no separate scheduler service;
- no distributed locks;
- no background thread per step (bounded worker pool only);
- no automatic resume after a crash without a human "resume" action (current product rule: a restart is not consent);
- no automatic retry of paid steps without a fresh budget check.

`HEARTBEAT_STALE_SECONDS` is currently unused; it becomes the reclaim threshold (or is removed in favour of lease expiry). Do not leave both.

---

## 6. Tests required

| Test | Type | Asserts |
|---|---|---|
| `test_claim_is_exactly_once` | integration, two sessions | one winner, one `None` |
| `test_two_processes_do_not_double_run` | subprocess test | one execution count |
| `test_lease_reclaim_after_kill` | integration | task `PENDING`, attempt incremented |
| `test_heartbeat_extends_lease` | unit | claim survives beyond initial lease |
| `test_gate_park_releases_claim` | unit | queue row not `claimed` |
| `test_approval_enqueues_successor_once` | integration | one successor, idempotent on repeat |
| `test_cancel_during_step` | integration | step finishes, no next step |
| `test_paid_step_prechecked_before_enqueue` | unit | no chargeable request without approval |
| `test_budget_halt_pauses_project` | integration | other projects continue |
| `test_restart_parks_and_resume_continues` | integration | no duplicate completed steps |
| `test_worker_threads_do_not_share_session` | unit | session per claim |
| `test_step_timeout_marks_failed` | integration | no stuck `RUNNING` |

A subprocess test is mandatory: in-process tests cannot prove cross-process exclusion.

---

## 7. Migration impact

- Additive `CREATE TABLE run_queue` (+ indexes) and optionally `run_events`.
- No column changes to `research_tasks` or `flow_runs`; use existing `checkpoint`, `error_log`, `attempts`.
- Backfill: on first start, no queue rows; existing `PENDING` tasks are enqueued by `plan()`.
- Rollback: leave tables in place; the old runner ignores them. This keeps downgrade safe.
- Backup: take a database copy before the migration (existing backup service).

---

## 8. Backlog items

| ID | Priority | Current state | Exact change | Depends | Risk | Test | Acceptance | Effort | Migration |
|---|---|---|---|---|---|---|---|---|---|
| W-01 | P0 | `_spawn` process-local | add `run_queue`, atomic claim, conditional task transition | W-02 | medium | exactly-once + subprocess | two processes cannot double-run | 5 d | additive |
| W-02 | P0 | no lease reads | lease/heartbeat/reclaim maintenance thread | — | medium | reclaim tests | killed worker recovered once | 3 d | additive |
| W-03 | P0 | no step timeout | `timeout_seconds` on step, enforce in worker | W-01 | low | timeout test | no stuck `RUNNING` | 1 d | none |
| W-04 | P0 | sync `/pipeline/run` | enqueue + 202 with run id; keep sync mode behind explicit flag | W-01 | medium | route + queue test | HTTP returns without executing | 2 d | none |
| W-05 | P0 | gate spawn best-effort | enqueue successors transactionally | W-01 | medium | approval idempotency | one successor | 2 d | additive |
| W-06 | P1 | no consistency repair | `repair_consistency()` on startup | W-01 | low | crash sim | no orphan `RUNNING` | 2 d | none |
| W-07 | P1 | request ceiling per object | per-run request budget in queue | W-01 | low | budget test | ceiling survives gateway churn | 1 d | none |
| W-08 | P1 | no worker CLI | optional `worker` entry point, same claim | W-01 | low | subprocess | safe alongside API | 1 d | none |
| W-09 | P2 | fairness incidental | round-robin tiebreak if contention observed | W-01 | low | benchmark | measured only | 1 d | none |
| W-10 | P2 | heartbeat constant unused | remove or wire `HEARTBEAT_STALE_SECONDS` | W-02 | low | grep/test | no dead constant | 0.5 d | none |

Effort assumes one engineer familiar with the codebase; it is an estimate, not a commitment.
