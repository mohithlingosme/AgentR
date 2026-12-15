# 40 — Prioritised Implementation Backlog

**Status:** planning only. No item below has been implemented.
**Date:** 2026-12-13
**Sources consolidated:** files 13 (VM-01…VM-12), 21 (W-01…W-10), 22 (D-01…D-09), 23 (P-01…P-07,
renamed PLG-*), 24 (QD-*), 30 (SRC-*), 31 (MSC-*), 45 (SA-*), and feature gaps F-001…F-118 from
file 02.

**ID policy.** Earlier documents used `W-`, `D-`, `P-`, `QD-`, `SRC-`, `MSC-`. In this backlog
`W-` becomes `RUN-`, `D-` becomes `DATA-`, and 23's `P-` becomes `PLG-` to avoid colliding with
product requirement IDs (`PR-`) and priority labels. The "Source" field preserves the old ID
for traceability. No item appears twice.

**Effort unit:** person-days for one experienced engineer, including tests, excluding review
latency. Legal review is called out separately.

---

## 1. Global rules for every item

1. The 679-test baseline must stay green (`CURRENT_TEST_BASELINE.md`); new tests are added,
   none are deleted to make a change pass.
2. No item may weaken: offline default, paid-off default, ₹200 per-paper ceiling, human-only
   gate approval, additive-only migrations, or the credential rule.
3. Every schema change is additive and goes through `db/migrations.py`'s guard.
4. No item may add Redis, Celery, Kubernetes, Postgres, a cloud queue, or a microservice.
5. No item may scrape, bypass a CAPTCHA/WAF, or automate submission/email/payment.
6. UI text changes that remove a false claim are release-blocking, not cosmetic.

---

## 2. P0 — safety, correctness, and truthfulness

P0 means: without it, autonomous multi-project operation or an honest release is not
defensible.

### RUN-01 — Atomic claim, lease, heartbeat, reclaim (queue core)
- **Source:** W-01 + W-02 + W-08 (merge).
- **Current state:** worker threads are process-local (`flow_runner.py:63` `_THREADS`,
  `:125-134` spawn); no row claim anywhere; heartbeat is written (`:402-403`) but never read
  (`HEARTBEAT_STALE_SECONDS` at `:63` is unused); recovery only parks rows (`:275-304`).
  Feature matrix F-006/F-007/F-008.
- **Exact change:** add `run_queue` + `run_events` (DATA-01); claim with
  `BEGIN IMMEDIATE` + conditional `UPDATE … WHERE state='QUEUED' AND (lease_until IS NULL OR
  lease_until < :now)`; owner + lease 600 s, heartbeat 30 s; on expiry, reclaim with
  `attempt+1`; worker is the only executor.
- **Depends on:** DATA-01.
- **Risk:** high — SQLite lock contention, double execution, lost wake-ups. Mitigate with a
  single-claim transaction per item, no long transactions, and the subprocess test in
  TEST-01.
- **Test / acceptance:** two processes claim the same idempotency key → exactly one handler
  invocation; expired lease reclaimed once; killed owner reclaimed after lease; event row per
  transition.
- **Effort:** 6 d. **Migration:** v5 tables only.

### RUN-02 — One execution path: API enqueues, worker executes
- **Source:** W-04 + F-009.
- **Current state:** `POST /pipeline/run` runs the workflow synchronously inside the request
  (`api/routes/pipeline.py:177-205`), while the directed flow uses daemon threads
  (`flow_runner.py:145-222`). Both mutate the same `ResearchTask` rows.
- **Exact change:** `pipeline_run`/`pipeline_resume` create a `run_queue` item and return
  immediately with `run_id`/queue id; remove in-request execution; keep `max_steps` as a
  per-run budget the worker honours.
- **Depends on:** RUN-01, DATA-01.
- **Risk:** medium — API contract change; long-held client expectations of a synchronous
  summary. Return a summary envelope with `state: QUEUED` and a link to run status.
- **Test / acceptance:** API call returns in < 1 s with a queue row and no handler side
  effects; worker completes the run; existing directed-flow tests pass through the queue.
- **Effort:** 3 d. **Migration:** none beyond RUN-01.

### RUN-03 — Per-step deadline without pretending to kill threads
- **Source:** W-03 + F-011.
- **Current state:** no wall-clock limit around a handler (`orchestration/engine.py:410-550`);
  a stuck call holds the claim and blocks the branch.
- **Exact change:** `timeout_seconds` per step definition; enforce before claim, after claim,
  and around every network/LLM call (existing HTTP timeouts already exist); for handlers that
  can block indefinitely, run them in a child process with a hard kill and map
  `TIMED_OUT` back to the task. Do not claim a thread can be interrupted.
- **Depends on:** RUN-01.
- **Risk:** medium — process isolation changes handler state; some handlers assume the
  request session. Restrict subprocess execution to handlers that take serialisable input.
- **Test / acceptance:** fake handler sleeps past deadline → task `TIMED_OUT`, lease released,
  retry policy applied once; normal handlers unaffected.
- **Effort:** 4 d. **Migration:** `timeout_seconds` column or step metadata only.

### RUN-04 — Gate decision and successor enqueue in one transaction
- **Source:** W-05 + F-018.
- **Current state:** approval resolution and flow wake-up are best-effort
  (`flow_runner.py:246-272`); a crash between the two leaves a gate approved with no
  successor.
