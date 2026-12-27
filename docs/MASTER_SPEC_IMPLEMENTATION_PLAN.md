# LexResearch AI — Master Specification Implementation Blueprint

**Document version:** 1.0 (first execution pass)  
**Date:** 16 December 2026  
**Scope:** Implementation of the *LEXRESEARCH AI — Master Product, Workflow & Technical Implementation Specification* (v1.0, 16 Dec 2026) and its workflow flowchart.  
**Approved plan:** `C:\Users\mohit\.qoder\plans\hushed-vault-crow.md` — user selected **Full phased implementation**.  
**Live baseline:** repository working tree at v1.3.0 (FastAPI + React 19/TypeScript + SQLite WAL/FTS5), Python 3.11.9, approximately 830 collected backend tests before this pass.  
**Execution boundary for this pass:** WP-BLUEPRINT + P0 closeout only; Phase 1 has **not** started and waits for human review.

> This document is the implementation authority for subsequent phases. Where the specification describes an earlier baseline and the live repository already implements a stronger capability, **the live code and its passing tests are the baseline**; later work extends them additively and records the delta instead of rewriting them blindly.

---

## 1. Authority and non-negotiable constraints

These rules apply to every work package in this document:

| Constraint | Enforcement |
|---|---|
| Live code and tests are the baseline | Audit before editing; reuse existing services, enums, routes and tests. Never replace a working subsystem with a parallel copy. |
| Additive schema changes only | Migrations add tables/columns/indexes only; guarded by `assert_additive` in `db/migrations.py`. No destructive SQL, no live database reset, no dropping data. |
| Test data only | Tests use temporary SQLite files, temporary `.env` paths and dummy credentials. Never read, print, copy or modify the operator's real `.env` or live database; only read-only inspection of production data is ever permissible outside tests. |
| No hardcoded secrets | Credentials come only from environment or configuration managed through the allowlisted environment manager; placeholders in docs/tests. |
| Human authority | Approval gates are resolved only by a named `USER` actor. Machine actors cannot approve, verify claims, final-approve manuscripts, submit papers, email editors, sign documents or pay fees. |
| No spend | Paid APIs remain off by default; purchases/subscriptions require a separate explicit human budget decision. Single-use paid approvals are consumed by one call. |
| Citation and factual integrity | Never invent citations, authorities, claims or provider capabilities. Empty/failed searches never prove novelty or absence of contrary authority. Preserve `UNKNOWN` legal status until verified. |
| Tests are never weakened | Existing assertions are preserved; counts/version pins are updated only when the code legitimately changes and a new assertion pins the new behavior. |
| Deleted root documents | Root markdown files deleted before this work are **not** recreated or edited; only the tracked `README.md` was reconciled to link to existing documents. |
| PyMuPDF AGPL | Current PyMuPDF shipping is refused for distribution; Phase 3.2 is decision-blocked until a permissibly licensed extractor is adopted or PyMuPDF is made an optional compliant installation. Do not silently ship it. |
| No production-ready claim | A package is accepted only with recorded test/browser/evidence results; security or UI acceptance is never inferred from compilation alone. |
| Frontend evidence | Any UI work package must be verified in a browser against a disposable local server and temporary database/config; compile success alone is insufficient. |
| Review gates | Each phase/package stops at its boundary for human review. Phase 1 does not start until this P0 wave is accepted. |

---

## 2. Specification-to-implementation crosswalk

The specification uses wave labels `P0`–`P5`; this repository executes them as bounded phases with work packages.

| Spec wave | Meaning in specification | Implementation phase / work packages |
|---|---|---|
| **P0** | Trust, safety, execution integrity, configuration truth | **WP-BLUEPRINT**, **P0-1** durable execution integrity, **P0-2** safety/citation invariants, **P0-3** configuration and truth reconciliation |
| **P1** | Profile, intake surface, settings/UI foundation | **Phase 1** (1.1 frontend harness, 1.2 profile/capability/budget), **Phase 2** (2.1 opportunity register/three intake paths, 2.2 Opportunity Centre/CFP UI) |
| **P2** | Qualification, source rights, breadth/novelty, CFP | **Phase 3** (3.1 rights model/Source Access Centre, 3.2 acquisition routes/extraction licensing), **Phase 4** (4.1 ROQE, 4.2 benchmark and calibration), plus 2.2 CFP UI |
| **P3** | Adaptive research cycles, legal/method depth | **Phase 5** (5.1 charters, cycles, change control), **Phase 6** (6.1 date-aware authority intelligence, 6.2 methodology plans) |
| **P4** | Journal-neutral manuscript, review, publication package | **Phase 7** (7.1 journal-ready manuscript production, 7.2 publication/CFP completion) |
| **P5** | Portfolio, value analytics, monitoring | **Phase 8** (8.1 verified portfolio/opportunities, 8.2 value analytics/monitoring) |
| **Existing** | Already in live v1.3.0; reuse and regression-guard | Provider registry/gateway, cost controller, human-only verification, submission refusal, transactional approvals, journal fit/legitimacy, claim–locator persistence |

### 2.1 State-vocabulary alignment policy

Specification Appendix A states that existing code values must be mapped to canonical concepts rather than replaced blindly. Therefore:

1. Before any model/UI change touching a lifecycle (opportunity, project, research cycle), inventory current enums, model columns, API payloads and UI labels.
2. Add canonical fields/states additively (new tables/columns or translation helpers); do not rename/drop existing enum values used by live records.
3. Map explicitly and test both directions (canonical ↔ existing). Existing project stages and approval gates remain authoritative for existing rows.
4. New lifecycle transitions must be validated and auditable; rejected/archived records remain retrievable.

---

## 3. Live delta register (audited baseline)

Status values: **implemented** (exists with tests), **partial** (subset exists; gap listed), **missing** (no implementation), **decision-blocked** (needs human decision before shipping).

