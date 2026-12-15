# 41 — Dependency Graph

**Date:** 2026-12-13
**Purpose:** show what can start now, what must wait, and which single item blocks the
autonomous multi-project claim. IDs refer to `40_PRIORISED_BACKLOG.md`.
**Notation:** `A --> B` means B depends on A. An item may start only when all inbound edges
are done.

---

## 1. Critical path

The shortest chain from today's state to "durable, exactly-once, multi-project execution":

```
DATA-01 (v5 tables)
  → RUN-01 (claim/lease/reclaim)
    → TEST-01 (real process-kill proof)
      → RUN-02 (single execution path)
        → RUN-04 (transactional gate successors)
          → UI-03 (queue view, optional but proves operability)
            → DESK-03 (clean Windows install proof)
              → RELEASE
```

`RUN-01` is the single highest-leverage item. `RUN-04` is the last correctness item; without
it, a crash can approve a gate and lose its successors.

A parallel critical path for honesty/publication:

```
DATA-01 → DATA-02 (citation verifications)
SEC-01 (URL validation) → DATA-02
MSC-02 (true footnotes) → MSC-03 (template) → MSC-06 (package hash needs DATA-04)
LIC-01 (licence decision) → MSC-05 (Unicode PDF) → RELEASE
TRUST-01 (truthful claims) → RELEASE
```

An optional value/portfolio path, only after the P0 core is green:

```
DATA-01 → VM-01 (opportunity fields)
  → VM-02 (assessment/thresholds) → VM-03 (dashboard) / VM-04 (outputs)
    → VM-05 (overlap) / VM-06 (CV) / VM-07 (UI)
      → VM-08…VM-12
```

`VM-*` is not on the critical path to the v2 core. It must not delay RUN-01, SEC-01 or
TRUST-01, and it may not ship with a machine-confirmed financial or recognition state.

---

## 2. Full graph (Mermaid)