- **Exact change:** in one transaction write the approval record, the `run_events` row
  (`gate_decided`), and enqueue successors with idempotency key `run_id:step_code:attempt`.
  On any failure, roll back all three.
- **Depends on:** RUN-01, DATA-03.
- **Risk:** medium — duplicate enqueue on client retry; solve with the partial unique index.
- **Test / acceptance:** approving twice enqueues one successor; kill between write and commit
  leaves no approved-without-successor state.
- **Effort:** 3 d. **Migration:** DATA-03.

### RUN-05 — Startup reconciliation and cancellation semantics
- **Source:** W-02/W-06 + F-010.
- **Current state:** restart parks QUEUED/RUNNING as PAUSED (`flow_runner.py:275-304`); a dead
  thread is never a state transition; cancel (`:225-243`) does not release a lease.
- **Exact change:** startup scan: claim lease expired → `QUEUED` with attempt+1 (bounded);
  cancel → `CANCELLED`, lease cleared, successors not enqueued; emit `run_events`.
- **Depends on:** RUN-01.
- **Risk:** medium — a genuinely long step could be reclaimed while still running. Lease
  heartbeat must be longer than the slowest declared step timeout, or the step must hold a
  renewable lease.
- **Test / acceptance:** forced process kill → exactly one reclaim; cancel during RUNNING →
  no further steps; no duplicate execution.
- **Effort:** 3 d. **Migration:** none.

### DATA-01 — Schema v5: run queue, events, export artefacts
- **Source:** D-01.
- **Current state:** 42 declared tables; no durable queue or append-only run event log;
  `schema_migrations` is at v4 (`db/migrations.py:261-273`).
- **Exact change:** v5 creates `run_queue`, `run_events`, `export_artifacts` with the partial
  unique index on active idempotency keys; columns listed in file 22.
- **Depends on:** none.
- **Risk:** low — additive only; guard refuses anything else.
- **Test / acceptance:** fresh install and v4 upgrade both reach v5; `assert_additive` rejects
  a planted destructive step; existing rows untouched.
- **Effort:** 2 d. **Migration:** v5.

### DATA-02 — Citation verification persistence (anti-fabrication)
- **Source:** D-02 + F-044.
- **Current state:** `citation/checks.py:86-89` has no existence lookup; issue codes cover
  structure but no persisted verification; feature matrix F-044 missing.
- **Exact change:** v6 `citation_verifications` (file 22) + service that resolves DOI/URL via
  Crossref/OpenAlex with scheme/host validation and writes MATCH / NO_MATCH / INCONCLUSIVE /
  BLOCKED; export posture reads it.
- **Depends on:** SEC-01 (safe outbound), DATA-01 mechanics.
- **Risk:** medium — false MATCH from title-only comparison. Require identifier agreement or
  title+year+author tolerance documented in code; otherwise INCONCLUSIVE.
- **Test / acceptance:** wrong DOI → NO_MATCH; ambiguous title → INCONCLUSIVE; human
  verification never overwritten; export cites the check date.
- **Effort:** 4 d. **Migration:** v6.

### SEC-01 — Outbound URL validation and redirect revalidation
- **Source:** F-070 (P0 security).
- **Current state:** `providers/http.py` follows redirects (`allow_redirects=True` at `:248`)
  and has no scheme/private-host validation; stored `fulltext_url` values can be attacker-
  influenced (SSRF).
- **Exact change:** allow only `https` plus explicit local exceptions; reject loopback,
  link-local, private ranges, and non-HTTP schemes; revalidate every redirect hop; cap hop
  count; apply to provider fetches, fulltext links, and citation URL checks.
- **Depends on:** none.
- **Risk:** medium — breaking legitimate local model calls; keep the Ollama allowlist
  explicit.
- **Test / acceptance:** `file:`, `ftp:`, `http://169.254.169.254/`, `http://127.0.0.1/` (non-
  allowlisted), and a public→private redirect are all refused; normal provider calls pass.
- **Effort:** 3 d. **Migration:** none.

### SEC-02 — Bind and access guard enforced by the server, not only the CLI
- **Source:** F-072.
- **Current state:** loopback bind guard exists only in `cli.py:653-660`; the API key gate is
  separate (`api/app.py:505-517`). A direct `uvicorn` start can bind broadly.
- **Exact change:** enforce bind/interface policy in the app startup path used by every entry
  point (CLI, desktop, packaged exe); refuse non-loopback without explicit opt-in and a token;
  log the actual bind address.
- **Depends on:** none.
- **Risk:** medium — packaging differences; test the desktop launcher.
- **Test / acceptance:** default start binds only `127.0.0.1`; a non-loopback attempt is
  refused; token-protected mode still works.
- **Effort:** 2 d. **Migration:** none.

### SEC-03 — Close budget/approval loopholes
- **Source:** F-067 + F-066.
- **Current state:** `cost/ledger.py:363-369` is flagged broken in the feature matrix; paid
  calls are gated but the approval path can be bypassed.
- **Exact change:** require a consumed, scoped approval for each paid call; tie approval to
  amount, project and run; refuse when `paid_budget_inr` is 0; record the approval id on
  `api_usage`.