| Capability | Status | Live modules / evidence | Gap / next action |
|---|---|---|---|
| Provider registry + truthful status | implemented | `providers/registry.py`, 21 adapters, `tests/test_providers_*`, `test_truthful_claims.py`; Consensus has no adapter and is asserted absent from registry | P0-3 removed the misleading Consensus adapter row from `docs/PROVIDER_CONFIGURATION.md`; keep claims pinned |
| Outbound HTTP gateway / SSRF / robots / cache / budget precheck | implemented | `providers/http.py`, `tests/test_ssrf_guard.py`, `test_offline_guard.py` | P0-2 added private DNS-answer, mixed-answer and redirect-to-hostname-resolving-private adversarial tests; all outbound calls must keep using this gateway |
| Durable queue with idempotency, lease, reclaim, append-only events | implemented (P0-1 extended) | `services/queue.py`, `db/models_queue.py`, migrations v5, `tests/test_run_queue.py`, `test_queue_reclaim.py`, `test_queue_execution.py` | Pre-P0 gap: no monotonic fencing token, stale owner transitions possible; P0-1 adds `fencing_token`, guarded transitions, `holds_lease`, `LeaseKeeper` and flow-worker integration; migration v7 additive |
| Long-handler lease renewal + stale-worker settlement refusal | implemented (P0-1) | `services/queue.py` `LeaseKeeper`; `orchestration/flow_runner.py` `_execute_item` / `_execute_flow_chunk` | Lease renewed during chunks; lost lease triggers cancellation reason, rollback check and skips settlement; tests added in `tests/test_run_queue.py` |
| Transactional human-only approvals + successor handoff | implemented | `services/projects.py` (`decide_approval`, `handoff_approved_step`, `cascade_gate_siblings`), `api/routes/approvals.py`, `tests/test_gate_transactions.py`, `test_budget_scope.py` | P0-2 added direct service-layer machine-signer regression test; API guard already returns 403 `human_actor_required` |
| Cost controller / paid-API kill switches / single-use approval | implemented | `cost/ledger.py`, `tests/test_costs.py`, `test_budget_scope.py` (no approval, small approval, single consumption, zero budget, cross-project, scope) | Reuse unchanged; no paid calls in tests |
| Citation machine lookup vs human verification | implemented | `citation/verify.py`, `citation/checks.py`, `db/models_citation.py`, `tests/test_citation_verification.py` | P0-2 added no-match-not-downgrading regression; machine lookup never changes `VerificationStatus`/`verified_by`; no promotion API exists |
| Environment Configuration Manager (allowlist, write-only secrets, atomic lock/write, restart status) | implemented | `services/environment_config.py`, `api/routes/environment.py`, frontend environment page; `tests/test_environment_config.py` | P0-3 aligns path: development `PROJECT_ROOT/.env`, frozen desktop `APP_HOME/.env` (`LRP_HOME` or `%LOCALAPPDATA%\LexResearch AI`); tests added with temp dirs |
| Additive migration ledger and drift repair | implemented | `db/migrations.py` (`assert_additive`, steps 1–7), `tests/test_migrations.py` | P0-1 added step 7 `queue_fencing`; fresh/upgrade row preservation tests updated to head 7 |
| Backup/restore and recovery helpers | implemented (existing) | `ops/backup.py`, `ops/recovery.py`, `ops/storage.py`, `tests/test_ops.py` | Re-verify with temp paths when Phase 1.2 exposes safe controls; never touch live backups in tests |
| Versioned research profile | implemented (Phase 1.2) | `services/profile.py`, `api/routes/profile.py`, `ResearcherProfile.tsx` history/revert/reset | Immutable version snapshots remain a Phase 2 extension (v8) |
| Provider capability snapshot and budget visibility in profile UI | implemented (Phase 1.2) | Read-only "Capability and budget snapshot" in `PlatformSettings.tsx`; counts pinned by `PlatformSettings.test.tsx` | Extend with qualification thresholds and rights policy in later phases |
| Frontend test harness | missing | Frontend has typecheck/build scripts only | Phase 1.1 add test tooling and critical smoke coverage |
| Three intake paths + common opportunity register | partial/missing | `TopicCandidate` (`db/models_plan.py`, `planning/topics.py`), `cfp` subsystem (`cfp/*`, `db/models_cfp.py`); no unified opportunity model with origin/provenance/deadline/dedupe/lifecycle | Phase 2.1 additive canonical opportunity model reusing existing candidates/CFP; no auto project creation |
| CFP UI management | partial | `cfp/*` services + routes (`api/routes/cfp.py`) and existing tab; no dedicated Opportunity Centre/CFP management UI | Phase 2.2 |
| Source versions + SARRE permissions + retention | partial/missing | `db/models_sources.py`, extraction, FTS, Zotero exist; no explicit version-aware permission model or access states | Phase 3.1; metadata must never imply full-text rights |
| Acquisition routes / user upload provenance / rights-aware retention | partial | PDF/DOCX/RIS/BibTeX intake, uploads and Zotero import exist; manual capture/legal-db provenance and retention deletion controls incomplete | Phase 3.2; PyMuPDF licensing decision blocks shipping |
| ROQE deterministic qualification engine | partial | `planning/topics.py` rubric/scoring subset; typed topic candidates/gaps exist | Phase 4.1 add non-compensatory G1–G8, versioned 0–5 rubric, deterministic score, ECI, objections, sensitivity/rank stability, reassessment |
| Qualification benchmark / calibration | missing | No held-out labelled benchmark harness | Phase 4.2; thresholds remain configurable pilot settings pending owner sign-off |
| Research charters, cycles, iterations, change control | missing | Directed flow (`orchestration/directed.py`, `flow_runner.py`) and 47 workflow steps exist as execution base | Phase 5.1 attach charters/cycles/iterations to queue/workflow; material change approval + stale marking |
| Date-aware legal authority / citator / contrary-authority report | partial | `legal/statutes.py`, `legal/cases.py`, `legal/comparative.py`, `db/models_legal.py`, `tests/test_providers_legal_2.py`; preserves UNKNOWN status | Phase 6.1 add as-of versions, hierarchy guards, treatment/conflicts, mandatory contrary-authority report with coverage limits |
| Research methodology families and empirical governance | partial | `planning/protocol.py` has protocol fields; empirical ethics/consent/sampling/data-governance plan controls missing | Phase 6.2 |
| Journal-neutral master manuscript + journal adaptation + native Word footnotes | partial | `manuscript/assembly.py`, `docx_export.py`, `export.py`, `pdf_export.py`, readiness; master exists, formatting/export checks exist | Phase 7.1 journal-adapted versions linked to requirement snapshots, native Word footnotes, revision comparison, 9-pass review matrix, 16-artifact manifest; human `HUMAN_APPROVED_FINAL` remains mandatory |
| Journal intelligence, legitimacy, recommendation, requirements, shortlist | implemented (core) | `journals/discovery.py`, `legitimacy.py`, `recommendation.py`, `requirements.py`, `shortlist.py`, `tests/test_journals.py`, `test_intelligence.py`; 8-factor fit + 12 due-diligence dimensions | Phase 7.2 extend CFP monitoring, publication records, verified DOI capture, human-recorded submission status; no auto-submit/email/pay |
| Verified portfolio / value analytics / monitoring | missing | No portfolio/value module; analytics service exists for research metrics | Phase 8 add verified academic/professional records, labelled actual/confirmed/pending/estimated amounts, opt-in bounded monitoring |
| UI blocked/waiting/unverified explanations | partial | Readiness, approval centre, flow console, environment page show honest states; new surfaces must follow rule | Phase 1.1 harness pins critical states; every later UI WP tests and explains blocked/next-action states |
| PyMuPDF AGPL distribution decision | decision-blocked | `extraction/` PDF extraction exists; current dependency cannot be shipped under AGPL-compatible distribution without decision | Human decision required before Phase 3.2 shipping: replace with permissive extractor or optional/compliant install |

---

## 4. Architecture invariants and attachment points

1. **Queue-only durable execution.** Any long-running or externally triggered work is enqueued as a `RunQueue` row with an idempotency key and executed by the worker. Each claim increments `fencing_token`; heartbeat/complete/fail/release/park require owner + token while provided. A worker that loses its lease cancels/aborts at safe boundaries and cannot settle the row. New phases attach cycle/opportunity/import/export jobs through `services/queue.py` and `orchestration/flow_runner.py`, not ad hoc threads with durable writes.
2. **Transactional approval and successor creation.** Gate decision + scope consumption + successor queue enqueue/park wake happen in one DB transaction (`services/projects.py`). New approval types (charters, material changes, rights purchases if ever approved) use the same pattern and remain human-only via API and service.
3. **Rights before processing.** Every source has provenance and recorded permission dimensions (read/retrieve/process/TDM/retain/quote/export) and distinct version levels (metadata/abstract/full text/accepted manuscript/version of record). Processors/exporters consult the rights model; metadata does not grant full-text access; restricted text is excluded from exports/packages; retention/deletion is auditable. Attachment: `models_sources.py`, extraction/intake/export services, package builders, Source Access Centre UI.
4. **Versioned research artifacts.** Profiles, charters, protocols, methodologies, qualification assessments, requirement snapshots, manuscripts/adaptations and approval records carry version identity and history. Rejected/declined records remain reassessable. Attachment: additive models under `db/`, services, API and UI.
5. **Human authority boundary.** Machine actors may create PENDING gates, compute machine-scoped findings and draft; they may not resolve gates, set claim/source `VERIFIED`, mark final manuscript approval, submit, email, sign or pay. Machine verification rows remain separate from human verification columns. New WPs reuse `decide_approval`/actor checks and add regression tests.
6. **Secrets and configuration.** Only the Environment Configuration Manager writes `.env`; allowlist, secret write-only responses, validation before disk, atomic replacement with lock, symlink/reparse refusal, comment preservation, environment precedence visibility, restart-required reporting. Development path `PROJECT_ROOT/.env`; frozen desktop path `APP_HOME/.env`.
7. **Truthful external claims.** Provider/status/UI/docs claims match registry and evidence; no invented capability, indexing claim, citation or completeness statement. Evidence must label fixture/mocked/local-model/real-provider/human sources.
8. **Additive data evolution.** Every schema change is an additive migration step with checksum ledger, drift detection/repair and temp-database upgrade tests proving existing rows survive.

---

## 5. Requirement traceability matrix (REQ-001 – REQ-062)

Columns: **ID**, **Requirement (from specification)**, **Spec wave**, **Status after P0 pass**, **Current module/evidence**, **Target WP / acceptance gate**. Status follows the live delta register; "implemented" means code exists and is regression-guarded in this pass unless noted.

