# Automation audit

Date: 2026-12-13; updated 2026-12-16. Scope: the LexResearch AI codebase audited against the
MASTER ENGINEERING DIRECTIVE (one START action → complete research workflow) and the five
product gaps: Research Intelligence, researcher profile, human-gate autonomy, publication
readiness/verification and end-to-end proof. "Verified" means a test or a measured run on
this workstation, not a design claim.

## 1. Entry points and the Start → manuscript trace

| Layer | Where |
|---|---|
| One-click START (UI) | `frontend/src` → Overview tab → `POST /api/v1/projects/{ident}/flow/start` |
| Durable run row | `flow_runs` (`orchestration/flow_runner.py`), one active slot per project |
| Phase machine | `orchestration/directed.py` (7 phases, 16 stages, 47 steps) |
| Step engine | `orchestration/engine.py` (`Orchestrator`, per-project lock, retries, gates, budget) |
| Steps | `orchestration/workflow.py` S01–S38, S11b, A01–A08 |
| Handlers | `orchestration/handlers.py` (registered per step code) |
| Collection | `services/discovery.py`, `providers/*` via `providers/http.py` |
| Researcher profile | `services/profile.py`, routes `profile.py` (`GET/PUT /profile`, history, revert) |
| Research Intelligence | `services/feedback.py`, `governance.py`, `evaluation.py`; routes `intelligence.py` |
| Readiness / gates | `services/readiness.py`, gate packets/evidence review; routes `intelligence.py` |
| Manuscript/package | `manuscript/*`, `services/export.py`, `journals/shortlist.py`, `journals/*` |
| Windows launch | `install_and_launch.ps1` (port 8030), `desktop/desktop_app.py`, `packaging/` |

The trace START → package is exercised end-to-end by
`tests/test_directed_flow.py::test_the_whole_flow_runs_steps_and_stops_at_every_human_gate`
(offline providers; human gates approved as a named person) and by the repeatable offline
acceptance harness `scripts/run_acceptance_benchmark.py` (3 runs, recorded under
`.run/acceptance/2026-12-15/`). Neither is a live-network test.

## 2. Feature status

### Verified by tests and/or recorded runs

- **Durable run lifecycle:** start, duplicate-start suppression (`created=false`), pause/resume,
  cancel, restart recovery (`interrupted by a process restart; resume to continue`).
- **Automatic resume** after a human gate decision (`resume_after_decision`); decisions are
  atomic and resumable; gate timings are measured (machine-active vs human-decision API vs
  gate-recorded wait).
- **Human-gate enforcement:** a machine actor is refused (`human_actor_required` /
  `refused_by_policy`); no machine-approved gate exists. In the acceptance run, 9 machine
  refusals across the decision points and 0 non-human resolved approvals. Portfolio item
  verification and `ACTUAL` / `CONFIRMED` value amounts carry the same refusal, which the
  latter did not until 2026-12-22 — see §5.
- **Unified evidence packets:** every decision gate exposes one packet (`packet_version`
  `gate-packet-1`) marked `is_approval=false`, `performs_action=false`, `provisional=true`,
  `decidable_by="a named human only"`; evidence review has its own human-only record route.
- **Researcher profile:** identity/affiliation/ORCID, interests, disciplines, legal subjects,
  jurisdictions (plus the §5.1 split: primary and comparator jurisdictions, recorded separately
  and unioned back into the flat list on write), languages, skills, hardware/database-access/model
  constraints, the five separately-weighted objectives (scholarship, professional development,
  policy impact, recognition, income), technology/financial interests, methodologies, weekly
  hours, budget INR,
  publication preferences, weighted default research areas (`corporate_commercial` 8.0,
  `automobile_mobility` 8.0, `ai_technology` 9.0, `financial_regulatory` 9.0 with
  sub-interests) and avoid areas. Versioned writes with history and revert (a revert is a new
  version; no history row is deleted, and the revertible field list is derived from the same
  table the write path uses, so a newer field cannot be left behind). `GET /profile` also
  returns a `completeness` gap list naming which field groups are still empty; it states what the
  system does not know and gates nothing. Unknown objective kinds are refused by name rather than
  dropped. Wired into topic discovery, protocol fields, feasibility
  statements, timeline/budget citations and venue matching (effective cap = lower of project
  budget and profile ceiling).