- **Depends on:** DATA-03.
- **Risk:** high — blocking legitimate runs; fail closed, with a clear refusal message.
- **Test / acceptance:** paid call with no approval → refused; approval for ₹100 cannot authorise
  ₹500; global ₹0 budget cannot be exceeded by any path.
- **Effort:** 3 d. **Migration:** DATA-03 columns.

### TRUST-01 — Remove or correct every overstated capability claim
- **Source:** F-038, F-050, F-090, F-091; provider dispositions in file 30.
- **Current state:** settings advertise Consensus with no adapter (`config.py:127-128`);
  README counts drift (`README.md:106`); user guide describes A03 differently from
  `workflow.py:149-153`; PDF export from the Manuscript tab is disconnected
  (`manuscript/export.py:37`, `routes/manuscript.py:71`).
- **Exact change:** delete the Consensus claim or implement it (do not implement); make README
  counts generated or remove them; fix the A03 text; wire or label the PDF action; mark
  RBI/SEBI/MCA/MeitY/SSO/MAS as manual capture.
- **Depends on:** none.
- **Risk:** low technically, high reputational if skipped.
- **Test / acceptance:** a doc/product test compares provider list to registry; README has no
  manually maintained count; UI says "manual capture" where file 30 says so.
- **Effort:** 2 d. **Migration:** none.

### LIC-01 — PyMuPDF licence decision
- **Source:** MSC-01.
- **Current state:** `pyproject.toml` is proprietary; `pymupdf>=1.24` is AGPL-3.0-or-later or
  commercial (file 31 §5.2).
- **Exact change:** operator/counsel decision: commercial licence, replacement renderer, or
  removal from the shipped distribution; record in `42_RISK_REGISTER.md` and
  `THIRD_PARTY_NOTICES`.
- **Depends on:** none.
- **Risk:** high legal/distribution; not an engineering judgement.
- **Test / acceptance:** written decision; dependency inventory reflects it; installer ships
  a notices file.
- **Effort:** 1–3 d engineering + legal. **Migration:** none.

### TEST-01 — Real process-kill and multi-process validation
- **Source:** F-094/F-095 + W-08 tests.
- **Current state:** restart recovery is mocked (`tests/test_flow_runner.py:188-209`); no
  multi-process concurrency test exists.
- **Exact change:** subprocess tests that start two workers against one SQLite file, kill one
  mid-claim, and assert exactly-once completion; wire into the standard suite with a
  temporary data directory.
- **Depends on:** RUN-01, RUN-05.
- **Risk:** flaky on CI/slow Windows; use generous timeouts and deterministic fake handlers.
- **Test / acceptance:** 20 consecutive runs with no duplicate execution and no lost item.
- **Effort:** 3 d. **Migration:** none.

---

## 3. P1 — capability and product coherence