| ID | Requirement | Wave | Status | Current module / evidence | Target WP / gate |
|---|---|---|---|---|---|
| REQ-001 | Separate user idea, autonomous research discovery and external opportunity intake. | P1 | partial | `planning/topics.py`, `services/discovery.py`, `cfp/*`; no three explicit intake paths feeding one register | Phase 2.1 distinct origin paths; tests per path and no cross-contamination |
| REQ-002 | Common opportunity register retains origin/provenance/deadline. | P1 | missing | No unified canonical opportunity model; existing `TopicCandidate` and CFP tables are domain-specific | Phase 2.1 additive model, dedupe/lifecycle/watchlists, additive backfill; provenance/deadline tests |
| REQ-003 | Versioned Research Intelligence Profile. | P1 | partial | `services/profile.py`, `api/routes/profile.py`; versioning exists but history/revert/default completeness pending | Phase 1.2 complete history/revert/default tests |
| REQ-004 | Research candidates are not automatically promoted to projects. | P1 | partial | Existing creation requires explicit project API/CLI action; unified intake does not exist | Phase 2.1 enforce intake never creates projects; regression/API test |
| REQ-005 | Bounded preliminary feasibility precedes topic approval. | P1 | partial | `planning/topics.py` rubric/scoring, protocol step; no explicit bounded feasibility gate record before approval | Phase 2.1/4.1 record feasibility summary and approval gate before promotion |
| REQ-006 | Prior-art search records exact queries, providers, dates and limits. | P1/P2 | partial | Discovery logs provider/request metadata and `api_usage`; full reproducibility record for every search pending | Phase 2.1/3.1 search-log artifact with query/provider/date/limit fields; reproducible log tests |
| REQ-007 | Gap assessment includes closest works, citation expansion and contrary work. | P2 | partial | `services/discovery.py`, `graph/citations.py`, `planning/topics.py` gap records; contrary-work step not mandatory | Phase 2.1/4.1 gap assessment fields and tests for closest/contrary/citation expansion |
| REQ-008 | No novelty claim from empty/failed search. | P2 | partial | Provider statuses report offline/failure; discovery notes; normative guard needs explicit test across gap/ROQE outputs | Phase 2.1/4.1 refusal test: empty/failed search cannot yield novelty claim |
| REQ-009 | ROQE uses non-compensatory gates G1–G8. | P2 | partial | Topic candidate scoring subset in `planning/topics.py`; no G1–G8 hard gates | Phase 4.1 versioned gate evaluation; one failing gate rejects despite high score |
| REQ-010 | ROQE has versioned 100-point rubric and anchored 0–5 ratings. | P2 | partial | Rubric constants exist for topics; not full versioned ROQE rubric | Phase 4.1 versioned rubric metadata and anchored ratings tests |
| REQ-011 | Deterministic score calculation; LLM cannot set final score. | P2 | partial | Deterministic scoring exists in topic rubric; no ROQE service separation | Phase 4.1 pure `MeritScore = 100 × Σ(w_j × r_ij / 5)`; tests replay identical inputs and reject model-written scores |
| REQ-012 | Every score/gate has evidence, rationale, limitations and assessor. | P2 | partial | Topic scoring rationale fields exist partially; gate-level assessor/limitations incomplete | Phase 4.1 assessment record schema + API/UI tests |
| REQ-013 | ECI is separate and is not probability. | P2 | missing | No Evidence Confidence Index | Phase 4.1 separate ECI score/weights; labels and tests state "not probability" |
| REQ-014 | Sensitivity analysis reports ranking stability and scenarios. | P2 | missing | No ROQE sensitivity analysis | Phase 4.1 scenarios/stability report; tests for deterministic scenario outputs |
| REQ-015 | No passing candidate means no recommendation; no threshold lowering. | P2 | missing | No qualification recommendation surface | Phase 4.1 explicit no-recommendation outcome; test threshold cannot be silently lowered |
| REQ-016 | Rejected candidates remain in history and can be reassessed on new evidence. | P2 | partial | `TopicCandidate` retains rows/status; reassessment policy/API incomplete | Phase 4.1 immutable history + requalification after new evidence/policy version; tests |
| REQ-017 | SARRE distinguishes read/retrieve/process/TDM/retain/export permissions. | P2 | missing | Source model lacks permission vector | Phase 3.1 SARRE schema + enforcement tests per permission |
| REQ-018 | Source location/version/licence/access method are recorded. | P2 | partial | Source model has URL/provider/kind/access metadata; licence/version/access method completeness pending | Phase 3.1 fields + provenance tests |
| REQ-019 | Metadata/abstract/full text/accepted manuscript/version of record are distinct. | P2 | partial | `models_sources.py` kinds/full-text fields and document extraction; version tiers not explicit | Phase 3.1 version-aware source model + tests proving metadata does not grant full-text |
| REQ-020 | Paywall/auth/CAPTCHA/WAF/rate-limit bypass is prohibited. | P0/P2 | implemented (baseline) | No bypass code; polite HTTP gateway respects robots/rate limits; provider failures reported; SSRF gateway | Phase 3.2 denied-access tests and provenance; keep regression |
| REQ-021 | Critical missing source creates blocker and impact report. | P2 | partial | Readiness/blockers and approval gates exist generally; rights-specific missing critical source impact report missing | Phase 3.1 blocker protocol + impact report tests; Source Access Centre state |
| REQ-022 | User-authorised manual access/upload supported with provenance/rights review. | P2 | partial | Upload/intake endpoints and extraction exist; rights review/provenance explicit record incomplete | Phase 3.2 upload/manual capture rights review + tests |
| REQ-023 | Journal landscape early, compatibility provisional, final target after findings. | P2 | partial | `journals/discovery.py`, `recommendation.py`; early landscape integration into protocol/opportunity intake incomplete | Phase 2.1/7.2 early provisional landscape snapshot; tests distinguish provisional vs final target |
| REQ-024 | Venue legitimacy and paper suitability are independent. | Existing/P2 | implemented | `journals/legitimacy.py` separate from `recommendation.py`; `tests/test_journals.py`, `test_intelligence.py` | Reuse; Phase 7.2 regression tests preserve separation |
| REQ-025 | Existing eight-factor journal fit and twelve due-diligence dimensions reused. | Existing | implemented | `journals/recommendation.py`, `journals/legitimacy.py`, routes/UI; tests | Phase 7.2 extend, do not duplicate |
| REQ-026 | CFP UI extends current subsystem rather than duplicating it. | P2 | partial | `cfp/*`, `api/routes/cfp.py`; UI surface limited | Phase 2.2 Opportunity Centre/CFP management extending `cfp` service/API |
| REQ-027 | Research Charter is versioned and approval-bound. | P3 | missing | No charter model; protocol/approval machinery exists | Phase 5.1 charter model/API/approval binding; tests |
| REQ-028 | ResearchIteration records objective, evidence, objections and sufficiency. | P3 | missing | No iteration record | Phase 5.1 iteration model/console; tests |
| REQ-029 | Minor refinement within charter is audited. | P3 | missing | Directed flow records steps/audit, no charter-relative classification | Phase 5.1 classification + audit row tests |
| REQ-030 | Material thesis/method/jurisdiction/scope/data/budget changes need approval. | P3 | partial | Many changes gated generally; no charter material-change workflow | Phase 5.1 material-change detector + human approval gate; tests |
| REQ-031 | Affected claims/sections marked stale after material change. | P3 | missing | No impact/stale map across claims/manuscript sections | Phase 5.1 stale marking + propagation tests |
| REQ-032 | Research-cycle stopping rules explicit and auditable. | P3 | partial | Flow runner has chunk/no-progress pause and step limits; no research sufficiency stop rules | Phase 5.1 explicit stop/sufficiency records; tests recorded stop reasons |
| REQ-033 | Methods can be combined and require rationale/integration. | P3 | partial | `planning/protocol.py` protocol fields; combinable families/integration rationale missing | Phase 6.2 combinable methodology model/validation tests |
| REQ-034 | Empirical methods include ethics, consent, sampling and data governance. | P3 | partial | Ethics/consent fields sparse; no empirical plan controls | Phase 6.2 plan requirements/validation without recruiting/collecting; tests |
| REQ-035 | Statutory research is date-aware and preserves UNKNOWN status. | P3 | partial | `legal/statutes.py`, `models_legal.py`, legal tab; in-force remains UNKNOWN until human verified | Phase 6.1 versioned commencement/amendment/repeal as-of queries; tests preserve UNKNOWN |
| REQ-036 | Case-treatment relationships are controlled and hierarchy-aware. | P3 | partial | `legal/cases.py`, case law models/tab; treatment/conflict depth limited | Phase 6.1 citator/conflicts/hierarchy guards; tests |
| REQ-037 | Contrary-authority report is mandatory for central legal propositions. | P3 | missing | No mandatory contrary-authority query/report artifact | Phase 6.1 central proposition report with coverage limits; empty search cannot say "none exists"; tests |
| REQ-038 | Claim/evidence locators persist into manuscript sections and exports. | Existing/P3 | implemented (baseline) | Evidence ledger with pinpoints/quotes; `manuscript/assembly.py`, `export.py`, `tests/test_evidence.py`, `test_manuscript_completeness.py` | Extend in Phase 7.1 for journal adaptations; preserve locator tests |
| REQ-039 | Machine verification never becomes human verification. | Existing | implemented (P0-2 guarded) | `citation/verify.py`, `services/projects.py`; `tests/test_citation_verification.py` (including new no-match regression), API 403 `human_actor_required` | Reuse; every new verification feature adds same invariant test |
| REQ-040 | Journal-neutral master manuscript is preserved. | P4 | partial | `manuscript/assembly.py`, `export.py`, master version flows; explicit immutable neutral-master vs adaptations separation pending | Phase 7.1 preserve neutral master, adaptations linked/derived; tests |
| REQ-041 | Journal-specific versions reference requirement snapshots. | P4 | partial | `journals/requirements.py` exists; linking adapted manuscript versions to snapshots incomplete | Phase 7.1 snapshot link + API/UI tests |
| REQ-042 | Native Word footnotes implemented when venue requires them. | P4 | partial/missing | `manuscript/docx_export.py` exists; native Word footnote structures/templates not verified | Phase 7.1 native DOCX footnotes + page/footnote inspection; human template decision |
| REQ-043 | Review matrix covers law, citations, evidence, literature, method, originality, adversarial, editorial, ethics and rights. | P4 | partial | Readiness/peer review/originality/citation/evidence checks exist across modules, no unified 9-pass matrix | Phase 7.1 review matrix + reviewer-comment matrix; tests and browser evidence |
| REQ-044 | Readiness blocks critical/high legal or integrity issues. | Existing/P4 | implemented/partial | `services/readiness.py`, `test_manuscript_completeness.py`, manuscript readiness states | Phase 7.1 extend matrix and keep blocking tests; machine readiness never final approval |
| REQ-045 | Publication package follows a completeness manifest. | P4 | partial | Manuscript/journals/publication package flows exist; 16-artifact manifest/completeness check incomplete | Phase 7.1 manifest/checks + tests; Phase 7.2 venue requirements |
| REQ-046 | Submission, email, signature and payment remain human-only. | Existing | implemented | `api/routes/journals.py` returns 409 `submission_not_automated`; tests; no submit/email/pay code path | Reuse; Phase 7.2 tests keep human-recorded submission only |
| REQ-047 | Academic portfolio uses verified publication/DOI/citation facts. | P5 | missing | No portfolio model | Phase 8.1 verified-only portfolio + tests ignoring unverified rows |
| REQ-048 | Actual, confirmed, pending and estimated values are distinct. | P5 | missing | No value labels/ledger | Phase 8.1 distinct amount kinds enforced in model/API/UI; tests |
| REQ-049 | Settings page manages allowlisted LRP configuration safely. | P1 | implemented | `services/environment_config.py`, `api/routes/environment.py`, frontend environment page; `tests/test_environment_config.py` | Reuse; P0-3 path alignment; no regression |
| REQ-050 | Existing secrets are never returned to UI/API. | P1 | implemented | Write-only secret views, redaction, tests in `test_environment_config.py` | Reuse; keep redaction tests in all phases |
| REQ-051 | Config save is validated/atomic; environment precedence is visible. | P1 | implemented | Validation before disk, atomic replace+lock, precedence/restart status; tests; P0-3 fixed frozen/dev path resolution | Reuse; desktop path tests added |
| REQ-052 | Provider capability claims match registry and live evidence. | P0/Existing | implemented (P0-3 reconciled) | `providers/registry.py`, `tests/test_truthful_claims.py`; Consensus removed from provider docs; README counts/links pinned | Keep pins updated only with code changes |
| REQ-053 | Every outbound call uses HttpGateway/approved equivalent. | Existing | implemented (baseline) | Providers use `providers/http.py`; offline guard; SSRF tests; static/behavioral audits | Phase 3.2 new acquisition paths must route through gateway or approved local connector with tests |
| REQ-054 | SSRF, DNS rebinding and redirect protections are tested. | P0 | implemented (P0-2 extended) | `providers/http.py` validates scheme/host/DNS answers and manual redirects; `tests/test_ssrf_guard.py` adds private DNS answer, mixed DNS answers, redirect-to-private-resolving-host | Reuse; add cases with each new connector |
| REQ-055 | LLM tools least-privileged; retrieved content untrusted. | P0/P1 | partial | `llm/gateway.py`, agent roster and prompts; local/hosted model controls; no comprehensive tool-permission test yet | Phase 1.2/4.1/6.1 tests that model output cannot set scores/gates/approvals; prompt-injection/untrusted-content handling tests |
| REQ-056 | Queue uses idempotency, lease, fencing, reclaim and append-only events. | P0 | implemented (P0-1) | `services/queue.py`, `models_queue.py` fencing column, migration 7, `flow_runner.py` lease keeper; tests in `test_run_queue.py` for stale tokens/renewal/loss plus existing reclaim/death/concurrency tests | Reuse in every phase; no direct unsynchronized durable execution |
| REQ-057 | Approval and successor enqueue are transactional. | P0 | implemented (P0-2 guarded) | `services/projects.py` single transaction; `tests/test_gate_transactions.py` (atomic enqueue, parked wake, scope, rollback, new service-layer machine refusal) | Reuse for charters/material changes/payments gates |
| REQ-058 | Backup/restore, migrations and recovery remain supported. | Existing/P0 | implemented | `db/migrations.py` v1–v7 additive guard/repair tests updated; `ops/backup.py`, `ops/recovery.py`, `tests/test_ops.py` | Phase 1.2 safe config/backup validation without secrets; keep temp-path tests |
| REQ-059 | Search logs and source versions reproducible. | P1/P2 | partial | `api_usage` + discovery provider metadata logs; source version fields incomplete | Phase 2.1/3.1 search log artifacts and versioned sources; reproducibility tests |
| REQ-060 | Benchmarks use held-out, human-reviewed cases and report false pass/reject. | P2/P4 | missing | No ROQE benchmark harness | Phase 4.2 labeled held-out benchmark, precision/recall/false pass/reject/rank correlation report; thresholds pending human approval |
| REQ-061 | End-to-end proof uses real sources and labels mocks separately. | P4 | partial | Existing suite is offline/mocked by design; real provider runs recorded outside tests (`API_INTEGRATION.md` was removed; use current docs/evidence discipline) | Phase 7.1/7.2 evidence runs with disposable profile and explicit fixture/mock/local/real-provider labels; never claim mock as real |
| REQ-062 | UI explains every blocked/waiting/unverified state and next action. | P1–P4 | partial | Flow console, approvals, readiness, environment page show states; full audit pending | Phase 1.1 harness; every UI WP tests blocked/waiting/unverified explanations and next action in browser |

