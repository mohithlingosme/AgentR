# 20 — Target Architecture

**Principle:** evolve the existing modular monolith. Do not replace it with a distributed system to solve a single-workstation problem.

---

## 1. Architecture drivers

| Driver | Implication |
|---|---|
| Local-first, one operator, Windows | keep one process and one SQLite database |
| Multiple projects in parallel | safe concurrent execution, not horizontal scale |
| Autonomy with human truth gates | orchestration must park and resume, never self-approve |
| Research integrity | provenance, locators and refusal are first-class data |
| Zero-spend default | every outbound call passes one gate |
| Additive-only data | schema evolves without destructive rewrites |
| Slow CPU-only models | work must be resumable and time-bounded |
| No infrastructure budget | no Redis, Celery, Kubernetes or managed queue |

**Explicitly rejected for this release**

| Option | Why rejected now |
|---|---|
| Redis + Celery | adds a second datastore and broker for ≤2 concurrent local runs; no evidence of need |
| PostgreSQL | single-user local data; migration would be destructive to the current store |
| Kubernetes / microservices | operational cost far exceeds the workload |
| Cloud job service | violates local-first and creates a data-egress surface |
| Server-side Word automation | Microsoft explicitly does not support it |

These may become appropriate only with evidence of multi-user, multi-machine demand. That evidence does not exist in this repository.

---

## 2. Target component model

```
┌──────────────────────────────────────────────────────────────────┐
│ Desktop shell (pywebview / WebView2, Edge --app fallback)        │
│  React 19 SPA — 17 tabs + Queue / Inbox / Audit / Deadlines      │
│  + Portfolio / Opportunities / Outputs                           │
└───────────────┬──────────────────────────────────────────────────┘
                │ /api/v1 (loopback, optional API key)
┌───────────────▼──────────────────────────────────────────────────┐
│ FastAPI application                                              │
│                                                                  │
│  API layer        routers, signed-actor dependency, audit        │
│  Application      project, planning, literature, legal, evidence │
│                   citation, manuscript, journals, publication    │
│                   value, portfolio, outputs (new)                │
│  Orchestration    workflow, engine, directed flow                │
│                   RunCoordinator (new)                           │
│  Gateways         HttpGateway, LLMGateway, CostController        │
│  Registries       providers, step handlers, exporters, agents    │
└───────────────┬──────────────────────────────────────────────────┘
                │ SQLAlchemy 2, BEGIN IMMEDIATE for claims
┌───────────────▼──────────────────────────────────────────────────┐
│ SQLite (WAL)                                                     │
│  existing 42 declared tables                                     │
│  + run_queue / run_events / export_artifacts                     │
│  + opportunity_assessments / research_outputs                    │
│  + output_overlap_checks / portfolio_metrics / profile_entries   │
│  + schema_migrations (existing)                                  │
└──────────────────────────────────────────────────────────────────┘
```

### 2.1 New orchestration component: `RunCoordinator`

Responsibilities:

- own the durable queue and the worker pool;
- atomically claim a runnable task;
- write leases and heartbeats;
- reclaim expired leases exactly once;
- enforce per-step timeouts;
- publish run events for the UI;
- refuse to start a second coordinator for the same database unless a lease proves the first is dead.

It replaces the ad-hoc `_THREADS` dictionary and the unguarded synchronous `/pipeline/run` execution path. `/pipeline/run` becomes a request to enqueue, not a request to execute.

### 2.2 New data components

| Component | Purpose |
|---|---|
| `run_queue` | one row per runnable unit: project, task, priority, state, available_at, owner, lease_until, heartbeat_at, attempt, idempotency_key |
| `run_events` | append-only event stream: enqueued, claimed, heartbeat, completed, failed, parked, resumed, cancelled |
| `export_artifacts` | produced files, kind, path, sha256, verification state |
| `llm_calls` (existing, extended) | agent, prompt fingerprint, model, backend, tokens, cost, output sha256 — **no second agent-run table** |
| `approval_records` (existing, extended) | `scope_json` and `consumed_at` for scoped, single-use approvals — **no second approvals table** |

