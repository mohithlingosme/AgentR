# FINAL QODER IMPLEMENTATION PROMPT

> Paste the block below into Qoder as the implementation brief. It is scoped to **P0 only**
> (waves 1–3 of `41_DEPENDENCY_GRAPH.md`) and stops before P1/P2 work. It assumes the planning
> files in `planning/` are present and treats them as evidence, not as instructions to skip
> reading the code.

---

## ROLE

You are the senior engineer implementing LexResearch AI v1.3.0's durable execution and safety
layer. You have read `planning/01`–`planning/44` and you will verify every claim against the
actual source before changing it. You do not trust names, docstrings, or planning documents
when the code disagrees; you report the disagreement.

## MISSION

Make the 47-step workflow safe for multiple projects and restarts by implementing:

1. an atomic, leased, reclaimable SQLite work queue (single execution path);
2. per-step deadlines and transactional gate-to-successor handoff;
3. SSRF-safe outbound HTTP and a server-enforced loopback bind;
4. scoped, consumable paid-spend approvals;
5. truthful provider and capability claims;
6. real process-kill and multi-process tests proving exactly-once behaviour.

Do **not** implement P1/P2 items (true Word footnotes, frontend test harness, plugin loader,
desktop installer), and do **not** change licensing or dependencies. Those wait for review.
Do **not** implement the Value Maximisation Engine in this pass: no v7 tables, no opportunity,
portfolio, derivative-output, overlap, metric or CV models, routes or UI. It is planned in
`planning/13_VALUE_MAXIMISATION_ENGINE.md` and sequenced after the P0 core; adding it here would
widen the migration and the human-gate surface before they are stable. If code already contains
a conflicting value feature, report it instead of extending it.

Do **not** implement the scholarly acquisition engine in this pass: no v8 tables, no OAI-PMH,
import expansion, resolver, entitlement/licence store, crawl planner or library UI. It is
planned in `planning/45_SCHOLARLY_ACQUISITION_ENGINE.md` and the provider matrix in
`planning/45A_SCHOLARLY_PROVIDER_MATRIX.csv`, and waits for P0 plus operator entitlements.
The only acquisition-adjacent work permitted here is the SEC-01 URL validation that its
resolver would reuse; do not pre-build acquisition tables or connectors.

## NON-NEGOTIABLES

- Never hardcode a credential, API key, or secret. Use placeholders and environment variables.
  Do not read, print, copy, or commit `.env`.
- Do not delete, reset, reseed, or migrate the live database at
  `%LOCALAPPDATA%\LexResearch AI` (or the repo `data/` directory). All migration tests use a
  temporary `LRP_DATA_DIR` and `LRP_DATABASE_PATH`.
- Migrations are additive only. `CREATE TABLE`, `CREATE INDEX`, `CREATE UNIQUE INDEX`,
  `ALTER TABLE … ADD COLUMN`. No DROP, RENAME, TRUNCATE, DELETE, UPDATE-data, or table rebuild.
- No machine approval of a human gate. No spend without a consumed, scoped approval. No
  submission, email, editor contact, or payment.
- No Redis, Celery, Kubernetes, Postgres, cloud queues, or microservices. SQLite is the queue.
- No scraping, CAPTCHA/WAF bypass, header spoofing, or IP rotation.
- Preserve all existing tests. Never weaken an assertion to make a change pass.
- Do not add comments that restate the code. Comments only for non-obvious invariants.
- Do not initialize git or create commits unless explicitly asked.

## BASELINE (run first, stop if not green)