```mermaid
flowchart TD
  subgraph Data["Schema and cost"]
    DATA01[DATA-01 v5 queue/events/artifacts]
    DATA03[DATA-03 approval scope]
    DATA04[DATA-04 export artifacts/hash]
    DATA05[DATA-05 usage linkage]
    DATA02[DATA-02 citation verifications v6]
    DATA06[DATA-06 backup before migrate]
    DATA08[DATA-08 value/portfolio v7]
    DATA10[DATA-10 vision schema v9]
    DATA01 --> DATA03
    DATA01 --> DATA04
    DATA01 --> DATA05
    DATA01 --> DATA06
    DATA01 --> DATA08
    DATA04 --> DATA10
    DATA09 --> DATA10
  end

  subgraph Runtime["Execution correctness"]
    RUN01[RUN-01 claim + lease + reclaim]
    RUN02[RUN-02 API enqueues only]
    RUN03[RUN-03 per-step deadline]
    RUN04[RUN-04 transactional gate successors]
    RUN05[RUN-05 reconciliation + cancel]
    RUN06[RUN-06 per-run budget]
    RUN07[RUN-07 worker CLI]
    RUN08[RUN-08 fairness]
    RUN09[RUN-09 remove dead constant]
    PERF01[PERF-01 benchmark harness]
    TEST01[TEST-01 subprocess kill tests]
    DATA01 --> RUN01
    RUN01 --> RUN02
    RUN01 --> RUN03
    RUN01 --> RUN05
    RUN01 --> RUN06
    RUN01 --> RUN07
    RUN01 --> RUN08
    RUN01 --> RUN09
    RUN01 --> PERF01
    RUN01 --> TEST01
    RUN05 --> TEST01
    DATA03 --> RUN04
    RUN01 --> RUN04
    RUN03 --> RUN04
  end

  subgraph Security["Security"]
    SEC01[SEC-01 URL validation + redirects]
    SEC02[SEC-02 bind guard everywhere]
    SEC03[SEC-03 budget loopholes]
    DATA03 --> SEC03
    SEC01 --> DATA02
    SEC01 --> SRC08
  end

  subgraph Research["Providers and citation integrity"]
    SRC01[SRC-01 India Code fixture]
    SRC02[SRC-02 provider dispositions]
    SRC03[SRC-03 arXiv https]
    SRC04[SRC-04 live probe script]
    SRC05[SRC-05 CourtListener token]
    SRC06[SRC-06 EUR-Lex fixtures]
    SRC07[SRC-07 IBBI timeout]
    SRC08[SRC-08 ETag cache]
    SRC09[SRC-09 data.gov.in optional]
    TRUST01[TRUST-01 truthful claims]
    SRC01 --> SRC04
    SRC04 --> SRC05
    SRC04 --> SRC06
    SRC04 --> SRC09
    TRUST01 --> SRC02
  end

  subgraph Manuscript["Manuscript and publication"]
    MSC02[MSC-02 true footnotes]
    MSC03[MSC-03 DOCX template]
    MSC04[MSC-04 version diff]
    MSC05[MSC-05 Unicode PDF]
    MSC06[MSC-06 package sha]
    MSC07[MSC-07 CSL evaluation]
    MSC08[MSC-08 tracked changes]
    MSC09[MSC-09 third-party notices]
    LIC01[LIC-01 PyMuPDF licence decision]
    DATA04 --> MSC06
    MSC02 --> MSC03
    MSC02 --> MSC07
    MSC02 --> MSC08
    LIC01 --> MSC05
    LIC01 --> MSC09
  end

  subgraph Frontend["Operability and accessibility"]
    UI01[UI-01 frontend test harness]
    UI02[UI-02 a11y baseline]
    UI03[UI-03 queue view]
    UI04[UI-04 decision inbox]
    UI05[UI-05 audit browser]
    UI06[UI-06 deadlines]
    PUB01[PUB-01 editorial timeline]
    PUB02[PUB-02 CFP list UI]
    RUN02 --> UI03
    RUN01 --> UI03
    RUN04 --> UI04
    UI01 --> UI02
    UI01 --> PUB02
  end

  subgraph Desktop["Desktop delivery"]
    DESK01[DESK-01 WebView2 fallback]
    DESK02[DESK-02 single instance]
    DESK03[DESK-03 clean install/upgrade proof]
    DESK01 --> DESK02
    DESK01 --> DESK03
    UI02 --> DESK03
    MSC05 --> DESK03
    LIC01 --> DESK03
  end

  subgraph Ops["Scheduler and optional plugins"]
    SCH01[SCH-01 scheduled jobs enqueue]
    SCH02[SCH-02 S20/S34 semantics]
    PLG01[PLG-01 plugin manifest loader]
    PLG02[PLG-02 guarded adapter]
    PLG03[PLG-03 plugin audit]
    PLG04[PLG-04 export templates]
    PLG05[PLG-05 prompt packs]
    PLG06[PLG-06 safe mode]
    PLG07[PLG-07 install UI]
    RUN01 --> SCH01
    DATA01 --> PLG01
    SEC01 --> PLG02
    PLG01 --> PLG02
    PLG01 --> PLG03
    PLG01 --> PLG04
    PLG01 --> PLG05
    PLG01 --> PLG06
    PLG01 --> PLG07
  end

  subgraph DevTools["Qoder development extensions"]
    QD01[QD-01 AGENTS.md]
    QD02[QD-02 hooks]
    QD03[QD-03 settings wire-up]
    QD04[QD-04 skills batch 1]
    QD05[QD-05 skills batch 2]
    QD06[QD-06 subagents]
    QD07[QD-07 commands]
    QD08[QD-08 plugin generator]
    QD09[QD-09 build exclusion assertion]
    QD01 --> QD02
    QD02 --> QD03
    QD01 --> QD04
    QD04 --> QD05
    QD04 --> QD06
    QD04 --> QD07
    QD05 --> QD08
    QD08 --> QD09
  end

  subgraph Value["Value and portfolio (optional wave 6+)"]
    VM01[VM-01 opportunity fields]
    VM02[VM-02 assessment + thresholds]
    VM03[VM-03 portfolio + dashboard]
    VM04[VM-04 output planner]
    VM05[VM-05 overlap register]
    VM06[VM-06 profile/CV]
    VM07[VM-07 value UI]
    VM08[VM-08 discovery feeds]
    VM09[VM-09 financial report]
    VM10[VM-10 application pack]
    VM11[VM-11 recognition metrics]
    VM12[VM-12 CV export]
    DATA08 --> VM01
    VM01 --> VM02
    VM02 --> VM03
    VM02 --> VM07
    VM01 --> VM04
    VM04 --> VM05
    VM04 --> VM10
    VM03 --> VM06
    VM03 --> VM09
    VM03 --> VM11
    VM06 --> VM12
    VM01 --> VM08
  end

  subgraph Acquisition["Scholarly acquisition (optional wave 6+)"]
    DATA09[DATA-09 v8 canonical/version/licence/retention]
    SA01[SA-01 capability + access manifest]
    SA02[SA-02 verified provider matrix]
    SA03[SA-03 canonical work service]
    SA04[SA-04 versions and notices]
    SA05[SA-05 access-state normalisation]
    SA06[SA-06 full-text resolver]
    SA07[SA-07 safe asset capture]
    SA08[SA-08 import expansion]
    SA09[SA-09 OAI-PMH connector]
    SA10[SA-10 free metadata connectors]
    SA11[SA-11 citation snowballing]
    SA12[SA-12 crawl planner + queue]
    SA13[SA-13 licence/entitlement + DPAPI]
    SA14[SA-14 retention enforcement]
    SA15[SA-15 library UI]
    SA16[SA-16 extraction expansion]
    SA17[SA-17 legal separation assertions]
    SA18[SA-18 coverage assessment]
    SA19[SA-19 publisher TDM specifications]
    SA20[SA-20 acquisition dashboard]
    DATA01 --> DATA09
    DATA09 --> SA03
    DATA09 --> SA13
    SRC04 --> SA02
    SA01 --> SA02
    SA01 --> SA10
    SA01 --> SA12
    SEC01 --> SA06
    SEC01 --> SA07
    SEC01 --> SA09
    RUN01 --> SA12
    SA03 --> SA04
    SA03 --> SA05
    SA03 --> SA08
    SA03 --> SA09
    SA03 --> SA11
    SA03 --> SA12
    SA03 --> SA15
    SA03 --> SA17
    SA05 --> SA06
    SA05 --> SA15
    SA06 --> SA07
    SA07 --> SA16
    LIC01 --> SA16
    SA11 --> SA18
    SA03 --> SA18
    SA12 --> SA20
    SA13 --> SA14
    SA13 --> SA19
    UI01 --> SA15
  end

  subgraph Vision["Definitive vision completion (optional wave 5+)"]
    VIS01[VIS-01 one-button start]
    VIS02[VIS-02 opportunity monitoring]
    VIS03[VIS-03 topic decision + overlap]
    VIS04[VIS-04 point-in-time statutes]
    VIS05[VIS-05 commentary register]
    VIS06[VIS-06 citator + hierarchy guard]
    VIS07[VIS-07 adversarial report]
    VIS08[VIS-08 adapted article + package]
    VIS09[VIS-09 nine reviews + readiness]
    VIS10[VIS-10 command centre]
    VIS11[VIS-11 real-source proof]
    RUN01 --> VIS01
    UI01 --> VIS01
    SCH01 --> VIS02
    SRC04 --> VIS02
    DATA01 --> VIS02
    DATA10 --> VIS02
    VIS02 --> VIS03
    DATA01 --> VIS03
    DATA01 --> VIS04
    DATA10 --> VIS04
    DATA01 --> VIS05
    DATA10 --> VIS05
    SRC04 --> VIS05
    SRC05 --> VIS06
    SA11 --> VIS06
    DATA10 --> VIS06
    VIS06 --> VIS07
    MSC03 --> VIS08
    DATA10 --> VIS08
    VIS08 --> VIS09
    DATA10 --> VIS09
    VIS01 --> VIS10
    UI01 --> VIS10
    SA20 --> VIS10
    VM03 --> VIS10
    VIS01 --> VIS11
    VIS03 --> VIS11
    VIS07 --> VIS11
    VIS08 --> VIS11
    VIS09 --> VIS11
    TEST01 --> VIS11
    VM08 --> VIS11
  end

  RELEASE[Release gate]
  TEST01 --> RELEASE
  RUN04 --> RELEASE
  SEC02 --> RELEASE
  SEC03 --> RELEASE
  DATA02 --> RELEASE
  TRUST01 --> RELEASE
  SRC02 --> RELEASE
  MSC03 --> RELEASE
  MSC06 --> RELEASE
  UI02 --> RELEASE
  DESK03 --> RELEASE
  LIC01 --> RELEASE
  QD09 --> RELEASE
```