- **Research Intelligence:**
  - explicit feedback (`PREFER`/`AVOID`/`NEUTRAL`) is stored as events and never edits the
    profile or a score by itself;
  - preference learning requires `MIN_SAMPLES=3` repeated signals, proposes at most
    `MAX_STEP=0.5`, stays `PROPOSED` until a named human applies or dismisses it, and applies
    only through the versioned profile write path; dismissal does not write a version;
  - local-only analytics (`local_only=true`, `telemetry_sent=false`, zero spend) and a
    sanitised local OTel span view; private notes do not leak into overviews or spans;
  - offline evaluation harness: deterministic suite `core` / `core-1`, 19 tasks, pinned
    baseline, no network/model/spend; a pass is a regression signal, not a claim about
    scholarship quality;
  - governance loop: policy snapshot/version recorded (`frozen-edf35a29caf6` in the acceptance
    policy state), change kinds classified; rubric/scoring changes require a completed
    evaluation run with zero regressions and human approval. Deterministic scoring remains
    frozen for feedback/proposals.
- **Publication readiness:** four-state machine (`NOT_READY`, `MAJOR_REVISIONS`,
  `MINOR_REVISIONS`, `SUBMISSION_READY`), rubric `readiness-1`, mandatory evidence-backed
  checks (`manuscript_present`, `manuscript_body`, `citation_integrity`,
  `claims_have_evidence`, `claims_human_verified`, `authorities_confirmed`,
  `peer_review_on_file`, `journal_selected`, `journal_legitimacy`, `venue_requirements`,
  `submission_package`, `exports_delivered`, `ai_disclosure_snapshot`). Machine assessment can
  never exceed `MINOR_REVISIONS`; `SUBMISSION_READY` requires all mandatory checks fresh PASS,
  an approved `FINAL_MANUSCRIPT` gate and a `USER` actor. Approval while mandatory checks fail
  is refused with 409 `readiness_not_approvable`. Readiness is explicitly distinct from
  acceptance prediction; the API never claims acceptance rates/probability, impact factors,
  review times, guaranteed indexing or editorial interest.
- **Journal legitimacy provenance:** verification carries dated sources and an explicit
  verified/unverified state; no indexing claim is made without a dated verified record.
- **Budget control:** shipped configuration sets a ₹500 per-paper project budget
  (`.env.example` `LRP_DEFAULT_PROJECT_BUDGET_INR=500`). `config.Settings` keeps a ₹200 compiled
  fallback and the researcher profile leaves `budget_inr` unset (0.0) until the researcher
  enters it, because existing money-control/journal-cost tests pin those defaults. An existing
  `.env` written for the older default keeps its own value (the installer never overwrites
  `.env`; an existing operator `.env` still says 200 until edited). Paid APIs are off at ₹0;
  prechecks run before requests. The acceptance run set both the project budget and the
  researcher profile `budget_inr` to ₹500 and recorded zero spend.
- **Dedup ingest** (DOI/title), search logs, audit trail; citation-integrity and evidence-ledger
  gates; manuscript exports (DOCX/PDF/MD) and package files.
- **Directed 7-phase flow** runs to `complete` with every phase done (offline).
- **Discovery concurrency, ordering, usage-row persistence, ceiling deferral, retry of failed
  pairs** (`tests/test_discovery_concurrency.py`), measured 3.89× faster than sequential in the
  synthetic benchmark.