---

## 6. Flowchart stage mapping

The attached workflow chart is realised as the following stages. Each stage cites the requirements it carries and its implementation anchor.

| # | Flowchart stage | Purpose | REQs | Current anchor / target WP |
|---|---|---|---|---|
| 1 | Research profile setup (versioned) | Capture researcher identity, interests, jurisdiction, methods, constraints and weights; version changes | REQ-003, 051 | `services/profile.py`; Phase 1.2 completes history/revert/UI |
| 2 | Three intake paths | User idea; autonomous research discovery; external opportunity discovery (CFP/grants/calls) | REQ-001, 004, 026 | `planning/topics.py`, `services/discovery.py`, `cfp/*`; Phase 2.1 separates paths |
| 3 | Normalise, dedupe, register | One common Opportunity Register retaining origin/provenance/deadline/watchlist/lifecycle; no auto project | REQ-002, 004, 006, 059 | Missing unified model; Phase 2.1/2.2 |
| 4 | Screen, preliminary feasibility, ROQE | Non-compensatory G1–G8, deterministic rubric, ECI separate, objections, sensitivity, no threshold lowering | REQ-005, 007–016, 060 | Topic scoring subset; Phase 2.1/4.1/4.2 |
| 5 | Human topic approval / provenance gate | Named human approves candidate before protocol/project creation | REQ-004, 057 | Existing approval machinery; Phase 2.1 gate binding |
| 6 | Research Charter & methodology/protocol | Versioned approval-bound charter, combinable methods with empirical ethics/consent/data governance | REQ-027, 033, 034 | `planning/protocol.py`, approvals; Phase 5.1/6.2 |
| 7 | Source discovery, rights, access | Version-aware sources, SARRE permissions, critical blockers, user-authorised upload/manual capture, no bypass | REQ-017–022, 053, 054 | Partial intake/extraction; Phase 3.1/3.2; PyMuPDF decision blocks shipping |
| 8 | Extraction, evidence ledger, verification | Claims ↔ sources/pinpoints/quotes; machine lookup separate from human verification; locators persist to manuscript | REQ-038, 039 | Implemented baseline; never weaken |
| 9 | Adaptive research cycles | Frame→Investigate→Verify→Analyse→Challenge→Assess sufficiency; minor refinement audited; material change approval + stale marking; explicit stop rules | REQ-028–032 | `directed.py`, 47-step workflow; Phase 5.1 |
| 10 | Legal and method depth review | Date-aware statutes, citator/treatment, contrary-authority mandatory report, UNKNOWN preserved, method compatibility | REQ-035–037 | `legal/*`, `planning/protocol.py`; Phase 6.1/6.2 |
| 11 | Synthesis and journal-neutral master manuscript | Preserve neutral master, readiness blocking critical/high issues, review matrix | REQ-040, 043, 044, 045 | `manuscript/*`, readiness; Phase 7.1 |
| 12 | Venue adaptation and publication package | Journal-specific versions ↔ requirement snapshots, native Word footnotes, 16-artifact manifest, CFP/venue monitoring; legitimacy independent of fit | REQ-023–026, 041, 042, 045, 060, 061 | `journals/*`, `cfp/*`; Phase 7.1/7.2 |
| 13 | Human-controlled submission/publication | Human records submission/DOI; no auto-submit/email/sign/payment | REQ-046 | Implemented refusal/records; Phase 7.2 extends records |
| 14 | Portfolio and value tracking | Verified academic/professional portfolio; actual/confirmed/pending/estimated distinct; opt-in monitoring | REQ-047, 048 | Missing; Phase 8.1/8.2 |
| 15 | Cross-cutting trust & configuration | Safe settings/secrets, provider truth, outbound gateway/SSRF, queue fencing, transactional approvals, truthful UI explanations, additive recovery | REQ-049–058, 062 | Implemented/extended in P0; reused everywhere |