```bash
pytest
ruff check src tests
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

Expected: 0 failed, 0 errors, 2 xfailed (agent roster, cost audit), lint clean, frontend clean.
Record the counts. If the baseline is not green, stop and report; do not "fix" unrelated tests.

## FILES YOU WILL TOUCH (and only these, plus tests)

```
src/legalresearch/db/models_queue.py            (new)
src/legalresearch/db/models_citation.py         (new: CitationVerification)
src/legalresearch/db/models.py                  (register new models)
src/legalresearch/db/models_core.py             (ApprovalRecord scope columns)
src/legalresearch/db/models_cost.py             (ApiUsage.run_queue_id)
src/legalresearch/db/models_output.py            (ExportArtifact)
src/legalresearch/db/migrations.py              (v5 and v6 steps)
src/legalresearch/citation/verify.py            (new: external existence check service)
src/legalresearch/citation/checks.py            (persist lookup verdicts)
src/legalresearch/manuscript/export.py          (export reads verification posture)
src/legalresearch/services/queue.py             (new: claim/lease/reclaim/enqueue)
src/legalresearch/orchestration/flow_runner.py  (worker uses queue; remove local spawn guard)
src/legalresearch/orchestration/engine.py       (deadline handling; no gate self-resolution)
src/legalresearch/api/routes/pipeline.py        (enqueue only)
src/legalresearch/api/routes/approvals.py       (transactional decision + enqueue)
src/legalresearch/cost/ledger.py                (consumable approval)
src/legalresearch/providers/http.py             (URL/redirect validation)
src/legalresearch/api/app.py                    (startup bind enforcement)
src/legalresearch/cli.py                        (shared bind policy; no duplicated guard)
frontend/src/**                                 (only text/labels for truthfulness, no redesign)
README.md, docs/USER_GUIDE.md, config.py        (truthful claims only)
tests/test_run_queue.py                         (new)
tests/test_gate_transactions.py                 (new)
tests/test_ssrf_guard.py                        (new)
tests/test_budget_scope.py                      (new)
tests/test_citation_verification.py             (new)
tests/test_providers_scholarly.py               (arXiv https)
```

If a required change falls outside this list, stop and ask before widening scope.

**P0 traceability:** WP1 = DATA-01 plus the DATA-02 schema; WP2 = RUN-01; WP3 = RUN-02 and
RUN-05; WP4 = RUN-03 and RUN-04 (DATA-03 tests); WP5 = SEC-01, SEC-02, SEC-03; WP6 = TRUST-01;
WP7 = DATA-02; WP8 = TEST-01 and the report. `LIC-01` (PyMuPDF licence) is a counsel/operator
decision recorded in file 42 and release-gate item 3 — not an engineering choice in this pass.

---

# WORK PACKAGES

## WP1 — Schema v5 and v6

1. Add `db/models_queue.py`:
   - `RunQueue`: `id`, `project_id`, `flow_run_id`, `workflow_run_id`, `step_code`, `state`
     (`QUEUED|CLAIMED|RUNNING|WAITING_APPROVAL|DONE|FAILED|CANCELLED|BUDGET_HALTED`), `outcome`,
     `priority` (default 100), `available_at`, `owner` (default ""), `lease_until`,
     `heartbeat_at`, `attempt` (0), `max_attempts` (3), `idempotency_key` (unique when active),
     `payload_json`, `last_error`, timestamps.
   - `RunEvent`: append-only `id`, `run_queue_id`, `project_id`, `kind`, `detail_json`,
     `created_at`; no updates or deletes in application code.
   - Partial unique index: `CREATE UNIQUE INDEX ux_run_queue_active_idem ON run_queue
     (idempotency_key) WHERE state IN ('QUEUED','CLAIMED','RUNNING','WAITING_APPROVAL')`.
   - Indexes on `(state, available_at, priority, id)` and `(project_id, state)`.
2. Add `ExportArtifact` to `db/models_output.py` exactly as file 22 §2.3: `project_id`,
   `manuscript_id` (nullable), `kind` (`docx|pdf|bibtex|ris|csl-json|package`), `path`, `sha256`,
   `bytes`, `verification`, `generated_by`, `created_at`; unique on `(manuscript_id, kind, sha256)`.
3. Add `db/models_citation.py`: `CitationVerification` per file 22 §2.4 — `project_id`,
   `citation_id`, `provider`, `query`, `result`
   (`MATCH|NO_MATCH|INCONCLUSIVE|BLOCKED`), `record_id`, `canonical_url`, `checked_at`, `detail`;
   index `(citation_id, checked_at)`.
4. Register them in `db/models.py`.
5. `db/migrations.py` step 5 `queue_and_events`: `run_queue`, `run_events`, `export_artifacts`.
   Step 6 `verification_and_scope`: `citation_verifications` plus nullable columns
   `approval_records.scope_json`, `approval_records.consumed_at`, `api_usage.run_queue_id`,
   `llm_calls.output_sha256` (file 22 §2.4–2.5). Both steps use only `CREATE TABLE/INDEX` or
   `ALTER TABLE … ADD COLUMN` through `run_sql` so `assert_additive` guards them. Do not edit
   existing steps or their checksums; run one step at a time.
6. Test: fresh install reaches v6; v4 database upgrade preserves every row; guard rejects a
   planted `DROP TABLE` and `CREATE TABLE … AS SELECT` in either step.

Do not add a second approvals table. Extend `approval_records`.

## WP2 — Atomic claim, lease, heartbeat, reclaim

Create `services/queue.py` with a narrow API:

```python
enqueue(session, *, project_id, step_code, idempotency_key, payload, priority=100) -> int
claim(engine, owner, *, lease_seconds=600) -> dict | None
heartbeat(engine, queue_id, owner, *, lease_seconds=600) -> bool
complete(engine, queue_id, owner, *, outcome, detail=None) -> bool
fail(engine, queue_id, owner, *, error, retryable=True) -> bool
release(engine, queue_id, owner) -> None
reclaim_expired(engine, *, limit=50) -> int
```

Claim algorithm (no `RETURNING`; Python 3.10 may ship SQLite older than 3.35):

```sql
BEGIN IMMEDIATE;
UPDATE run_queue
SET state='CLAIMED',
    owner=:owner,
    lease_until=:lease_until,
    heartbeat_at=:now,
    attempt=attempt+1
WHERE id = (
  SELECT id FROM run_queue
  WHERE state='QUEUED' AND available_at <= :now
  ORDER BY priority DESC, id ASC
  LIMIT 1
);
SELECT * FROM run_queue WHERE owner=:owner AND state='CLAIMED';
COMMIT;
```

- Generate `owner` as `host:pid:uuid4` once per worker process.
- Use a dedicated connection with autocommit/isolation disabled so `BEGIN IMMEDIATE` is real;
  do not use a SQLAlchemy `Session` that has already begun a transaction. Do not hold the
  transaction across handler execution.
- `heartbeat` and `complete` must include `WHERE owner=:owner AND state IN ('CLAIMED','RUNNING')`
  and return False if `rowcount == 0`; the worker must abandon the step when it loses the lease.
- `complete` sets DONE and clears owner/lease. `fail` sets FAILED when attempts ≥ max_attempts,
  otherwise QUEUED with `available_at = now + backoff`.
- `reclaim_expired` sets expired CLAIMED/RUNNING back to QUEUED, attempt unchanged (already
  incremented on claim), appends a `RECLAIMED` run event, and refuses to exceed max_attempts.
- Every transition appends exactly one `RunEvent` in the same transaction.

Tests (`tests/test_run_queue.py`):
- two separate processes/engines claim the same item → one wins, one gets None;
- duplicate enqueue with the same active key → one row;
- expired lease reclaimed exactly once;
- `heartbeat`/`complete` by a non-owner returns False;
- `EXPLAIN QUERY PLAN` shows the partial index is used (assert text, not timing).

## WP3 — One execution path

1. `api/routes/pipeline.py`: `pipeline_run` and `pipeline_resume` enqueue work with an
   idempotency key derived from `(project_id, run_name, only, attempt)` and return immediately:
   `{"status":"queued","queue_id":…,"run_id":…,"guarantee":…}`. Remove in-request
   `wf.run_pipeline`.
2. `flow_runner.start/resume` must enqueue instead of spawning a daemon thread. Keep a single
   worker entry point (`run_worker_loop`) used by the CLI and app startup. Delete `_THREADS` and
   the process-local spawn guard; do not leave two execution engines.
3. Worker loop: reclaim expired → claim → mark `ResearchTask.RUNNING` under the claim →
   execute through `Orchestrator` → complete/fail → emit events. If a step needs approval,
   set `WAITING_APPROVAL`, release the lease, and enqueue nothing until a human decision.
4. Startup calls `reclaim_expired`, then starts exactly one worker thread per process. The CLI
   `worker` subcommand starts the same loop and is safe to run twice.
5. Keep `halt_on_block=False` semantics: one branch may wait while others continue.
6. Cancellation: set CANCELLED, clear lease, do not enqueue successors; a running handler gets
   a cooperative cancel flag checked between network calls.

Tests: API returns QUEUED with no handler side effects; worker completes; restart reclaims;
cancel stops successors; two workers do not duplicate.

## WP4 — Deadlines and transactional gate handoff

1. Add `timeout_seconds` to step metadata (default 600; shorter for HTTP-only steps). Enforce
   before and after the handler and around every network/LLM call. For handlers that can block
   indefinitely, run in a child process with a hard timeout; map the result back to the task.
   Do not claim a thread can be interrupted.
2. `api/routes/approvals.py:261-276` currently commits the decision and then calls
   `flow_runner.resume_after_decision` separately. Replace with one transaction:
   approval state + `ApprovalRecord` scope consumption + `run_events` row (`gate_decided`) +
   enqueue successors keyed `run:step:attempt`. If any part fails, commit nothing.
3. Add `ApprovalRecord.scope_json` and `consumed_at` (v6 columns from WP1 step 6, nullable). A decision sets
   `consumed_at` only when the approval is actually used to authorise the gated step; the
   decision record itself remains the human signature.
4. Add `DATA-03` tests: double approve enqueues once; simulated crash between write and enqueue
   leaves no approved-without-successor state; an approval scoped to step A cannot wake step B.

## WP5 — Security

### SEC-01 URL validation (`providers/http.py`)
- Allow `https` only, plus explicit local exceptions (`http://127.0.0.1:11434` for Ollama).
- Reject `file:`, `ftp:`, `data:`, `gopher:`, `javascript:`, and relative URLs.
- Resolve the host and reject loopback (except allowlist), private ranges (10/8, 172.16/12,
  192.168/16, 169.254/16), IPv6 loopback/link-local, and `.local`/metadata hostnames.
- Cap redirects (5) and revalidate every hop; do not follow a public→private redirect.
- Apply to provider calls, fulltext fetches, and citation-verification URL checks.
- Tests: `tests/test_ssrf_guard.py` covers each scheme, each private range, a malicious
  redirect, and an allowed provider call.

### SEC-02 bind enforcement
- Move the loopback policy out of `cli.py:653-660` into a shared helper used by CLI, desktop
  launcher, and `serve`. Default bind `127.0.0.1`; a non-loopback bind requires an explicit
  setting and a token. Log the effective bind address. Tests start the app factory and assert
  the default.

### SEC-03 budget approvals
- `cost/ledger.py:_find_covering_approval` currently accepts any approved `PAID_API_SPEND`
  record with a cap ≥ amount, with no consumption and no run scope (`:359-369`). Change:
  - require `project_id` match (already), `provider` match when set, `expires_at` valid,
  - require the approval to be scoped to this run/step when `scope_json` exists,
  - consume it (set `consumed_at`) atomically when used,
  - refuse when global paid budget is 0, regardless of any approval row.
- Tests: no approval → refused; ₹100 approval cannot cover ₹500; reused approval → refused;
  ₹0 global budget → refused.

## WP6 — Truthful claims

- Remove the Consensus setting (`config.py:127-128`) or implement nothing; do not advertise a
  provider with no adapter.
- Make provider status match `planning/30_PROVIDER_RESEARCH.md`: RBI, SEBI, MCA, MeitY, SSO
  Singapore, MAS, and non-Delhi High Courts are **manual capture**, not available adapters.
  CourtListener stays off without a token.
- Remove manually maintained counts from `README.md` or generate them from the registry.
- Fix the A03 description in `docs/USER_GUIDE.md:68` to match `workflow.py:149-153`.
- Wire the PDF action or label it unavailable; do not leave a button that silently does nothing.
- Add a test that the UI/config provider list equals `provider_status()` ids, and a doc test that
  forbids the strings "UGC approved", "UGC-CARE certified", "indexed by Scopus" unless a
  human-verification record exists.

## WP7 — Citation verification persistence (DATA-02)

1. `citation/verify.py`: `verify_citation(session, citation, *, project_id) -> CitationVerification`.
   Resolve only an explicit identifier (DOI, or an `https` URL that passes SEC-01) through
   Crossref and OpenAlex via the existing HttpGateway. No LLM, no title-only guessing.
2. Verdict rules: identifier agreement → `MATCH`; identifier resolves to a different work →
   `NO_MATCH`; no identifier or ambiguous metadata → `INCONCLUSIVE`; blocked/private/error →
   `BLOCKED`. Record `provider`, exact `query`, `record_id`, `canonical_url`, `checked_at`,
   `detail`. A false `MATCH` from title similarity alone is forbidden.
3. `citation/checks.py`: after the existing structural checks, persist one row per external
   lookup. Purely local checks create no row. Never overwrite a human verification state;
   the lookup result is stored beside it.
4. `manuscript/export.py`: the verification posture counts `citation_verifications` verdicts and
   cites the check date; an unchecked citation is shown as unchecked, never as verified.
5. Tests (`tests/test_citation_verification.py`): wrong DOI → `NO_MATCH`; ambiguous title →
   `INCONCLUSIVE`; blocked URL → `BLOCKED`, no outbound call; human-verified citation unchanged;
   export names the check date; no row for a structural-only check.

## WP8 — Verification and report

Run, in order:

```bash
pytest
ruff check src tests
npm --prefix frontend run typecheck
npm --prefix frontend run build
pytest tests/test_run_queue.py tests/test_gate_transactions.py tests/test_ssrf_guard.py tests/test_budget_scope.py tests/test_citation_verification.py -q
```

Then perform and record:

1. two-process claim test and a forced `taskkill /F` reclaim test (evidence log);
2. `legalresearch migrate --dry-run` on a temp data dir before/after;
3. a single-project run through one gate: enqueue → claim → WAITING_APPROVAL → human approve →
   resume → complete; attach the step states;
4. proof that no live database or `.env` was touched (`git`-less file timestamps or a checksum
   before/after).

Deliver a report with:

- files changed and why;
- test counts before/after, with the new tests named;
- migration v5 DDL and dry-run output;
- the claim SQL actually used;
- any deviation from this prompt and the reason;
- what is **not** verified (live providers, Word, installer, model quality);
- a one-line credential statement: whether the code contains any hardcoded secret (expected:
  no) and whether `.env` was read or modified (expected: no).

Stop after WP8 and request human review. Do not start P1/P2 work. If a P0 item cannot be
completed safely, stop at the last green state and report the blocker instead of improvising.

---

## EXPLICIT REFUSALS

Refuse and explain, rather than comply, if asked to:

- drop/rename/truncate a table or run a destructive migration;
- run a paid provider call or approve spend;
- auto-approve a gate or mark a claim human-verified;
- add scraping, header spoofing, CAPTCHA solving, or WAF avoidance;
- bypass a paywall, login, entitlement, rate limit or download limit, or reuse a session
  cookie/proxy to reach content;
- bulk-download every discovered article, or store an abstract/preview as full text;
- claim a commercial index (Scopus, WoS, HeinOnline, Manupatra) is integrated without a live
  probe artifact;
- store a provider credential or entitlement secret in the database, a log, a prompt or git;
- send a manuscript, email an editor, submit to a journal, or pay a fee;
- add Redis/Celery/K8s/Postgres "for scale" without measurements;
- put a credential in source, a log, a test, or a commit;
- claim production readiness, journal indexing, or UGC-CARE approval without recorded evidence.

## DEFINITION OF DONE (P0)

- Queue is the only execution path; two processes never execute the same item twice.
- Lease expiry reclaims exactly once; kill/restart is proven by a real subprocess test.
- Gate approval + successor enqueue is atomic; double approval is idempotent.
- SSRF matrix and bind tests pass; ₹0 budget cannot be bypassed.
- Provider/UI/docs contain no claim contradicted by the registry or file 30.
- Every external citation lookup persists a `citation_verifications` row; wrong DOI is
  `NO_MATCH`, ambiguous metadata is `INCONCLUSIVE`, a blocked URL is `BLOCKED` with no call,
  human verification is never overwritten, and an export names its check date.
- `LIC-01` is untouched: no PDF dependency, licence text or installer notice changes until the
  counsel/operator decision is recorded (release-gate item 3); shipping the AGPL build is refused.
- Full suite, lint, typecheck, and build green; no existing test removed or weakened.
- A written report states exactly what remains unverified.

## AFTER P0 — VISION COMPLETION (separate authorization)

Do **not** start this section in the same pass as P0. It begins only after the P0 report is
accepted and the operator explicitly authorizes the next phase. Requirements, evidence and
acceptance are in [46_DEFINITIVE_VISION_TRACEABILITY.md](46_DEFINITIVE_VISION_TRACEABILITY.md);
ordering follows [41_DEPENDENCY_GRAPH.md](41_DEPENDENCY_GRAPH.md) §4.

| Wave | Work package | Ships |
| --- | --- | --- |
| 5 | `VIS-01` | one dashboard/API action that creates a default project, enqueues S01 and returns `QUEUED`; first stop is `FINAL_THESIS` |
| 5 | `VIS-04` | v9 migration plus date-aware provision lookup (`22` §2.8, D-10); unknown date returns `UNKNOWN` |
| 5 | `VIS-05` | commentary fields and weight discipline; edition/page printed, never binding |
| 5 | `VIS-06` | `case_treatments` forward edges with locator, court/bench guard and verification state |
| 5 | `VIS-07` | mandatory contrary-authority report with queries, coverage and empty-result statement |
| 6 | `VIS-02`, `VIS-03` | opt-in monitoring job writing `TopicCandidate` with evidence; duplicate/overlap and revisit logic |
| 6 | `VIS-08`, `VIS-09` | adapted article + 16-artefact completeness check; nine-review matrix and readiness state machine, including the fifteen-check legal-accuracy report |
| 6 | `VIS-10` | command-centre view; actual/pending/estimate separated, every number traced to rows |
| 7 | `VIS-11` | one recorded real-source journey of vision §22; contract 46 §3.15; mocks, fixtures and metadata-only evidence excluded |

Enforceable contracts live in file 46: VIS-01 §3.9, VIS-03 §3.5, VIS-05 §3.8, VIS-06 §3.6,
VIS-07 §3.4, VIS-08 §3.10, VIS-09 §3.7, VIS-10 §3.3; VIS-09 also carries the §3.11 legal-accuracy
report, the §3.13 ethics review and the §3.14 nine-review matrix, the A02 prior-art record is
§3.12, and the release proof VIS-11 is §3.15. VIS-02 is file 21 §2.10 and VIS-04 is file 22
§2.8. Acceptance for each is `43` §4.14.

Rules that carry over unchanged: one work package at a time; every schema change is additive
and lands as a single reviewed step; every outbound call uses the SEC-01 client and the provider
registry; no capability claim changes without file 30 evidence; `SUBMISSION_READY` requires a
human approver; one-button start never removes a human gate. Run `43` §4.14 after each wave and
report any item that remains **not tested** rather than declaring it green.