| ID | Source | Current state + evidence | Exact change | Deps | Risk | Test / acceptance | Effort | Migration |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| RUN-06 | W-07 | HTTP ceiling is per-run and partial (`http.py:225-231`); no queue-level budget | Link `api_usage` and `run_queue`; enforce per-run request budget in the claim loop | RUN-01 | Medium | a run exceeding its budget halts with `BUDGET_HALTED`, not a crash | 2 d | DATA-05 |
| RUN-07 | W-08 | No worker CLI; only in-process threads | `legalresearch worker` subcommand: run/reclaim/status, loopback-only diagnostics | RUN-01 | Low | CLI starts one worker, prints queue depth, exits cleanly on signal | 2 d | none |
| RUN-08 | W-09 | Fairness is incidental (`flow_runner.py:48-66`) | Round-robin/priority claim in SQL; oldest-first per project | RUN-01 | Low | three projects, one worker: no project starves | 2 d | index only |
| DATA-03 | D-03 | Approvals have no scope/consumption (`models_core.py:249-275`) | `scope_json`, `consumed_at`; scoped approval service | DATA-01 | Medium | approval cannot be replayed; scope mismatch refused | 2 d | v5 columns |
| DATA-04 | D-04 | `package_path` only; no artefact hash | `export_artifacts` rows + sha256; submit verifies | DATA-01 | Low | tampered file detected before submission record | 2 d | v5 |
| DATA-05 | D-05 | `api_usage` not linked to queue/run | `run_queue_id` column + diagnostics join | DATA-01 | Low | cost per step visible in diagnostics | 1 d | v5 |
| DATA-08 | D-08 | No value/portfolio storage | v7: extend `cfp_opportunities`; add assessment/output/overlap/metric/profile tables | DATA-01 | Low | upgrade keeps rows; unknown amount stays null; no inferred profile | 3 d | v7 |
| DATA-09 | D-09 | No canonical work, version, licence or retention storage | v8: 13 tables + `documents`/`citations`/`academic_papers` columns (file 45 §5) | DATA-01, SEC-01 | Medium | upgrade preserves rows; no work or metadata invented; licensed asset needs a licence | 3 d | v8 |
| DATA-10 | D-10 | No provision versions, citator edges, commentary/topic-origin fields or readiness state | v9: `provision_versions`, `case_treatments` + commentary, `topic_candidates.origin_url/origin_checked_at`, `manuscript_versions` readiness columns (file 22 §2.8) | DATA-01, DATA-04, DATA-09 | Medium | unknown date returns `UNKNOWN`; no treatment without locator; candidate needs URL and date; readiness needs a human | 3 d | v9 |
| SRC-01 | SRC-01 | India Code adapter has no test (`04_PROVIDER_INVENTORY.csv`) | Fixture test from a redacted hal+json capture | none | Low | parser handles missing fields; no live call | 2 d | none |
| SRC-02 | SRC-02 | Provider UI/registry overstates 7 sources | Render disposition from file 30; hide/disable manual-only rows from the sweep | TRUST-01 | Low | UI list equals registry status; no "available" for blocked | 2 d | none |
| SRC-03 | SRC-03 | arXiv uses `http://` | Switch to `https://` | none | Low | adapter test passes; no plain-HTTP call | 0.5 d | none |
| SRC-04 | SRC-04 | No repeatable live-probe script | `scripts/probe_providers.py --metadata-only`, opt-in, no creds, writes artifact | SRC-01 | Low | one request per source, status recorded, no secret leakage | 2 d | none |
| MSC-02 | MSC-03 | DOCX uses endnotes (`docx_export.py`) | True footnotes via template + OPC; endnotes fallback on failure | none | High | Word opens without repair; notes pane correct; zip assertions | 4 d | none |
| MSC-03 | MSC-04 | Default python-docx styling | Reference template with styles, header, page numbers | MSC-02 | Low | visual check; heading/body/notes styles present | 2 d | none |
| MSC-04 | MSC-05 | No version-to-version change report | Markdown/HTML diff between `ManuscriptVersion` rows | none | Low | two versions produce a readable diff; no Word claim | 1 d | none |
| MSC-05 | MSC-06 | PDF Latin-1 only (`pdf_export.py`) | Unicode-capable renderer after LIC-01 | LIC-01 | Medium | Devanagari/Greek/quotes render or fail loudly | 3 d | none |
| MSC-06 | MSC-07 | Package hash absent | `publication_submissions.package_sha256` + verify on record | DATA-04 | Low | changed file blocks "submitted" record | 1 d | column |
| UI-01 | F-080 | No frontend test runner | Vitest + Testing Library; first tests for tabs, gates, errors | none | Low | `npm test` runs in CI; 5 critical components covered | 3 d | none |
| UI-02 | F-081 | No a11y tests | axe/Playwright on 5 primary routes; keyboard checks | UI-01 | Medium | no critical violations; focus visible; dialogs trap focus | 3 d | none |
| UI-03 | F-082 | No cross-project queue view | Queue page: state, project, step, lease, retry, cancel | RUN-01, RUN-02 | Low | queue reflects DB; actions audited | 3 d | none |
| UI-04 | F-084 | Approvals split across surfaces | Unified decision inbox with gate, evidence summary, approve/refuse | RUN-04 | Medium | one place lists all pending gates; no bulk approve | 3 d | none |
| UI-05 | F-085 | Audit history only counts | Read-only audit browser with filters | data already exists | Low | filters by actor/action/entity; no mutation | 2 d | none |
| DESK-01 | F-087 | Missing-browser message broken (`desktop_app.py:342-346`) | Detect WebView2 absence; actionable install message; no white screen | none | Low | clean VM without WebView2 shows guidance | 2 d | none |
| DESK-02 | F-088 | Single instance partial (`desktop_app.py:281-285`) | Named mutex/port lock; second launch focuses first | DESK-01 | Low | double launch does not start two servers | 1 d | none |
| DESK-03 | F-089 | No clean Windows install test | Scripted install/upgrade/uninstall test on a clean profile | LIC-01 | Medium | data survives uninstall/upgrade; documented evidence | 3 d | none |
| SCH-01 | F-020 | Timed jobs execute inline in request (`routes/jobs.py:267`) | Enqueue scheduled job into `run_queue` | RUN-01 | Medium | scheduler returns immediately; job runs in worker | 2 d | none |
| SCH-02 | F-017 | S20/S34 status semantics broken (`handlers.py:1057`) | Define explicit states; test each | none | Medium | no false COMPLETED; matrix test per step | 2 d | none |
| QD-01 | QD-01 | No `AGENTS.md` | Root memory file per file 24 §5 | none | Low | Qoder loads it; commands correct | 0.5 d | none |
| QD-02 | QD-02 | No hooks | Two guard scripts + tests per file 24 §9 | QD-01 | Low | destructive deny, benign allow, secret deny | 1 d | none |
| QD-03 | QD-03 | No wired settings | `.qoder/settings.json` wire-up per file 24 §9 | QD-02 | Low | hooks fire with expected payload on the installed version | 0.5 d | none |
| QD-04 | QD-04 | No skills | Audit/gate/migration skills first | QD-01 | Low | `/skills` lists them; no approve/spend commands | 2 d | none |
| VM-01 | 13 VM-01 | `cfp_opportunities` has no value/finance fields | Value fields over DATA-08 tables; assessment service | DATA-08 | Low | unknown amount stays null; source and unknowns retained | 3 d | none |
| VM-02 | 13 VM-02 | No scoring or threshold engine | Weighted assessment with mandatory integrity thresholds and immutable history | VM-01 | Medium | below-threshold work cannot rank high; history immutable | 3 d | none |
| VM-03 | 13 VM-03 | No portfolio view | Classes A–E + dashboard derived from stored rows | VM-01, DATA-05 | Medium | confirmed/estimated never blended; source required | 3 d | none |
| VM-04 | 13 VM-04 | One manuscript, no derivatives | Output planner with audience/purpose/contribution + local similarity | MSC-02, VM-01 | Medium | each output distinct; similarity visible | 3 d | none |
| VM-05 | 13 VM-05 | Journal policy only | Overlap/disclosure register per output and venue | VM-04 | Low | READY blocked on UNCHECKED/CONFLICT | 2 d | none |
| VM-06 | 13 VM-06 | No profile/CV | `profile_entries` with evidence states + export | VM-03 | Low | draft never prints as published; human-only CONFIRMED | 2 d | none |
| VM-07 | 13 VM-07 | No CFP or portfolio UI | Opportunity register, assessment panel, portfolio dashboard | VM-02, UI-01 | Low | keyboard accessible; no overclaim copy | 4 d | none |