Leases live on the `run_queue` row rather than in a separate table: one claim updates one row,
which keeps the claim transaction short and avoids a join on the hot path. All are additive
migrations; no existing column is renamed or dropped.

### 2.3 Event flow

```
Start research
  → create FlowRun
  → enqueue first phase chunk
  → worker claims lease (atomic)
  → engine executes one bounded chunk
  → emit run_event per step
  → gate? park + emit run_event (waiting_approval)
  → human decision + emit run_event (gate_decided)
  → enqueue next chunk
  → repeat until phase complete or blocked
```

The UI reads events and snapshot state; it never infers state from thread existence.

### 2.4 Value and portfolio module

The value engine is a normal application module, not a scheduler or a second workflow engine.

| Responsibility | Implementation |
|---|---|
| Canonical opportunity register | extend `cfp_opportunities`; journal articles stay in `journals` |
| Assessment history | `opportunity_assessments`, immutable per method version |
| Portfolio class | columns on `research_projects`, human-confirmed |
| Dashboard | derived read model over existing rows plus `portfolio_metrics` |
| Derivative outputs | `research_outputs` + `output_overlap_checks` |
| Profile/CV | `profile_entries`, human-confirmed only |

It never writes a confirmed financial or recognition result. `CONFIRMED` transitions require a
human actor check, like claim verification. The module makes no outbound request of its own;
discovery uses the existing provider gateway and its URL/budget guards.

### 2.5 Scholarly acquisition module

Acquisition is a normal service layer over the existing gateway and queue, not a second crawler
daemon and not a second workflow engine. Design and migration detail live in
[45_SCHOLARLY_ACQUISITION_ENGINE.md](45_SCHOLARLY_ACQUISITION_ENGINE.md).

| Responsibility | Implementation |
|---|---|
| Provider capability truth | extend `ProviderAdapter` attributes (`access_class`, `fulltext_modes`, `requires_entitlement`, `live_verified`); adapter class stays the source of truth — no provider DB table |
| Canonical works | global `scholarly_works` + `work_identifiers` + `source_instances`; project association kept in `research_sources` and `project_work_links` |
| Versions and notices | `publication_versions`, `work_notices`; a published version is never replaced by a preprint |
| Access states | one normalised state per asset; `documents.access_basis` plus `content_access_events` audit |
| Resolver | `services/acquisition/resolver.py` reusing `providers/http.py` after SEC-01; verify DOI or title+year+author, licence, entitlement, hash |
| Licence and retention | `provider_licences`, `provider_entitlements`, `retention_schedules`; entitlements gate class B/C calls |
| Crawl | work items are `run_queue` kinds claimed through RUN-01; `crawl_runs` is a summary, not a job table |
| Extraction | reuse `extraction/` and `safe_files`; JATS/lxml with entities disabled and no network; no second PDF/OCR pipeline before LIC-01 |
| Library UI | read model over canonical works plus project links; shows provenance, version, licence, access and verification state |

It never downloads every discovered item, never bypasses access controls, and never treats an
abstract, preview or metadata row as full text. A crawl is opt-in per project, bounded by
quota, disk and run budget.

### 2.6 Definitive-vision completion components

These close the gaps in [46_DEFINITIVE_VISION_TRACEABILITY.md](46_DEFINITIVE_VISION_TRACEABILITY.md).
They reuse the queue, gates and existing models; none is a new engine.

