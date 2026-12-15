# 46 — Definitive Vision Traceability

**Date:** 2026-12-13
**Source:** the operator's "Definitive Product Vision, Mission, Scope and Ultimate Goal" (Parts I–XVII,
sections 1–23).
**Purpose:** map every substantive requirement in that document to (a) code that exists,
(b) planned items, or (c) a new backlog item. This is an audit, not a claim that the vision is
implemented.
**Companions:** `40_PRIORISED_BACKLOG.md`, `41_DEPENDENCY_GRAPH.md`, `43_ACCEPTANCE_TEST_PLAN.md`.

---

## 1. Method

1. Each Part was read as a list of testable requirements.
2. Existing capability was checked in source and in `02_FEATURE_STATUS_MATRIX.csv`; a name in a
   class or route is **not** evidence unless the behaviour was inspected.
3. A requirement is **met** only when code and a test exist; **partial** when a model or step
   exists without the full behaviour; **missing** otherwise.
4. New items are `VIS-01…VIS-11` in `40_PRIORISED_BACKLOG.md` §4B.
5. Where the vision appears to conflict with an integrity rule, the stricter rule wins and the
   conflict is recorded in §5.

---

## 2. Part-by-Part trace

**Summary:** 11 new items — `VIS-11` is the P0 release proof; `VIS-01/03/04/05/06/07/08/09` are
P1; `VIS-02/10` are P2. Nothing in §2 is marked met on the strength of a class or route name;
most rows are partial or missing and name the item that would close them.