---

## 4. P2 — leverage, polish, and later options

| ID | Source | Current state | Exact change | Deps | Test / acceptance | Effort |
| --- | --- | --- | --- | --- | --- | --- |
| RUN-09 | W-10 | Dead `HEARTBEAT_STALE_SECONDS` | Remove after RUN-01 lands; one source of truth | RUN-01 | constant no longer referenced | 0.5 d |
| DATA-06 | D-07 | Backups exist but not forced before migration | Pre-migration SQLite `VACUUM INTO` backup; path in migration report | DATA-01 | migrate leaves a restorable copy | 2 d |
| SRC-05 | SRC-05/06 | CourtListener unverified with token | Operator-supplied token validation; documented failure | SRC-04 | 200 with token; clear 401 without | 2 d |
| SRC-06 | SRC-07 | EUR-Lex SPARQL correctness unproven | CELEX fixtures; fix query | SRC-04 | two known CELEX ids resolve | 2 d |
| SRC-07 | SRC-08 | IBBI slow/500s | Timeout + bounded retry; no retry storm | RUN-03 | worst-case latency bounded | 1 d |
| SRC-08 | SRC-09 | No ETag cache | Conditional GET cache per provider | SEC-01 | second call `cache_hit` | 2 d |
| SRC-09 | SRC-10 | data.gov.in unwired | Optional adapter behind flag; labelled as data | SRC-04 | dataset record never rendered as law | 2 d |
| MSC-07 | MSC-08 | No CSL engine | Evaluate citeproc-py only if a journal style is unsupported | MSC-02 | style-render fixture passes; licence checked | 3 d |
| MSC-08 | MSC-09 | No Word tracked changes | OOXML `w:ins`/`w:del` only on real demand | MSC-02 | Word shows tracked changes; no corruption | 5 d+ |
| MSC-09 | MSC-10 | No third-party notices | Generate `THIRD_PARTY_NOTICES` at build | LIC-01 | shipped installer includes it | 1 d |
| PLG-01 | 23 P-01 | No runtime plugin loader | Manifest loader + schema validation (safe kinds only) | DATA-01 | unknown/paid plugin refused | 3 d |
| PLG-02 | 23 P-02 | No host guard for plugin providers | `GuardedAdapter` allowlist using SEC-01 | PLG-01 | off-list host refused | 2 d |
| PLG-03 | 23 P-03 | No plugin audit | Install/enable/disable audit rows | PLG-01 | every lifecycle action audited | 1 d |
| PLG-04 | 23 P-04 | No export templates | Data-only template plugin kind | PLG-01 | template cannot write DB/network | 2 d |
| PLG-05 | 23 P-05 | No prompt packs | Versioned prompt pack plugin kind | PLG-01 | no gate/spend effect | 2 d |
| PLG-06 | 23 P-06 | No safe mode | Start with all plugins disabled | PLG-01 | app starts clean in safe mode | 1 d |
| PLG-07 | 23 P-07 | No install UI | Operator confirmation + checksum display | PLG-01 | install requires explicit confirm | 2 d |
| QD-05 | QD-05 | Remaining skills | Provider/manuscript/e2e/release skills | QD-04 | load and refuse correctly | 3 d |
| QD-06 | QD-06 | No subagents | Three read-only agents | QD-04 | `plan` mode, no bypass | 1.5 d |
| QD-07 | QD-07 | No commands | Four `/lex:*` commands | QD-04 | all listed, no collision | 1 d |
| QD-08 | QD-08 | No distributable plugin | Generator + drift check | QD-04, QD-06 | generated tree equals source | 2 d |
| QD-09 | QD-09 | No build exclusion assertion | Assert `.qoder/` absent from artifacts | QD-08 | archive test passes | 1 d |
| VM-08 | 13 VM-08 | No opportunity discovery | Reviewed free official-source adapters; source + state per row | SRC-04, VM-01 | every row sourced; blocked recorded blocked | 5 d+ |
| VM-09 | 13 VM-09 | No financial report | Expenses vs confirmed vs estimate, with method | VM-03 | no invented amount; method shown | 2 d |
| VM-10 | 13 VM-10 | No application pack | Checklist, draft, fit statement; no send | VM-04 | unresolved-fields banner; refusal test | 3 d |
| VM-11 | 13 VM-11 | No recognition metrics | Import citations/downloads with named source | VM-03 | source required; no scraping | 2 d |
| VM-12 | 13 VM-12 | No CV export | Reproducible profile/portfolio export | VM-06 | state preserved; rows re-render | 1 d |
| UI-06 | F-083 | No deadlines | Deadline home + reminders from existing dates | RUN-01 | upcoming deadlines per project | 3 d |
| PUB-01 | F-063 | No editorial timeline | Manual status log (submitted, under review, decision) | none | no auto-contact; timeline visible | 2 d |
| PUB-02 | F-065 | CFP backend has no UI | Read-only CFP list in frontend | none | data from existing API | 2 d |
| OCR-01 | F-042 | No OCR for scans | Optional local OCR only; label uncertainty | none | scanned PDF produces text or explicit failure | 4 d |
| PERF-01 | 44 | No benchmark harness | Script per file 44; store JSON results | RUN-01 | repeatable numbers with hardware recorded | 2 d |

