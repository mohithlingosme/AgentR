# Canonical traceability register

Generated 2026-12-24 12:20 by `docs/charter/build_traceability.py`. Row grain: one charter implementation task. Machine-readable copy: `traceability.csv`.

## Totals

- goals: 164 · tasks: 899 · requirements: 62
- priorities: P0 229, P1 285, P2 385
- work packages: WP-00 115, WP-01 131, WP-02 79, WP-03 116, WP-04 65, WP-05 58, WP-06 112, WP-07 98, WP-08 42, WP-09 83
- verified status recorded so far: working-with-limitations 493, partially-implemented 380, not-implemented 15, configuration-dependent 6, verified-working 5

## Coverage gaps

- tasks with no `TC-*` test id anywhere on their goal card: **0** (0 goals); P0 among them: **0**
- goals mapped to no requirement: **0**
- requirements reached by no task: **0**

## Per work package

| WP | tasks | P0 | P1 | P2 | tasks without a TC id | goals with recorded status |
|---|---|---|---|---|---|---|
| WP-00 | 115 | 104 | 11 | 0 | 0 | 21 / 21 |
| WP-01 | 131 | 96 | 35 | 0 | 0 | 22 / 22 |
| WP-02 | 79 | 0 | 79 | 0 | 0 | 14 / 14 |
| WP-03 | 116 | 0 | 63 | 53 | 0 | 21 / 21 |
| WP-04 | 65 | 0 | 0 | 65 | 0 | 12 / 12 |
| WP-05 | 58 | 0 | 0 | 58 | 0 | 11 / 11 |
| WP-06 | 112 | 0 | 37 | 75 | 0 | 22 / 22 |
| WP-07 | 98 | 0 | 6 | 92 | 0 | 19 / 19 |
| WP-08 | 42 | 0 | 6 | 36 | 0 | 8 / 8 |
| WP-09 | 83 | 29 | 48 | 6 | 0 | 14 / 14 |

## Recorded goal statuses

