# 43 — Acceptance Test Plan

**Status:** plan only. No test was executed for this document; the last recorded baseline is
679 collected / 677 passed / 2 xfailed (`CURRENT_TEST_BASELINE.md`, 2026-12-13).
**Purpose:** define what "done" means per backlog item, with commands, evidence, and pass/fail
rules that a reviewer can reproduce.
**Companions:** `40_PRIORISED_BACKLOG.md`, `41_DEPENDENCY_GRAPH.md`, `44_PERFORMANCE_BENCHMARK_PLAN.md`.

---

## 1. Test principles

1. **A passing unit test is not proof of a working feature.** Each P0 item needs at least one
   integration or process-level test plus, where relevant, a manual Windows check.
2. **No network by default.** The suite stays offline; live provider tests are opt-in
   (`@pytest.mark.network`, `--run-network` or `LRP_RUN_NETWORK=1`).
3. **No real credentials in tests.** Fake keys are clearly fake (`test-...`, `dummy-...`).
4. **No production data.** Tests use a temporary SQLite file and temporary data dir; never
   `%LOCALAPPDATA%\LexResearch AI`.
5. **Migrations are tested on a copy**, never on the researcher's live database.
6. **Manual checks produce artifacts** (screenshot, log, install record) stored under
   `.run/acceptance/<date>/`; an unrecorded manual check is not evidence.
7. **No test may be weakened to make a change pass.** Replacing an assertion requires a
   written reason in the PR/commit description.

---

## 2. Environments

| Env | Purpose | Requirements |
| --- | --- | --- |
| E1 Developer | unit/integration | Windows 10/11 x64, Python 3.10+, Node 20+, repo checkout |
| E2 Clean VM | install/upgrade/uninstall | Windows 11, no Python/Node, no prior LexResearch data, WebView2 present and absent variants |
| E3 Word | DOCX fidelity | Microsoft Word 2016 or Microsoft 365; LibreOffice as secondary only |
| E4 Network-opt-in | provider probes | operator approval; no paid keys; one request per source |
| E5 Concurrency | queue proof | two processes, one temp DB directory, no debugger |

Hardware/runtime to record with every benchmark: CPU model, RAM, Windows build, Python
version, SQLite version, Ollama model if used.

---

## 3. Commands

```bash
# full offline suite
pytest

# focused areas
pytest tests/test_flow_runner.py tests/test_workflow.py
pytest tests/test_migrations.py
pytest tests/test_costs.py tests/test_offline_guard.py
pytest tests/test_citations.py tests/test_manuscript_completeness.py
pytest tests/test_providers_scholarly.py tests/test_providers_legal_2.py
pytest tests/test_api_areas.py

# lint and frontend
ruff check src tests
npm --prefix frontend run typecheck
npm --prefix frontend run build

# opt-in live provider checks (operator approval; metadata only)
pytest --run-network -m network
```

Proposed new test files (created by the implementation, not now):

```
tests/test_run_queue.py            # claim, lease, reclaim, cancel
tests/test_gate_transactions.py    # approval + enqueue atomicity
tests/test_ssrf_guard.py           # scheme/host/redirect refusal
tests/test_budget_scope.py         # scoped approval, ₹0 default
tests/test_provider_india_code.py  # fixture parser
tests/test_citation_verifications.py
tests/test_value_engine.py         # opportunity, thresholds, portfolio states
tests/test_scholarly_acquisition.py # canonical works, access states, resolver, imports, retention
tests/test_docx_footnotes.py
frontend/src/**/*.test.tsx         # Vitest + Testing Library
e2e/*.spec.ts                      # Playwright + axe
```

---

## 4. Suites

### 4.1 Baseline regression (every change)

| Check | Pass condition |
| --- | --- |
| `pytest` | 0 failed, 0 errors; count ≥ 679 minus any explicit, justified removals |
| `ruff check src tests` | clean |
| `npm --prefix frontend run typecheck` | clean |
| `npm --prefix frontend run build` | success |
| Startup | API starts on loopback; SPA loads; no traceback in log |