---

## 4A — Scholarly acquisition (SA-01…SA-20)

Source: [45_SCHOLARLY_ACQUISITION_ENGINE.md](45_SCHOLARLY_ACQUISITION_ENGINE.md) and
[45A_SCHOLARLY_PROVIDER_MATRIX.csv](45A_SCHOLARLY_PROVIDER_MATRIX.csv). These items extend the
existing `research_sources`/`documents`/`citations` layers; they do not create a parallel
library. `DATA-09` is the v8 schema item in §3.

| ID | Priority | Current state | Exact change | Deps | Test / acceptance | Effort |
| --- | --- | --- | --- | --- | --- | --- |
| SA-01 | P1 | Adapter has `capabilities` but no access class or entitlement fields | Add access class, full-text modes, OAI/RSS flags, `requires_entitlement`, `live_verified`; expose in status | none | status equals the CSV; no live claim without a probe artifact | 2 d |
| SA-02 | P1 | Provider screen overstates 7 sources; no probe record | Recorded metadata-only probes, CSV updated, disposition rendered | SRC-04 | every row has an evidence level; blocked shown blocked | 3 d |
| DATA-09 | P1 | No v8 storage | Canonical/version/instance/licence/retention tables (file 45 §5) | DATA-01, SEC-01 | v7→v8 preserves rows; no invented work | 3 d |
| SA-03 | P1 | `research_sources` is per project; no global work | Canonical work service, identifiers, instances, links; opt-in backfill | DATA-09 | same DOI in two projects → one work, two links, two provenance rows | 5 d |
| SA-04 | P1 | No version/retraction model | Ingest versions and notices; link preprint to version of record | SA-03 | retraction visible; published version never replaced by preprint | 3 d |
| SA-05 | P1 | `full_text_status` string drift | Normalise access states; update filters, exports, stats together | SA-03 | counts agree; abstract never counted as full text | 2 d |
| SA-06 | P1 | No resolver; `_capture` grabs up to 2 links | DOI/OA resolution, identity verification, licence gate, failure states | SEC-01, SA-03/05 | OA captured; restricted stays metadata; failed recorded | 5 d |
| SA-07 | P1 | Downloads have no size/content-type cap | Stream to disk, cap bytes, verify type, reuse `ingest_file`, audit | SEC-01, DATA-09 | oversize/HTML/mismatched file refused; audit row written | 3 d |
| SA-08 | P1 | RIS/BibTeX/CSV only | EndNote XML, NBIB/MEDLINE, JATS metadata, CSV field mapping | SA-03 | each format round-trips; malformed rows rejected | 3 d |
| SA-09 | P1 | No OAI-PMH | Generic connector with manifests, datestamp, resumption token | SEC-01, SA-03 | incremental harvest; token resume; robots respected | 5 d |
| SA-10 | P1 | Six free sources absent | CORE, OpenAIRE, Unpaywall, PubMed, Europe PMC/PMC, RePEc | SA-01/02 | fixture tests; opt-in live probe per source | 3 d each |
| SA-11 | P1 | References harvested but no snowball planner | Backward/forward/related with depth and caps; record method | SA-03 | depth 2 cap honoured; every edge names its origin | 4 d |
| SA-12 | P1 | No crawl scheduler | Crawl as `run_queue` kind; budgets, quotas, pause/cancel | RUN-01, SA-01/03 | restart resumes; offline refuses; no duplicate retrieval | 4 d |
| SA-13 | P2 | Keys in env only; no licence model | Entitlement manager + DPAPI store; connector refuses without active entitlement | DATA-09 | no secret in DB/log; expired entitlement refused | 5 d |
| SA-14 | P2 | No document retention | Retention enforcement job; delete file, keep metadata + audit | SA-13 | asset deleted at due date; audit survives | 3 d |
| SA-15 | P1 | Sources list uses `LIKE`; no access filters | Library view: access, licence, version, provenance, duplicate review | SA-03/05, UI-01 | keyboard accessible; restricted ≠ failed; no false "full text" | 5 d |
| SA-16 | P2 | No JATS/TEI/HTML/footnotes/reference parsing | Parsers with XXE-safe lxml; footnote/page map; reference candidates | SA-07, LIC-01 | structure preserved; no external entity resolution | 6 d |
| SA-17 | P1 | Legal/scholarly kinds exist but no assertion | Refuse judgment-as-article; classification tests | SA-03 | misclassification rejected in service and test | 2 d |
| SA-18 | P2 | No coverage assessment | Provider mix, recency, saturation, contradictions as inputs | SA-03/11 | never prints "research complete"; inputs shown | 3 d |
| SA-19 | P2 | No publisher/TDM specification | Written specs for 11 publisher platforms; no implementation | SA-13 | each has terms URL and entitlement requirement | 4 d |
| SA-20 | P2 | No acquisition dashboard | Counts, coverage, failure queue, acceptance/perf harness | SA-12 | counts equal DB; non-zero failures surfaced | 3 d |

