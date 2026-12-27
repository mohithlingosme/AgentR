# Automation architecture

## 1. One start, one run

```
Browser (React)                    FastAPI /api/v1                    SQLite (WAL)
─────────────────                  ─────────────────                  ────────────
Overview ▸ START  ──POST /flow/start──▶ flow service ──INSERT──▶ flow_runs (unique active slot)
                                              │                  run_queue (one chunk per row)
                                              │
                                              ▼
                                        queue worker (one per process)
                                        reclaim → claim → execute → settle
                                                   │
                                                   ▼
                                        directed.advance()
                                                   │  phases: topic → protocol → target →
                                                   │  research → synthesis → manuscript → package
                                                   ▼
                                        Orchestrator.run()  ── tasks, checkpoints, gates ──▶ research_tasks
                                                   │
                          ┌────────────────────────┼─────────────────────────┐
                          ▼                        ▼                         ▼
                   discovery (threads)        legal collection          LLM gateway
                   per-provider workers       free providers            local / declared-free hosted
```

`POST /flow/start` is idempotent for a project: an existing active run is returned with
`created=false`. The run row and its queue chunk are the durable units; the worker process can
die without losing either.

`POST /projects/{id}/pipeline/run` and `/pipeline/resume` only enqueue: they return
`{"status": "queued", "queue_id": …, "run_id": …}` and name the row, never a summary of work
that has not happened yet. The same single worker loop executes both kinds of request.
`legalresearch run` and `legalresearch resume` enqueue through the same
`services/pipeline_requests.py` call and then drain the queue in the foreground (bounded by
`--wait`), so a terminal invocation and a browser click travel the identical execution path.

## 2. Durable execution

- `flow_runs.status ∈ QUEUED, RUNNING, WAITING_HUMAN, PAUSED, FAILED, CANCELLED, COMPLETED`.
- Every chunk is a `run_queue` row keyed by `(run id, chunk index)`, claimed under a lease.
  `reclaim_expired()` returns a dead worker's lease to the queue; `recover_stale()` parks the
  interrupted run as `PAUSED` with "interrupted by a process restart; resume to continue", and
  the reclaimed chunk then settles without advancing the paused run.
- A queued chunk or pipeline request whose lease expires is retried within the row's attempt
  budget with exponential backoff; exhaustion marks the row `FAILED` and, for a flow, the run.
- Cancellation is a flag checked before every chunk; it also cancels any chunk still waiting in
  the queue. A handler that is already running asks the same flag between HTTP and model calls
  (re-read at most twice a second), so it unwinds at the next call boundary. The interrupted
  step is recorded `BLOCKED`, not failed. The run finishes as `CANCELLED`.
- Step deadlines: each attempt receives `timeout_seconds` (default 600). The remaining budget
  is clamped into every HTTP, robots and model call, so no single call can outlive the step;
  an overrun is recorded as a timeout and retried within the attempt budget. Pure computation
  is checked before and after the handler but not interrupted — a Python thread cannot be
  pre-empted, and no handler in this codebase makes an unbounded call.
- A human gate decision calls `resume_after_decision(project_id)` so the run continues without
  a second click.
- Step state lives on `research_tasks`: status, attempts, `error_log` (last 20), and a JSON
  `checkpoint`. Completed steps are never re-executed.

### Retry policy

- HTTP: `provider/http.py` retries transient statuses with `2^n × backoff_base`, honouring
  `Retry-After`; the per-run ceiling defers without failing.
- Step: `2^attempts × 2 s`, capped by jitter factor 1.0–1.5, recorded as
  `next_retry_after_seconds` (nominal) and `retry_at` (epoch). `Orchestrator.ready()` excludes
  a step until `retry_at`; `Orchestrator.run()` waits for the earliest deferred retry instead
  of spinning. After `max_attempts` the task is `FAILED` and optional dependants are skipped.
- Chunk: the flow runner retries a failed chunk with jittered `min(2^errors, 8) s`, then parks
  the run as `FAILED` with the error text.

## 3. Concurrency model (SQLite-aware)

SQLite allows one writer. The design therefore separates network work from database work:

- Discovery creates one worker per provider (`LRP_DISCOVERY_WORKERS`, default 4). Each worker
  owns a **session-less** `HttpGateway`, which writes only to the on-disk response cache and
  appends `ApiUsage` objects to an in-memory log.
- The main thread consumes finished providers in plan order: it persists the usage rows, calls
  `ingest.ingest_response` (dedup + upsert), writes the search log, and checkpoints the pair.
- A shared thread-safe `CallCounter` enforces one per-run request ceiling across workers.
- Provider pacing is process-wide and per host: `_throttle()` reserves a host slot under a lock
  and sleeps outside it, so provider A's 1.2 s interval never delays provider B.
- The UI polls (`usePoll`) only while the run is live at a 4 s interval; no busy loop.

## 4. Budget and credentials

- `CostController.precheck` runs before every outbound request and LLM call.
- `CostClass`: FREE / FREE_KEY_REQUIRED / OPTIONAL_PAID / PAID / HUMAN / LOCAL. Paid classes
  are refused while `allow_paid_apis=false`; the shipped configuration sets a ₹500 project
  budget (compiled fallback ₹200); paid API
  budget is ₹0 by default.
- A hosted model is only admissible when `LRP_OPENAI_COMPATIBLE_FREE_TIER=true` (declared
  no-cost). Manuscript text still requires `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=true`
  **and** an approved `EXTERNAL_MODEL_UPLOAD` gate.
- Secrets come from `.env` only; usage rows and error text are masked (`mask_url`,
  `mask_text`).

## 5. Integrity boundaries

- Gate steps (A01–A08) require a named human; machine actors get `403 human_actor_required`.
  The platform never approves a gate itself.
- Verification statuses are separate from `COMPLETED`: a source is not "verified" because a
  step ran. Evidence claims start PENDING and cannot be machine-verified.
- External acts (contact, submission, payment) exist only as gate steps and are never
  executed by code.
- Machine findings and human verification are labelled differently in every report.

## 6. Known architectural limits

- No per-step wall-clock timeout; a hung handler relies on its own network timeouts.
- Heartbeats are per chunk, not per stage-fraction.
- No dedicated local-model generation mutex across projects (only `LRP_FLOW_CONCURRENCY`).
- S11/S11b citation-harvest and full-text retrieval remain sequential.