---

## 7. Work-package catalogue

Each package follows Appendix B discipline: goal, requirement IDs, entry audit, allowed/forbidden paths, data/API/UI/migration, tests, acceptance, evidence and stop condition. P0 packages are complete in this pass pending full-suite verification; later packages are planned only.

### 7.0 WP-BLUEPRINT — Implementation blueprint (this document)

- **Goal:** Authoritative implementation plan, live delta register, full REQ/flowchart traceability, phase gates, verification/evidence rules and execution record.
- **REQs:** all (traceability only; no feature code).
- **Entry audit:** Live module/test inventory, counts recomputed from code (52 declared tables, 216 API operations over 194 paths under `/api/v1`, 18 project tabs, 47 steps/16 stages/7 gates, 21 adapters).
- **Allowed/forbidden paths:** create `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md`, edit only `README.md` for truth reconciliation; never recreate deleted root markdown documents.
- **Acceptance:** document contains all sections above; README links only existing docs; truthful pins pass.
- **Status:** created; README links reconciled.

### 7.1 P0-1 — Durable execution integrity (completed in this pass)

- **Goal:** Monotonic fencing per queue claim, conditional transitions, lease renewal during long work, stale-worker refusal, idempotent settlement so recovery cannot duplicate externally visible effects.
- **REQs:** REQ-056, REQ-058, supports REQ-057 and all phases.
- **Entry audit:** Queue had idempotency/lease/reclaim/append-only events; no fencing token; lease not renewed during long flow chunks; stale owner transitions only checked `owner` string.
- **Allowed paths:** `db/models_queue.py`, `db/migrations.py`, `services/queue.py`, `orchestration/flow_runner.py`, `tests/test_run_queue.py`, `tests/test_migrations.py`. No new user-facing API.
- **Data/migration:** `RunQueue.fencing_token` non-null integer default 0; migration step 7 `queue_fencing` adds column only if absent; fresh schema includes column.
- **Behavior:**
  - `claim()` increments `fencing_token` in same `BEGIN IMMEDIATE` transaction as state/attempt update.
  - `heartbeat`, `_transition` (`complete`/`release`/`park`), and `fail` accept optional `fencing_token`; when supplied, SQL guard adds `AND fencing_token=?`. `holds_lease(engine, queue_id, owner, token)` checks active state + owner + token.
  - `LeaseKeeper` daemon renews lease periodically (default lease/3) with the token; sets `lost` event when heartbeat returns false; `stop()` joins.
  - `flow_runner._execute_item` reads token, starts keeper, passes `lease_alive` to `_execute_flow_chunk` (cancellation watch also reports lease loss), checks ownership after advance and before settlement; lost lease rolls back flow advance check and skips complete/fail/park; `finally` stops keeper/closes session.
- **Tests added:** stale token rejected for heartbeat/complete/fail/park/release after reclaim/same-owner reclaim; stale token cannot settle; live token completes once; `LeaseKeeper` renews and detects superseded token; migration tests head 7 and upgrade 5→6→7 preserving research rows. Existing reclaim/kill/concurrency/duplicate-enqueue tests remain.
- **Acceptance:** two workers/expired lease/process death/duplicate delivery/restart/cancellation tests pass; stale owner cannot mutate row; recovery does not duplicate active work.
- **Evidence:** targeted run of `tests/test_run_queue.py`, `tests/test_migrations.py` during this pass (recorded in §11).
- **Stop condition:** done; human review at P0 boundary.

### 7.2 P0-2 — Safety and citation invariants (completed in this pass)

- **Goal:** Prove and regression-guard human-only approvals/atomic successor, paid single-use/budget refusal, SSRF/DNS/redirect controls, machine citation verification separate from human verification.
- **REQs:** REQ-039, REQ-046, REQ-053–057, supporting REQ-020.
- **Entry audit:** Approvals transactional and human-only; cost controller single-use approvals and zero-budget refusal covered in `test_budget_scope.py`/`test_costs.py`; SSRF covered literal private/metadata/redirects; citation lookups covered not overwriting human state; no promotion API exists (no new API added).
- **Allowed paths:** tests and only targeted fixes if a test exposes a real defect; `providers/http.py`, `citation/*`, `services/projects.py`, cost ledger only as needed. No weakening assertions.
- **Tests added/strengthened:**
  - `test_gate_transactions.py`: service-layer `decide_approval(actor_kind="AUTOMATION")` raises `PermissionError`, leaves gate PENDING, no queue row; existing API 403 `human_actor_required`, atomic enqueue/parked wake/scope rollback retained.
  - `test_ssrf_guard.py`: hostname resolving to private IP refused; mixed public+private DNS answers refused; redirect to hostname resolving private refused before second call; existing literal/scheme/relative/redirect-cap tests retained.
  - `test_citation_verification.py`: machine `NO_MATCH` leaves source human verification fields byte-for-byte unchanged; existing match lookup invariant retained.
  - Existing `test_budget_scope.py` (no approval, small approval, single consumption, zero budget, cross-project, scope) and `test_costs.py` kept as acceptance evidence.
- **Acceptance:** all targeted safety tests pass; no bypass path introduced; no spend/submission/email/payment code added.
- **Evidence:** targeted run in §11.