Commercial indexes and law databases (Scopus, Web of Science, ProQuest, EBSCO, HeinOnline,
JSTOR, SCC Online, Manupatra, LexisNexis, Westlaw) have **no implementation item**. Their only
supported path is manual export plus import under an entitlement.

---

## 4B — Definitive vision completion (VIS-01…VIS-11)

Source: [46_DEFINITIVE_VISION_TRACEABILITY.md](46_DEFINITIVE_VISION_TRACEABILITY.md). These
items close the gap between the operating system built around the 47-step DAG and the operator's
definitive vision (autonomous discovery, date-correct law, a citator, a nine-review matrix, a
one-button entry and one real end-to-end proof). They do not duplicate `SA-*` (acquisition) or
`VM-*` (value).

| ID | Priority | Current state | Exact change | Deps | Test / acceptance | Effort |
| --- | --- | --- | --- | --- | --- | --- |
| VIS-01 | P1 | `POST /pipeline/run` needs a project; topic scope is manual | One action creates a default project and enqueues S01; no topic/domain/method/journal/database mandatory | RUN-01/02, UI-01 | one action reaches `FINAL_THESIS`; no in-request execution (contract file 46 §3.9) | 3 d |
| VIS-02 | P2 | Topic candidates exist only inside a started pipeline | Opt-in scheduled court/legislature/regulator checks (contract file 21 §2.10); write candidates with origin URL and check date via `SCH-01` | SCH-01, SRC-04, DATA-01, DATA-10 | new judgment/amendment yields an evidenced candidate; offline does nothing | 5 d |
| VIS-03 | P1 | Same-title rewrite and `existing_question` are per-project only (`topics.py:403-425`); no cross-project duplicate check; no revisit trigger | Selection/rejection rationale; cross-project similarity; revisit when material law changes (contract file 46 §3.5) | DATA-01, VIS-02 | near-duplicate flagged or refused; every decision audited | 4 d |
| VIS-04 | P1 | One provision row with `is_current`/`repealed` flags | Provision version rows with effective ranges and amendment/repeal links; date-aware lookup | DATA-01, DATA-10, S14/S15 | two versions coexist; date query returns right text or `UNKNOWN` | 5 d |
| VIS-05 | P1 | Commentary types exist; no acquisition or edition fields | Commentary/digest register with author, publisher, edition, year, page, weight | DATA-01, DATA-10, S13 | commentary never fills a binding slot; edition and page state shown (contract file 46 §3.8) | 4 d |
| VIS-06 | P1 | `JudicialTreatment` enum and per-case columns; no forward harvest | Harvest later citing cases where accessible; typed treatment with paragraph context; hierarchy guard (contract file 46 §3.6) | S18, SA-11, SRC-05, DATA-10 | distinguish ≠ overrule; smaller bench does not displace larger; `UNKNOWN` when unverified | 6 d |
| VIS-07 | P1 | No mandatory contrary-authority report | Per-question adversarial search with query log, coverage and empty-result statement (contract file 46 §3.4) | S09/S16/S18, VIS-06, LLM gate | draft cannot pass evidence review without it | 4 d |
| VIS-08 | P1 | One manuscript is packaged; anonymisation, a versioned requirement/compliance report with `UNKNOWN` fields, and an intentionally unchecked venue checklist exist (`shortlist.py:476-609`, `requirements.py:101-205`) | Journal-adapted article; declared 16-artefact package (file 46 §3.1 per-artefact map) with a completeness assertion (contract file 46 §3.10) | MSC-02/03, A05, S36, DATA-10 | master unchanged; any `partial` or `missing` artefact blocks `READY` | 6 d |
| VIS-09 | P1 | Scattered review steps; no readiness state machine | Nine review reports; legal-accuracy report with the fifteen §9 checks (contract file 46 §3.11); ethics review checklist (contract file 46 §3.13); nine-row matrix schema (contract file 46 §3.14); `NOT_READY/MAJOR/MINOR/SUBMISSION_READY`; mandatory failure overrides score (contract file 46 §3.7) | S29/S31/S32, VIS-08, DATA-10 | every review has a report; readiness cannot advance past a failed mandatory check | 6 d |
| VIS-10 | P2 | 17 separate tabs | One command-centre view with actual/pending/estimate separation and traceable counts | VIS-01, UI-01, SA-20, VM-03 | every number traces to rows; keyboard accessible | 6 d |
| VIS-11 | P0 (conditional release proof) | No recorded live end-to-end run | One real-source journey through vision §22's eighteen steps (contract: 46 §3.15), recorded under `.run/acceptance/<date>/vision11/` | all P0 + VIS-01/03/07/08/09, VM-08, TEST-01 | 46 §3.15 and `43` §4.14 pass; mocks, fixtures and metadata-only evidence not accepted | 5 d |