---

## 3. Edge list (authoritative)

| From | To | Why |
| --- | --- | --- |
| DATA-01 | RUN-01 | queue tables must exist |
| DATA-01 | DATA-03/04/05/06 | additive columns/tables share the v5 step |
| DATA-01 | PLG-01 | plugin install/enable audit needs a durable store |
| RUN-01 | RUN-02/03/05/06/07/08/09 | all consume claim/lease |
| RUN-01 | PERF-01 | the benchmark harness must measure the real claim path, not the old in-process run |
| RUN-01 | TEST-01 | tests exercise the real claim |
| RUN-05 | TEST-01 | kill/reclaim semantics |
| DATA-03 | RUN-04 | gate decision is scoped/consumed in the same transaction |
| RUN-01 | RUN-04 | successors are enqueued into the queue |
| RUN-03 | RUN-04 | a timed-out step must not hold a gate transaction |
| DATA-03 | SEC-03 | paid call needs a consumable approval |
| SEC-01 | DATA-02 | citation checks make outbound requests |
| SEC-01 | SRC-08 | cache requests use the same validated client |
| SEC-01 | PLG-02 | plugin provider host allowlist |
| SRC-01 | SRC-04 | probe script needs a known-good parser |
| SRC-04 | SRC-05/06/09 | live evidence before enabling |
| TRUST-01 | SRC-02 | claims can only be corrected after the disposition is agreed |
| DATA-04 | MSC-06 | package hash storage |
| MSC-02 | MSC-03/07/08 | template, CSL, redline all build on footnote-capable export |
| LIC-01 | MSC-05/09 | renderer and notices depend on the licence decision |
| RUN-01/02 | UI-03 | queue view reads the real queue |
| RUN-04 | UI-04 | inbox reflects scoped approvals |
| UI-01 | UI-02 | a11y tests need a runner |
| UI-01 | PUB-02 | the CFP list UI needs the frontend test runner; PUB-01 (manual editorial timeline) has no prerequisite |
| UI-02, MSC-05, LIC-01 | DESK-03 | clean-install proof includes accessible UI and a lawful PDF path |
| RUN-01 | SCH-01 | scheduled jobs use the queue |
| QD-01 → QD-02 → QD-03; QD-01 → QD-04 → QD-05/06/07; QD-05 → QD-08 → QD-09 | | sequential tooling build |
| DATA-01 | DATA-08 | v7 value tables build on the additive migration ledger |
| DATA-08 | VM-01 | the v7 tables and value columns must exist before assessment |
| VM-01 | VM-02/VM-04/VM-08 | assessment, output planning and discovery all read the extended opportunity row |
| VM-02 | VM-03/VM-07 | dashboard and UI consume assessed rows |
| VM-04 | VM-05/VM-10 | overlap check and application pack need a planned output |
| VM-03 | VM-06/VM-09/VM-11 | profile, financial report and recognition metrics read portfolio observations |
| VM-06 | VM-12 | CV export needs profile entries |
| UI-01 | VM-07 | the value UI needs a frontend test runner |
| DATA-01 | DATA-09 | v8 acquisition tables build on the additive migration ledger |
| DATA-04, DATA-09 | DATA-10 | v9 version/citator/readiness columns build on the export ledger and the v8 ledger |
| DATA-10 | VIS-02/04/05/06/08/09 | origin fields, provision versions, commentary, citator edges, artefact kind and readiness state |
| DATA-09 | SA-03/13 | canonical works and licence/entitlement storage must exist before resolution or entitlement checks |
| SRC-04 | SA-02 | only probed providers may be marked verified |
| SA-01 | SA-02/10/12 | the capability/access manifest defines what each connector may attempt |
| SEC-01 | SA-06/07/09 | every resolver, capture and OAI fetch uses the validated client |
| RUN-01 | SA-12 | crawl work items are claimed through the queue |
| SA-03 | SA-04/05/08/11/15/17/18 | versions, access states, imports, snowballing, UI, legal separation and coverage all read canonical works |
| SA-05 | SA-06/15 | the resolver and UI consume normalised access states |
| SA-06 | SA-07 | capture happens only after identity and access are resolved |
| SA-07 | SA-16 | extraction runs on a safely stored asset |
| LIC-01 | SA-16 | no second PDF/OCR pipeline before the licence decision |
| SA-11 | SA-18 | coverage evidence includes snowballed citation edges |
| SA-12 | SA-20 | dashboard counts read crawl runs |
| SA-13 | SA-14/19 | retention enforcement and TDM specs depend on licence/entitlement records |
| UI-01 | SA-15 | the library UI needs the frontend test runner |
| RUN-01, UI-01 | VIS-01 | one-button start enqueues S01 and surfaces it in the UI |
| SCH-01, SRC-04, DATA-01 | VIS-02 | monitoring uses the scheduler, a probed feed and durable candidate storage |
| VIS-02, DATA-01 | VIS-03 | duplicate/revisit checks compare new candidates with stored topics |
| DATA-01 | VIS-04/05 | provision versions and commentary rows are additive schema work |
| SRC-05, SA-11 | VIS-06 | citator needs a legal provider and reference harvesting |
| VIS-06 | VIS-07 | the adversarial report consumes treatment findings |
| MSC-03 | VIS-08 | the adapted article builds on the DOCX template |
| VIS-08 | VIS-09 | readiness reviews operate on the adapted article and package |
| VIS-01, UI-01, SA-20, VM-03 | VIS-10 | the dashboard reads the start action, UI runner, acquisition and value counts |
| VIS-01/03/07/08/09, TEST-01 | VIS-11 | the recorded real-source proof exercises each vision capability once (contract file 46 §3.15) |
| VM-08 | VIS-11 | step 17 requires the system to identify opportunities from reviewed feeds, not only ingest user-supplied pages |