### 7.3 P0-3 — Configuration and truth reconciliation (completed in this pass)

- **Goal:** Align managed `.env` path between development and frozen desktop; keep allowlist/write-only secrets/atomic lock/restart precedence; reconcile provider and README claims to code.
- **REQs:** REQ-049–052, REQ-058, REQ-062 (docs/claims only).
- **Entry audit:** `api/routes/environment.py:env_config_path()` and `EnvironmentConfigManager` default hardcoded `PROJECT_ROOT/.env`; frozen desktop writes `%LOCALAPPDATA%\LexResearch AI` (or `LRP_HOME`) and loads `.env` there, so settings page edited the wrong file. README had stale counts/links; provider doc listed Consensus without an adapter; frontend tabs comment said seventeen while 18 tabs exist.
- **Allowed paths:** `config.py`, `api/routes/environment.py`, `services/environment_config.py`, `README.md`, `docs/PROVIDER_CONFIGURATION.md`, `frontend/src/tabs/index.ts` (comment only), `tests/test_environment_config.py`, `tests/test_truthful_claims.py`. No real `.env` read/write; no deleted root doc recreation.
- **Changes:**
  - `config.py`: `APP_TITLE`, `app_home_dir()` (`LRP_HOME` override, else `LOCALAPPDATA` or home / `LexResearch AI`) and `env_file_path()` (frozen → `APP_HOME/.env`, dev → `PROJECT_ROOT/.env`). `_env` legacy load and `Settings.model_config.env_file` use `env_file_path()`.
  - Route `env_config_path()` returns `env_file_path()` and ensures app-home parent exists; manager default uses `env_file_path()`.
  - Docs: README counts updated to 52 declared tables, 18 project tabs, added Readiness & gates to tab order, removed links to deleted root documents, linked existing docs. Provider doc removes Consensus adapter row and states no adapter exists. Tabs comment corrected. (Phase 1.3 later corrected the route pin to 216 operations over 194 prefixed paths; the original per-module AST count collapsed same-path decorators and undercounted by one.)
  - Tests: temp-dir frozen/dev env path tests; truthful pins compute declared table count, API operation/path counts, tab count from frontend `TABS`; broken markdown link check; existing provider registry pins retained.
- **Acceptance:** config tests and truthful-claim tests pass; no real secrets touched; README links all exist.
- **Evidence:** targeted run in §11.

### 7.4 Phase 1 — Verification foundation, configuration and profile

#### 1.1 Frontend test harness
- **Goal:** Add frontend test tooling/scripts and critical component/browser smoke coverage without product behavior change.
- **REQs:** REQ-062, supports all UI WPs; evidence discipline.
- **Entry audit:** `frontend` has build/typecheck only.
- **Allowed/forbidden:** `frontend/package.json`, lockfile, test config/setup, smoke tests, small testability tweaks only if required; no backend behavior change; no new external paid services.
- **Tests:** Harness smoke tests for navigation, Environment Configuration, approval pending/refused states, blocked/waiting/unverified states; run with disposable backend/temp config; document how to run.
- **Acceptance/evidence:** test script passes; browser smoke verified; no compile-only claim.
- **Stop:** review before 1.2? Package boundary report.

#### 1.2 Profile, capability and budget visibility
- **Goal:** Complete versioned profile history/revert/defaults; expose read-only provider capability snapshots and cost/budget status; safe backup/config validation controls without secrets.
- **REQs:** REQ-003, REQ-049–051, REQ-055, REQ-058, REQ-062.
- **Entry audit:** `services/profile.py`/routes/frontend profile page; registry/cost/environment config services.
- **Allowed:** profile service/routes/UI/tests, read-only capability/budget endpoint, safe config/backup validation reusing `ops/backup.py` with temp paths only; no paid calls; no live backup mutation.
- **Tests:** versioning/revert/defaults, UI/registry consistency, zero-budget display, no secret leakage, backup path safety.
- **Acceptance:** tests + browser verification; stop for review.

### 7.5 Phase 2 — Opportunity intake and register

#### 2.1 Common Opportunity Register and three intake engines
- **Goal:** Additive canonical opportunity model with origin/provenance/deadline/dedupe/lifecycle/watchlists/profile alignment; three separate intake paths feed one register; intake never auto-creates research projects; duplicates retain linked origins; search logs reproducible.
- **REQs:** REQ-001, 002, 004, 005, 006, 007, 008, 023, 059.
- **Entry audit:** `TopicCandidate` and CFP models exist; reuse references; no unified model.
- **Allowed:** new additive model/migration, services/routes/tests; adapt existing planning/discovery/cfp services; no destructive changes; no project creation from intake.
- **Data/API:** additive tables/columns; CRUD/list/filter/dedupe/watchlist endpoints; provenance and deadline required; linked duplicate origins; canonical state mapping per §2.1.
- **Tests:** each intake path, dedupe linked origins, no auto project, provenance/deadline retention, empty/failed search no novelty, migration row preservation.
- **Acceptance:** API tests + additive migration test; stop review.

#### 2.2 Opportunity Centre and CFP UI
- **Goal:** Opportunity Centre navigation/page and CFP management UI extending existing `cfp` subsystem; one-button discovery uses saved profile and enqueues work without manual topic entry; clear blocked/next-action states.
- **REQs:** REQ-001, 002, 026, 062.
- **Allowed:** `frontend` pages/nav/tabs/api client/tests; extend existing CFP routes/services; no duplicate CFP subsystem.
- **Tests/browser:** start/filter/watchlist/CFP edit golden paths and blocked states in browser against temp backend; frontend tests.
- **Acceptance:** browser evidence + tests; stop review.

### 7.6 Phase 3 — Source access and rights

#### 3.1 Rights model and Source Access Centre
- **Goal:** Version-aware sources and SARRE permission dimensions; importance levels; blocker/impact report; rights-aware retention; enforce in processing/export/package; metadata never implies full-text rights; restricted text excluded from exports; Source Access Centre.
- **REQs:** REQ-017–021, 006, 059, 038.
- **Allowed:** additive source/rights models/migration, extraction/intake/export/package integration, API/UI/tests; never bypass paywall/auth/CAPTCHA/WAF/rate limit.
- **Tests:** each permission enforced, denied access, metadata vs full-text distinction, critical blocker report, retention deletion provenance, restricted text excluded from exports/packages, migration upgrade preserves rows.
- **Acceptance:** tests + UI browser evidence; stop review (shipping extraction still blocked on licensing decision).

#### 3.2 Acquisition routes and extraction licensing
- **Goal:** User-authorised upload/manual capture, permitted repository routes, legal-database access modes with provenance; retention/deletion controls; resolve PyMuPDF AGPL before shipping.
- **REQs:** REQ-017–022, 053, 054.
- **Decision gate:** human licensing decision (permissive extractor replacement vs optional compliant PyMuPDF packaging). Until signed, no PyMuPDF shipping claim/build change; implementation may prepare config-gated optional path only.
- **Allowed:** extraction/intake services, upload/manual APIs, routes/UI, tests using dummy fixtures; no external paywall access; all outbound via gateway/approved local connector.
- **Tests:** source outcomes, denied access, retention deletion, provenance, gateway/SSRF for any new connector; frontend upload/rights review browser test.
- **Acceptance:** depends on signed licensing decision; stop review.

### 7.7 Phase 4 — Qualification engine and calibration

#### 4.1 ROQE implementation
- **Goal:** Extend topic rubric into versioned ROQE with non-compensatory hard gates G1–G8; anchored 0–5 rubric (provisional weights 12/18/18/14/8/10/8/7/5); deterministic `MeritScore = 100 × Σ(w_j × r_ij / 5)`; critical floors; separate ECI (25/25/15/15/10/10); assessor objections/reports; history; sensitivity/rank stability; qualification UI with audit trail; no passing candidate → no recommendation; model cannot set scores/gates; rejected candidates remain reassessable.
- **REQs:** REQ-005, 007–016, 055, 060.
- **Allowed:** additive models/migration, ROQE service, routes/UI/tests; deterministic computation in code; model outputs advisory only.
- **Tests:** hard gate non-compensation, anchor/rubric version pinning, deterministic score replay, ECI distinct/not probability, evidence/rationale/limitations/assessor required, sensitivity scenarios/stability, no threshold lowering, reassessment after new evidence, API/UI audit trail.
- **Acceptance:** tests + browser evidence; thresholds remain pilot settings; stop review.

