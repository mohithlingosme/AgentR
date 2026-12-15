# Current feature matrix

Status vocabulary: **IMPLEMENTED** (code plus evidence it runs), **PARTIAL** (real code, not
verified end to end or narrower than the specification), **BLOCKED** (external dependency
prevents completion), **MISSING**.

Updated 2026-12-13 after the master-implementation work. Evidence is named inline; test counts
are in `CURRENT_TEST_BASELINE.md`.

## Autonomy and execution

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| One-click START from the UI | IMPLEMENTED | `AutonomyConsole.tsx` → `POST /flow/start`; live run `FLOW-19b7dfb161` started from the UI. |
| Persistent run identity | IMPLEMENTED | Durable `flow_runs` table; the run survives page close and restart. |
| Per-project lock, duplicate-start protection | IMPLEMENTED | One active slot per project; a second start returns the same run with `created=false`. |
| Bounded execution, per-step retry | IMPLEMENTED | `MAX_STEPS_PER_ADVANCE=40`, `MAX_CHUNKS`, per-step retries, 600 s model-call timeout. |
| Heartbeat and restart recovery | IMPLEMENTED | Heartbeat per chunk; `recover_stale()` marks dead runs `PAUSED` with an explicit reason. Observed twice. |
| Cancellation | IMPLEMENTED | `POST /flow/cancel`; the loop stops after the current step and records why. |
| Pause/resume after human approval | IMPLEMENTED | `resume_after_decision(project_id)` from every decision route; observed on topic, protocol and target gates. |
| Human-signature validation on decisions | IMPLEMENTED | `deps.human_signature`; 403 `human_actor_required` for non-USER actors. |
| Budget halt | IMPLEMENTED | Cost controller INR 200, paid ceiling 0, orchestrator parks on budget stop. |
| Long-run write-lock safety | IMPLEMENTED | RUNNING marker committed before the handler; regression test `test_a_running_step_does_not_hold_the_database_write_lock`. |

## Topic, protocol, venue

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| ≥10 differentiated topics with dossiers | IMPLEMENTED | `planning/topics.py` `MIN_CANDIDATES=10`; origin/basis provenance per candidate. |
| 30/25/25/20 deterministic scoring + AI explanation | IMPLEMENTED | Weights significance 0.30, feasibility 0.25, originality room 0.25, data access 0.20. |
| Bounded originality language | IMPLEMENTED | Topics do not claim novelty; originality is a separate bounded comparison. |
| Protocol with profile-supported fields | IMPLEMENTED | Fifteen fields; each `derived` or `needs_input`; approved-topic fallback. |
| Human topic/protocol gates | IMPLEMENTED | USER-only approvals; auto-resume. |
| Eight-factor transparent venue fit | IMPLEMENTED | `MATCH_WEIGHTS` in `journals/discovery.py`; weights sum to 1.0. |
| Best/second/third recommendation with integrity separation | IMPLEMENTED | `journals/recommendation.py`; blocked venues never appear in picks. |
| Human target approval (`JOURNAL_SELECTION`) | IMPLEMENTED | Gate payload carries recommendation, sources, limitations, candidate rationale. |

## CFP subsystem

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| CFP module | IMPLEMENTED | `src/legalresearch/cfp/{service,extract,feeds,matching}.py`; routes in `api/routes/cfp.py`. |
| Multi-type opportunities | IMPLEMENTED | Journal calls, special issues, conferences, chapters, competitions stored by type. |
| RSS/Atom and official-page adapters | IMPLEMENTED | Feed parsing and same-host link extraction through the shared gateway. |
| robots/rate limits, no CAPTCHA/auth/paywall bypass | IMPLEMENTED | Enforced at `providers/http.py`; refusals recorded. |
| Structured extraction with evidence/unknowns | IMPLEMENTED | Fields stored only when present; unknown stays unknown. |
| Monitoring, deadline alerts, change detection | IMPLEMENTED | Durable scheduler jobs; deadline window and change notes on rows. |
| Topic matching with explanation | IMPLEMENTED | Deterministic match JSON with factors; ranking before display. |
| CFP management UI | PARTIAL | Active CFPs appear in the publication recommendation panel; discovery/watchlist creation is API/CLI-only. |
| Never auto-approve or contact | IMPLEMENTED | No code path; availability separated from legitimacy in API and UI. |