---

## 4. Topological waves

| Wave | Items that can start immediately | Gate to close the wave |
| --- | --- | --- |
| 0 (now) | DATA-01, SEC-01, SEC-02, TRUST-01, SRC-01, SRC-03, QD-01, UI-01, LIC-01 (decision process) | schema v5 applied on a copy; security tests written |
| 1 | RUN-01, DATA-03/04/05/06, SRC-02, QD-02, MSC-02 | claim test green in two processes |
| 2 | RUN-02/03/05/06/07/08/09, DATA-08, TEST-01, PERF-01, SEC-03, SRC-04, QD-03, MSC-03/04 | exactly-once proof, budget proof, first benchmark run |
| 3 | RUN-04, DATA-02, SRC-05/06/07/08/09, UI-02/03, QD-04, SA-01/02 | gate crash test, citation fixtures, acquisition capability matrix |
| 4 | UI-04/05/06, MSC-05/06/07/08, SCH-01/02, PLG-01, DATA-09 | export and UI acceptance, v8 schema on a copy |
| 5 | PLG-02…07, QD-05…09, DESK-01/02/03, PUB-01/02, OCR-01, SA-03/05/17, DATA-10, VIS-01/04/05/06/07 | clean Windows install evidence, canonical work + access states, date-correct law and citator |
| 6 | VM-01 → VM-02 → VM-03/VM-04 → VM-05/VM-06/VM-07; then VM-08…VM-12. SA-06/07/08/09/10/11/12/15, then SA-13/14/16/18/19/20. VIS-02/03/08/09/10 | value claims traceable; no machine-confirmed money/recognition; no acquisition claim without a probe artifact; adapted article + nine reviews |
| 7 | VIS-11, RELEASE | all gates in file 40 §7, with VIS-11 passed or its still-unverified vision steps named (40 §7 item 10) |