- **Per-project orchestration serialization (new fix):** `orchestration/engine.py` uses a
  per-project re-entrant lock (`project_lock` / `_serialized`) around `plan`, `execute`, `run`,
  `resume`, and `workflow.run_pipeline` / `directed._run_phase` hold the same lock while
  creating and running the engine; `plan` refreshes task rows with `populate_existing=True`.
  This closes the race between the queue worker waking an approved step and `/flow/advance`
  resetting a live `RUNNING` task to `PENDING`, which had caused duplicate step execution.
  Regression test: `tests/test_orchestration_concurrency.py`.
- **Packaging idempotency:** `prepare_submission_package` reuses an existing `PREPARED`
  `PublicationSubmission` for the same project/journal/manuscript when its folder still holds
  `manifest.json`; it returns the reconstructed package with `reused=True` and creates no new
  code, folder, gate or submission. Test:
  `tests/test_journals.py::test_preparing_the_same_package_twice_reuses_it`. Acceptance run:
  one `SUB-0001`, 17 package files, 8 export files, 18 flow iterations, `retried_tasks=[]`.
- **Step retry backoff** is recorded and enforced with jitter; chunk retries in the flow runner
  are jittered too.
- **Per-run request ceiling** is shared across workers via `CallCounter`; a deferred stop is
  not checkpointed, so resume retries only what was not reached.

### Implemented and integrated, but only partially hardened

- **S08 enrichment** fans out DOI lookups across providers (`_enrich_one`) without a dedicated
  fixture test.
- **Heartbeats** are written per chunk, not per stage-fraction.
- **Mid-round durable checkpoints**: handlers pass `commit=False`; `run_discovery` batches
  commits when the caller asks. A crash mid-step can re-run searches (idempotent through
  dedup) rather than resume from the exact query.
- **S11 citation harvest / S11b full-text retrieval** remain sequential per paper.
- **Profile budget interplay**: venue matching uses the lower of the project budget and the
  profile ceiling; an existing `.env` written for the older default keeps its own
  `LRP_DEFAULT_PROJECT_BUDGET_INR` until changed by the operator (the app never overwrites
  `.env`).

### Partial / not done (honest gaps)

- **Per-step timeouts**: there is no orchestration-level wall-clock limit for a step. Network
  calls have HTTP/Ollama timeouts; a handler that loops without one is not bounded.
- **SSE/WebSocket progress**: the UI polls with `usePoll(reload, live, 4000)` only while a run
  is live. Bounded polling was judged adequate; no SSE channel exists.
- **CPU generation exclusion**: `LRP_FLOW_CONCURRENCY` (default 2) bounds concurrent runs,
  but there is no dedicated mutex that serialises two projects' local-model generations.
- **Live network E2E**: not demonstrated in this cycle. No hosted model key exists on this
  machine (`environment.json` records presence booleans only, all false; values never read),
  and the acceptance harness runs with `offline_mode=True` for determinism. Provider behaviour
  under live rate limits is unit-tested with recorded shapes, not proven live.
- **Generative model prose**: the local Ollama `qwen2.5:7b-instruct` endpoint was reachable
  during development but `offline_mode=True` disables it inside the harness; an ad-hoc probe
  generated about 7 tokens/s (~20 s for 84 tokens) on this CPU, too slow for full multi-section
  prose in one sitting. The acceptance manuscript is a structure-only scaffold explicitly
  labelled as containing no generated prose.
- **Readiness in the acceptance run** correctly stays `NOT_READY`: the researcher's thesis was
  recorded as one CORE `NOT_VERIFIED` claim with no fabricated source; offline, no
  claim/source or journal-index verification was possible, so `citation_integrity`,
  `claims_have_evidence`, `claims_human_verified` and `journal_legitimacy` fail and human
  approval is refused (409). Machine max was `MINOR_REVISIONS`.

### Mock / fabricated content

None found in the pipeline: providers return real shapes or an explicit OFFLINE/ERROR status;
local-AI fallbacks are labelled deterministic; the acceptance scaffold is labelled; test
fixtures are clearly test-only. No acceptance/prediction claim is fabricated.