Known expected xfails: `test_agent_roster::test_the_roster_is_the_director_plus_eleven_specialised_agents`
and `test_costs::test_the_audit_row_records_how_many_records_a_call_yielded`. A new xfail
requires a reason.

### 4.2 Schema and migration (DATA-01…06, MSC-06)

| Test | Given / When / Then |
| --- | --- |
| Fresh install | empty DB → `init_schema` + `migrate` → head version, all model tables, FTS enabled or fallback reported |
| v4 → v5/v6 upgrade | DB with rows in projects/sources/tasks → migrate → rows unchanged, new tables/columns present, ledger checksums recorded |
| Guard | a planted `DROP TABLE`, `ALTER TABLE … RENAME`, `CREATE TABLE … AS SELECT` is refused before execution |
| Idempotence | `migrate` twice → second run reports no pending steps and no data change |
| Backup | migration creates a restorable copy first (DATA-06) |
| Drift | delete a table → `plan` reports drift; `repair` recreates it empty and does not touch other rows |

Evidence: `.run/acceptance/<date>/migration-{before,after}.json`, schema dump, backup path.

### 4.3 Queue, concurrency, durability (RUN-01…09, TEST-01)

| Test | Given / When / Then |
| --- | --- |
| Single claim | two processes poll one queued item → exactly one handler invocation; the loser sees no row |
| Idempotency | same key enqueued twice → one active row (partial unique index) |
| Lease expiry | owner stops heartbeating past lease → another worker reclaims with attempt+1 |
| Kill during run | `taskkill /F` the owner → restart reclaims once; no duplicate completion |
| Cancel | cancel RUNNING → no further steps; lease cleared; event recorded |
| Timeout | handler exceeds deadline → `TIMED_OUT`, lease released, retry policy once |
| Gate crash | kill between approval write and enqueue (test hook) → transaction rolls back; no approved-without-successor |
| Double approve | two simultaneous approve calls → one successor, one 409/idempotent no-op |
| Fairness | 3 projects, 1 worker → all progress within a bounded window (RUN-08) |
| Budget halt | run exceeds per-run HTTP budget → `BUDGET_HALTED`, no paid call |
| Recovery matrix | each state (QUEUED, RUNNING, WAITING_APPROVAL, PAUSED, FAILED, CANCELLED) maps to the documented restart action |

Evidence: worker logs with claim ids, `run_events` export, two-process test output.

### 4.4 Gates and approvals (RUN-04, DATA-03, UI-04)

| Test | Pass condition |
| --- | --- |
| Machine refusal | an API actor cannot approve; refusal is explicit and audited (existing `api/deps.py` guard must still hold at all 31 sites) |
| Human approval | a named human actor resolves a gate once; a `run_events` row and an audit row exist |
| Scope | an approval for ₹100/one step does not authorise ₹500/another step |
| Replay | consumed approval cannot be reused |
| Gate semantics | all 7 declared + 3 conditional gates appear with correct blocking behaviour |
| S20/S34 | states are explicit and tested (SCH-02) |

### 4.5 Security (SEC-01…03, R-24)

| Test | Pass condition |
| --- | --- |
| SSRF scheme | `file:`, `ftp:`, `data:`, `gopher:` refused |
| SSRF host | `127.0.0.1` (non-allowlisted), `10.x`, `172.16–31.x`, `192.168.x`, `169.254.169.254`, `::1` refused |
| Redirect | public URL → private/metadata host refused at the hop |
| Bind | default start binds `127.0.0.1` only; non-loopback requires explicit opt-in + token |
| Budget | ₹0 paid budget cannot be bypassed by any route, job, or retry |
| Secrets | `git`-less scan of the tree finds no key-shaped string; `.env` untouched; logs redact |
| Upload | existing `safe_files` tests still pass; zip-slip and oversized inputs refused |
| Hooks | Qoder secret-scan hook denies a planted key; destructive-command hook denies `DROP TABLE`; benign `pytest` allowed |