| Responsibility | Implementation |
|---|---|
| One-button entry (`VIS-01`) | `services/autonomy.py`: create a default project, enqueue S01, return `QUEUED`; the first human pause is `FINAL_THESIS` |
| Opportunity monitoring (`VIS-02`) | a scheduler job that writes `topic_candidates` into a watchlist project with origin URL, check date and basis; opt-in, offline-safe |
| Topic control (`VIS-03`) | duplicate/overlap check over `topic_candidates` and existing projects; rejection and revisit reasons stored |
| Point-in-time law (`VIS-04`) | additive `provision_versions` linked to `statutory_provisions`, with effective ranges; date-aware lookup returns text or `UNKNOWN` |
| Commentary register (`VIS-05`) | commentary fields behind `SourceKind.SECONDARY_COMMENTARY`; never promoted to binding authority |
| Citator (`VIS-06`) | additive `case_treatments` rows linking citing and cited cases, with treatment type, paragraph locator, court/bench guard and verification state |
| Adversarial report (`VIS-07`) | a required synthesis artefact with queries, coverage and empty-result statement |
| Adapted article and package (`VIS-08`) | a second manuscript artefact derived from the master; outlet checklist; package completeness assertion |
| Readiness (`VIS-09`) | a state machine over nine review reports; mandatory failure overrides any score; human approval last |
| Command centre (`VIS-10`) | one frontend view over existing read models; every number traced to rows |

All schema changes are additive and one migration step at a time. No new infrastructure, agent or
scheduler process is introduced.

---

## 3. Concurrency and consistency model

### 3.1 Claim protocol

```
BEGIN IMMEDIATE;
  UPDATE run_queue
     SET state='claimed', owner=?, lease_until=?, heartbeat_at=?
   WHERE id = (
     SELECT id FROM run_queue
      WHERE state='queued' AND available_at <= now
      ORDER BY priority DESC, created_at
      LIMIT 1)
    AND state='queued';
  -- rowcount 0 means another worker won
  UPDATE research_tasks SET status='RUNNING'
   WHERE id=? AND status='PENDING';
COMMIT;
```

If the task update affects zero rows, the claim is released and the worker moves on. This closes the "two processes execute the same task" hole without Redis.

### 3.2 Lease and recovery

- Lease length: 2× the step timeout, with heartbeat every 30 s.
- A worker that cannot heartbeat loses the lease.
- Reclaiming a lease increments `attempt`; the engine's idempotency key prevents duplicate side effects.
- A `RUNNING` task with an expired lease and no live owner is reset to `PENDING`, not fabricated as complete.
- One reclaim owner per row, enforced by the same conditional update.

### 3.3 SQLite settings

- WAL already enabled.
- `busy_timeout` must be set for worker and API connections.
- Write transactions must be short; no handler holds a write transaction while performing network I/O.
- `BEGIN IMMEDIATE` only for claim/reclaim, not for the whole chunk.

### 3.4 Timeouts

| Level | Policy |
|---|---|
| HTTP request | existing 40 s, retries 4 |
| Model call | existing backend timeout |
| Step | new: per-handler timeout class, default 5 min, external 10 min |
| Chunk | new: 15 min |
| Run | no total cap; bounded by steps and gates |

A timed-out step is marked `FAILED` with a reason, not left `RUNNING`.

---

## 4. Security architecture changes

| Control | Current | Target |
|---|---|---|
| URL scheme/host validation | absent | allow only http/https; resolve and block loopback, link-local, private, multicast, metadata ranges |
| Redirects | followed blindly | re-validate every hop; cap hops |
| robots.txt | sparse | fetch, cache, honour; record refusal |
| Bind address | enforced only in CLI | enforce in `create_app()` and desktop shell |
| Stored fulltext fetch | user-settable URL | validate at ingest and at fetch |
| Secrets | env only (good) | unchanged; add secret-scan test |
| Audit | written | add read route and browser |
| Paid approval scope | loose | positive estimate, explicit subject, expiry |
| Local API | optional key | keep optional; document loopback assumption; consider per-session token for desktop |

No new external service is introduced into the trust boundary.

---

## 5. Research-integrity architecture

| Layer | Rule |
|---|---|
| Ingest | store canonical URL, retrieval time, access basis, content hash |
| Extract | preserve page/section locators; mark scanned-without-text |
| Claim | provenance enum; never auto-verify |
| Evidence | quote containment returns matched/mismatch/inconclusive |
| Citation | structural checks; existence checks only via an explicit, recorded lookup |
| Originality | local-corpus similarity; no certificate |
| Manuscript | markers resolve from ledger; unsupported text is flagged |
| Review | machine-derived; no accept |
| Publication | package only; no outbound act |
| Reporting | status vocabulary is exact; skipped ≠ completed |