#### 4.2 Benchmark and calibration gate
- **Goal:** Held-out human-reviewed benchmark covering strong topics, false gaps, duplicates, inaccessible/restricted evidence, ethics/jurisdiction issues; report precision/recall, false pass/reject, gate agreement, ranking correlation, robustness; thresholds configurable pending owner approval.
- **REQs:** REQ-013–015, 060.
- **Allowed:** benchmark fixtures (labelled non-production), evaluation services/scripts/tests, docs; no auto threshold lowering.
- **Tests/evidence:** benchmark run report with false pass/reject; held-out split discipline; calibration gate record.
- **Acceptance:** human calibration sign-off before defaults set to 85 / ECI 80 / 80% stability; stop review.

### 7.8 Phase 5 — Adaptive research control

#### 5.1 Charters, cycles, iterations and change control
- **Goal:** Versioned human-approved Research Charters; cycles (Frame/Investigate/Verify/Analyse/Challenge/Assess sufficiency); iterations; sufficiency/stopping records; impact/stale marking; durable queue execution attaching existing 47-step handlers to cycle objectives; minor agent refinements audited; material thesis/method/scope/data/jurisdiction/budget changes require human approval and mark affected claims/sections stale; Research Cycle Console; tests change propagation/staleness and recorded stop rules.
- **REQs:** REQ-027–032, 038, 057, 062.
- **Allowed:** additive models/migration, orchestration/cycle services using queue/flow runner, routes/UI/tests; reuse 47-step handlers rather than new pipeline.
- **Tests:** charter approval binding, stop rule audit, minor audit, material approval gate, stale propagation to claims/sections, queue lease/fencing behavior with cycles, console/browser states.
- **Acceptance:** tests + browser; stop review.

### 7.9 Phase 6 — Legal and methodology depth

#### 6.1 Date-aware authority intelligence
- **Goal:** Versioned statutes/commencement/amendment/repeal as-of queries; authority hierarchy guards; case treatment citator/conflicts; mandatory contrary-authority reports for central propositions with recorded queries/coverage limits; empty search never proves no contrary authority; preserve UNKNOWN; link locators through claims to manuscript sections; Legal Authority Explorer.
- **REQs:** REQ-035–039, 053, 059, 062.
- **Allowed:** additive legal models/migration, `legal/*` services, routes/UI/tests; official source adapters only through gateway/politeness; human verification remains human-only.
- **Tests:** as-of version queries, hierarchy validation, citator relationships, contrary-authority required coverage/no-result wording, UNKNOWN preservation, locator persistence, migration row preservation.
- **Acceptance:** tests + browser; stop review.

#### 6.2 Methodology plans
- **Goal:** Combinable methodology families (doctrinal/comparative/empirical quantitative/qualitative/historical/theoretical/mixed) with integration rationale; empirical plans cover ethics/consent/sampling/data governance without recruiting/collecting; tests incompatible combinations, missing rationale, required ethical controls.
- **REQs:** REQ-033, 034, 062.
- **Allowed:** planning models/migration/services/routes/UI/tests.
- **Tests:** compatibility validation, rationale requirement, empirical control requirements, no recruiting/collection features.
- **Acceptance:** tests + browser; stop review.

### 7.10 Phase 7 — Manuscript and publication completion

#### 7.1 Journal-ready manuscript production
- **Goal:** Preserve neutral master; journal-adapted versions linked to requirement snapshots; native Word footnotes through supported document structures; formatting profiles; revision comparison; 9-pass review matrix and reviewer-comment matrix; 16-artifact package manifest/completeness checks; machine readiness flags defects and caps below final approval; `HUMAN_APPROVED_FINAL` mandatory; render/inspect pages, verify footnotes, anonymization, hashes, exclusion of restricted content.
- **REQs:** REQ-038, 040–045, 061, 062.
- **Allowed:** additive manuscript/package models/migration, `manuscript/*`, journals requirements integration, export/package routes/UI/tests; no auto submission; no restricted content in exports.
- **Tests:** neutral master preserved, adaptation snapshot link, DOCX footnote structure/page inspection, review matrix coverage, manifest completeness, readiness blocking/cap, human final gate, hashes/anonymization/restricted exclusion, migration safety.
- **Acceptance:** backend tests + real rendering inspection + browser evidence with labels; stop review.

#### 7.2 Publication/CFP completion
- **Goal:** Extend journal intelligence/CFP: complete CFP management, requirement monitoring, publication records, DOI capture from verified metadata, human-recorded submission status; never auto-submit/email/sign/pay.
- **REQs:** REQ-023–026, 045, 046, 061, 062.
- **Allowed:** existing `journals/*`/`cfp/*` routes/services/UI/tests; additive models/migration; DOI stored only from verified metadata with provenance.
- **Tests:** submission remains human-recorded event and submission endpoint refusal preserved; CFP management/monitoring; legitimacy separate from fit; DOI provenance; browser.
- **Acceptance:** tests + browser; stop review.

### 7.11 Phase 8 — Portfolio and value

#### 8.1 Verified portfolio and opportunities
- **Goal:** Academic/professional records only from verified publication/DOI facts; grants/fellowships/opportunities with actual/confirmed/pending/estimated amounts separately labelled; derivative-overlap/copyright/exclusivity checks.
- **REQs:** REQ-047, 048, 062.
- **Allowed:** additive portfolio/value models/migration, services/routes/UI/tests; no scraping paid sources; no acceptance probabilities.
- **Tests:** unverified records excluded from portfolio/derived metrics, amount labels enforced in model/API/UI, overlap/copyright/exclusivity checks.
- **Acceptance:** tests + browser; stop review.

#### 8.2 Value analytics and monitoring
- **Goal:** Learning/value metrics only on trustworthy portfolio data with visible evidence/limitations and no acceptance probabilities; monitoring opt-in, bounded, queued.
- **REQs:** REQ-047, 048, 056, 062.
- **Allowed:** analytics service/route/UI/tests, queue-backed monitoring config; no unbounded background scanning; no paid calls without approval.
- **Tests:** unverified records do not affect metrics; estimated never shown as actual; opt-in/bounded queue behavior; browser.
- **Acceptance:** tests + browser; final human value-engine sign-off; stop for release review.

---

## 8. Human decisions required

| Decision | Recommendation | Safe default until signed | Owner | Blocks |
|---|---|---|---|---|
| PyMuPDF AGPL distribution | Replace bundled default with permissively licensed extractor, or make PyMuPDF optional/compliant installation; do not silently ship current dependency | No PyMuPDF shipping claim/build change; extraction feature flags documented honestly | Product owner + legal/licensing review | Phase 3.2 shipping/build |
| Rights retention / backup handling for restricted text | Retention/deletion per source rights; exclude restricted text from backups/exports; assess Windows secret vault for credentials | Do not retain/export restricted text beyond permissions; no vault credential migration | Product owner + security | Phase 3.1/3.2 finalization |
| ROQE rubric weights, gate floors, 85/100 threshold, ECI 80, 80% rank stability, visible candidate count | Pilot values as spec; approve only after benchmark calibration | Values remain configurable pilot settings; no automatic threshold lowering; no recommendation when none passes | Product owner + domain expert | Phase 4.1/4.2 defaults |
| Paid-provider/purchase budgets and single-use approval limits | Paid API budget remains 0; separate explicit budget for purchases/subscriptions | All paid calls refused; no purchase/credit buying code | Product owner | Any Phase 3+ paid access |
| Autonomy: material-change definition, stopping criteria/limits, permitted model routing | Agent refines within charter; material changes require approval; explicit sufficiency/diminishing-return/budget/time/critical-blocker stops | No material change without human approval; stop and request review when uncertain | Product owner | Phase 5.1 defaults |
| Publishing: footnote capability/templates, anonymization rules, duplicate-publication policy | Venue-specific native Word footnotes/templates; human final approval | No auto-submission/email/signature/payment; anonymous/neutral master preserved | Product owner + publishing reviewer | Phase 7.1/7.2 final templates |
| Value metrics definitions/data sources and enablement timing | Enable only after verified portfolio/publication records exist; no acceptance probabilities | Value metrics hidden/disabled on unverified data; estimated never shown as actual | Product owner | Phase 8.2 enablement |