## 3. Changes made in this cycle

1. `providers/http.py` — thread-safe `CallCounter`; session-less gateways capture `ApiUsage`
   rows in `usage_log`; `ProviderUnavailable(deferred=True)` marks ceiling stops so they are not
   checkpointed; host pacing reserves slots under a lock and sleeps outside it; explicit `0` ms
   means zero.
2. `services/discovery.py` — `run_discovery` runs one worker per provider
   (`LRP_DISCOVERY_WORKERS`, default 4) with session-less gateways; the main session persists
   usage rows and ingests responses in plan order, preserving report shape; failed
   (query, provider) pairs are reported but not checkpointed; commits batched (8);
   `enrich_library` fans out DOI lookups.
3. `orchestration/engine.py` — jittered exponential backoff with enforced `retry_at`;
   per-project `RLock` serialization of `plan/execute/run/resume`; `populate_existing=True` in
   `plan`; `Orchestrator.run` waits out deferred retries instead of busy-looping.
4. `orchestration/workflow.py`, `orchestration/directed.py` — hold `project_lock` around engine
   creation + plan + run so queue worker and `/flow/advance` cannot execute the same step twice.
5. `orchestration/flow_runner.py` — chunk-retry backoff jittered.
6. `journals/shortlist.py` — idempotent submission-package reuse (`reused=True`).
7. Product-gap services/routes/UI added earlier in this release: researcher profile + history/
   revert, feedback/preference suggestions/analytics/OTel/offline evaluation/governance,
   unified gate packets + evidence review, four-state readiness/human approval, journal
   legitimacy provenance, `ResearcherProfilePanel` / `ResearchIntelligenceConsole` /
   `ReadinessTab` in the React workbench.
8. Paper-budget alignment: `.env.example` ships `LRP_DEFAULT_PROJECT_BUDGET_INR=500` (₹500 per
   paper; compiled fallback remains 200 and profile `budget_inr` stays unset until entered
   because existing cost/journal tests pin those defaults), and `api/routes/projects.py` /
   `cost/ledger.py` docstrings, `README.md`, `docs/AUTOMATION_ARCHITECTURE.md`,
   `docs/USER_GUIDE.md` describe the distinction. Existing `.env` is never overwritten.
9. Tests added: `tests/test_discovery_concurrency.py` (6), `tests/test_orchestration_concurrency.py`
   (1), package-idempotency test in `tests/test_journals.py`, plus the intelligence/profile/
   readiness suites. Benchmark script: `scripts/benchmark_discovery.py` (discovery) and
   `scripts/run_acceptance_benchmark.py` (offline acceptance, 13 criteria/run).

## 4. Requirement ↔ status summary

| Directive area | Status |
|---|---|
| Central orchestrator, Start action | Implemented, verified offline |
| Durable state, leases, recovery | Implemented, verified for restart/recovery |
| Automatic retries + backoff + jitter | Implemented, verified by unit tests |
| Bounded concurrency, provider pacing | Implemented, measured (3.89×) |
| Per-project execution serialization | Implemented, regression-tested |
| Caching | Existing HTTP cache + LLM cache; measured 100% hit on warm re-run |
| Deterministic non-LLM steps | Design: validate/normalise/dedup/format in Python |
| Research Intelligence | Implemented, verified by tests and acceptance run |
| Researcher profile + wiring | Implemented, verified by tests and acceptance run |
| Human-gate autonomy / packets / timings | Implemented, verified; machine actors refused |
| Readiness machine + human approval | Implemented, verified including refusal while checks fail |
| Journal legitimacy provenance | Implemented; no unverified indexing claims |
| ₹500 paper budget (shipped config/profile) / ₹0 paid | Implemented, verified by tests; acceptance ₹500 envelope, ₹0 spend |
| Failure isolation/fallback | Provider errors reported, siblings unaffected (tested) |
| Project isolation | Per-project scoping; duplicate start prevented |
| Full E2E without manual stage starts | Verified offline with immediate human gate decisions; live network/model not demonstrated |
| Manuscript revision loop | Implemented (S31/S32) and exercised in the offline walk |
| Packaging idempotency | Implemented, regression-tested, acceptance clean (`SUB-0001` once) |