### 4.6 Providers (SRC-01…09)

| Test | Pass condition |
| --- | --- |
| Contract fixtures | each adapter parses a recorded response into `NormalizedRecord`; malformed row skipped without sinking the search |
| Registry guard | paid adapter cannot register (existing import assertion) |
| Dispositions | UI/status matches file 30: blocked sources are not "available"; manual-only sources say so |
| India Code | fixture test; parser tolerant of missing fields |
| arXiv | no `http://` request |
| Live probes | opt-in, one request per source, status/content-type recorded; 403/503 reported as blocked, not retried aggressively |
| Cache | ETag hit reported as `cache_hit` (SRC-08) |
| No scraping | code review + tests assert no HTML-screen parser for sources marked blocked |

### 4.7 Citation and manuscript (DATA-02, MSC-02…06)

| Test | Pass condition |
| --- | --- |
| Styles | OSCOLA, Bluebook, APA7, CUSTOM fixtures unchanged; `gaps` visible |
| Integrity | all 10 issue codes still fire on their fixtures; no new code invented |
| Verification | MATCH requires identifier + title/year tolerance; wrong DOI → NO_MATCH; ambiguous → INCONCLUSIVE; human record never overwritten |
| Footnotes | DOCX zip has `word/footnotes.xml`, rels, content type, N references for N notes |
| Word | opens without repair; notes pane correct; continuous numbering; survives save/reopen (manual E3) |
| Unresolved | unresolved marker yields a visible unresolved note, never a dropped citation |
| PDF | Unicode smoke test; no silent `?`; page numbers/margins stable |
| Package hash | changing any file invalidates the recorded hash (MSC-06) |
| Posture | export banner states verification counts, gate state, no originality certificate |

### 4.8 API contract (all routes)

| Test | Pass condition |
| --- | --- |
| Smoke | every route in `api/routes/` responds with documented shape; auth/refusals correct |
| Pipeline | `/pipeline/run` returns QUEUED immediately and performs no handler work (RUN-02) |
| Runs/tasks | status tallies match DB; `UNPLANNED` for uncreated tasks |
| Errors | consistent `{status, error, message}` refusal shape; no stack traces |
| Redaction | secrets/keys never appear in responses or logs |

Existing `tests/test_api_areas.py` is the base; extend for the queue and claims.

### 4.9 Frontend and accessibility (UI-01…06)

| Test | Pass condition |
| --- | --- |
| Unit | Vitest + Testing Library cover tabs, gate actions, queue, error/empty/loading states |
| Typecheck/build | clean |
| a11y | axe: no critical/serious violations on 5 primary routes; keyboard-only path works; focus visible; dialogs trap/restore focus |
| Reduced motion | respected |
| Queue/inbox | reflect DB; no bulk approve; refuse action requires a reason |
| Copy | no "indexed", "approved by UGC", "verified by AI", or "submitted" overclaim |

### 4.10 Desktop and install (DESK-01…03)

| Test | Pass condition |
| --- | --- |
| Onefile build | builds; launches; data dir created |
| WebView2 absent | actionable message, no white screen |
| Single instance | second launch focuses the first; one server |
| Clean install | install → create project → run → gate → approve → export on E2 |
| Upgrade | install new version over old → data, manuscript versions, approvals preserved; migration backup exists |
| Uninstall | program removed; data preserved with documented location |
| No-network | app starts and serves UI with network disabled; provider calls refused by offline mode |

### 4.11 Offline and privacy

| Test | Pass condition |
| --- | --- |
| Offline mode | no socket opened for provider/LLM calls; refusal is explicit |
| Local model | Ollama path works when enabled; timeout/refusal handled |
| Manuscript privacy | paid/external model refuses manuscript text unless the explicit setting is on; test both states |
| Export | no network during DOCX/PDF generation |
| Telemetry | none by default; verify no unexpected outbound requests during a full local journey |

### 4.12 Value, portfolio and recognition (VM-01…VM-12)