| goal | status | requirements | evidence anchor |
|---|---|---|---|
| LRAI-ARCS-001 | partially-implemented | REQ-027 | Charter versioning and its human gate work and are tested: fields are seeded from the approved candidate (research_control/service.py:80-86, models_gr |
| LRAI-ARCS-002 | partially-implemented | REQ-028 | A manually recorded cycle is reconstructible: outcome, outcome_reason, findings, open_issues and evidence_count are stored (research_control/service.p |
| LRAI-ARCS-003 | partially-implemented | REQ-029 | The minor/material boundary is defined and enforced for the fields the card names: sixteen MATERIAL_FIELDS covering research question, scope, jurisdic |
| LRAI-ARCS-004 | partially-implemented | REQ-030 | No material change can take effect without a named human: material triggers are the MATERIAL_FIELDS set (research_control/service.py:43-44), decide_ch |
| LRAI-ARCS-005 | partially-implemented | REQ-031 | Staleness marking is faithful and never destructive: affected outputs are marked with reason, marker and timestamp, re-marking is idempotent (research |
| LRAI-ARCS-006 | partially-implemented | REQ-032 | The stopping vocabulary exists and is validated: outcomes are constrained to ITERATION_OUTCOMES -- CONTINUE, REFRAME_MINOR, CHANGE_REVIEW_REQUIRED, HO |
| LRAI-ARCS-007 | working-with-limitations | REQ-028 | Research lifecycle and execution queue are genuinely separate and the separation is enforced: queue states are a closed set never joined to iteration  |
| LRAI-ARCS-008 | partially-implemented | REQ-027 | Restart and retry safety over durable handlers is the strongest part of ARCS: a step whose idempotency_key matches a COMPLETED task is SKIPPED rather  |
| LRAI-AUD-001 | partially-implemented | REQ-052 | Sections 1-19 of WP-00_BASELINE.md: 228 py files / 77826 LOC, 304 API operations over 268 paths, 14 gates with an enforcement map, 16 stages, 16 migra |
| LRAI-AUD-002 | partially-implemented | REQ-052 | docs/charter/build_disposition.py emits FEATURE_DISPOSITION.md + feature-disposition.csv: 29 feature rows and 62/62 requirement rows with PRESERVE/EXT |
| LRAI-AUD-003 | partially-implemented | REQ-009 | DEC-015/DISC-001 resolved by live code: 18 workspace tabs rendered unconditionally from TABS in frontend/src/tabs/index.ts at ProjectWorkspace.tsx:133 |
| LRAI-AUD-004 | partially-implemented | REQ-061 | journey_probe3 against a disposable uvicorn: create -> flow start 200 QUEUED -> WAITING_HUMAN with 10 candidates -> gate refusals -> export 200 -> imp |
| LRAI-AUD-005 | partially-implemented | REQ-061 | Measured 2026-12-17 after the gate suites: pytest exit 0, 1101 collected = 1098 passed + 2 xfailed + 1 skipped (WP-00 entry baseline was 879/876). Fro |
| LRAI-AUD-006 | partially-implemented | REQ-062 | docs/charter/build_traceability.py emits traceability.csv + TRACEABILITY.md: 899 task rows over 164 goals, 62 requirements, priorities P0 229/P1 285/P |
| LRAI-CFG-001 | partially-implemented | REQ-003 | Audit 2026-12-22. Met: services/profile.py owns one local profile (DEFAULT_PROFILE keys: interests, disciplines, legal_subjects, jurisdictions, techno |
| LRAI-CFG-002 | working-with-limitations | REQ-049, REQ-051 | Audit 2026-12-22. services/environment_config.py is the only writer of .env and is allowlist-driven: the schema is derived from Settings (no duplicate |
| LRAI-CFG-003 | working-with-limitations | REQ-050, REQ-051 | Allowlisted config manager (services/environment_config.py) is the only .env writer for all LRP_* settings: 8 secret fields (*_API_KEY, *_API_TOKEN, * |
| LRAI-CFG-004 | working-with-limitations | REQ-055 | Re-measured 2026-12-22. llm/models.py (new) declares 11 task-type profiles (general, classification, topic_generation, literature, legal_analysis, evi |
| LRAI-CFG-005 | working-with-limitations | REQ-053, REQ-057 | Budget governance implemented and measured 2026-12-20. Audit: Settings and ResearchProject defaults remain project budget 200 INR (compiled), paid API |
| LRAI-CFG-006 | working-with-limitations | REQ-018, REQ-058 | Audit 2026-12-22. Met: config.py owns LRP_HOME and the derived data directories (uploads, exports, backups, cache, logs) with ensure_dirs; ops/storage |
| LRAI-DB-001 | configuration-dependent | REQ-001 | Read-only measurement of live data/legalresearch.sqlite3: 61 sqlite_master tables vs 85 modelled; 39 modelled tables absent; schema_migrations has 4 o |
| LRAI-DB-002 | working-with-limitations | REQ-058 | live_migrate_rehearsal.py applies pending steps 5-15 to a COPY of the live database: v4 -> v15, 39 tables added, 0 lost, 22880 -> 22891 rows (the +11  |
| LRAI-DB-003 | working-with-limitations | REQ-018, REQ-038, REQ-059 | Audit 2026-12-22. Met: db/fts.py maintains FTS5 mirrors additively (test_relationships proves the mirrors leave rows intact and db/migrations.py only  |
| LRAI-DB-004 | partially-implemented | REQ-012 | Append-only evidence chain verified for gates: approval.requested and approval.approved audit rows carry actor and actor_kind; export/import copies hi |
| LRAI-DB-005 | working-with-limitations | REQ-018, REQ-045, REQ-058 | Audit 2026-12-22. Met: ops/export_project.py writes a portable bundle - project.json with every project-scoped table (brief, questions, protocol and c |
| LRAI-ENG-001 | partially-implemented | REQ-053 | docs/ARCHITECTURE.md records packages, layer table and allowed dependency directions (TASK-01/03/05); scripts/check_architecture.py + tests/test_archi |
| LRAI-ENG-002 | working-with-limitations | REQ-039,REQ-049,REQ-057,REQ-062 | TASK-01/02 inventory: docs/charter/api-operations.json and WP-00_BASELINE.md count the /api/v1 surface (304 operations over 268 paths, recomputed from |
| LRAI-ENG-003 | working-with-limitations | REQ-053,REQ-054,REQ-055 | One audited gateway now carries all provider and model egress: inventory done (WP-00 section 25 table) and enforced by test_only_the_egress_module_ope |
| LRAI-ENG-004 | working-with-limitations | REQ-056 | Durable queue execution, lease and idempotency controls implemented and measured 2026-12-20. Audit recorded in WP-00_BASELINE section 31: durable run_ |
| LRAI-ENG-005 | working-with-limitations | REQ-057 | Transactional human approval and successor handoff implemented and measured 2026-12-20. Audit recorded in WP-00_BASELINE section 32: canonical APPROVA |
| LRAI-ENG-006 | working-with-limitations | REQ-011, REQ-012, REQ-039, REQ-055 | Re-measured 2026-12-22. llm/agents holds the 12 role classes behind one roster and tests/test_agent_roster.py proves the roster is exactly that and th |
| LRAI-ENG-007 | partially-implemented | REQ-049, REQ-053, REQ-062 | Audit 2026-12-22. Met: docs/ARCHITECTURE.md records layers, allowed dependency directions, bounded modules and recorded debt, and scripts/check_archit |
| LRAI-EVD-001 | working-with-limitations | REQ-018, REQ-059 | Audit 2026-12-22. Met: every used source resolves to a durable record with work and manifestation identity (DOI, ISBN, provider ids in db/models_sourc |
| LRAI-EVD-002 | working-with-limitations | REQ-038 | Audit 2026-12-22. Met: claims are rows with type, wording, scope and importance in db/models_evidence.py and api/routes/evidence.py; each claim links  |
| LRAI-EVD-003 | working-with-limitations | REQ-038 | Audit 2026-12-22. Met: typed locators for page, paragraph, section, provision, footnote and URL are produced by extraction/find_locators and rendered  |
| LRAI-EVD-004 | working-with-limitations | REQ-007, REQ-037 | Audit 2026-12-22. Met: work-level identity plus provider ids keep repeat discovery from counting as corroboration - the library page states the rule a |
| LRAI-EVD-005 | verified-working | REQ-039, REQ-052 | Audit 2026-12-22. All five bullets are implemented and directly tested: citation/verify.py records MATCH, NO_MATCH, INCONCLUSIVE and BLOCKED outcomes; |
| LRAI-EVD-006 | working-with-limitations | REQ-018, REQ-019 | Audit 2026-12-22. Met: extraction/safe_files.py validates extension against magic bytes, caps upload size, neutralises traversal names, flags zip-bomb |
| LRAI-EVD-007 | working-with-limitations | REQ-038, REQ-031 | Audit 2026-12-22. Met: claims link to questions, findings and manuscript sections and the manuscript markers resolve through the claim or the bibliogr |
| LRAI-INT-001 | working-with-limitations | REQ-052, REQ-053, REQ-059, REQ-061 | Audit 2026-12-22. Met: providers/base.py defines one adapter contract (capability set, build_params, search, record mapping, normalised record fields, |
| LRAI-INT-002 | partially-implemented | REQ-052, REQ-061 | Audit 2026-12-22. Met: the canonical state vocabulary is defined in code and reused by UI - AVAILABLE, CONNECTED, KEY_REQUIRED, PLAN_REQUIRED, USER_AC |
| LRAI-INT-003 | working-with-limitations | REQ-006, REQ-007, REQ-018, REQ-059 | Audit 2026-12-22. Met: OpenAlex, Crossref, Semantic Scholar, arXiv, PubMed/PMC, DOAJ, SSRN and the legal adapters implement metadata search and canoni |
| LRAI-INT-004 | partially-implemented | REQ-022, REQ-059 | Audit 2026-12-22. Met: providers/zotero.py supports both the local Desktop transport (loopback, no key) and the Web API (key plus library), stays off  |
| LRAI-INT-005 | working-with-limitations | REQ-052 | The research-tool registry is the honest part of the surface. Sider is UNAVAILABLE_NOT_VERIFIED, Consensus KEY_REQUIRED, Elicit and scite PLAN_REQUIRE |
| LRAI-INT-006 | partially-implemented | REQ-017 | The safety property holds: legal databases are declared LEGAL_DATABASE/INSTITUTIONAL with empty supports and USER_ACTION_REQUIRED for Manupatra, SCC O |
| LRAI-INT-007 | partially-implemented | REQ-035 | Adapter-level honesty is strong and measured. Thirteen legal adapters ship (providers/legal/__init__.py:29-42: india_code, e_gazette, rbi, sebi, ibbi, |
| LRAI-JRN-001 | working-with-limitations | REQ-023 | The three stages exist end to end (manuscript/publication.py:36 EARLY_LANDSCAPE, PROVISIONAL_COMPATIBILITY, FINAL_VENUE), provisional compatibility is |
| LRAI-JRN-002 | working-with-limitations | REQ-024 | The counts the card asks to audit are exact: twelve due-diligence dimensions returned by verification_dimensions (journals/recommendation.py:190-203:  |
| LRAI-JRN-003 | working-with-limitations | REQ-025 | All five tasks are met. The eight factors and their weights are visible and echoed (discovery.py:669, api/routes/journals.py:678), each carries a note |
| LRAI-JRN-004 | partially-implemented | REQ-023 | Requirements are captured as immutable, hashed, versioned snapshots: JournalRequirement carries version, source_url and content_hash with a monotonic  |
| LRAI-JRN-005 | partially-implemented | REQ-026 | One CFP database exists and the pipeline around it is real: models_cfp.py:21,83 with fingerprint de-duplication, per-field extraction_state COMPLETE/P |
| LRAI-JRN-006 | partially-implemented | REQ-040 | Derivatives are append-only and human-gated: create_adaptation always inserts a new row so prior derivatives persist (manuscript/publication.py:196-20 |
| LRAI-JRN-007 | partially-implemented | REQ-046 | Money cannot be moved by this platform and every layer says so: submit_to_venue is an always-409 refusal route (api/routes/journals.py:1120 -> journal |
| LRAI-LEG-001 | working-with-limitations | REQ-035 | Every authority row carries a jurisdiction, an explicit binding weight and provenance (db/models_legal.py:40-52, domain/enums.py:200), classify() sepa |
| LRAI-LEG-002 | working-with-limitations | REQ-035 | As-of reconstruction works and is tested: enactment, notification, commencement, effective, repeal and last-amended dates are separate fields (models_ |
| LRAI-LEG-003 | partially-implemented | REQ-035 | Commencement is recorded with its source and PARTIALLY_IN_FORCE is honoured (models_growth.py:617, models_legal.py:52, asof.py:78), applicability for  |
| LRAI-LEG-004 | working-with-limitations | REQ-036 | Case records are structurally complete and honestly labelled: court, court level, bench strength, judges, decision date and procedural posture (models |
| LRAI-LEG-005 | partially-implemented | REQ-036 | A treatment vocabulary with an UNKNOWN default exists (models_legal.py:185, legal/asof.py:24), the case matrix reports recorded treatment with court h |
| LRAI-LEG-006 | working-with-limitations | REQ-036 | Court hierarchy and jurisdiction are modelled and applied (legal/cases.py:34,116), bench composition is recorded only when verified and never guessed  |
| LRAI-LEG-007 | partially-implemented | REQ-037 | A contrary-authority report is a first-class validated record: per-entry treatment and stance labels, citation, court or body, date, source and pinpoi |
| LRAI-LEG-008 | working-with-limitations | REQ-035 | Jurisdiction-aware lawful acquisition is real: adapters for the India code library, e-gazette, Supreme Court, high courts, four regulators, EUR-Lex, S |
| LRAI-LEG-009 | working-with-limitations | REQ-039 | Human verification of authorities is guarded three independent ways and each is tested: separate verification states per record type (models_legal.py: |
| LRAI-MAN-001 | working-with-limitations | REQ-040 | The master is journal-neutral, immutable and section-aware: ManuscriptVersion is an append-only revision (db/models_output.py:18) written with version |
| LRAI-MAN-002 | working-with-limitations | REQ-038 | Drafting is evidence-constrained and the constraint is enforced in code: only ledger rows the project holds are offered to the writing agent (writing. |
| LRAI-MAN-003 | partially-implemented | REQ-042 | Citation semantics are largely honoured: OSCOLA, Bluebook, APA7 and custom styles (citation/styles.py), bibliography build, de-duplication and groupin |
| LRAI-MAN-004 | partially-implemented | REQ-043 | The matrix skeleton is enforced: all ten pass keys are enumerated (manuscript/publication.py:21-32), PASS_SEVERITIES and compute_readiness map the wor |
| LRAI-MAN-005 | working-with-limitations | REQ-044 | The human-only boundary is enforced and tested: assemble_package refuses a machine-requested HUMAN_APPROVED_FINAL (manuscript/publication.py:402-405), |
| LRAI-MAN-006 | partially-implemented | REQ-043 | Reviewer comments are storable and reach the package: manual entry with route, reviewer_source, status and a manuscript_version_id link plus linked_ch |
| LRAI-MAN-007 | working-with-limitations | REQ-045 | The manifest is sixteen entries by construction and every entry states a truthful status: the list is asserted at manuscript/publication.py:49-74, bui |
| LRAI-MAN-008 | partially-implemented | REQ-042 | Export paths are inventoried and guarded: markdown, docx, bibliography, RIS, BibTeX, ledger and network exports (manuscript/export.py:37, api/routes/m |
| LRAI-MAN-009 | working-with-limitations | REQ-046 | Confidentiality and disclosure are grounded in records rather than prose: every assisted call stores agent, purpose, backend, model, prompt fingerprin |
| LRAI-MTH-001 | partially-implemented | REQ-033 | Method exists as a controlled vocabulary plus a versioned protocol. MethodologyKind enumerates 11 families (domain/enums.py:227) and literature/screen |
| LRAI-MTH-002 | partially-implemented | REQ-033 | A charter version can hold several method labels (db/models_growth.py:542, a JSON list accepted verbatim by api/routes/research_control.py:46) and the |
| LRAI-MTH-003 | working-with-limitations | REQ-035 | Doctrinal machinery is the deepest of the methodology cards. Five non-mixable source classes separate primary legal authority from secondary commentar |
| LRAI-MTH-004 | working-with-limitations | REQ-033 | Comparative records are written against a real minimum. legal/comparative.py:226-250 raises when a comparison has no stated rationale or no named Indi |
| LRAI-MTH-005 | partially-implemented | REQ-034 | The one hard rule works and is visible: requesting a methodology in EMPIRICAL_METHODS stops the step at ApprovalRequired(HUMAN_SUBJECTS) (orchestratio |
| LRAI-MTH-006 | not-implemented | REQ-033 | No quantitative or historical-design machinery exists. HISTORICAL appears in MethodologyKind (domain/enums.py:234) only as a keyword used to screen th |
| LRAI-OPP-001 | working-with-limitations | REQ-003 | Implementation 2026-12-22, supersedes the same-day audit that found the jurisdiction split, languages, objectives and constraints absent. Met: the sev |
| LRAI-OPP-002 | working-with-limitations | REQ-001, REQ-002 | Audit 2026-12-22. Met: opportunities/service.py run_profile_discovery loads the active profile version, derives search terms from it (_profile_terms), |
| LRAI-OPP-003 | working-with-limitations | REQ-001, REQ-026 | Audit 2026-12-22. Met: src/legalresearch/cfp/service.py extends the register with official source, organiser, eligibility, jurisdiction, topic, deadli |
| LRAI-OPP-004 | working-with-limitations | REQ-001 | Audit 2026-12-22. Met: IntakeRecord (db/models_growth.py) exists before any project or run and stores intake_engine, inputs, state, actor and actor_ki |
| LRAI-OPP-005 | working-with-limitations | REQ-002, REQ-004 | Audit 2026-12-22. Met: one canonical Opportunity row (code, title, opportunity_type, intake_engine, jurisdiction, discipline, organiser, deadline, can |
| LRAI-OPP-006 | working-with-limitations | REQ-002 | Implemented 2026-12-22 (WP-00, section LRAI-OPP-006). The three gaps in the morning audit are closed in opportunities/service.py and pinned by tests/t |
| LRAI-OPP-007 | working-with-limitations | REQ-006, REQ-059 | Re-measured 2026-12-22. SearchRun, DiscoveryRun and the providers/http.py audit rows still carry provider, exact query, filters, counts, timestamps an |
| LRAI-OPP-008 | partially-implemented | REQ-005 | Audit 2026-12-22. Met: planning/topics.py builds candidates from the project's own rows (collect_signals), seeds issue statements and research questio |
| LRAI-OPP-009 | partially-implemented | REQ-005 | Audit 2026-12-22. Met: the qualification engine scores a bounded preliminary dossier (merit score, ECI components, non-compensatory gates, disqualifie |
| LRAI-OPP-010 | working-with-limitations | REQ-001, REQ-003, REQ-015, REQ-062 | Audit 2026-12-22. Met: frontend/src/pages/OpportunityCentre.tsx presents Engine A (profile discovery) as the primary action with Engine B (external ca |
| LRAI-OPP-011 | partially-implemented | REQ-059 | Audit 2026-12-22; the overwrite defect found by that audit was fixed the same day. Met: CFP watches with user-selected cadence (cfp/service.py:516 sch |
| LRAI-OPS-001 | working-with-limitations | REQ-056, REQ-058, REQ-061, REQ-062 | Audit 2026-12-22. Met: pages/OperationsPage.tsx reads only backend state - health and schema version, queue counts with lease ages and worker heartbea |
| LRAI-OPS-002 | working-with-limitations | REQ-061 | LRAI-OPS-002 implemented: diagnostics report now carries versions, queue, exceptions, evidence labels, alerts and health sections; recursive sanitizat |
| LRAI-OPS-003 | partially-implemented | REQ-017 | Export -> import round trip verified live (export 200 with 6 tables/27 rows, import 201 as PRJ-3A44A2-IMP, scheduled jobs disabled, paid approval rese |
| LRAI-OPS-004 | partially-implemented | REQ-058 | Audit 2026-12-22, manifest correction same day. Met: install_and_launch.ps1 and scripts/install_desktop_shortcut.ps1 create the venv, install locked d |
| LRAI-OPS-005 | working-with-limitations | NFR-02, NFR-06, NFR-07 | Audit 2026-12-22. Met: measured workloads are recorded in docs/PERFORMANCE_BASELINE.md and docs/PERFORMANCE_RESULTS.md, with nearest-rank p50/p90 timi |
| LRAI-OPS-006 | working-with-limitations | REQ-055, REQ-056, REQ-057 | Audit 2026-12-22. Met: the switches are separate and each is enforced where the work happens - offline_mode refuses every outbound call before a socke |
| LRAI-OPS-007 | working-with-limitations | REQ-061, REQ-062 | Audit 2026-12-22. Met: docs/release/16_GUIDES.md carries the user, developer and operator guides, docs/release/README.md indexes 21 evidence deliverab |
| LRAI-POR-001 | partially-implemented | REQ-047 | Verification is genuinely human-gated: portfolio/service.py:102-121 refuses a non-USER actor and requires a verification_ref before an item reads as v |
| LRAI-POR-002 | not-implemented | REQ-047 | Audit 2026-12-22. Nothing in the portfolio layer records publication metadata: a PortfolioItem carries a free-text verification_ref and no DOI, venue, |
| LRAI-POR-003 | not-implemented | REQ-047 | Audit 2026-12-22. Citation and impact metrics have no provenance model. source.citation_count is a bare integer column (db/models_sources.py:96) writt |
| LRAI-POR-004 | working-with-limitations | REQ-048 | The aggregation cannot imply unearned money: realised totals add ACTUAL and CONFIRMED only while PENDING, ESTIMATED and HYPOTHETICAL stay in a separat |
| LRAI-POR-005 | partially-implemented | REQ-047 | Opportunity state is real and guarded: an Opportunity carries deadline, organiser, url and status (models_growth.py:150-180) moved only through POST / |
| LRAI-PRD-001 | working-with-limitations | REQ-001, REQ-004, REQ-027, REQ-038 | Autonomy is separated from human decisions, and one test walks the journey. src/legalresearch/orchestration/workflow.py builds a 47-step DAG (verified |
| LRAI-PRD-002 | working-with-limitations | NFR-01, REQ-055 | Local stays the default everywhere it costs money or speaks to a model, and the exception is named below. Verified in config.py: llm_backend defaults  |
| LRAI-PRD-003 | working-with-limitations | REQ-038, REQ-039 | Evidence is a precondition of the record, not a decoration on the prose. src/legalresearch/evidence/ledger.py models claim-source links with a relatio |
| LRAI-PRD-004 | working-with-limitations | REQ-030 | Human accountability is enforced, adversarially tested and blocking-tested: actor_identity refuses unnamed and machine-shaped signers (DISC-019 hole c |
| LRAI-PRD-005 | partially-implemented | REQ-030 | Least privilege measured live plus blocking proven: paid-API switch 409, machine budget raise 403, machine delete 422, free-class-only adapter registr |
| LRAI-PRD-006 | working-with-limitations | REQ-006, REQ-059, NFR-11 | Re-measured 2026-12-22 (WP-00, section LRAI-PRD-006 / LRAI-OPP-007 / LRAI-ENG-006 / LRAI-CFG-004). The two gaps in the morning audit are closed: servi |
| LRAI-PRD-007 | working-with-limitations | REQ-006, REQ-007, REQ-008, REQ-037 | VERIFIED 2026-12-18 end to end on a disposable instance: the five outcome classes are derived, persisted, displayed and defended by tests; no novelty  |
| LRAI-PRD-008 | working-with-limitations | REQ-062 | Readiness service exposes explicit severity taxonomy (CRITICAL/BLOCKING/ADVISORY), unresolved_claims, unverified_sources and LIMITATIONS on current/pe |
| LRAI-REL-001 | partially-implemented | REQ-062 | Added config/release_gates.json (five mandatory gates GATE-PRODUCT/ENGINEERING/QA/SECURITY/RELEASE, owners, criteria, evidence bundles, exact build SH |
| LRAI-REL-002 | working-with-limitations | REQ-001, REQ-015, REQ-020, REQ-027, REQ-030, REQ-061 | Added six permanent end-to-end release journeys in tests/test_growth_spine.py (test_e2e_01..06) exercising profile-led discovery through human-approve |
| LRAI-REL-003 | partially-implemented | REQ-058 | Audit 2026-12-22. Met at the data/upgrade level: docs/release/18_RELEASE_NOTES_WINDOWS_UPGRADE.md documents install, supported upgrade with backup bef |
| LRAI-REL-004 | partially-implemented | NFR-01 to NFR-12 | Audit 2026-12-22. Met: the target class is stated (single-user Windows 11 workstation, loopback FastAPI plus React workbench, SQLite WAL) and measurem |
| LRAI-REL-005 | working-with-limitations | REQ-061, REQ-062 | Audit 2026-12-22. Met: docs/release/16_GUIDES.md plus docs/USER_GUIDE.md, docs/LexResearch_AI_User_Guide.pdf and docs/onboarding cover onboarding agai |
| LRAI-REL-006 | working-with-limitations | REQ-060, REQ-061, REQ-062 | Compiled docs/release/21_FINAL_READINESS_DOSSIER.md and linked it from docs/release/README.md. Recorded git HEAD b364cad8d4da46bda0e63e134310198e08703 |
| LRAI-ROQE-001 | working-with-limitations | REQ-009 | Assessments are append-only, versioned and decomposable: rubric/threshold/engine versions and timestamps persist per assessment (qualification/roqe.py |
| LRAI-ROQE-002 | partially-implemented | REQ-009 | Gate combination is deterministic and non-compensatory and both directions are tested: a HOLD or INDETERMINATE gate holds a candidate whose merit is 1 |
| LRAI-ROQE-003 | partially-implemented | REQ-006 | The honesty rule the card asks for is implemented and tested at project level: an unsearched library, a single answering provider or shallow screening |
| LRAI-ROQE-004 | partially-implemented | REQ-009 | Critical/high/contextual source classification is validated (source_access/sarrie.py:32, models_growth.py:303, service.py:28-30) and a ten-step access |
| LRAI-ROQE-005 | partially-implemented | REQ-009 | Only the non-compensatory shell of G5 exists, and it is real: a G5 HOLD, INDETERMINATE or FAIL cannot be outweighed by merit (qualification/roqe.py:13 |
| LRAI-ROQE-006 | partially-implemented | REQ-017 | Rights enforcement is deterministic, fail-closed and separately tested across the lifecycle: six permission dimensions default to UNKNOWN with basis f |
| LRAI-ROQE-007 | partially-implemented | REQ-009 | Integrity and execution remain two separate gate codes with independent outcomes (roqe.py:41-50,130-150), and the integrity override resists caller in |
| LRAI-ROQE-008 | working-with-limitations | REQ-010 | Scoring is versioned, decomposable and reproducible: fixed whole-number criterion weights summing to 100 (roqe.py:26-39), the total computed only in r |
| LRAI-ROQE-009 | working-with-limitations | REQ-013 | Merit, ECI and ranking stability are genuinely separate, explainable outputs: six named ECI components covering authority quality, evidence strength,  |
| LRAI-ROQE-010 | partially-implemented | REQ-015 | No-pass behaviour and honest pilot labelling are implemented and tested: an empty ranking returns NO_QUALIFIED_CANDIDATE (roqe.py:298-307, test_growth |
| LRAI-SARRE-001 | working-with-limitations | REQ-017 | Rights are genuinely per-dimension and versioned, and they now say who asserted them. A source version carries many append-only SourceRightsProfile ro |
| LRAI-SARRE-002 | partially-implemented | REQ-018 | Identifier and access coverage is real: doi plus OpenAlex/CrossRef/Semantic/DOAJ/arXiv/SSRN/PubMed/ISBN on the source row (db/models_sources.py:67,148 |
| LRAI-SARRE-003 | working-with-limitations | REQ-020 | The waterfall, its per-attempt ledger and the refusal of circumvention are implemented and tested. Ten steps in source_access/sarrie.py:33-54; each at |
| LRAI-SARRE-004 | partially-implemented | REQ-021 | Cases carry importance, status, attempts and next action, and a CRITICAL label exists, but nothing joins a case to a claim, question or objective -- n |
| LRAI-SARRE-005 | working-with-limitations | REQ-017 | Enforcement happens before text is consumed, at every boundary the product crosses: ingestion sets BLOCKED_RIGHTS (services/documents.py:207-215) and  |
| LRAI-SARRE-006 | working-with-limitations | REQ-055 | Audit 2026-12-22. Met: llm/gateway.py classifies the outbound payload by destination (loopback is local, anything else external) and by data class (ma |
| LRAI-SARRE-007 | partially-implemented | REQ-017 | Where text would leave the machine, SARRE does gate it: project export raises rather than ship restricted text (services/documents.py:469), backup cre |
| LRAI-SARRE-008 | working-with-limitations | REQ-022 | Upload validation is hard and the intake is confidential by default. extraction/safe_files.py:498-590 enforces non-empty content, an upload_max_mb cei |
| LRAI-SEC-001 | working-with-limitations | REQ-054 | Single egress policy: providers/http.py is the only module in src/ and scripts/ that opens a socket, and a tree-scanning test fails the build if anoth |
| LRAI-SEC-002 | working-with-limitations | REQ-055 | Retrieved content is confined to labelled bounded source blocks: isolation.py declares SLOT_TIERS for all 12 prompts (POLICY pass-through only for POL |
| LRAI-SEC-003 | working-with-limitations | REQ-050, REQ-055 | Default-local transfer gate in services/confidentiality.py + llm/gateway.py: manuscript and confidential_source need their own global switch (allow_ma |
| LRAI-SEC-004 | working-with-limitations | REQ-055 | LRAI-SEC-004 implemented: upload reads chunked and stops with 413 upload_too_large past LRP_UPLOAD_MAX_MB; DOCX archive validation rejects traversal/a |
| LRAI-SEC-005 | working-with-limitations | REQ-055, REQ-057 | Agent package has no shell, network or filesystem surface: AST tests prove only allowlisted stdlib+sqlalchemy imports, no forbidden builtins (open/eva |
| LRAI-SEC-006 | working-with-limitations | REQ-057 | LRAI-SEC-006 implemented: canonical actor identity domain (domain/identity.py) trims/collapses whitespace, rejects control and Unicode Cf characters a |
| LRAI-SEC-007 | partially-implemented | REQ-017, REQ-018, REQ-021 | Audit 2026-12-22. Met: rights-driven invalidation reaches every derivative that matters - invalidate_for_case marks documents and indexes, refresh_pro |
| LRAI-SEC-008 | working-with-limitations | REQ-017, REQ-045 | Audit 2026-12-22. Met: quotation is governed separately from SARRE's six dimensions - SourceRightsProfile carries a quotation_policy document, source_ |
| LRAI-TST-001 | partially-implemented | REQ-054 | pytest --collect-only -q enumerates 42 modules and 879 node ids; the progress-character tally (876 dot + 2 x + 1 s) reconciles exactly with 879. Chart |
| LRAI-TST-002 | working-with-limitations | REQ-057 | Added 13 deterministic table-driven tests to tests/test_growth_spine.py (47 passed): stage 16x16 move matrix, gate effects, verification transition ta |
| LRAI-TST-003 | working-with-limitations | REQ-001, REQ-017, REQ-027, REQ-038, REQ-045, REQ-047 | Audit 2026-12-22. Met: integration coverage across real services and SQLite transactions - test_growth_spine.py (43) walks intake-register-candidate-q |
| LRAI-TST-004 | working-with-limitations | REQ-039 | Gate coverage is now two-sided over all 14 gates: tests/test_gate_adversarial.py (165) proves no automated signer can decide or flip a gate, and tests |
| LRAI-TST-005 | working-with-limitations | REQ-058 | tests/test_migrations.py (15 tests): additive guard accepts only CREATE/ADD, refuses every destructive shape including CTAS-replace, run_sql refuses b |
| LRAI-TST-006 | working-with-limitations | REQ-056, REQ-057, NFR-02 | Added three persisted-state recovery tests in tests/test_queue_execution.py: four real worker processes over 24 rows on one disposable SQLite file end |
| LRAI-TST-007 | working-with-limitations | REQ-017, REQ-020, REQ-054, REQ-055 | Added tests/test_rights_lifecycle.py (3 critical tests) covering all six SARRE dimensions across search/retrieval/extraction/LLM/retention/export, UNK |
| LRAI-TST-008 | partially-implemented | REQ-052, REQ-053, REQ-061 | Audit 2026-12-22. Met: provider contract fixtures cover success, partial metadata, empty result, garbage payload, unreachable portal and HTTP 429/5xx  |
| LRAI-TST-009 | partially-implemented | REQ-009 to REQ-016 | The engine under test is versioned and honest about being provisional -- roqe-rubric-1.0, roqe-thresholds-1.0-pilot and roqe-engine-1.0, with calibrat |
| LRAI-TST-010 | partially-implemented | REQ-035 | Version plumbing and abstention behaviour are real: rubric_version, model_version, tool_version and thresholds_version columns on assessment rows (db/ |
| LRAI-TST-011 | working-with-limitations | REQ-040 | Export QA goes further than most of this cluster: real PDF and DOCX fixtures are built in tests (test_extraction.py:110-190 using pymupdf and python-d |
| LRAI-TST-012 | partially-implemented | REQ-001 to REQ-022 | Six permanent end-to-end journeys exist in the repo (tests/test_growth_spine.py:2030-2349, test_e2e_01 through test_e2e_06), including the two adverse |
| LRAI-TST-013 | partially-implemented | REQ-062, NFR-08, NFR-09 | Audit 2026-12-22. Met: 18 headless-Edge screenshots of the running workbench (16 primary destinations, Environment configuration, sample project works |
| LRAI-TST-014 | working-with-limitations | REQ-060,REQ-061,REQ-062 | CI contract authored and locally green. config/ci_suites.yaml owns each of the 52 tests/test_*.py modules exactly once; measured 2026-12-19 in one ses |
| LRAI-UX-001 | working-with-limitations | REQ-001, REQ-003, REQ-015, REQ-062 | Audit 2026-12-22. Met: components/AutonomyConsole.tsx renders the actual flow rows from the backend - state, blocked meaning a human step, paid-API ap |
| LRAI-UX-002 | partially-implemented | REQ-001, REQ-002, REQ-004, REQ-026 | Audit 2026-12-22. Met: pages/OpportunityCentre.tsx gives three entry panels (profile discovery, external capture, user intake) that all write into the |
| LRAI-UX-003 | partially-implemented | REQ-009 | The page is wired to live endpoints and honest about the rubric: QualificationCentre.tsx reads /qualification/rubric, /opportunities/candidates and /q |
| LRAI-UX-004 | partially-implemented | REQ-030, REQ-039, REQ-046, REQ-057 | Audit 2026-12-22. Met: pages/ApprovalCentre.tsx gathers every gate machine-wide, groups it by project with a deep link to that project's overview, pri |
| LRAI-UX-005 | working-with-limitations |  | Workspace IA reconciled from code, not from documents: docs/charter/build_workspace_ia.py parses tabs/index.ts, navigation.ts, App.tsx and StageId and |
| LRAI-UX-006 | working-with-limitations | REQ-018, REQ-019, REQ-038 | Audit 2026-12-22. Met: pages/LibraryPage.tsx is the cross-project library surface with search, ingest and rights state; records keep work-level and ma |
| LRAI-UX-007 | partially-implemented | REQ-017 | SourceAccessCentre.tsx reads /source-access/waterfall, /cases, /research-tools and /tool-runs and posts case, rights, enforce and attempt. The six per |
| LRAI-UX-008 | partially-implemented | REQ-028 | Both surfaces are genuinely connected: /legal renders as-of snapshot creation and lookup plus contrary-authority reports with treatment, conflicts and |
| LRAI-UX-009 | partially-implemented | REQ-038 | Revision without loss is available: ManuscriptTab.tsx:410-447 edits sections, outline and assembly through /manuscript, and ManuscriptStudio.tsx links |
| LRAI-UX-010 | partially-implemented | REQ-023 | The publication and portfolio pages call real growth endpoints: PublicationCentre.tsx renders the sixteen-artifact manifest from /publication/spec wit |

## Reading notes

- A task inherits the `TC-*` ids its goal card lists. The charter attaches tests at goal granularity, so a goal with three tasks and two test ids does not mean one task is untested -- it means the mapping is not yet task-level. Closing that gap is LRAI-TST-001 work, and the `tc_count = 0` column is the shortest list of where to start.
- `verified_status` comes only from `status.py`, i.e. from evidence recorded against the live checkout. The charter's own `charter_status` column keeps its `UNKNOWN -- audit required` default visible so nobody mistakes the document's assumption for a finding.
- Requirements are reached through their mapped goals, which is how the charter's Appendix A defines the link; there is no task-level requirement text in the source document.