## 5. Charter disposition sweep (2026-12-22)

All 164 goal cards in `docs/charter/goal-register.json` now carry a status with file-level evidence in
`docs/charter/goal-status.json`; none reads `unknown`. The distribution is the honest one, not the
aspirational one: 1 `verified-working`, 88 `working-with-limitations`, 71 `partially-implemented`,
1 `configuration-dependent`, 3 `not-implemented`. Regenerated traceability reports `tasks=899 goals=164
reqs=62`, no test-less task, no goal without a requirement, no unreached requirement. Critical CI
(31 modules): 748 passed, 0 failures, 0 skips, exit 0.

The sweep contradicts three things this document's §2 phrasing could be read to imply, so they are stated
here rather than left to inference:

- **Human-only controls were not exhaustive.** The bullet above held for approval gates and evidence
  review, but a machine actor could still write an `ACTUAL` portfolio amount. Fixed:
  `portfolio/service.py:124-146` refuses a non-`USER` actor for `ACTUAL`/`CONFIRMED`,
  `api/routes/portfolio.py:152-156` threads the actor kind it already had, and
  `tests/test_growth_spine.py` asserts both the refusal and the human success.
- **"Rights fail closed" is true only for content that is linked to an access case.** Enforcement is
  genuinely broad (ingestion, re-extraction, search, LLM transfer, export, package assembly), but an
  unlinked document passes every gate (`source_access/lifecycle.py:137-142`,
  `services/documents.py:555`) and uploads open no case and record no licence note
  (`api/routes/library.py:647-686`). See LRAI-SARRE-005 and LRAI-SARRE-008.
- **Retraction handling is enforcement without an input.** The statuses are honoured when set by hand but
  no route, service path or provider mapping can set them, so the protection is dormant
  (LRAI-SARRE-002).

Recorded as defects, with the site named in the card evidence (the paragraph below says which were closed
the same day): `journals/discovery.py:834` overwrites
`match_score`/`match_rationale` so venue-assessment history is lost; `cfp/service.py` updated watched calls
in place, which LRAI-OPP-011 asks against; `source_access/service.py` discarded the rights
reviewer identity although the columns exist; `planning/protocol.py:560-567,610-624` labels an edit
`human_written` and approves without checking `missing_fields`;
`requirements.txt` bundled the AGPL `pymupdf` that `pyproject.toml:36-38` declares optional; and
`frontend/src/pages/SourceAccessCentre.tsx:183` offered an `IMPORTANCE` value the backend rejects.

Five of the recorded defects were closed on 2026-12-22, each re-measured through the critical CI run-set
(31 modules, exit 0, 748 passed then 749 once the rights test was added, 750 with the new migration test).
The portfolio money guard is
described above. The second is the rights-author guard: `verified_by` / `verified_by_kind` / `verified_at` were
columns nothing wrote, and `record_rights` and `create_case` now take the actor kind the route already
computed (`source_access/service.py:83-85,164-166`, `api/routes/source_access.py:123,128,148,154`), storing
an automation as `AGENT` rather than letting it read as a person and leaving an all-UNKNOWN default row
unattributed; `tests/test_rights_lifecycle.py` covers all four cases. The third is the `IMPORTANCE` hint,
which now names the values `sarrie.IMPORTANCE_LEVELS` accepts. The fourth is the AGPL licensing mismatch:
`requirements.txt` shipped `pymupdf>=1.24` as a runtime requirement
while `pyproject.toml:36-38`, README.md:166-167 and `docs/release/17_KNOWN_LIMITATIONS.md:15-16` all say the
AGPL library is *not* a default dependency, so three published documents described a licence posture the
shipped manifest silently broke. The runtime line is removed and the four test modules that build real PDFs
now take `pymupdf` from `requirements-dev.txt`, which changes no test. The absence path was measured, not
inferred: with the import blocked, `extraction/text._extract_pdf` returns `status=FAILED` saying
"pymupdf is not importable, so PDF text cannot be extracted" and
`manuscript/pdf_export.write_pdf` raises its AGPL refusal without writing a file; DOCX and Markdown
extraction and export are unaffected. Whether any *distributed* build carries PyMuPDF remains an operator
decision, recorded in `docs/release/01_AUDIT_AND_DISPOSITION.md` — this change does not make it.