| Test | Pass condition |
| --- | --- |
| Unknown amount | an opportunity saying "funding available" with no figure stores `amount_inr = NULL`; UI says "not stated", never zero |
| Evidence and unknowns | missing eligibility/deadline/IP terms appear in `unknown_fields`; no guessed value |
| Threshold block | a candidate below originality/method/evidence/legal/ethics threshold cannot be ranked `HIGH_DUAL` |
| Immutable assessment | re-assessing adds a row; earlier weights, inputs and rationale are unchanged |
| Probability discipline | `expected_net_inr` is null when amount is null; every value has probability basis and expenses |
| Human-only confirmation | machine actor cannot set `CONFIRMED` on income, publication, award or profile entry |
| Dashboard separation | confirmed income, reported pending, and estimated value render separately and never sum |
| Derivative distinctness | near-identical outputs are flagged with similarity evidence; READY blocked |
| Overlap conflict | unchecked or conflicting overlap blocks READY; checked policy hash is stored |
| CV truth | `PREPARED`/`SUBMITTED`/`ACCEPTED`/`PUBLISHED_CONFIRMED` are distinct and print as such |
| No outbound | no route or worker submits an application, contacts an organisation, accepts terms or pays |
| Indexing honesty | an "indexed" advert without a record stays `NOT_CHECKED` |
| Audit | every assessment, override, pursuit, submission record and confirmation has actor and time |
| End-to-end value journey | one project → manuscript → opportunity assessment → output plan → overlap check → package → human submission record; nothing is sent; confirmed outcome only after human entry |

Evidence: `tests/test_value_engine.py` output, API responses, dashboard screenshot under
`.run/acceptance/<date>/`, and a live journey that stops before any outbound act.

### 4.13 Scholarly acquisition (SA-01…SA-20)

| Test | Pass condition |
| --- | --- |
| Capability truth | every adapter's status matches `45A_SCHOLARLY_PROVIDER_MATRIX.csv`; a provider without a key or entitlement is disabled |
| Canonical identity | the same DOI from two providers and two projects yields one work, two instances, two project links; both raw payloads retained |
| No title-only merge | a 0.9 title similarity without an identifier is flagged, not merged |
| Access states | metadata-only, abstract, OA, licensed, user-imported, restricted, failed and unverified are distinct; the API filter and stats agree |
| Resolver identity | a link whose DOI or title+year+first author does not match is rejected and recorded, not stored |
| No bypass | a 401/403/CAPTCHA/robots refusal becomes RESTRICTED; no retry with cookies, headers, proxy or browser |
| Licence gate | a `LICENSED` basis without a licence or an entitlement is refused; an expired entitlement is refused |
| Imports | RIS, BibTeX, CSV, EndNote XML and NBIB parse; malformed rows are rejected with a reason |
| Versions and notices | a preprint links to the version of record; a retraction is visible and never silently dropped |
| Structure | JATS/PDF extraction preserves headings, pages, notes and locators; XML entities are not resolved |
| Retention | scheduled deletion removes the file, keeps metadata and writes an audit row |
| Secrets | no key appears in the DB, logs, error text or a prompt; DPAPI/env path tested |
| Offline | a crawl with offline mode opens zero sockets and returns a refusal |
| Legal separation | a judgment or statute cannot be stored as an academic article |
| Library consumption | discovery feeds the existing screening/evidence path without a new agent |
| Dashboard counts | discovered, captured and failed counts equal the underlying rows |
| Live evidence | mocked fixtures are labelled mocked; only `--run-network` rows may say live |
| End-to-end | project → bounded crawl → canonical library → extract → screen → citation edge; restricted items stay restricted; no purchase, login or outbound act |

Evidence: `tests/test_scholarly_acquisition.py`, one opt-in live probe artifact per class-A
connector, a resolver decision log, and a library screenshot under `.run/acceptance/<date>/`.
Acceptance item 6 in the directive (licensed full text through a real entitlement) is
**blocked** until the operator supplies one; it is recorded as not tested, not passed.