---

## 6. Frontend architecture

Keep React 19 + Vite + Tailwind. Add:

| Addition | Purpose | Test |
|---|---|---|
| Queue page | cross-project position, state, pause/resume | Vitest + Playwright |
| Decision inbox | approvals + directed decisions in one list | component + E2E |
| Audit browser | read `run_events`/`audit_logs` | E2E |
| Deadline panel | project and CFP dates | unit |
| Gate inventory | declared + conditional, with blocking explanation | E2E |
| Export panel | DOCX/PDF/CSL-JSON/RIS/BibTeX | E2E |
| Portfolio dashboard | class mix, confirmed vs estimated value, outputs | unit + E2E |
| Opportunity register | source, eligibility, amount state, deadline, verification | component + E2E |
| Output planner | audience, purpose, similarity, overlap state | component + E2E |
| Accessibility baseline | keyboard, focus, labels, contrast | axe + manual checklist |

Test stack: **Vitest** for units, **Testing Library** for components, **Playwright** for browser flows, **axe-core** for accessibility. The frontend currently has zero tests; this is a P0 gap, not a polish item.

---

## 7. Packaging architecture

| Concern | Target |
|---|---|
| Installer | signed per-user installer (MSIX or Inno Setup), preserves `%LOCALAPPDATA%` data on upgrade |
| First run | creates data dir, database, migrations, diagnostics |
| Uninstall | never deletes research; offers optional export |
| Updates | versioned, backup before migration |
| Crash handling | logs, recovery on next start, no duplicate work |
| Model | Ollama optional; app works fully without it |
| Fonts | bundle fonts needed for PDF rendering |
| PDF | LibreOffice headless optional bundle, pinned version and isolated profile |

No claim of installability until a clean Windows VM test exists.

---

## 8. Deployment and operational model

- One application process by default, with an embedded worker pool.
- An optional `legalresearch worker --database <path>` process for advanced users; it uses the same claim protocol, so running it is safe.
- The desktop shell starts the API and the coordinator; closing the window requests a graceful drain, then stops.
- Backups run against a consistent snapshot; a migration is preceded by a backup.
- Diagnostics collect versions, provider status and health, never secrets.

---

## 9. Architecture acceptance criteria

1. Two processes against one database cannot execute the same task (test).
2. A killed worker is reclaimed after lease expiry with no duplicate step result (test).
3. A pending gate is visible in one inventory and blocks the phase it claims to block (test).
4. Every outbound request passes URL validation and the budget gate (test).
5. Every export is reproducible from stored rows and carries verification state (test).
6. The frontend has smoke, queue, gate and export E2E tests (test).
7. A clean Windows install, upgrade and uninstall work (manual evidence).
8. No new infrastructure dependency is added without a written justification (review gate).
9. No opportunity amount, income, award, acceptance or CV entry can reach `CONFIRMED` without a named human actor and a source (test).
10. A derivative output cannot be marked ready while its overlap/disclosure check is unchecked or conflicting (test).
11. Confirmed income, reported pending income and estimated value are stored and rendered as distinct states, never summed (test).
12. A provider's displayed integration/access state matches its capability manifest and a probe artifact; no title-only merge creates one work (test).
13. A licensed asset cannot be stored without an active entitlement, and a restricted or failed retrieval stays visibly restricted (test).
14. A judgment or statute cannot be stored as an academic article (test).
15. No readiness state, review matrix or originality conclusion is produced from missing, `NOT_RUN` or unreplayable evidence; each traceable review stage refuses rather than scores (test) — [46_DEFINITIVE_VISION_TRACEABILITY.md](46_DEFINITIVE_VISION_TRACEABILITY.md) §3.11–§3.14.

If any of these fails, the architecture is not ready for the v2 label.