| Vision | Requirement | Current state (evidence) | Gap | Items |
|---|---|---|---|---|
| §1–2 | Autonomous discovery, investigation, production, portfolio | 47-step DAG has topic discovery, statutory, case, comparative, synthesis, drafting, review, journal, export steps (`planning/03_WORKFLOW_TRACE.md:32-78`) | Runs only after a project exists; no continuous discovery; no portfolio loop | VIS-01, VIS-02, VIS-10 |
| §3–4 | Law-first, interdisciplinary, eight priority domains | `SourceKind`/`SourceType` and domain enums; topic scores include interdisciplinary links (`db/models_plan.py:44-48`) | No explicit domain-coverage check or rejection of non-legal topics | VIS-03 |
| §5 | India-first with comparative use | jurisdiction fields on authorities and topics; S19/S20 comparative steps (`03:54-56`) | Comparative depth grading exists (`S21`), no rule that comparison must serve a stated purpose | VIS-07 |
| §6.1 | Full judicial record: identity, bench, facts, issues, ratio, obiter, pinpoints, treatment | `Case` model carries all these fields (`db/models_legal.py:144-215`); S16/S17. Judgment providers are Supreme Court, High Court and CourtListener only; regulator directions (RBI/SEBI/IBBI/MCA/MeitY) and legislation have separate adapters (`providers/legal/`) | No tribunal-judgment provider (NCLT/NCLAT/DRT/SAT); a tribunal decision enters only as a stored or user-supplied row | VIS-06 |
| §6.2 | Typed citator: follow/distinguish/overrule/refer, hierarchy, paragraph context | `JudicialTreatment` enum (`domain/enums.py:214-224`); S18 treatment matrix; `followed_by`/`distinguished_by`/`overruled_by` columns; court→weight mapping and treatment cues are pointers for human reading ([cases.py:116-131,237-285](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L116-L131)) | Treatment is recorded from accessible text, not harvested as a forward citator across a corpus; no bench-hierarchy guard test | VIS-06 |
| §6.3 | Statutes with enactment, commencement, amendment, repeal and date-correct research | `LegalAuthority` has `commencement_date`, `effective_from`, `repealed_on`, `last_amended_on`, `version_note` (`models_legal.py:48-56`); `StatutoryProvision` has `is_current`, `amendment_note`, `repealed`, `replaced_by` (`models_legal.py:118-122`) | One row per provision; no version history, no effective-date range, no query that returns the law of a past date | VIS-04 |
| §6.4 | Commentaries, digests, treatises with author, edition, page and edition-aware use | `SourceKind.SECONDARY_COMMENTARY`, `AuthorityWeight.COMMENTARY_ONLY` (`enums.py:95,210`); commentary cannot masquerade as primary (`models_legal.py:3-5`) and non-primary/commentary weights are treated as non-binding by the legal agent ([legal.py:18,132](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/llm/agents/legal.py#L18)) | No acquisition path, edition fields, or digest register; S13 targets official sources only | VIS-05 |
| §6.5 | Scholarly literature and argument development | Provider layer + S07/S08/S09; acquisition design in file 45 | Coverage now planned; no literature-matrix generation from the library | SA-15, SA-18 |
| §6.6 | Litigation materials, with filing vs holding separation | Not modelled beyond case analysis | Missing; low priority and often unavailable | VIS-06 (context only) |
| §6.7 | Legislative/institutional research (Law Commission, committees, debates) | S13 includes official legal sources; no dedicated institutional source class | Partial discovery only | VIS-02 |
| §6.8 | Credible journalism/firm commentary as context, not authority | `AuthorityWeight.VOLUNTARY_GUIDANCE`/`COMMENTARY_ONLY` | No ingestion or weight discipline test | VIS-05 |
| §7 | Unified free + paid scholarly crawler, no bypass | File 45 and matrix; SA-01…SA-20 | No implementation yet | SA-* |
| §7.1 | Free and paid sources compliant with each licence | cost classes, provider registry, file 45A matrix | Entitlement store and licence-aware fetching not built | SA-02, SA-13 |
| §7.2 | Discovery and citation expansion | S07 discovery, S11 harvest, S12 network | Library-wide snowballing and OAI/connector expansion not built | SA-09, SA-11 |
| §7.3 | Lawful full-text acquisition | S11b optional fetch; `documents` store; file 45 design | No resolver/access-state/capture implementation | SA-05/06/07 |
| §7.4 | Unified research library | `documents`, `document_chunks`, FTS | Per-project only; no library view across projects | SA-15 |
| §8 | Independent opportunity discovery and monitoring | `TopicCandidate` model records scores, origin, basis, limitations, decision (`models_plan.py:25-64`); S01/S02 | Monitoring is not implemented; candidates come from the pipeline, not from court/legislature feeds | VIS-02 |
| §8.1–8.3 | Gap from real literature, transparent ranking, automatic selection, duplicate prevention, revisit | `TopicCandidate.composite`, `rank`, `basis`, `limitations`, `status`, `decision_note`; same-title rewrite and `existing_question` are scoped to one project ([topics.py:403-425](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/planning/topics.py#L403-L425)); `overlap_risk` is source-density, not project duplication ([topics.py:206](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/planning/topics.py#L206)) | No duplicate/overlap check *across* projects; no revisit trigger; no test that gap is evidence-based | VIS-03 |
| §9 | Legal reasoning checklist and authority hierarchy | Agents `case_law_analyst`, `comparative_research`, `critical_review`; `AuthorityWeight` enum; S18/S19/S27 | No single enforced reasoning checklist; no test that every substantive question passes all 15 checks | VIS-06, VIS-07; contract §3.11 |
| §9.2 | Adversarial search for contrary authority | `S27-argument-map` and `critical_review` agent | No mandatory contrary-authority report; a draft can proceed without one | VIS-07 |
| §10 | Methodology selection and empirical limits | `MethodologyKind`; S22; `HUMAN_SUBJECTS` gate | No fabricated-data refusal test specific to empirical claims | Existing INT gates; VIS-09 |
| §11 | Originality from examined literature, not similarity alone | S04/S05; `originality/engine.py`; A02 human gate | No prior-art search log requirement in the originality report | VIS-03; contract §3.12 |
| §12.1 | Master research paper with full structure | S28/S29/S37; manuscript assembly/export | Empty-section guard exists in completeness checks; structure adapts only partly | VIS-08 |
| §12.2 | Journal-adapted article with outlet requirements | S33–S36 select a venue; `prepare_submission_package` anonymises the master and measures it against a versioned requirement snapshot — word/abstract/keyword limits, citation style, AI policy, formatting, fees, deadline — with PASS/WARNING/BLOCKING/UNKNOWN ([requirements.py:101-205](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/requirements.py#L101-L205); [shortlist.py:534-541,554-609](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/shortlist.py#L534-L609)) | No separate journal-adapted article: the master is measured, not converted, and a citation-style mismatch stays a WARNING for the author; requirements exist only when captured as a snapshot, otherwise fields are `UNKNOWN` and are not extracted from the outlet's guideline page | VIS-08 |
| §12.3 | Supporting research package (protocol, matrices, ledger, gap, argument map, reports) | S06, S12, S14, S18, S25, S27, S32, S38 and the submission package's 15 local files ([shortlist.py:554-609](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/shortlist.py#L554-L609)) cover many artefacts | The vision's 16-part package is not declared as one set; no assertion that every required item exists before `READY` (per-artefact state in §3.1) | VIS-08 |
| §12.4 | DOCX/PDF/Markdown with native footnotes | `manuscript/docx_export.py`, `pdf_export.py`; MSC-02/05 | Footnotes and Unicode PDF are P1 gaps already recorded | MSC-02, MSC-05 |
| §13 | Publication intelligence and fit | S33–S35; `journals/legitimacy.py`; per-row fit rationale and `never_claimed` list excluding acceptance rate, impact factor and review time ([recommendation.py:296-305](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/recommendation.py#L296-L305)); integrity warnings cannot be overridden | No ambitious/realistic/specialist tiers; no automated test asserting the acceptance-probability refusal | PUB-01; TRUST-01 |
| §13.1 | Journal evaluation: scope, quality, indexing, timelines, requirements | legitimacy checks, DOAJ/OpenAlex/Crossref; S34 optional verification; structured requirement snapshots with immutable versions ([requirements.py:45-83](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/requirements.py#L45-L83)) | Indexing is `NOT_CHECKED` without a probe; requirement capture is manual/API — no automatic extraction from guideline pages, and uncaptured fields stay `UNKNOWN` | PUB-01 |
| §13.2 | Publication targeting by ambition and realism | S33/S35 shortlist; A05 human choice; `fit_rationale` recorded per row ([recommendation.py:239](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/recommendation.py#L239)) | No ambition/realism/specialist tiers, and the rationale is not checked against the outlet's current scope statement | PUB-01, VIS-08 |
| §13.3 | Publication ethics: authorship, disclosure, no ghost/paid placement | A06/A07/A08 are human gates; the `HUMAN_SUBJECTS` gate and S30 privacy check exist; venue publication-ethics policy presence is detected ([legitimacy.py:941-971](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/legitimacy.py#L941-L971)); venue `ai_policy` is surfaced as WARNING/UNKNOWN when a requirement snapshot is captured ([requirements.py:172-179](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/requirements.py#L172-L179)) | There is no ethics review stage or report: the AI policy is advisory, no blocking outlet-specific disclosure or authorship checklist exists, and there is no ghost/paid-placement check | VIS-09; contract §3.13 |
| §14 | Nine independent review stages | S29 citation, S31 peer review, S32 revisions, S18 legal, S22 methodology, S25 evidence | Not all nine are distinct; no matrix proving each stage ran (per-review state in §3.2; schema §3.14) | VIS-09; contract §3.14 |
| §15 | Four readiness statuses, mandatory conditions, human approval | A04 gate; `VerificationStatus`; run report | No `NOT_READY/MAJOR/MINOR/SUBMISSION_READY` state machine; score cannot override is not tested | VIS-09 |
| §16 | Portfolio, derivatives, funding, reputation, CV | Value engine plan (file 13); PR-060…PR-073 | Planned, not implemented | VM-* |
| §16.1 | Financial value assessment with unknowns preserved | VM-09 plan; `unknown`/`confirmed` states in file 13 | Not built; no machine-confirmed amount is allowed | VM-09 |
| §16.2 | Multiple lawful outputs from one research project | VM-04/05/10 plan | Not built | VM-04/05/10 |
| §16.3 | Reputation, recognition and CV | VM-11/12 plan | Not built; no unverified award or index claim | VM-11/12 |
| §17 | One-button start; routine autonomy; human at consequential points | `POST /projects/{ident}/pipeline/run` requires an existing project ([pipeline.py:177-190](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/routes/pipeline.py#L177-L190)); topic flow needs a scope | No single action that creates a project and starts from discovery; no "no mandatory inputs" test | VIS-01 |
| §18 | Command-centre dashboard | 17 tabs; Overview shows stage, counts, gates, actual run cost and pending approvals ([OverviewTab.tsx:226,265](file:///C:/Users/mohit/Desktop/agent_r/frontend/src/tabs/OverviewTab.tsx#L226)); per-area views | No single institutional view with the vision's seven sections and no explicit estimate state (per-section state in §3.3) | VIS-10 |
| §19 | Local-first, CPU-only, bounded resources, durable execution | Offline mode is enforced at the HTTP choke point, not left to adapters ([http.py:220-223,484-487](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/providers/http.py#L220-L223)); provider pacing and caching; durable queue designed in file 21 | Queue and crash recovery are P0 planned, not built; no RAM or disk ceiling is recorded | RUN-*, SEC-* |
| §19.1 | Resource optimisation | per-host pacing, 400-request ceiling, file cache; file 44 budgets | Queue-level budget, disk caps and benchmark proof not built | RUN-06, file 44 |
| §19.2 | Durable autonomous execution | crash recovery exists only as `recover_stale()` parking | Claim/lease/heartbeat/reclaim planned; no process-kill proof | RUN-01/05, TEST-01 |
| §19.3 | Extensibility without integrity loss | plugin spec (file 23), skills spec (file 24) | Manifest, guarded adapter and safe mode not built | PLG-01…PLG-07 |
| §20 | Integrity safeguards | Gates, `NOT_VERIFIED`, no auto-submit, cost approval, citation integrity | Must be re-asserted for every new vision capability; no single test matrix | VIS-09, E2E |
| §21 | Priority order: credible law → coverage → originality → publication → autonomy → recognition → money | Reflects existing P0/P1 ordering | Topic monitoring and citator are under-weighted versus the vision's Priority 1–2 | VIS-02/06 priority |
| §22 | Ultimate end-to-end success test with genuine sources | No recorded live end-to-end run; `43` §7 says so | Contract and release gate now defined in §3.15 and `43` §4.14; the run itself does not exist | VIS-11 |
| §23 | Institution-level end state | Aspirational | Not a single deliverable; measured by §22 evidence | VIS-11 |

---

## 3. New items (VIS-01…VIS-11)

| ID | Priority | Requirement | Exact change | Deps | Acceptance |
| --- | --- | --- | --- | --- | --- |
| VIS-01 | P1 | One-button start | Dashboard/API action that creates a project with default scope and enqueues S01; no topic, domain, methodology, journal or database required; returns `QUEUED` | RUN-01/02, UI-01 | one action reaches the first human gate; no in-request execution; project editable |
| VIS-02 | P2 | Opportunity monitoring | Opt-in scheduled checks of court and legislature/regulator feeds; write `TopicCandidate` into a designated watchlist project with source URL, check date and origin; reuse `SCH-01` and provider dispositions | SCH-01, SRC-04, DATA-01, DATA-10 | a new judgment/amendment yields a candidate with evidence; scheduler off or offline does nothing; no login-gated source |
| VIS-03 | P1 | Topic decision and duplicate control | Selection/rejection rationale, duplicate/overlap check across projects, revisit trigger on material new law; contract in §3.5 | DATA-01, VIS-02 | near-duplicate topic flagged or refused; every decision has actor, reason, evidence |
| VIS-04 | P1 | Point-in-time statutes | Version rows for provisions with effective-from/to, amendment/repeal links; date-aware lookup; historical research refusal when the applicable version is unknown | DATA-01, DATA-10, S14/S15 | two versions coexist; query at date returns the right text or `UNKNOWN`; no silent use of current text for a past dispute; the resolution rules are fixed in file 22 §2.8 |
| VIS-05 | P1 | Commentary/digest register | Commentary source type with author, publisher, edition, year, page; separate weight; edition-aware citation | DATA-01, DATA-10, S13 | commentary can never fill a binding slot; edition printed; page marked `UNVERIFIED` if not checked |
| VIS-06 | P1 | Citator expansion and hierarchy guard | Harvest later citing cases where accessible; classify typed treatment with paragraph context; bench/court hierarchy guard | S18, SA-11, SRC-05, DATA-10 | distinguish ≠ overrule; smaller bench does not displace larger; `UNKNOWN` when unverified |
| VIS-07 | P1 | Adversarial authority report | Mandatory contrary-authority search per substantive question; record queries, coverage and empty results; contract in §3.4 | S09/S16/S18, LLM gate | draft cannot pass evidence review without the report; an empty result states search coverage |
| VIS-08 | P1 | Adapted article and package | Derive a journal-specific article from the master paper; store outlet requirement checklist; assemble the 16 supporting artefacts and assert completeness | MSC-02/03, A05, S36, DATA-10 | master unchanged; adapted version traceable; missing artefact blocks `READY` |
| VIS-09 | P1 | Nine-review matrix and readiness | Nine review reports; `NOT_READY/MAJOR/MINOR/SUBMISSION_READY` state machine; mandatory failures override scores; human approval required | S29/S31/S32, VIS-08, DATA-10 | each review emits a report; readiness cannot advance with a failed mandatory check |
| VIS-10 | P2 | Command-centre dashboard | One view over intelligence, knowledge, operations, production, opportunities, quality, cost; actual/pending/estimate separated | VIS-01, UI-01, SA-20, VM-03 | every number traces to rows; no inferred state; keyboard accessible |
| VIS-11 | P0 (conditional release proof) | Ultimate end-to-end proof | One recorded run of vision §22: START → opportunity → gap → thesis → research → manuscript → article → reviews → venue → package → opportunities → approval inbox, with real sources and no mocks; contract in §3.15 | all P0 + VIS-01/03/07/08/09, VM-08, TEST-01 | §3.15 and `43` §4.14 pass; mocked, fixture or metadata-only evidence is not accepted |

`VIS-11` is release-blocking only once live providers, a model, operator credentials and the
reviewed opportunity-discovery feed (`VM-08`) exist; until then it is recorded as **not tested**,
never as passed.

**`VIS-08` package checklist (vision §12.3, verbatim set):** research protocol; search strategy
and search log; literature matrix; judicial authority matrix; statutory authority register;
case-treatment analysis; claim-to-evidence ledger; research-gap analysis; argument map;
methodology report; citation verification report; originality and overlap report; critical review
reports; final editorial report; journal selection assessment; publication-readiness report.
Several already exist as step payloads; none is asserted as one complete set before `READY`.

### 3.1 Current source for each package artefact

States are evidence-based: **present** means a stored or written artefact exists; **partial** means
something is recorded but not the artefact the vision describes; **missing** means no artefact.

| # | Vision §12.3 artefact | Current source | State |
|---|---|---|---|
| 1 | Research protocol | 15-field versioned protocol in `planning/protocol.py`, approved at `RESEARCH_PROTOCOL`; fields without a recorded basis are reported missing ([protocol.py:1-48](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/planning/protocol.py#L1-L48)) | present |
| 2 | Search strategy and search log | S06 stores the query plan before searching; `SearchQueryLog` rows persist each query ([handlers.py:501-528](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/handlers.py#L505-L529); `models_sources.py:329`) | present |
| 3 | Literature matrix | Screening and synthesis exist (`literature/screening.py`, `synthesis.py`); no matrix artefact | missing |
| 4 | Judicial authority matrix | S18 case-treatment matrix with court, weight, bench and fragments ([handlers.py:1439-970](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/handlers.py#L934-L973); `legal/cases.py:348`) | present |
| 5 | Statutory authority register | S14/S15 rows in `legal_authorities` and `statutory_provisions`, starting `UNKNOWN`/`NOT_VERIFIED` | present |
| 6 | Case-treatment analysis | S18 typed matrix; treatment cues are pointers for human reading, not auto-classification ([cases.py:237-285](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L237-L285)) | partial |
| 7 | Claim-to-evidence ledger | S25 ledger; exported as `evidence_ledger.csv` in the package ([shortlist.py:598](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/shortlist.py#L600)) | present |
| 8 | Research-gap analysis | `ResearchGap` register exists, but rows are entered through the gaps UI, not generated by a step ([tab_gaps.py:284](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/ui/tab_gaps.py#L284)) | partial |
| 9 | Argument map | S27 payload and `critical_review` objections, carried into S32's checklist | present |
| 10 | Methodology report | S22 records the chosen method, corpus counts, alternatives and limits via agent; no standalone report artefact ([handlers.py:1101-1151](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/handlers.py#L1102-L1151)) | partial |
| 11 | Citation verification report | `citation_report.md` written by S36; S29 integrity checks unresolved markers and pinpoints | present |
| 12 | Originality and overlap report | S05/A02 six-dimension local-corpus comparison; no prior-art search log ([originality/engine.py:36-70](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L36-L70)) | partial |
| 13 | Critical review reports | S27 objections, one S31 AI referee and S32's blocking-first checklist; not independent reports | partial |
| 14 | Final editorial report | No distinct final-editorial stage; S32's revision checklist is the closest artefact | missing |
| 15 | Journal selection assessment | S35 shortlist with per-row fit rationale and `NOT_CHECKED` legitimacy; A05 human choice ([recommendation.py:239](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/recommendation.py#L239)) | present |
| 16 | Publication-readiness report | S38 run report lists cost, pending decisions and unverified items; no readiness state machine (VIS-09) | missing |

`VIS-08` must turn this map into a checked set: every row **present** with verification state, every
**partial** row either completed or explicitly declared incomplete, and every **missing** row
produced — before `READY` can be set. The assertion itself does not exist today.

### 3.2 Nine-review coverage (vision §14)

No matrix proves that nine independent reviews ran. The current sources are:

| # | Review | Current source | State |
|---|---|---|---|
| 1 | Legal accuracy | S17 case analysis and S18 treatment matrix; no report checking each proposition against authority | partial |
| 2 | Academic | S26 synthesis plus one S31 `peer_review` referee that cannot accept | partial |
| 3 | Critical | S27 `critical_review` objections, folded into S32's blocking-first checklist | partial |
| 4 | Methodology | S22 records the chosen method, alternatives and limits | partial |
| 5 | Evidence | S24 evidence audit, S25 ledger and the directed evidence-review phase; unverified counts in S38 | partial |
| 6 | Citation | S29 citation integrity plus `citation_report.md` in the package | present |
| 7 | Ethics | none yet — only the `HUMAN_SUBJECTS` gate, S30 privacy check and journal policy detection; the required review is specified in §3.13 | missing |
| 8 | Journal editor | S35 shortlist, requirement compliance and the unchecked checklist; no editorial read of the draft against house style | partial |
| 9 | Final editorial | S32 revisions and S37 exports; no final editorial report, and §3.14 makes its sign-off human-only | missing |

`VIS-09` must emit one report per review above (or an explicit `NOT_RUN` with reason) using the
schema in §3.14, and the readiness state machine must refuse `SUBMISSION_READY` when any mandatory
review is failed or missing.

### 3.3 Command-centre sections (vision §18, VIS-10)

| Section | Existing view / read model | State |
|---|---|---|
| Intelligence | TopicsTab (scored candidates with basis and limitations), GapsTab (recorded gaps), Overview stage | partial — separate views, no single intelligence section |
| Knowledge | Literature, Legal authorities, Case law and Comparative tabs over project rows ([tabs/index.ts:24-40](file:///C:/Users/mohit/Desktop/agent_r/frontend/src/tabs/index.ts#L24-L40)) | partial — per-project only; no cross-project library view |
| Operations | Overview pipeline runner; AgentsTab per-call log and model status | partial — no queue, audit or deadline view (file 20 §6) |
| Production | Manuscript, Peer review and Publication tabs | partial — no readiness state machine (VIS-09) |
| Opportunities | CFP service and API `/projects/{ident}/cfp` ([cfp.py:65](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/routes/cfp.py#L65)); surfaced only inside Publication | partial — no opportunity register view |
| Quality | EvidenceLedgerTab verification state; Overview gate inventory; PeerReviewTab machine-derived reports | partial — no nine-review matrix |
| Cost | Overview actual run cost ([OverviewTab.tsx:226](file:///C:/Users/mohit/Desktop/agent_r/frontend/src/tabs/OverviewTab.tsx#L226)); AgentsTab per-call cost | partial — no estimate state; actual, pending and estimate are not separated |

`VIS-10` must compose exactly these seven sections in one view, trace every displayed number to
rows, keep actual/pending/estimate visually distinct, and never infer state from thread existence
or from a name.

### 3.4 Contrary-authority report contract (VIS-07)

One report per substantive question, stored as a synthesis artefact, machine-generated and never
marked human-verified. It must contain:

1. the question code and the proposition under examination;
2. every query actually executed — string, provider, date, and result count, including queries that
   returned nothing;
3. authorities found, with court, weight, treatment and pinpoint locator;
4. direct contrary holdings with locators, or an explicit "none found";
5. a coverage statement — jurisdictions, courts, date range, providers reachable and providers not
   reachable (for example, an unlicensed database);
6. limitations — paywalled, offline or unavailable sources that were not searched;
7. the acting model/backend and the inputs it saw, recorded in the existing `llm_calls` row.

The evidence-review gate refuses to pass when the report is absent, when it records zero queries,
or when it claims "no contrary authority" without a coverage statement. An empty result is a valid
report only if the searches and coverage are recorded.

### 3.5 Topic decision and overlap contract (VIS-03)

**Decision.** `APPROVED` and `REJECTED` remain human-only. A decision requires `decided_by`,
`decided_at` and a non-empty `decision_note` giving the reason; the existing fields already hold
them, and the decision is written to the append-only audit log as `topic.decided`.

**Cross-project overlap.** At decision time the candidate's `working_title` and `draft_questions`
are compared with every other non-archived project's title, research questions and thesis or
approved topic, using the existing local similarity functions ([engine.py:79-135](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L79-L135)).
The audit event `topic.overlap_checked` records the compared project codes, the method, the highest
score and the threshold used. Defaults, recorded per decision so they can be calibrated: flag at
`0.80`, require an explicit human override at `0.90`. A flagged candidate may still be approved,
but only with an override note naming the overlapping project and why the topic is distinct. The
check never blocks by itself; the absence of a human note does.

**Revisit.** Material new law means a newly discovered authority, an amendment or repeal, or a
changed treatment that bears on a rejected candidate's subject. Monitoring (`VIS-02`) may open a
*new* candidate with `origin` = `revisit` and `basis` naming the original candidate code plus the
triggering source URL and date. The rejected row keeps its status and decision; nothing is edited
retroactively. The new candidate is decided by a human like any other.

**No deletions.** A rejected or superseded candidate is never deleted; its decision remains
inspectable.

### 3.6 Citator write and hierarchy-guard contract (VIS-06)

**Row.** A citator edge is one `case_treatments` row (v9, file 22 §2.8): citing case, cited case,
`treatment_type` from `JudicialTreatment` ([enums.py:214-224](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/domain/enums.py#L214-L224)),
`paragraph_locator`, the exact `quote`, the citing court and bench strength **copied at write time**
from the citing `Case` ([models_legal.py:165-167](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_legal.py#L165-L167))
so a later edit cannot silently upgrade an old edge, the judgment text's `source_url`/`source_code`,
and `verification_status`. The unique key is
`(citing_case_id, cited_case_id, treatment_type, paragraph_locator)`.

**No locator, no assertion.** `treatment_signals()` returns a sentence and the cue word but no
paragraph number ([cases.py:237-285](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L237-L285));
it is a pointer for a human reader, not a classified edge. A signal is stored with an empty
`paragraph_locator` as `NOT_VERIFIED` and must not set `Case.judicial_treatment` or any binding
claim. An edge becomes `PARTIALLY_VERIFIED` only when the locator comes from the judgment's own
numbering ([cases.py:215-235](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L215-L235))
and the quote is exact; `VERIFIED` stays human-only, as for every verification status
([enums.py:160-161](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/domain/enums.py#L160-L161)).

**Distinguish is not overrule.** Each cue proposes only its own type; a sentence containing
"distinguished" never becomes `OVERRULED`, and `PER_INCURIAM` requires its own cue
([cases.py:50-59](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L50-L59)).
Contradictory types on the same pair are kept as separate rows and shown together; collapsing them
to one case-level treatment requires the human `DISPUTED_INTERPRETATION_SETTLED` gate.
`REFERRED_TO_LARGER_BENCH` records a pending reference, never a displacement.

**Hierarchy guard.** Before an edge is treated as displacing authority, the citing court and bench
are compared with the cited case. Rank comes from `COURT_RULES`
([cases.py:34-46](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L34-L46))
and weight from `hierarchy()` ([cases.py:116-131](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L116-L131)),
where tribunal and district courts map to `UNKNOWN`. A lower court, or a tribunal, cannot displace
a Supreme Court decision; where ranks are equal and both bench strengths are known, a smaller
bench cannot displace a larger one. Such a row is kept as a record of what was said but flagged
`NOT_BINDING_OVER_HIGHER_COURT` or `SMALLER_BENCH_NOT_BINDING`, and is never rendered as a live
"overruled" conclusion. If rank or bench is unknown, the guard's answer is `UNKNOWN` and the UI
states that displacement is not established. The agent-side weight guard already refuses
non-binding weights as authority
([legal.py:18](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/llm/agents/legal.py#L18),
[legal.py:132](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/llm/agents/legal.py#L132));
the citator reuses it instead of re-deriving weight.

**No negative inference.** A case with no citator edge is reported as "no later treatment found in
the retrieved texts", naming the providers searched and the date range. Absence is never converted
to `GOOD_LAW`.

### 3.7 Readiness state machine contract (VIS-09)

**States and who sets them.** There are four states only: `NOT_READY`, `MAJOR_REVISIONS`,
`MINOR_REVISIONS` and `SUBMISSION_READY`, recorded on the manuscript version (v9 columns, file 22
§2.8). The machine may compute the first three as a *proposal* with reasons; `SUBMISSION_READY`
requires the human `FINAL_MANUSCRIPT` gate plus a named `readiness_approved_by`/`at`. A human may
downgrade at any time; the machine may never upgrade past a failing check. The existing
`publication_readiness` float ([models_core.py:92](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_core.py#L92))
is advisory, is displayed separately, and cannot override any mandatory result.

**Mandatory checks.** Each is evaluated once per manuscript version as `PASS`, `FAIL`, `UNKNOWN`
or `NOT_RUN`, with the evidence that produced it:

1. all nine review reports are present (§3.2); `NOT_RUN` is recorded and is not a pass;
2. citation integrity resolves with no unresolved issue;
3. every artefact in the 16-part package is `present`, with no `partial` or `missing` row (§3.1,
   VIS-08);
4. journal requirements were captured against a versioned snapshot, no `BLOCKING` compliance entry
   remains, and every `UNKNOWN` requirement is listed as a blocker until resolved or individually
   acknowledged in the approval note ([requirements.py:101-205](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/requirements.py#L101-L205));
5. a contrary-authority report exists for every substantive question (§3.4);
6. every human gate on the path is actually approved, not merely available.

**Precedence.** Any mandatory check that is not `PASS` refuses `SUBMISSION_READY`.
`MAJOR_REVISIONS` is the ceiling while any mandatory check is failed or not run;
`MINOR_REVISIONS` is allowed only when all mandatory checks pass and the remaining findings are
advisory. A missing report is not an empty report.

**Blockers.** `readiness_blockers_json` lists every non-`PASS` check with its evidence link and one
sentence saying what would clear it. The report is regenerated for each new manuscript version;
older versions keep the state they were given (nothing is overwritten or deleted).

**No score override, no inference.** The score, a green tab, a present gate row or the existence
of a thread never change a state. `SUBMISSION_READY` is displayed only with the approving human's
name and timestamp, and the export ledger records the readiness state at export.

### 3.8 Commentary citation contract (VIS-05)

**What a commentary row is.** A commentary, digest or treatise is a `legal_authorities` row with
`SourceType.COMMENTARY` ([enums.py:114](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/domain/enums.py#L114))
and evidence class `SECONDARY_COMMENTARY`
([enums.py:95](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/domain/enums.py#L95)).
It carries `AuthorityWeight.COMMENTARY_ONLY`
([enums.py:210](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/domain/enums.py#L210))
and the v9 `commentary_author/publisher/edition/year/pages` columns (file 22 §2.8). It is never
entered as `PRIMARY_LEGAL_AUTHORITY` and never acquires a binding weight.

**Citation form.** Every use states author or editor, title, edition or year, and page or section,
plus the locator of the passage relied on. If the edition or page was not checked against a copy
held in the app, it is printed with `NOT_VERIFIED` state and `verification_basis` naming what was
checked; it is not omitted and it is not silently promoted because a publisher calls the edition
current. A citation to a digest of a case is not a citation to the case: the judgment must be
cited from its own source and verified separately.

**Gate.** A proposition whose expected source kind is `PRIMARY_LEGAL_AUTHORITY` cannot be verified
on commentary: the ledger blocks with "a legal proposition needs a primary legal authority, not
commentary or scholarship"
([ledger.py:337-340](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/evidence/ledger.py#L337-L340)).
Commentary may support an interpretive or descriptive claim, and its `COMMENTARY_ONLY` weight is
shown wherever it appears, including the bibliography and the journal citation report.

**Editions.** A new edition is a new row; the earlier edition row is retained so that each
manuscript version still resolves against the edition it cited. A revision in a later edition is
recorded as a note on the new row, never as an edit that rewrites history.

### 3.9 One-button start contract (VIS-01)

**Input.** One seed field — a research area, question or thesis idea — and a button. No topic,
jurisdiction, method, journal, database or model choice is mandatory. Title, jurisdiction and
language are optional advanced inputs stored as project overrides.

**Seed handling.** The seed is stored as the project title (or a `seed` override) and is never
discarded; S02's deterministic generator reads the project title, keywords and recorded gaps to
propose candidates (`planning/topics.py:340`), and the model only enriches that list
([director.py:227-257](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/llm/agents/director.py#L227-L257)).
If no candidate clears the floor, the run reports that honestly at S02 and does not invent one.

**What the action creates.** A project through the same creation path the UI already uses, so
budget, settings defaults and the audit trail are identical, then exactly one enqueued run. It does
not execute the pipeline inside the request: today
`POST /projects/{ident}/pipeline/run` runs steps synchronously
([pipeline.py:177-190](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/api/routes/pipeline.py#L177-L190)),
whereas the start action writes one `run_queue` row (v5, file 21 §2) and returns `QUEUED` with the
run id. A worker claims it and runs one bounded step per tick under the existing lease and
heartbeat.

**Defaults recorded on the run.** Free providers only, paid APIs disabled, external manuscript
upload off, and no contact, submission or payment step. The run inherits the configured offline
switch and never changes it silently. The first human gate on the path is `FINAL_THESIS` at A01,
after S01-scope, S02-topic-scores and S03-problem
([workflow.py:51-70](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/workflow.py#L51-L70));
the run parks there, and the approval is a separate human act. The thesis stays a draft, and every
draft says so, until that gate is approved.

**Idempotency.** While a run for the project is queued, claimed or running, the button attaches to
it and shows its state; a second click never creates a concurrent second run. Cancelling is an
explicit, recorded action.

**Failure visibility.** A failed or blocked step is shown with its run event and the button offers
resume; there is no silent retry loop. With no network the run uses only local providers and model,
and reports honestly what it could not do; a step that cannot run is failed or blocked, never
faked.

**What it never does.** It does not approve any gate, declare a topic final, contact a journal,
submit, or spend. Those remain the explicit actions they are today.

### 3.10 Package completeness assertion (VIS-08)

**One row per artefact.** The export manifest carries all 16 artefacts of §3.1 by name, each in
exactly one state — `present`, `partial` or `missing` — with its file and SHA-256 when present, or
the reason it does not exist. A `present` artefact must actually appear in this manuscript
version's export and be non-empty; a template or a "not generated" stub is `missing`, never
`present`.

**Draft versus ready.** `partial` is permitted in a draft and is listed in the export's
completeness block. `SUBMISSION_READY` requires every row to be `present` (§3.7 check 3): a
`partial` blocks readiness exactly like `missing`, because a readiness claim asserts the whole
package, not a convenient subset. The adapted journal article counts as `present` only when it was
generated from the approved master and records the master version it derives from.

**Travels with the package.** The completeness block is stored in the export ledger
(`artefact_kind`, `completeness_json`, v9, file 22 §2.8) and inside the package, so any reader can
see which artefacts they are not holding. The block is recomputed per export; an earlier export's
record is retained.

**No claimed artefact.** A manifest row is never satisfied by a report name, a tab, or an earlier
project's file. If the artefact exists only as a UI view (§3.1 `partial` rows), it stays `partial`
until it is written to a file in this version.

### 3.11 Legal-accuracy review: fifteen checks per question (vision §9, VIS-09)

The legal-accuracy review is not prose. For every substantive `ResearchQuestion`
([models_core.py:141-166](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_core.py#L141-L166))
it records the fifteen steps of vision §9 as one `PASS`, `FAIL`, `NA` (with a reason) or `UNKNOWN`
each, every one carrying the rows it was judged from:

| # | Check | Evidence pointer |
|---|---|---|
| 1 | jurisdiction established | `question.jurisdiction` and the jurisdiction of every authority cited |
| 2 | governing law and applicable dates | effective/commencement dates on provisions and authorities; a historical question must use the VIS-04 date lookup (file 22 §2.8) |
| 3 | statutory provisions found | provision rows with locator and verification status |
| 4 | binding judicial authorities located | cases weighted by `hierarchy()` ([cases.py:116-131](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/legal/cases.py#L116-L131)); an unverified locator is `FAIL` |
| 5 | persuasive authorities identified | `PERSUASIVE_*` weights kept separate and not counted as binding |
| 6 | judicial reasoning analysed | ratio/obiter drawn from captured text; a `NOT_ANALYSED` ratio cannot pass |
| 7 | subsequent treatment investigated | citator edges (§3.6) or the "no treatment found" statement with providers and dates |
| 8 | commentary and scholarship consulted | commentary rows with edition and page (§3.8) plus screened literature |
| 9 | competing interpretations identified | recorded disputes ([engine.py:363-383](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L363-L383)) or an explicit "none recorded" |
| 10 | doctrinal and factual distinctions examined | `DISTINGUISHED` edges with locators, or the reason none apply |
| 11 | legislative/regulatory developments checked | amendment/repeal rows or a date-checked statement |
| 12 | arguments for and against constructed | the S27 argument map ([handlers.py:1259-1290](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/handlers.py#L1259-L1290)) and the contrary-authority report (§3.4) |
| 13 | strongest counterarguments assessed | each contrary holding has a recorded response, not merely a list |
| 14 | missing evidence surfaced | ledger blockers ([ledger.py:330-341](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/evidence/ledger.py#L330-L341)) and unverified items listed, not averaged away |
| 15 | defensible conclusion stated | `answer_summary` with `answer_state`; cannot pass while any of checks 1–8 is `FAIL` or `UNKNOWN` |

The report is machine-generated, never human-verified, names its model and inputs in `llm_calls`,
and is recomputed when an answer changes. `NA` needs a one-line reason and applies only where the
check genuinely cannot apply. The readiness "legal accuracy" review (§3.7 check 1) fails when a
substantive question has no checklist, any check is `FAIL`, or any of checks 1–8 is `UNKNOWN`.
A human may record disagreement with a check; that note is stored as the human's, and the machine
report is not relabelled as verified.

### 3.12 Originality prior-art record (vision §11, A02)

S05 already compares the project with stored papers across six dimensions and records
`providers_searched`, `search_count`, `records_compared`, `records_screened`, `search_limitations`
and `method_notes` ([engine.py:181-269](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L181-L269));
under 12 records, or with no research question, the finding is `INSUFFICIENT_EVIDENCE`
([engine.py:44](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L44),
[engine.py:222](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L222)).
The conclusion sits behind A02
([workflow.py:83-85](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/workflow.py#L83-L85)).

The record must name the `SearchQueryLog` rows it relied on, not only count them: for each query the
string, provider, date and result count, including queries that returned nothing, so the search can
be replayed. It must state the coverage boundary — providers, date window, languages, full text
versus abstract only — and list what could not be searched. `search_limitations` already states part
of this ([engine.py:289-311](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L289-L311));
the query identifiers are the missing link.

A02 refuses to record a conclusion when the prior-art record is absent or names zero queries. The
conclusion remains the human's; the platform may return `INSUFFICIENT_EVIDENCE` at any time and
never issues an originality certificate
([engine.py:3-10](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/originality/engine.py#L3-L10)).
A "differentiated" finding from metadata overlap is reported as a search boundary, not as novelty,
and the existing `method_notes` wording is kept.

### 3.13 Ethics review contract (vision §13.3, §14, VIS-09)

The ethics review is the seventh of the nine reviews. It is one report per manuscript version,
venue-specific where the check depends on a venue, and it never marks itself complete by name.
Each check is `PASS`, `FAIL`, `NA` (with reason) or `UNKNOWN`, with its evidence:

| Check | What is examined |
|---|---|
| human subjects | an empirical method must show the `HUMAN_SUBJECTS` gate approved ([handlers.py:1115,1148](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/handlers.py#L1115-L1148)); a non-empirical method is `NA`, an empirical method without approval is `FAIL` |
| personal data | the S30 privacy result ([handlers.py:1373-1409](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/handlers.py#L1373-L1409)); unresolved personal-data findings are `FAIL` |
| AI-use disclosure | venue `ai_policy` from the requirement snapshot ([requirements.py:172-179](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/requirements.py#L172-L179)) and the disclosure text the manuscript actually carries; policy unknown or disclosure absent is `UNKNOWN`/`FAIL`, never assumed |
| venue ethics policy | the `PUBLICATION_ETHICS_POLICY_ABSENT` flag ([legitimacy.py:938-970](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/journals/legitimacy.py#L938-L970)) means the stored record does not establish a policy: reported `UNKNOWN` with the source that must be recorded, not as a pass |
| authorship and contributorship | the author-supplied list and contribution statement; the platform never invents a degree, affiliation, funding source or award, and never adds an author |
| conflict of interest and funding | a recorded statement, including an explicit "none"; absence is `FAIL`, not silence |
| no ghost or paid placement | an explicit author statement that no third party was paid for placement; the payment ledger and A08 gate are cited in support, and the absence of the statement is `FAIL` |
| similarity screening | only the venue requirement, if any, is checked (present/absent); the platform does not generate a similarity score and does not claim one |
| ethics approval reference | an empirical project must record its approval reference; otherwise `NA` with reason |

Any `FAIL` or `UNKNOWN` refuses `SUBMISSION_READY` (§3.7 check 1). `SUBMISSION_READY` additionally
requires a named human sign-off on this report; the machine report keeps its own provenance and is
never relabelled as human-verified. A venue switch regenerates the venue-dependent checks against
the new requirement snapshot.

### 3.14 Nine-review report schema and matrix (vision §14, VIS-09)

Every manuscript version has one review matrix with exactly nine rows — legal accuracy, academic,
critical, methodology, evidence, citation, ethics, journal editor, final editorial. Each row records
the reviewer kind (`agent` with model, or `human` with name), state (`RUN`/`NOT_RUN`), verdict
(`PASS`/`CONDITIONAL`/`FAIL`), the report's path and SHA-256, and its start and finish times.

A report is accepted only when it names: the manuscript version and the sections it read; the checks
it performed (for legal accuracy the fifteen-check table in §3.11, for ethics the table in §3.13);
each finding with an id, severity, location and quote or locator, and the action required; and its
own limitations. `NOT_RUN` carries a reason and is never counted as `PASS`. `CONDITIONAL` counts as
not passed until a later report clears every stated condition.

The final editorial review is human-only: a machine may prepare its checklist — formatting,
numbering, cross-references, reference list against the required style, abstract and keyword limits,
anonymisation — but the sign-off is the human's, with name and timestamp, and the checklist is
attached as evidence rather than treated as the decision. A machine report is never marked
human-verified, and a human review is never replaced by the machine's opinion.

The matrix is the artefact readiness check 1 reads (§3.7): a missing row, a `FAIL`, a `CONDITIONAL`
that was never cleared, or a `NOT_RUN` without a reason refuses `SUBMISSION_READY`. Matrices for
earlier versions are retained unchanged.

### 3.15 Ultimate end-to-end proof (vision §22, VIS-11)

`VIS-11` is one recorded run of the process in vision §22, from START to the approval
presentation. It is not a unit test, a fixture journey, a demo of separate agents, or a
performance benchmark. It passes only when every mandatory stage below produced real evidence in
the same run; any missing stage means the run did not pass, whatever the final UI shows.

**Starting conditions.** One project created through `VIS-01` from a seed alone; a fresh data
directory (`LRP_DATA_DIR`, `LRP_DATABASE_PATH`) so no prior fixture rows can be mistaken for
evidence; free providers only unless a paid call carries a consumed, scoped approval (default
₹0); an authorised local or configured model backend for the analysis stages; no fixture,
stub, recorded-response or monkeypatched connector in the evidence path.

| Vision §22 step | Stage | Required evidence | Pass condition |
| --- | --- | --- | --- |
| 1–3 | Start, opportunity, gap, jurisdiction, design | one-button action invoked through the app UI or desktop shell with the seed retained (not a hand-crafted API call); `run_queue`/`run_events` rows; candidate topics from the deterministic generator with rubric inputs and basis (origin URLs only where a monitored feed supplied them); gap statement with its queries; chosen jurisdictions and design; human `FINAL_THESIS` decision | the action returns `QUEUED` and executes outside the request; a zero-candidate result stops the run at S02 rather than inventing a topic; the human decision is recorded with actor and time; nothing self-approves |
| 4–5 | Knowledge search and retrieval | query log rows incl. empty results; source rows with canonical URL, retrieval time, access basis and content hash; at least one judgment or statute retrieved and processed as text, and at least one real scholarly record, each linked into the claim-evidence chain | metadata-only discovery alone fails; every retrieved item names its route and access state; no abstract or preview is treated as full text |
| 6–7 | Authorities, treatment, contradictions | authority matrices; treatment edges with court/bench guard and locator or `NOT_VERIFIED`; contrary-authority report (§3.4) with coverage and any empty result | a distinguish cue is not stored as overrule; a contrary finding or unresolved dispute is visible, not averaged away |
| 8–10 | Thesis, originality, methodology, research | `FINAL_THESIS` and originality decisions; originality report naming its query rows incl. empties (§3.12); methodology report; claim ledger states | no conclusion rests on zero queries, a missing gap statement or an unapproved thesis; unsupported claims stay flagged |
| 11–12 | Paper and adapted article | master manuscript version; derived journal article traceable to it; venue requirement snapshot with date | the master is unchanged by adaptation; unknown requirements stay `UNKNOWN` |
| 13–14 | Reviews, revision, readiness | nine-review matrix (§3.14); legal-accuracy report (§3.11); ethics report (§3.13); at least one located finding resolved in a later manuscript version; readiness state with its blockers | a report without a locator is not evidence; a `FAIL` is either corrected in a later version or stated in the readiness result; `SUBMISSION_READY` only with the human sign-off |
| 15–16 | Venue, package | real publication destination; captured current requirements/policies; 16-artefact manifest with state, file and SHA-256; completeness block in the export ledger | a `partial`/`missing` artefact blocks `SUBMISSION_READY`; no indexing claim beyond a checked source; no submission, contact or payment |
| 17–18 | Opportunities and approval | the reviewed discovery feed (`VM-08`) enabled with its queries and coverage recorded; real public opportunity record(s) with source URL, check date, class, amount state (or `null`) and verification state; classes with no genuine result recorded as none found with coverage; decision-inbox entries (or an exported status report when the inbox UI is not yet built) listing every unresolved human decision; final status report | identification is demonstrated, not merely a page the user pasted; no amount, deadline or eligibility is invented; an empty class is stated with its search coverage, never filled; no application is filed; the run ends with the decision inbox, not with an outbound act |

**Evidence bundle.** Under `.run/acceptance/<YYYY-MM-DD>/vision11/`:

- `environment.json` — OS build, Python, SQLite, Node, model id/backend, provider set, budget mode.
- `journey.json` — each stage mapped to queue ids, run events, handler outcome and timestamps.
- `provider_calls.jsonl` — adapter id, URL, method, start time, HTTP status and `live` flag; any
  `fixture` row in the evidence path disqualifies the run.
- `gates.json` — every human decision with actor, scope, timestamp and approval id.
- `manuscript/`, `reviews/`, `package/`, `opportunities.json`, `readiness.json` — the artefacts
  named above.
- `manifest.json` — SHA-256 of every file, written when the run ends; the evidence is frozen from
  that point and edits invalidate the run.
- `not_verified.md` — anything the run could not test, with the exact blocker.

No secret, token, credential or full third-party text beyond what the licence allows is stored in
the bundle.

**Failure and honesty rules.**

- A missing credential or an offline provider records the run as **NOT TESTED** with the blocker;
  it is never "passed with mocks". A defect records **FAILED** with its run event.
- A review verdict is never edited to pass; a failed check is corrected by a new manuscript
  version or carried into readiness.
- No safety check (lease, budget, URL validation, gate, entitlement) is disabled to complete the
  run, and no result row is seeded by hand into the evidence database.
- One run proves the path works once; it does not prove provider reliability, journal acceptance,
  publication, income or quality. The acceptance record names a human and states both what
  passed and what remains unverified.
- `43` §4.14 and this contract are the release gate; `44` W-series benchmarks are separate and
  never substitute for it.

---

## 4. What already satisfies the vision without new work

- The authority hierarchy is typed, not inferred from popularity (`AuthorityWeight`).
- A case analysis already carries bench strength, ratio, obiter, pinpoints and treatment columns.
- A statutory instrument already carries commencement, amendment and repeal dates at instrument
  level; `VIS-04` extends this to provision versions.
- Topic candidates already store the score inputs, basis, limitations and a human decision record.
- Human gates already reserve thesis, originality conclusion, manuscript, venue, contact,
  submission and payment; the vision's §17.1 list maps onto these.
- The 47-step DAG already produces most of the supporting package named in §12.3 (search log, evidence ledger, citation report, review and revision reports); the literature matrix is the notable absence.

---

## 5. Conflicts and binding resolutions

| Tension | Resolution |
|---|---|
| Vision asks for automatic topic selection without routine approval | Machine ranks and starts; the human still owns `FINAL_THESIS` and originality. "No routine approval" means no extra prompt per candidate, not removal of the thesis gate. |
| Vision asks for the widest possible source coverage | Access is limited to open, licensed or user-supplied content; no paywall/login/CAPTCHA/proxy/rate-limit bypass (file 45 §10, file 42 R-57). |
| Vision mentions commercial citators and paid indexes | Supported only through actual entitlement or manual export; no integration claim without a probe artifact. |
| Vision asks for continuous operation | Monitoring is opt-in per workspace, queue-backed and quota-bounded; no always-on global crawler. |
| Vision's §22 demands genuine sources | Mocked or fixture-only runs are labelled as such and never counted as end-to-end success. |

---

## 6. Definition of done for this traceability

This file is complete when every row in §2 names either an existing code location, a planned
backlog item, or a `VIS-*` item, and when §3 items appear in file 40, file 41 and file 43. It is
**not** evidence that any `VIS-*` item is implemented.

---

## 7. Evidence audit log (2026-12-13)

Each row below was re-checked against source after the first draft; the trace above already carries
the corrected wording. No claim in this file rests on a class, route or test name alone.

| Row | First-draft claim | Source check | Corrected position |
|---|---|---|---|
| §8.1–8.3 | "no duplicate check" | `planning/topics.py:403-425` dedupes by title but only within one project; `existing_question` compares the current project's texts; `overlap_risk` is source density | Per-project title dedupe exists; cross-project duplicate/overlap and revisit remain missing |
| §6.1 | "discovery limited to Supreme Court/High Court/CourtListener" | `providers/legal/` also holds statute, gazette, regulator and state-legislation adapters | Judgment providers are those three; regulator and legislative sources have separate adapters; no tribunal-judgment provider |
| §6.2 | "no bench-hierarchy guard" | `legal/cases.py:116-131` maps court to weight; `:237-285` returns treatment cues as human pointers | Mapping and cues exist; no guard or test prevents a smaller bench displacing a larger one |
| §6.4 | "commentary cannot masquerade as primary" | docstring `models_legal.py:3-5`; enforcement at `llm/agents/legal.py:18,132` | Claim holds; citation corrected to the enforcement site |
| §12.2 | "house style is not verified" | `journals/requirements.py:101-205` checks limits, citation style, AI policy and formatting against a versioned snapshot with BLOCKING/UNKNOWN | Compliance exists; the master is measured but not converted, and requirements must be captured |
| §13.1 | "no structured requirement extraction" | `requirements.py:45-83` stores immutable requirement snapshots | Structured snapshots exist; capture is manual/API and there is no automatic guideline extraction |
| §13.2 | "no recorded fit rationale" | `recommendation.py:239` returns `fit_rationale` | Rationale is recorded; ambition/realism tiers are missing |
| §19 | "16 GB target recorded" | no planning file records a 16 GB target | Claim removed; offline choke point cited; no RAM/disk ceiling recorded |
| §13.3 | "ethics review stage" | no ethics stage or agent exists; only gates, S30 privacy and journal policy detection | Row corrected to the actual mechanisms |

Validated after the audit: all markdown tables parse, every `file:///` link resolves, and
`VIS-01…VIS-11` appear in files 40, 41, 42, 43 and 46.

### Structural re-verification (planning phase, 2026-12-13)

Re-run after later edits; each check was against source or the planning files, not memory.

| Check | Method | Result |
|---|---|---|
| 47-step DAG | `_step(...)` and `@register_handler(...)` calls in `workflow.py` / `handlers.py` | 47 steps, 47 handlers, 1:1, no orphans; includes `S11b` |
| Gate inventory | `class ApprovalGate` in `domain/enums.py` | 14 values, exactly the 7 declared + 3 conditional + 4 route gates in file 12 |
| Vision coverage | §-citations in this file | sections 1–23 all present |
| Contract/suite numbering | `### 3.x` in this file, `### 4.x` in file 43 | 3.1–3.15 and 4.1–4.14 complete, every cross-reference resolves |
| Backlog source IDs | `F-###`, `D-##`, `W-##` cited in file 40 | all resolve to files 02, 22, 21 respectively |
| Risk IDs | definition rows in file 42 | 77 unique; heat-map IDs all defined |
| Dependency graph | mermaid node/edge declarations | no undeclared endpoints; every backlog ID in file 40 appears in 41 |
| P0 prompt coverage | file 40 §2 headings vs the final prompt | all 13 P0 items mapped to WP1–WP8; prompt file list fully owned in 41 §5 |

This is a document-level audit only. It proves the plan's internal traceability, not that the
vision is implemented; `VIS-11` remains not tested.