### 4.14 Definitive vision completion (VIS-01…VIS-11)

Source: [46_DEFINITIVE_VISION_TRACEABILITY.md](46_DEFINITIVE_VISION_TRACEABILITY.md).

| Test | Pass condition |
| --- | --- |
| `VIS-01` one-button start | a single action with only a seed creates a default project, enqueues S01 through `run_queue` and returns `QUEUED`; a second click attaches instead of duplicating; the run parks at `FINAL_THESIS`; it approves nothing, spends nothing, contacts and submits nothing; an offline or provider failure is shown with its run event, not faked |
| `VIS-02` monitoring | a scheduled check of a fixture court/legislature feed writes a candidate with URL and check date; scheduler off or offline writes nothing |
| `VIS-03` topic control | a near-duplicate of an existing topic is flagged with the compared project and score; a flagged approval requires a named override; every selection/rejection has actor, reason and evidence; a material amendment opens a new `revisit` candidate while the rejected row keeps its decision |
| `VIS-04` point-in-time law | two provision versions coexist; a lookup at a past date returns the applicable text or `UNKNOWN` with a reason; overlapping ranges and dates before the earliest version are `UNKNOWN`; the current text is never silently used for a historical dispute |
| `VIS-05` commentary | a commentary row prints author, edition and page; its weight is `COMMENTARY_ONLY`; it cannot fill a binding-authority slot; an unchecked edition or page stays `NOT_VERIFIED`; a new edition is a new row and the earlier row is retained |
| `VIS-06` citator | a "distinguished" sentence is never stored as overruled; a signal without a paragraph locator stays `NOT_VERIFIED` and does not change case treatment; a lower court or a smaller bench cannot displace a higher or larger one; unknown rank or bench yields `UNKNOWN`, not "overruled"; a case with no edge is never labelled `GOOD_LAW` |
| `VIS-07` adversarial report | a draft cannot pass evidence review without a contrary-authority report; the gate refuses a report with zero queries or a "none found" claim without a coverage statement; an empty result states what was searched |
| `VIS-08` adapted article and package | the master paper is unchanged; the adapted article is derived and traceable to it; compliance is measured against a versioned requirement snapshot and unknown fields stay `UNKNOWN`; the export manifest lists all 16 artefacts with state, and any `partial` or `missing` row blocks `SUBMISSION_READY`; a stub is never `present` |
| `VIS-09` nine reviews | each of the nine reviews emits a report or an explicit `NOT_RUN`; the legal-accuracy report carries the fifteen §9 checks per question; any mandatory check that is not `PASS` refuses `SUBMISSION_READY` regardless of score; `MAJOR_REVISIONS` while a check is failed or not run; `MINOR_REVISIONS` only when all mandatory checks pass and findings are advisory; `SUBMISSION_READY` carries the human's name and timestamp; earlier versions keep their recorded state |
| `VIS-10` dashboard | each displayed count matches its rows; actual, pending and estimate are visually distinct; keyboard-only navigation works |
| `VIS-11` end-to-end | one recorded START-to-approval run against real sources passes the stage table in 46 §3.15 and this section with no mocked, fixture or metadata-only response in the evidence path; opportunity identification uses the reviewed discovery feed with queries and coverage recorded; a blocked provider or feed leaves the run recorded as not tested |
| §9 legal-accuracy checks | every substantive question has a fifteen-check report; no question is reported answered while a check is `FAIL` or a core check (1–8) is `UNKNOWN`; `NA` carries a reason |
| §11 prior-art record | the originality report names the query rows it used, including empty results; A02 refuses a conclusion when the record is absent or names zero queries |
| §13.3 ethics review | an empirical project without the `HUMAN_SUBJECTS` approval, unresolved personal-data findings, a missing conflict/funding statement, or a missing "no paid placement" statement each fail the review; an unrecorded venue ethics policy stays `UNKNOWN`; any failure or unknown refuses `SUBMISSION_READY`, which also needs the named human sign-off |
| §14 review matrix | one matrix per manuscript version with exactly nine rows; each report names the version, checks, located findings and limitations; `NOT_RUN` and uncleared `CONDITIONAL` never count as `PASS`; the final editorial sign-off is human-only; an earlier version's matrix is unchanged |
| No regression of safeguards | no `VIS-*` route bypasses a gate, performs an outbound submission/payment, or marks AI output human-verified |

