# Feature disposition register (LRAI-AUD-002)

Built by `docs/charter/build_disposition.py`. One row per deployed capability boundary, then one
row per charter requirement. Dispositions are planning judgements about code that was measured or
read in this audit -- never a claim that a feature works because a document says it does.

## Totals

- features: 29 · requirements: 62 of 62
- by feature disposition: DEFER 1, DEPRECATE 1, EXTEND 11, PRESERVE 14, REFACTOR 2
- by requirement disposition: DEFER 4, EXTEND 37, PRESERVE 19, REFACTOR 2
- DEFER rows are blocked on an undecided charter decision (DEC-001 rubric weights, frozen benchmark
  snapshot) -- they are not filled with an invented value.

## Feature dispositions

| feature | surface evidence | disposition | established by | requirements | note |
|---|---|---|---|---|---|
| Projects and workspace | routes/projects.py (9 ops), 18 tabs in frontend/src/tabs/index.ts rendered at ProjectWorkspace.tsx:133 | **PRESERVE** | measured | REQ-001, REQ-004 | The 18-tab workspace is the live answer to DEC-015; creation, detail and journey start were observed working. |
| Topic discovery and approval | routes/planning.py (12 ops), planning/topics.py, topic_candidates table, tab 'Topic discovery' | **PRESERVE** | measured | REQ-004, REQ-005, REQ-016 | Live: candidates generated offline (10 rows), run parked at choose_topic, decision is human-only and refused for AGENT. |
| Research protocol and charter | planning/protocol.py, research_charter_versions, research_iterations, tab 'Research protocol' | **EXTEND** | inspected | REQ-027, REQ-028, REQ-029, REQ-033 | Versioned protocol with request_approval exists; charter/iteration tables are absent on the live workspace (DISC-018). |
| Research questions | routes/questions.py (8 ops), tab 'Research questions' | **PRESERVE** | inspected | REQ-033, REQ-036 | Questions carry jurisdiction and element decomposition; no duplication found. |
| Literature and citations | routes/library.py (17 ops), library.py service, citation_verifications, tab 'Literature' | **PRESERVE** | inspected | REQ-019, REQ-059 | Metadata/abstract/full-text separation is modelled; FTS mirrors build on a fresh install (100 objects). |
| Legal authorities and case law | routes/legal.py (21 ops), legal_asof.py, tabs 'Legal authorities' + 'Case law' | **EXTEND** | inspected | REQ-035, REQ-036, REQ-037 | As-of date awareness is a dedicated module; contrary-authority reporting depends on a table the live DB lacks. |
| ROQE qualification scoring | services/evaluation.py, qualification_{assessments,criterion_scores,decisions,evidence}, routes/analysis.py (9 ops) | **DEFER** | inventory | REQ-009, REQ-010, REQ-011, REQ-012, REQ-014, REQ-015 | Structure is present; the rubric weights and thresholds are open charter decision DEC-001 (DISC-012). No value is invented. |
| Originality and prior-art | originality/engine.py, routes/originality.py (5 ops), tab 'Research gaps' | **PRESERVE** | inspected | REQ-006, REQ-007, REQ-008 | engine.py opens a gate through request_approval; test_truthful_claims.py pins the no-claim-from-empty-search rule. |
| Source access rights (ARCS) | routes/source_access.py (7 ops), source_rights_profiles, source_access_cases, access_attempts, intake_records | **EXTEND** | inspected | REQ-017, REQ-018, REQ-021, REQ-022 | Permission axes are modelled per action; the whole family is absent from the live workspace until it is migrated. |
| Journal landscape and fit | routes/journals.py (15 ops), journals/shortlist.py, tab 'Journal discovery' | **PRESERVE** | measured | REQ-023, REQ-024, REQ-025 | Eight-factor fit and legitimacy state are computed from stored metadata only; the gate text says so verbatim. |
| CFP handling | routes/cfp.py (10 ops) | **PRESERVE** | inventory | REQ-026 | Extends the existing subsystem rather than duplicating it; counted from api-operations.json. |
| Manuscript production | routes/manuscript.py (21 ops), manuscript_adaptations, footnote_maps, tab 'Manuscript' | **EXTEND** | inspected | REQ-038, REQ-040, REQ-041, REQ-042 | Journal-neutral master and adaptation tables exist; native Word footnotes are a release-blocker item to verify, not assume. |
| Peer review and readiness | evaluation_runs, reviewer_responses, readiness_assessments, services/readiness.py, tabs 'Peer review' + 'Readiness & gates' | **EXTEND** | inspected | REQ-043, REQ-044, REQ-060 | Review matrix dimensions are modelled; held-out human-reviewed benchmark reporting is still open (DEFER until a frozen snapshot exists). |
| Publication package | routes/publication.py, submission_packages, tab 'Publication' | **EXTEND** | inspected | REQ-045, REQ-046 | Completeness manifest path exists; submission, email, signature and payment stay human-only and unautomated. |
| Academic portfolio | routes/portfolio.py (10 ops), portfolios, portfolio_items, value_estimates, tab n/a | **EXTEND** | inventory | REQ-047, REQ-048 | Migration step 15 'portfolio_value' creates them; the head step is 16 'novelty_classification'; the live workspace has reached neither. |
| Cost control and budgets | routes/costs.py (7 ops), cost/ledger.py, tab 'Project settings' | **PRESERVE** | measured | REQ-030, REQ-058 | Live refusals observed: machine budget raise 403 human_actor_required, paid-API switch 409 paid_api_switch_not_here. |
| Approvals and gates | routes/approvals.py (6 ops), services/approval_packet.py, approval_records | **REFACTOR** | measured | REQ-030, REQ-039, REQ-057 | Two gate contracts coexist (DISC-016): pipeline gates open a PENDING record when they park, the topic gate writes its record at decision time, so the approvals inbox cannot show what waits. |
| Flow orchestration | orchestration/{flow_runner,directed,engine,handlers}.py, flow_runs, run_queue, run_events | **PRESERVE** | measured | REQ-004, REQ-032, REQ-056, REQ-057 | Queue rows, lease, fencing and append-only events observed directly on a disposable DB; migration steps 5 and 7 add them. |
| Jobs and scheduling | routes/jobs.py (11 ops), scheduled_jobs, scheduler service | **PRESERVE** | inspected | REQ-029, REQ-032 | Disabled by default (enable_scheduler false) and forced disabled on import -- verified in the restore round trip. |
| Provider adapters | 21 adapter classes in providers/, registry.py FREE-class assertion, capabilities.py | **PRESERVE** | inspected | REQ-020, REQ-052, REQ-053 | registry.py:66 raises on any non-free scholarly class; per-provider pacing lives in request_min_interval_ms. |
| HTTP gateway and network guards | http gateway module, tests/{test_offline_guard,test_ssrf_guard,test_bind_policy}.py | **PRESERVE** | measured | REQ-020, REQ-053, REQ-054 | Whole journey ran with LRP_OFFLINE_MODE=true and still produced candidates, which proves the offline path, not the online one. |
| LLM gateway and tools | llm/gateway.py, routes/research_tools.py (10 ops), research_tool_connections | **EXTEND** | inspected | REQ-011, REQ-055 | Backend defaults to 'none'; gateway opens an approval record for paid tiers. Least-privilege enforcement per tool is the open half. |
| Evidence ledger | routes/evidence.py (14 ops), evidence_reviews, tab 'Evidence ledger' | **EXTEND** | inspected | REQ-012, REQ-038, REQ-039 | Locator persistence into sections and exports is the requirement that still needs proof. |
| Ops: backup, export, restore | routes/ops.py (17 ops), ops/export_project.py, backups dir | **EXTEND** | measured | REQ-058, REQ-061 | Import defect (globally unique flow_runs.code) found live and fixed with a regression test; clean-target verified restore remains open. |
| Environment and settings manager | routes/environment.py (6 ops), services/environment_config.py, tab 'Project settings' | **PRESERVE** | inspected | REQ-049, REQ-050, REQ-051 | config.public_dict() masks api_key/token/secret/password; LRP_ prefix prevents unrelated shell collisions. |
| Researcher profile | routes/profile.py (6 ops) and routes/profiles.py (4 ops) | **REFACTOR** | measured | REQ-003, REQ-049 | Two modules and two OpenAPI tags for one concept; profile.py is deliberately ungated, which USER_GUIDE.md:272 contradicts (DISC-014). |
| AI agent monitor | routes/intelligence.py (22 ops), agent roster service, tab 'AI agent monitor' | **EXTEND** | inspected | REQ-001, REQ-055 | Largest tag by operation count; actor model (x-actor / x-actor-kind) is the seam that must stay machine-shaped by default. |
| Legacy Streamlit UI | README.md:107 marks it deprecated; 13 pages vs the 18-tab React workspace | **DEPRECATE** | measured | REQ-049, REQ-061 | Keep reachable during WP-06 so nothing is lost, stop adding to it, and remove only against a signed-off parity list. |
| Traceability and register artefacts | docs/charter/build_traceability.py -> traceability.csv, TRACEABILITY.md | **PRESERVE** | measured | REQ-062 | Reproduces charter totals 164/899/62 with zero coverage gaps; task-level test mapping is the next increment. |