The fifth is the reassessment LRAI-OPP-011 forbids. A recheck now archives the version it replaces before
the live row moves on: `cfp_capture_snapshots` (`db/models_cfp.py:110`) is append-only, holds the superseded
field set together with the fit that was scored from it, names the check that replaced it, and lists the
fields that moved (`cfp/service.py:123,276`); `GET /api/v1/projects/{id}/cfp/{code}/history`
(`api/routes/cfp.py:208`) returns those versions plus the current one. `tests/test_cfp.py:178,222` cover the
deadline that survived a recheck, the check that found the same page and added nothing, and the rule that a
check's own bookkeeping is not reported as a finding about the call. The table needed no ledger step: it is
metadata-declared and reaches an existing database through `migrate()`'s repair path, which
`tests/test_migrations.py:126` asserts instead of assuming, so the schema head stays 16 while the declared
table count moves to 86. What remains open on that card is the rest of it — no watchlist for research issues
or authorities, and no monitoring surface in `frontend/src`.

The sixth recorded defect, `journals/discovery.py:834` overwriting `match_score`/`match_rationale` so a venue
ranking could not be read back, was closed on 2026-12-24 under LRAI-JRN-003. `venue_assessments`
(`db/models_output.py:196`) is append-only and holds, for every write, the score, the eight factor readings,
the weights in force, the integrity pen, the position assigned, the manuscript reference and a SHA-256 of the
text it was read from; `record_assessment` (`journals/discovery.py:906`) is called from all three writers
(`discovery.py:870`, `shortlist.py:160`, `llm/agents/writing.py:652`), and `scorer_version()`
(`discovery.py:683`) fingerprints the weighting so a ranking made under different weights is visible as one
rather than being rescored into agreement. History is keyed on the venue's code, not its row id, so the
readings outlive the venue (`assessment_history`, `discovery.py:975`), and
`GET /api/v1/projects/{ident}/journals/{journal_id}/assessments` (`api/routes/journals.py:726`) answers it
without scoring or writing. The fifth task on that card — sensitivity analysis — is met by
`weight_sensitivity` (`discovery.py:1031`), which re-ranks the *same* readings with one weight moved by 0.05
in each direction and reports `order_changed`, `venues_moved`, leader flips and a
`stable`/`order-sensitive`/`leader-sensitive` verdict, returned on the shortlist route
(`api/routes/journals.py:687`). It is arithmetic on the stored factor readings, not a re-derivation from
source text, and the React UI does not show it yet. Covered by `tests/test_journals.py:887,924,944` and
`tests/test_api_areas.py:926`. Re-measured the same day: critical CI 31 modules **750 passed**, 0 failures,
0 skips, exit 0; full offline run-set 58 modules **1500 collected = 1498 passed + 1 skipped + 1 xfailed**,
exit 0; frontend 44 tests over 13 files; 87 declared tables, schema head still 16 for the same repair-path
reason as above. The API surface is unchanged at 308 operations over 272 paths — the sensitivity block is a
field on an existing route, so no count pin moved.

Quantitative and historical research design (LRAI-MTH-006) has no implementation at all, which also means
the platform cannot produce a numeric finding, fabricated or otherwise.