**Blocked:** `VIS-11` needs live providers, an authorised model and operator credentials. Until
then it is recorded as **not tested**; a mocked run is not evidence.

---

## 5. Acceptance matrix for P0 items

| Backlog | Required evidence | Blocking if missing |
| --- | --- | --- |
| RUN-01 | two-process claim test + kill/reclaim + `run_events` | yes |
| RUN-02 | API returns QUEUED with no side effects; worker completes | yes |
| RUN-03 | timeout test with lease release | yes |
| RUN-04 | crash-window test + double-approve test | yes |
| RUN-05 | cancel + restart reconciliation | yes |
| DATA-01 | fresh + upgrade + guard tests | yes |
| DATA-02 | MATCH/NO_MATCH/INCONCLUSIVE/BLOCKED fixtures | yes |
| SEC-01 | SSRF matrix | yes |
| SEC-02 | bind test on every entrypoint | yes |
| SEC-03 | ₹0 bypass attempts refused | yes |
| TRUST-01 | UI/doc snapshot tests + manual review | yes |
| LIC-01 | written decision in risk register | yes for release |
| TEST-01 | 20 consecutive runs without duplicate execution | yes |
| VIS-11 | recorded real-source journey through discovery, research, manuscript, article, review, venue, package, opportunity identification and approval presentation (46 §3.15); mocks and fixtures excluded | yes for a vision-complete release |

---

## 6. Evidence and artifacts

Store per release under `.run/acceptance/<YYYY-MM-DD>/`:

- `pytest.xml` (JUnit) and the console summary;
- `ruff.txt`, `frontend-typecheck.txt`, `frontend-build.txt`;
- `migration-before.json`, `migration-after.json`, backup path;
- `queue-two-process.log`, `run_events.json`;
- `provider-probes.json` (if opt-in ran), with `network_used: true`;
- Word screenshots of footnote pane and page 1;
- PDF Unicode sample;
- `install-record.md` for E2 with exact steps and outcomes;
- a short `README.md` stating what was **not** tested.

An acceptance claim without the matching artifact is treated as "not tested".

---

## 7. Entry and exit criteria

**Entry to a release candidate:** all P0 items merged; full suite green locally; migration
tested on a copy; no secrets in tree; licence decision recorded.

**Exit (release):**

1. Every P0 item has its required evidence.
2. No open critical/high risk without a written acceptance.
3. Clean install/upgrade/uninstall performed on E2 and recorded.
4. Live end-to-end journey recorded, or the release is labelled "not end-to-end verified".
5. Provider screen and docs match the registry and file 30.
6. Word and PDF samples reviewed by a human.
7. No claim of production readiness, journal indexing, or UGC-CARE approval beyond what the
   evidence supports.

---

## 8. Flaky-test policy

- A flaky test is a defect, not a nuisance. Quarantine requires an issue, an owner, and a
  deadline.
- Concurrency tests may use retries **inside the test harness** to detect a race, never to
  hide it; the pass criterion remains "no duplicate execution in 20 runs".
- Time-based tests use fake clocks where possible; wall-clock tests document tolerance.
- Network tests are never part of the default gate.

---

## 9. What cannot be automated

- Word's repair prompt (requires Word).
- Whether a human considers a manuscript publishable.
- Whether a journal is currently indexed or UGC-CARE-listed.
- Whether a pinpoint is substantively correct (requires reading the source).
- Clean-machine installation fidelity (requires a VM).
- Provider terms compliance (requires human review of terms).

These stay manual and must be recorded; automated substitutes are not accepted as proof.