Waves are starts, not deadlines. Wave N+1 work that touches the same files should wait for the
Wave N owner to land, because `flow_runner.py`, `engine.py`, `pipeline.py`, and `migrations.py`
are single-owner files.

---

## 5. File ownership to avoid merge collisions

| File | Items that may touch it | Rule |
| --- | --- | --- |
| `db/migrations.py` | DATA-01, DATA-02, DATA-03, DATA-04, DATA-05, DATA-06, DATA-10, MSC-06 | one schema step at a time; no parallel edits |
| `orchestration/flow_runner.py` | RUN-01…09 | serialize; RUN-01 first |
| `orchestration/engine.py` | RUN-03, RUN-04 | after RUN-01 |
| `api/routes/pipeline.py` | RUN-02, UI-03 | after RUN-01 |
| `providers/http.py` | SEC-01, SRC-08 | SEC-01 first |
| `providers/legal/*` | SRC-02, SRC-05/06/07/09 | independent per module |
| `manuscript/docx_export.py`, `manuscript/pdf_export.py` | MSC-02/03/05/08/09 | MSC-02 first |
| `frontend/src/**` | UI-01…06, PUB-01/02, DESK-02 | UI-01 first |
| `scripts/benchmark_queue.py` | PERF-01 | new file; no collision |
| `desktop/desktop_app.py` | DESK-01/02 | sequential |
| `.qoder/**`, `AGENTS.md` | QD-* | QD-01 first |
| `providers/acquisition/*`, `services/acquisition*` | SA-03…SA-20 | SA-01 first; entitlement check before any fetch |
| `db/migrations.py` (v8) | DATA-09, SA-03, SA-13 | one schema step, after v7 lands |
| `db/models_legal.py`, `db/models_plan.py` | VIS-02/03 (plan), VIS-04/05/06 (legal) | additive columns/tables; one migration step |
| `orchestration/handlers.py` | VIS-06/07/08/09 | after RUN-01; review stages serialized |
| `db/models_queue.py`, `services/queue.py` | DATA-01, RUN-01…09 | new files; RUN-01 owns the only queue implementation |
| `db/models.py` | DATA-01, DATA-02 | registration-only edits; one new model per change |
| `db/models_output.py` | DATA-01 (ExportArtifact), MSC-* | additive model only; no column renames |
| `db/models_citation.py`, `citation/verify.py` | DATA-02 | new files; identifier-only lookup, no LLM |
| `citation/checks.py` | DATA-02, VIS-06 | persist lookup rows only; structural checks unchanged |
| `manuscript/export.py` | DATA-02, MSC-02/05 | reads the verification posture; after DATA-02 lands |
| `db/models_core.py` | RUN-04, DATA-03, SEC-03 | approval scope columns arrive in v6; RUN-04 first |
| `db/models_cost.py`, `cost/ledger.py` | RUN-01, SEC-03 | `run_queue_id` and consumable approval; SEC-03 after RUN-01 |
| `api/routes/approvals.py` | RUN-04 | one transaction with `run_events`; after RUN-01 |
| `api/app.py`, `cli.py` | SEC-02 | one shared bind helper; no duplicated guard |
| `README.md`, `docs/USER_GUIDE.md`, `config.py` | TRUST-01 | truthful-claims edits only; no new capability |

---

## 6. External blockers (not engineering tasks)

| Blocker | What it stops | Owner | Evidence needed |
| --- | --- | --- | --- |
| PyMuPDF licence decision | MSC-05, MSC-09, DESK-03, release | Operator + counsel | written decision |
| CourtListener token | SRC-05 | Operator | token in env, not committed |
| Current UGC-CARE list status | any index claim in UI | Operator (human check) | screenshot/date of official list |
| Journal requirement for Word tracked changes | MSC-08 | Target journal / operator | real author guideline |
| Clean Windows machine for install test | DESK-03 | Operator | test record |
| Live model quality benchmark | F-025 | Operator (may cost time, not money in `none` mode) | recorded outputs; no "quality" claim before |
| One real licensed entitlement | SA-13/16, directive acceptance #6 | Operator | written entitlement + one authorised fetch record |
| Commercial index approval/key (Scopus, WoS) | SA-02/10 | Operator | approval or key in env, never committed |
| Publisher TDM agreement text | SA-19 | Operator + counsel | real TDM terms, not assumed |

Until these close, the corresponding items stay P2 or are explicitly labelled unverified.