---

## 9. Verification strategy and evidence labels

### 9.1 Evidence labels

Every test, demo, browser check or report must state its evidence class:

- **fixture/mocked** — deterministic test fixtures/replayed payloads, no network.
- **temp-local** — disposable temp SQLite/config/database, local process, no real operator data.
- **local-model** — local Ollama/model execution with configured model, outputs labelled machine-generated.
- **real-provider** — actual external free-source request from this machine, recorded with query/date/limits and separate from the automated suite.
- **human-review** — named person reviewed/approved/verified; never inferred from machine checks.

### 9.2 Commands and gates

- Backend targeted tests: `PYTHONPATH=src .venv/Scripts/python.exe -m pytest <files> -q`
- Full backend suite: `PYTHONPATH=src .venv/Scripts/python.exe -m pytest -q` (offline; no network marker tests without explicit opt-in).
- Frontend (after Phase 1.1 harness exists): typecheck/build/test scripts; UI changes additionally verified in a browser against a disposable server/temp DB/config.
- Migrations: fresh temp database and upgrade from prior schema on temp DB; prove existing rows survive and destructive SQL is refused.
- Security/invariants: adversarial tests for queue fencing/stale token, machine approvals, single-use paid approval/budget denial, SSRF/DNS/redirect, secret redaction, rights exclusion; never weaken assertions.
- No acceptance without commands/results recorded, limitations stated, and review stop observed.

---

## 10. P0 execution record (16 December 2026)

| WP | Files changed | Verification evidence | Result / limitations |
|---|---|---|---|
| WP-BLUEPRINT | `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md`; `README.md` link/count reconciliation | README truthful-claim tests | Blueprint authored; phase 1 not started |
| P0-1 | `src/legalresearch/db/models_queue.py`, `db/migrations.py` (step 7), `services/queue.py`, `orchestration/flow_runner.py`; `tests/test_run_queue.py`, `tests/test_migrations.py` | Targeted pytest: queue/migration files pass | Fencing token monotonic per claim; stale token transitions rejected; `LeaseKeeper` renewal/lost detection; flow worker refuses settlement after lease loss; migration v7 additive; existing rows preserved in upgrade test |
| P0-2 | `tests/test_gate_transactions.py`, `tests/test_ssrf_guard.py`, `tests/test_citation_verification.py` | Targeted pytest: gates/SSRF/citation files pass | Machine signer refused at service layer; DNS private/mixed and redirect-private cases refused before transport; machine NO_MATCH leaves human citation verification fields unchanged; existing cost single-use/budget tests retained |
| P0-3 | `src/legalresearch/config.py`, `api/routes/environment.py`, `services/environment_config.py`; `docs/PROVIDER_CONFIGURATION.md`; `frontend/src/tabs/index.ts` comment; `tests/test_environment_config.py`, `tests/test_truthful_claims.py`; `README.md` | Targeted pytest: environment config and truthful-claim tests pass; full-suite run below | Dev `.env` path stays project root; frozen path resolves `LRP_HOME` or `%LOCALAPPDATA%\LexResearch AI`; write-only secrets/atomic saves unchanged; docs counts/links/provider claims reconciled; migration-head pin in `tests/test_intelligence.py` updated to 7 (assertion retained); six trivial pre-existing lint findings cleared (`approval_packet.py`, `governance.py`, `readiness.py`, `scripts/run_acceptance_benchmark.py`) |

Final verification (16 December 2026):

- Full backend suite: `PYTHONPATH=src .venv/Scripts/python.exe -m pytest -rs` → **838 passed, 1 skipped, 2 xfailed, 3 warnings in 134.12s**, exit code 0.
  - Skip: `tests/test_environment_config.py:469` — symlink creation is not permitted on this workstation.
  - Xfails: the two recorded pre-existing defects (`normalise_doi` argument handling; `CostEntry.settled` reconciliation) documented in `README.md`.
  - Warnings: pre-existing Starlette `httpx` deprecation and SQLAlchemy table-sort `SAWarning` in `tests/test_ops.py`.
- Lint: `/c/Users/mohit/AppData/Local/Programs/Python/Python311/Scripts/ruff check src tests scripts desktop` → **All checks passed!**
- Test collection: 841 tests.
- Scope/limits: temporary SQLite databases and temp config/dummy credentials only; no real `.env` read, no live database migrated or modified, no network calls, no paid calls, no frontend behavior changes. Frontend tabs comment edit only; no UI WP claimed. No Phase 1 work has begun.

---

## 10A. Phase 1.1–1.2 execution record (16 December 2026)

| WP | Files changed | Verification evidence | Result / limitations |
|---|---|---|---|
| 1.1 Frontend harness | `frontend/package.json`, Vitest/jsdom/Testing Library config and setup, six `*.test.tsx` files | `npm test` (13 tests), `npm run typecheck` | Harness in place; navigation, environment configuration, approval states and capability snapshot covered. No product behaviour changed |
| 1.2 Profile visibility | `src/legalresearch/services/profile.py`, `api/routes/profile.py`, `frontend/src/components/ResearcherProfile.tsx` | Targeted backend profile tests; frontend typecheck | History, revert and reset-to-defaults reachable from the UI; earlier versions retained |
| 1.2 Capability and budget snapshot | `frontend/src/pages/PlatformSettings.tsx`, `frontend/src/pages/PlatformSettings.test.tsx`, `api/routes/system.py` capabilities payload | `PlatformSettings.test.tsx` 2/2 pass; targeted backend run 38 passed (visibility, truthful claims, UI) | Read-only panel: provider counts, paid/offline state, environment counts and pending names, backup health, budget defaults, zero-budget projects. No mutation controls in the panel |
| Test repair | `frontend/src/pages/PlatformSettings.test.tsx` | `npm test` | Duplicate-text queries scoped with `within(panel)`; duplicate assurance text asserted with `getAllByText(...).length > 0`. Assertions kept, not weakened |

Phase 1.2 limitations:

- The capability snapshot is display-only; it does not yet include qualification thresholds, rights policy or capability snapshots per run (later phases).
- Full backend suite and production build were not re-run after the Phase 1.2 edits; they are the Phase 1.3 acceptance run.
- No browser verification was recorded for the capability panel; the component test is the current evidence.
- Streamlit remains shipped at this point; deprecation is Phase 1.3, removal Phase 1.4–2.

## 10B. Phase 1.3 truth closeout (16 December 2026)

- `README.md`: route pin corrected from "216 operations over 193 paths" to "216 operations over 194 paths" under `/api/v1`.
- `tests/test_truthful_claims.py`: counts now derived from `create_app().openapi()` filtered to `API_PREFIX`; the earlier per-module decorator scan collapsed identical literal paths across routers and undercounted by one.
- `frontend/src/pages/Dashboard.tsx:223`, `frontend/src/pages/ProjectWorkspace.tsx:2,131`: "seventeen workspaces" corrected to "eighteen".
- This document: counts and status rows reconciled; Phase 1.1–1.2 record added.
- New deliverable: `docs/FULL_STACK_GAP_ANALYSIS_AND_PLAN.md` (target-vs-live gap matrix, add/modify/delete/preserve/defer registers, migrations v8–v15, phase detail and open decisions).

Verification (16 December 2026):

- `tests/test_truthful_claims.py` → **7 passed**. The route pin now matches the prefixed OpenAPI surface (216 operations / 194 paths).
- Full backend suite → **845 tests, 0 failures, 0 errors, 3 skipped** (exit 0), recorded via JUnit XML.
- Frontend → **6 files / 13 tests passed**; `npm run typecheck` clean; `npm run build` succeeds (3.71s).
- Stale copy scan → no "seventeen" occurrences remain under `frontend/src` or in `README.md`.
- Limits: no live database was opened; no `.env` was read; no browser session was run for 1.3 (the change is copy, tests and docs only).

## 11. Next step

Human review of this record and `docs/FULL_STACK_GAP_ANALYSIS_AND_PLAN.md` is required. On acceptance, execute **Phase 1.4** (orchestration and operations hardening) and then **Phase 2** (opportunity register and intake) as bounded work packages with evidence and a review stop before Phase 3. Open human decisions D-1–D-7 in the gap-analysis document block their phases as noted.