## Research and evidence

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| Multi-provider literature search | IMPLEMENTED | 19 providers; metadata-only where the provider is metadata-only. |
| Official legal source capture | PARTIAL | Provider blocks documented (e-Gazette TLS, India Code 403, Singapore 403); rows keep failures. |
| Instrument/provision/amendment/status | PARTIAL | Rows exist with `verification_status`; historical vs current handling is narrow. |
| Case law metadata, citation, pinpoint, treatment | PARTIAL | Fields exist; most remain `NOT_VERIFIED` until a human checks. |
| Claim/evidence ledger | IMPLEMENTED | Claims ↔ sources with quote/pinpoint; ledger step and CSV export. |
| Never auto-verify a claim | IMPLEMENTED | Only the human review route changes verification. |
| Full-text → claims extraction | PARTIAL | Handler exists; not demonstrated at scale on the live pilot. |

## Manuscript

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| Adaptive outline with word allocation | IMPLEMENTED | Supplied outline or scaled house structure; length scaled to target words. |
| Section-by-section drafting | IMPLEMENTED | Agent loops every requested section with RQs, thesis, ledger spine, citation style. |
| Abstract and keywords | IMPLEMENTED | Composed deterministically from recorded claims and outline (no model invention). |
| `[SOURCE NEEDED]` / `[LEGAL VERIFICATION REQUIRED]` / `[PINPOINT REQUIRED]` | IMPLEMENTED | Markers preserved; unresolved markers force readiness BLOCKING. |
| Readings/marker readiness levels | IMPLEMENTED | `manuscript.py` `readiness()`; BLOCKING/WARNING/INFORMATION/CLEAR; tested and rendered. |
| Author style calibration without copying | IMPLEMENTED | Only `WritingSample.approved_for_style` samples; explicit no-imitation note otherwise. |
| Anonymised independent peer review | IMPLEMENTED | S31 handler; report labelled machine review; not external refereeing. |
| Immutable revision versions | IMPLEMENTED | `ManuscriptVersion` rows are never rewritten; revision creates a new version. |
| Human final manuscript approval | IMPLEMENTED | `FINAL_MANUSCRIPT` USER-only gate on a named version. |
| Manuscript Studio UI | IMPLEMENTED | Readiness panel, marker list, exports; crash found and fixed this phase. |

## Publication, compliance, package

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| Venue requirement capture and versioning | IMPLEMENTED | `journals/requirements.py`; numbered snapshots with source URL. |
| Compliance checks with uncertainty | IMPLEMENTED | PASS/WARNING/BLOCKING/UNKNOWN; never edits the manuscript. |
| DOCX/PDF/Markdown export | IMPLEMENTED | DOCX/PDF use numbered endnotes with an explicit formatting note (no true footnotes). |
| Package with §12 artefacts | PARTIAL | Anonymised manuscript, cover-letter draft, highlights, unchecked checklist, bibliography, refusal file. Citation report, source register, evidence ledger, peer-review report and revision history live in the database/export bundle but are not all inside the package folder. |
| No auto submission/contact/payment | IMPLEMENTED | Submit route refuses with 409; recording is a human act. |
| Indexing/legitimacy verification | BLOCKED | Scopus/WoS/UGC-CARE have no free machine route; stays `NOT_CHECKED` with official URLs. |
| Publication recommendation UI | IMPLEMENTED | Panel in `PublicationTab.tsx`: picks, factors, twelve dimensions, CFPs, never-claimed list. |

## UI and operations

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| React primary UI, 17 project tabs | IMPLEMENTED | Built; typecheck and production build pass. |
| One primary START action | IMPLEMENTED | Home console button; real run state from the backend. |
| Live execution console from backend state | IMPLEMENTED | Status, phase, steps, heartbeat, pending approval, next act. |
| Consolidated approval inbox | IMPLEMENTED | Payload shows what/why/recommendation/sources/limitations; approval auto-resumes. |
| Standard journey not split across tabs | IMPLEMENTED | `DirectedFlow` phase rail drives one journey; tabs are deep-dive views. |
| Backups, restore, integrity, redaction | IMPLEMENTED | `ops/` modules and tests; additive-safe restores. |
| Windows launch | IMPLEMENTED | `install_and_launch.ps1`; single origin on 8030. |
| Streamlit retained | IMPLEMENTED | Legacy dashboard still runs (`serve ui`). |

## Summary

The autonomous runner, topic/protocol/target gates, CFP engine, eight-factor recommendation,
manuscript readiness and the consolidated UI are now implemented and exercised. Partial areas
are legal-source depth, package completeness, CFP management UI and scale of claim extraction.
Externally blocked: machine-verifiable indexing. Not claimed: a complete one-session live
journey on CPU-only inference (see `KNOWN_LIMITATIONS.md`).