`§3.11` (the fifteen-check legal-accuracy report) ships inside VIS-09. `§3.12` (the prior-art
record naming its query rows, gated at A02) is a small P1 change to S04/S05 and A02; it adds no
schema.

`VIS-11` stays "not tested" until live providers, an authorised model, operator credentials and
the reviewed opportunity feed (`VM-08`) exist. It is not a licence to relax the mocked-test suite;
it is an additional gate. The release gate (file 40 §7 item 10) may label vision steps as
unverified instead of passing them.

---

## 5. Explicit non-goals (do not backlog as work)

- **Automatic journal submission (F-061).** Forbidden. Keep `PublicationSubmission` manual.
- **Machine verification of Scopus/WoS/SSCI/UGC-CARE (F-058).** Not machine-queryable; keep
  human checklist and `NOT_CHECKED`. Do not scrape login-gated lists.
- **Originality certificate (F-047).** The product explicitly does not certify originality
  (`manuscript/export.py:72`). Do not add a certificate; keep the local similarity report.
- **Runtime agent plugins / step handler plugins (file 23).** Out of scope for v1.
- **Redis/Celery/K8s/Postgres/cloud jobs.** No evidence they are needed for a single-user
  desktop app; SQLite queue suffices.
- **Browser automation past CAPTCHA/WAF; MCA/SSO/MAS scraping.** Forbidden.
- **Paywall, login-wall, CAPTCHA, proxy-rotation or cookie-reuse access.** Forbidden. A 401/403
  is a terminal state (RESTRICTED), not a challenge.
- **An arbitrary config-defined crawler.** Configuration may enable or parameterise a connector;
  a new source needs an adapter class, a manifest and a fixture test.
- **Automatic bulk download of every discovered article.** Metadata first; capture needs a
  basis, a relevance threshold and a disk budget.
- **An always-on global crawler.** Discovery is opt-in per project and runs through the queue.
- **A paid-index integration claim or "indexed in Scopus/WoS" badge from a publisher page.**
  Provider-reported metadata only; no machine verification.
- **A second PDF/AGPL parser before LIC-01.** And no OCR dependency in this release.
- **Server-side Word automation.** Requires Word licensing and is unsupported by Microsoft.
- **Automatic grant/fellowship/award/commission applications.** The app may prepare; a human
  submits outside the app and records it.
- **Purchased recognition.** No fee buys indexing, citations, awards or guaranteed acceptance.
- **Treating a probability-weighted estimate as income.** Estimates and confirmed money are
  different states and are never summed.
- **A machine-confirmed CV or publication record.** Only a human may confirm an outcome.

---

## 6. Suggested sequence (dependency-aware)

```
Wave 1 (weeks 1–2):   DATA-01 → RUN-01 → TEST-01 → RUN-02 → RUN-05
Wave 2 (weeks 2–4):   RUN-03, RUN-04, DATA-03, DATA-08, SEC-01, SEC-02, SEC-03
Wave 3 (weeks 4–6):   DATA-02, TRUST-01, SRC-01/02/03, SA-01/02, TEST-01 hardening
Wave 4 (weeks 6–8):   MSC-02, MSC-03, MSC-04, UI-01/02/03/04, DATA-09
Wave 5 (weeks 8–10):  DESK-01/02/03, LIC-01 resolution, SA-03/05/17, DATA-10, VIS-01/04/05/06/07,
                      release gate
Wave 6 (optional for a first release; required before any vision-journey claim):
                      VM-01→VM-02→VM-03/VM-04→VM-05/VM-06/VM-07, then VM-08…VM-12;
                      SA-06/07/08/09/10/11/12/15, then SA-13/14/16/18/19/20;
                      VIS-02/03/08/09/10; PLG-*, QD-*, PUB-*, OCR-01, MSC-07/08
Wave 7 (release proof): VIS-11 (real-source journey of 46 §3.15) — either recorded, or the
                      release names every vision step still unverified (40 §7 item 10)
```

Rationale: the queue plus security plus truthful claims are the minimum for an autonomous
multi-project claim. Manuscript production follows because it depends on verified citation
records and a stable export path, not on the queue.

---

## 7. Release gate (all must hold)

1. 679+ tests green; new concurrency tests green; lint clean; frontend typecheck/build green.
2. No P0 item open.
3. `LIC-01` decided in writing; notices shipped.
4. Clean Windows install/upgrade/uninstall evidence recorded.
5. Provider screen and README match the registry; no blocked source shown as available.
6. No secret in the repository; `.env` untouched; no credential in any new file.
7. Live end-to-end journey performed (create → run → gate → approve → resume → export) and
   recorded, or the release is explicitly labelled "not end-to-end verified".
8. If any value/portfolio surface ships: confirmed income, reported pending income and estimated
   value are visibly separate; no machine-confirmed metric, publication or CV entry exists; no
   output is READY with unchecked overlap.
9. If any acquisition surface ships: every provider row matches
   `45A_SCHOLARLY_PROVIDER_MATRIX.csv`; no row claims live verification without an artifact;
   no restricted work is presented as full text; a licensed asset has a recorded licence; and
   no route bypasses a paywall, login or CAPTCHA.
10. `VIS-11`: the file 46 §3 end-to-end proof is recorded with real sources, or the release
   states exactly which vision steps remain unverified. A mocked run never closes this item.