## Requirement dispositions

| req | requirement | feature | disposition | established by | why |
|---|---|---|---|---|---|
| REQ-001 | Separate user idea, autonomous research discovery and external opportunity intake. | Source access rights (ARCS) | **EXTEND** | inspected | Three intake origins exist as separate routes and tables; the register must carry origin through to the project. |
| REQ-002 | Common opportunity register retains origin/provenance/deadline. | Source access rights (ARCS) | **EXTEND** | inventory | opportunity_sources and opportunity_pipeline_events hold provenance; deadline coverage needs proof. |
| REQ-003 | Versioned Research Intelligence Profile. P1 | Researcher profile | **REFACTOR** | measured | profile_versions service exists; the profile surface is split across two modules. |
| REQ-004 | Research candidates are not automatically promoted to projects. | Flow orchestration | **PRESERVE** | measured | Observed live: the flow parks at a human action and a machine actor cannot advance it. |
| REQ-005 | Bounded preliminary feasibility precedes topic approval. | Topic discovery and approval | **EXTEND** | measured | Preliminary feasibility is bounded by max_steps; the ordering guarantee needs a test. |
| REQ-006 | Prior-art search records exact queries, providers, dates and limits. | Literature and citations | **EXTEND** | inventory | search_runs and discovery_runs record query, provider and limits; both tables are absent on the live DB. |
| REQ-007 | Gap assessment includes closest works, citation expansion and contrary work. | Originality and prior-art | **EXTEND** | inspected | Gap tab and contrary-work path exist; citation expansion coverage is partial. |
| REQ-008 | No novelty claim from empty/failed search. | Originality and prior-art | **PRESERVE** | inspected | test_truthful_claims.py pins the rule; no novelty claim is derived from an empty result. |
| REQ-009 | ROQE uses non-compensatory gates G1­ G8. | ROQE qualification scoring | **DEFER** | inventory | Gate structure exists; the non-compensatory weight set is charter DEC-001 and is not invented here. |
| REQ-010 | ROQE has versioned 100-point rubric and anchored 0­5 ratings. | ROQE qualification scoring | **DEFER** | inventory | Rubric versioning is modelled; anchored 0-5 weights await DEC-001. |
| REQ-011 | Deterministic score calculation; LLM cannot set final score. | ROQE qualification scoring | **EXTEND** | inspected | Deterministic calculation is the design; proving the LLM cannot set the final number needs an adversarial test. |
| REQ-012 | Every score/gate has evidence, rationale, limitations and assessor. TST-012 | Evidence ledger | **EXTEND** | inspected | qualification_evidence carries evidence per score; assessor and limitations fields need coverage across every gate. |
| REQ-013 | ECI is separate and is not probability. P2 | ROQE qualification scoring | **EXTEND** | inspected | ECI must stay a separate object and never a probability; wording surfaces in analysis copy. |
| REQ-014 | Sensitivity analysis reports ranking stability and scenarios. | ROQE qualification scoring | **EXTEND** | inspected | Sensitivity output is analysis territory; ranking-stability reporting is not yet measured. |
| REQ-015 | No passing candidate means no recommendation; no threshold lowering. REL-002 | ROQE qualification scoring | **DEFER** | inventory | 'No pass means no recommendation' needs the DEC-001 thresholds to be testable. |
| REQ-016 | Rejected candidates remain in history and can be reassessed on new evidence. REQ ID Requirement  | Topic discovery and approval | **PRESERVE** | measured | Rejections stay as rows with status and decision note; nothing is deleted on reject. |
| REQ-017 | SARRE distinguishes read/retrieve/process/TDM/retain/export permissions. | Source access rights (ARCS) | **EXTEND** | inventory | Five permission axes are modelled in source_rights_profiles; each needs a UI and export path. |
| REQ-018 | Source location/version/licence/access method are recorded. TST-012 | Source access rights (ARCS) | **EXTEND** | inventory | Location, version, licence and access method are columns; coverage from upload to export is the work. |
| REQ-019 | Metadata/abstract/full text/accepted manuscript/version of record are distinct. | Literature and citations | **PRESERVE** | inspected | Document kinds separate metadata, abstract, full text, accepted manuscript and version of record. |
| REQ-020 | Paywall/auth/CAPTCHA/WAF/rate-limit bypass is prohibited. REL-002 | HTTP gateway and network guards | **PRESERVE** | measured | Bypass is structurally refused: free-class registry assertion, offline guard tests, per-provider pacing. |
| REQ-021 | Critical missing source creates blocker and impact report. | Legal authorities and case law | **EXTEND** | inspected | Blocker plus impact report for a critical missing source is a readiness interaction, not built out. |
| REQ-022 | User-authorised manual access/upload supported with provenance/rights review. | Source access rights (ARCS) | **EXTEND** | measured | Uploads carry provenance; the rights-review queue for manual access needs the ARCS tables live. |
| REQ-023 | Journal landscape early, compatibility provisional, final target after findings. | Journal landscape and fit | **PRESERVE** | measured | Directed flow scans venues early and opens the target gate late; that ordering is the requirement. |
| REQ-024 | Venue legitimacy and paper suitability are independent. Existing/P2 UX-010 | Journal landscape and fit | **PRESERVE** | inspected | legitimacy_state and fit score are separate fields computed independently. |
| REQ-025 | Existing eight-factor journal fit and twelve due-diligence dimensions reused. Existing | Journal landscape and fit | **PRESERVE** | inspected | Eight-factor fit plus diligence dimensions already ship; charter says reuse, not rebuild. |
| REQ-026 | CFP UI extends current subsystem rather than duplicating it. | CFP handling | **PRESERVE** | inventory | cfp.py extends the existing library and evidence surfaces; no parallel CFP store found. |
| REQ-027 | Research Charter is versioned and approval-bound. P3 | Research protocol and charter | **EXTEND** | inventory | research_charter_versions is the right table; approval-binding enforcement needs proof. |
| REQ-028 | ResearchIteration records objective, evidence, objections and sufficiency. P3 | Research protocol and charter | **EXTEND** | inventory | research_iterations models objective/evidence/objections; sufficiency judgement is not yet surfaced. |
| REQ-029 | Minor refinement within charter is audited. | Research questions | **EXTEND** | inspected | Minor refinement must be audited; audit() exists, the refinement path needs the event. |
| REQ-030 | Material thesis/method/jurisdiction/scope/data/bu dget changes need approval. P3 REL-002 | Approvals and gates | **REFACTOR** | measured | Material changes need approval, but two gate contracts mean the inbox is unreliable (DISC-016). |
| REQ-031 | Affected claims/sections marked stale after material change. P3 | Manuscript production | **EXTEND** | inventory | stale_output_marks is the intended mechanism; propagation from a change request is unproven. |
| REQ-032 | Research-cycle stopping rules explicit and auditable. P3 | Flow orchestration | **EXTEND** | measured | max_steps, stop_reason and pause/cancel exist; explicit stopping rules per phase are the gap. |
| REQ-033 | Methods can be combined and require rationale/integration. P3 | Research questions | **EXTEND** | inspected | Method combination with rationale and integration notes needs a first-class record. |
| REQ-034 | Empirical methods include ethics, consent, sampling and data governance. P3 MTH-006 | Evidence ledger | **EXTEND** | inspected | samples/dataset.py covers empirical gates; ethics, consent, sampling and governance fields need coverage. |
| REQ-035 | Statutory research is date-aware and preserves UNKNOWN status. P3 REQ ID Requirement from source | Legal authorities and case law | **PRESERVE** | inspected | legal_asof.py is date-aware and keeps UNKNOWN distinct from 'not found'. |
| REQ-036 | Case-treatment relationships are controlled and hierarchy-aware. P3 | Legal authorities and case law | **EXTEND** | inspected | Case-treatment relationships are controlled vocabulary; hierarchy-awareness needs a test. |
| REQ-037 | Contrary-authority report is mandatory for central legal propositions. P3 TST-010 | Legal authorities and case law | **EXTEND** | inventory | contrary_authority_reports table exists and is mandatory-gated in the originality engine. |
| REQ-038 | Claim/evidence locators persist into manuscript sections and exports. Existing/P3 | Evidence ledger | **EXTEND** | inspected | Locators persist into manuscript sections; export persistence is the open half. |
| REQ-039 | Machine verification never becomes human verification. Existing TST-004 | Approvals and gates | **PRESERVE** | measured | decide_approval refuses a non-human signer on its own; the machine/human boundary is enforced twice. |
| REQ-040 | Journal-neutral master manuscript is preserved. P4 | Manuscript production | **EXTEND** | inspected | Master plus adaptations is the model; guaranteeing the master stays journal-neutral needs a rule. |
| REQ-041 | Journal-specific versions reference requirement snapshots. P4 | Manuscript production | **EXTEND** | inventory | manuscript_adaptations should point at a requirement snapshot version, not a live venue row. |
| REQ-042 | Native Word footnotes implemented when venue requires them. P4 | Manuscript production | **EXTEND** | inventory | footnote_maps exists to support native Word footnotes; the DOCX writer is the deliverable. |
| REQ-043 | Review matrix covers law, citations, evidence, literature, method, originality, adversarial, edi | Peer review and readiness | **EXTEND** | inventory | Ten review dimensions are modelled as evaluation_runs plus reviewer_responses. |
| REQ-044 | Readiness blocks critical/high legal or integrity issues. Existing/P4 | Peer review and readiness | **PRESERVE** | measured | services/readiness.py is the blocking surface; the flow's readiness value was observed live. |
| REQ-045 | Publication package follows a completeness manifest. P4 TST-011 | Publication package | **EXTEND** | inventory | submission_packages plus a completeness manifest; the manifest content rules are open. |
| REQ-046 | Submission, email, signature and payment remain human-only. Existing SEC-006 | Publication package | **PRESERVE** | measured | Nothing in the platform sends, signs or pays; cost guard and approval routes state it. |
| REQ-047 | Academic portfolio uses verified publication/DOI/citation facts. P5 | Academic portfolio | **EXTEND** | inventory | portfolios/portfolio_items arrive with migration step 15, one below the head step 16; verified DOI facts are the requirement. |
| REQ-048 | Actual, confirmed, pending and estimated values are distinct. P5 | Academic portfolio | **EXTEND** | inventory | value_estimates separates actual, confirmed, pending and estimated; UI must not collapse them. |
| REQ-049 | Settings page manages allowlisted LRP configuration safely. | Environment and settings manager | **PRESERVE** | measured | Allowlisted LRP_ settings with validation; the paid-API switch is deliberately not in this route. |
| REQ-050 | Existing secrets are never returned to UI/API. | Environment and settings manager | **PRESERVE** | inspected | public_dict() masks api_key/token/secret/password; secrets are environment-only by construction. |
| REQ-051 | Config save is validated/atomic; environment precedence is visible. CFG-003 | Environment and settings manager | **EXTEND** | inspected | Atomic validated save exists; showing environment precedence honestly in the UI is open. |
| REQ-052 | Provider capability claims match registry and live evidence. P0/Existing | Provider adapters | **EXTEND** | inventory | provider_capability_snapshots is the right object; live evidence reconciliation is not running. |
| REQ-053 | Every outbound call uses HttpGateway/approved equivalent. Existing TST-008 | HTTP gateway and network guards | **PRESERVE** | measured | Adapters reach the network through the gateway only; offline mode short-circuits every probe. |
| REQ-054 | SSRF, DNS rebinding and redirect protections are tested. REQ ID Requirement from source specific | HTTP gateway and network guards | **PRESERVE** | inspected | test_ssrf_guard.py plus bind policy and offline tests are the required coverage. |
| REQ-055 | LLM tools least-privileged; retrieved content untrusted. | LLM gateway and tools | **EXTEND** | inspected | Tool allow-listing exists per connection; treating retrieved text as untrusted input needs adversarial tests. |
| REQ-056 | Queue uses idempotency, lease, fencing, reclaim and append-only events. TST-006 | Flow orchestration | **PRESERVE** | measured | Idempotency, lease, fencing, reclaim and append-only events are tested and were read directly from run_queue. |
| REQ-057 | Approval and successor enqueue are transactional. TST-006 | Approvals and gates | **EXTEND** | inspected | test_gate_transactions.py covers the transaction; per-gate adversarial coverage is uneven (DISC-007). |
| REQ-058 | Backup/restore, migrations and recovery remain supported. Existing/P0 REL-003 | Ops: backup, export, restore | **EXTEND** | measured | Export/import round trip proven live after the fix; verified restore on a clean target is outstanding. |
| REQ-059 | Search logs and source versions reproducible. | Literature and citations | **EXTEND** | inventory | search_runs make discovery reproducible; version pinning of sources is partial. |
| REQ-060 | Benchmarks use held-out, human- reviewed cases and report false pass/reject. P2/P4 | Peer review and readiness | **DEFER** | inventory | Held-out human-reviewed benchmark cases do not exist yet; no false pass/reject rate may be reported before they do. |
| REQ-061 | End-to-end proof uses real sources and labels mocks separately. P4 | Ops: backup, export, restore | **EXTEND** | measured | Journey probes ran offline against a disposable instance; real-source E2E proof must be labelled separately from mocks. |
| REQ-062 | ) renumbering. Each row is cross-linked to one or more goal IDs in this charter. Source wave lab | Traceability and register artefacts | **PRESERVE** | measured | Canonical register built and reproducing charter totals. |

## Reading notes

- `established by` is the evidence class: **measured** means observed on a running disposable
  instance (`journey_probe3.py`), **inspected** means read in source with the file named in the
  feature row, **inventory** means counted from a generated artefact (`api-operations.json`,
  migration steps, table list). Inventory evidence never supports a working claim.
- Every REFACTOR row has a discrepancy id behind it: DISC-014 and DISC-016 for the profile and gate
  surfaces. Every EXTEND row whose tables are in the unapplied migration band is also gated on
  DISC-018, which only the operator can clear by running `legalresearch migrate`.
- No disposition in this register authorises deletion. DEPRECATE means stop growing the surface and
  prove parity before any REMOVE is proposed.
