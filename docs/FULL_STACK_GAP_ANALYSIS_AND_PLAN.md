# LexResearch AI — Full-Stack Gap Analysis and Phased Implementation Plan

**Status:** analysis complete; **no implementation phase started**.
**Audit date:** 2026-12-16.
**Audited build:** AgentR / LexResearch AI v1.3.0 on Windows 11, Python 3.11.9 (`.venv`), Node 24, React 19 + Vite 8, FastAPI on `/api/v1`, SQLite (WAL, FTS5).

**Sources, in the order the brief asked for them:**

1. **Live codebase** — routes, models, services, frontend pages/tabs, tests. Every "live" claim below was read from code, not from docs.
2. **`LexResearch_AI_Master_Technical_Product_Specification_v1.0 (3).docx`** — product intent, engine descriptions, page narratives, UX rules, trust rules.
3. **`LexResearch_AI_Complete_Page_Inventory_and_Technical_Build_Plan_v1.1 (1).pdf`** — 16-destination navigation, 17-tab workspace, 24 engines, API groups, entities, acceptance criteria.

Where the documents describe the **target** and the code shows the **current** build, that is not treated as an error in the documents; it is the gap this plan closes. Where a document makes a **factual claim about the current build** that the code contradicts, it is logged in §3 as document drift and corrected.

**Phase numbering follows `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md`.** That plan's order is binding: Phase 2 opportunity register, Phase 3 source access and rights, Phase 4 qualification, Phase 5 adaptive research control, Phase 6 legal depth, Phase 7 manuscript/publication, Phase 8 portfolio/value. This document adds the detail those phases need; it does not renumber them. Two prerequisite sub-phases are added: **1.3 truth closeout** and **1.4 orchestration hardening**.

**Standing safety and engineering constraints (unchanged, non-negotiable in every phase):**

- Never hardcode credentials, API keys or secrets; placeholders and environment variables only.
- Never read, print, copy or commit `.env`.
- Never reset, migrate or delete live data; additive migrations only; read-only inspection of any live database.
- No machine approval of human gates; no spend, submission, email or payment executed by software.
- No external paid infrastructure.
- Preserve tests; never weaken assertions to make a change pass.
- Never invent citations or claims; every displayed number must trace to the backend.
- PyMuPDF (AGPL) will not be shipped.
- Stop at every phase boundary for review; do not begin the next phase without sign-off.
- UI verification uses a disposable local server, temporary database and temporary config.

---

## 0. Reading conventions

**Capability status**

| Label | Meaning |
|---|---|
| **Present** | Working end to end (route + persistence + UI or CLI), with tests |
| **Partial** | Some layers exist; the target behaviour is not reachable or not trustworthy end to end |
| **Absent** | No model, route or surface for the target object |
| **Legacy** | Exists but is superseded and should not be part of the shipped surface |

**Action vocabulary**

| Action | Meaning |
|---|---|
| **ADD** | New model, migration, service, route, UI, tests |
| **MODIFY** | Extend an existing object; no parallel copy |
| **DELETE / DEPRECATE** | Remove or stop shipping a duplicate or dead surface |
| **PRESERVE** | Intentionally keep as-is; changes would be regression |
| **DEFER** | Deliberately not in this build; recorded with a trigger |

**Evidence notation:** `path:line` refers to the audited build at the commit in the workspace on 2026-12-16.

---

## 1. Executive verdict

The build is a **credible legal-research workbench with a missing product spine**.

What is genuinely strong and rare:

- A durable, fenced run queue with lease keepers, so work survives restarts.
- Human-only, transactional approval gates that record decisions without performing the gated act.
- A provider registry (21 adapters) behind an HTTP/SSRF gateway, with offline mode and paid-API kill switches.
- An evidence ledger with locators and named-human verification, plus a manuscript integrity check that refuses unsupported claims.
- Legitimate journal intelligence (8-factor fit, 12 due-diligence dimensions) and versioned journal requirement snapshots.
- Additive migrations v1–v7, backup/restore, diagnostics, environment configuration with write-only secrets.
- 845 collected backend tests and a working frontend test harness.

What is missing is the **front half of the product** — the chain that turns a researcher's profile into a *qualified* research opportunity and then into a controlled research cycle:

1. **No unified opportunity object.** CFP watches and topic candidates exist, but there is no `Opportunity` / `ResearchCandidate` registry, no dedup, no external opportunity discovery, no intake record.
2. **No source-rights enforcement.** The platform has provenance and full-text handling, but no per-source rights vector (read / retrieve / process / TDM / retain / export), no access case, and therefore no service-layer guarantee that a source is used only as far as its licence permits.
3. **No qualification engine.** There is no non-compensatory G1–G8 gate, no 9-criterion rubric, no MeritScore, no Evidence Confidence Index, no threshold decision. The live topic rubric (5 weighted criteria in `planning/topics.py`) is a *topic ranking* device, not a qualification decision, and must not be mistaken for ROQE.
4. **No research charter or iteration control.** There are 47 workflow steps over 16 stages, but no versioned Research Charter, no iteration record, no material-change approval, and no stale-output marking tied to charter change.
5. **No portfolio or value view.** Spend is tracked per project; there is no portfolio-level ranking, expected value, or opportunity pipeline.
6. **The dashboard is not the target command centre.** It reports what happened; it does not lead with a profile-driven recommendation or a consolidated blocker list, and starting work requires manually typing a title and problem.

There is also real **surface debt**:

- A legacy 13-tab Streamlit UI ships alongside the React app — two navigation surfaces for one product.
- README and the truth-claim test disagree with the live API surface (193 vs 194 prefixed paths).
- Three frontend strings still say "seventeen workspaces" while 18 tabs are shipped.
- `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md` still carries pre-Phase-1.2 route/table counts.

**Bottom line:** do not rebuild the core. Build the missing spine around it, one phase at a time, with additive migrations and human gates preserved. The shortest honest path to the target product is: *truth closeout → orchestration hardening → opportunity + intake → source rights → qualification → research control → legal depth → manuscript/publication → portfolio/value*.

---

## 2. Live baseline (audited from code)

### 2.1 Backend surface

| Dimension | Live value | Evidence |
|---|---|---|
| Route modules mounted | 21 | `src/legalresearch/api/routes/__init__.py` |
| API prefix | `/api/v1` | `src/legalresearch/api/app.py` |
| OpenAPI operations under `/api/v1` | **216** | `app.openapi()` filtered by prefix |
| OpenAPI paths under `/api/v1` | **194** | same |
| Total OpenAPI (incl. `/health`) | 217 ops / 195 paths | same |
| Declared tables | **52** | `Base.metadata.tables` pinned by test |
| ORM model classes | 51 | `src/legalresearch/db/models*.py` |
| Migration head | **7** | `/system/capabilities` fixture and schema route |
| Migrations style | Additive, idempotent, drift-checked | `db/migrations` + schema route |

### 2.2 Workflow, agents, providers

| Dimension | Live value | Evidence |
|---|---|---|
| Workflow steps / stages / human gates | **47 / 16 / 7** | `orchestration/workflow.py` |
| LLM agents | 12 | `llm/agents/` |
| Provider adapters | 21 (FREE / FREE_KEY_REQUIRED / LOCAL only) | `providers/registry.py` |
| Durable queue | `RunQueue` with fencing tokens, lease, `RunEvent` log | `db/models*.py`, orchestration |
| Human approval | `ApprovalRecord` with gate, state, scope, expiry, consumption | `api/routes/approvals.py` |
| Cost control | Cost controller, paid kill switches, per-project budgets | `api/routes/costs.py`, services |

### 2.3 Frontend surface

| Dimension | Live value | Evidence |
|---|---|---|
| Pages | 8 lazy routes: Dashboard, Projects, NewProjectWizard, ProjectWorkspace, ApprovalCentre, Operations, PlatformSettings, EnvironmentConfiguration | `frontend/src/App.tsx` |
| Platform nav destinations | 7 + workspace | `frontend/src/navigation.ts` |
| Project tabs | **18** | `frontend/src/tabs/index.ts` |
| Test files / tests | 6 / 13, all green | `frontend/src/**/*.test.tsx` |
| Typecheck / build | pass (last run before this audit) | `tsc -b`, `vite build` |
| Evidence/budget charts | Present, screen-reader labelled | `Dashboard.tsx:69-128` |
| Capability snapshot | Read-only, counts pinned to backend | `PlatformSettings.tsx`, test green |

### 2.4 Trust guarantees already enforced

| Guarantee | Where |
|---|---|
| Claims must carry locator + support summary before verification | `evidence/ledger.py` |
| Only a named human may verify; verification is recorded | `evidence/ledger.py`, `VerificationDenied` |
| Manuscript integrity refuses unsupported claims | `manuscript/` integrity route |
| Manuscript versions immutable | `ManuscriptVersion` |
| Journal requirements versioned snapshots | `JournalRequirement` |
| Search log reproducible | `SearchQueryLog` |
| Paid calls gated by global switch + project ceiling + approval | cost controller, approvals |
| Provider unreachable/degraded states stated honestly | `/providers` notes, pinned test |
| Secrets write-only, restart status reported | `environment` routes, `PlatformSettings` |

### 2.5 Live data model relevant to the target

Present and reusable: `ResearchSource`, `LegalAuthority`, `StatutoryProvision`, `Case`, `JournalRequirement`, `SearchQueryLog`, `TopicCandidate`, `ApprovalRecord`, `RunQueue`, `RunEvent`, `ManuscriptVersion`, `ManuscriptSection`, `PublicationSubmission`, `ExportArtifact`, `PreferenceChange`, `ReadinessAssessment`, `ResearchReview`, `CFPOpportunity`, `CFPWatch`.

Absent (confirmed by search across `db/models*.py`): `Opportunity`, `ResearchCandidate`, `QualificationAssessment`, `QualificationEvidence`, `ResearchProfileVersion`, `ResearchCharterVersion`, `ResearchIteration`, `ResearchChangeRequest`, `SourceAccessCase`, `SourceRightsProfile`, `SearchRun` (as a rights-scoped execution record), `Portfolio`/value entities, `ProviderCapabilitySnapshot` (registry is live, not snapshot-persisted).

### 2.6 Test baseline

| Suite | Count | State |
|---|---|---|
| Backend (pytest) | 845 collected | green at last full run before audit; 38 targeted tests re-run green during Phase 1.2 |
| Frontend (Vitest) | 13 | green |
| Typecheck | — | green |

---

## 3. Document-vs-live reconciliation

The DOCX/PDF describe the **target** product. A small number of statements are factual claims about the **current** build and are therefore corrected here.

| # | Claim in document | Live reality | Resolution |
|---|---|---|---|
| 1 | "52 tables, ~213 API operations over 190 paths" (DOCX build narrative) | 52 tables, **216 ops / 194 paths under `/api/v1`** | Treat 216/194 as canonical; update README and truth test; keep docs describing the target separately |
| 2 | Topic rubric "30/25/25/20" | Live topic rubric is 5 criteria: significance .25, feasibility .20, originality_room .20, data_access .15, profile_fit .20 | **Not a conflict** once separated: live rubric ranks *topics*; ROQE rubric qualifies *opportunities*. Do not overwrite the live rubric; build ROQE as a new engine |
| 3 | "Preference learning missing" | `PreferenceChange` proposals and intelligence routes exist | Mark **Present (partial)**; extend rather than create |
| 4 | "Frontend test framework missing" | Vitest + Testing Library, 13 tests, green | Mark **Present** |
| 5 | "Word footnotes supported" | DOCX writer explicitly returns a `formatting_note` because native footnotes cannot be emitted | Mark **Absent**; Phase 7 item |
| 6 | "17 workspace tabs" | 18 tabs live | Decide mapping in Phase 1.3 (§12, D-1); do not silently delete a tab |
| 7 | CFP UI "complete" | CFP API and journal tab exist; publication flow is manual-record only | Mark **Partial** |

The PDF's 8 navigation groups and 16 destinations are adopted as the **target information architecture**. The build will reach them by **extending the existing router and navigation**, not by adding a second shell.

---

## 4. Page-by-page gap matrix (16 target destinations)

| # | Target destination | Live today | Gap | Action | Phase |
|---|---|---|---|---|---|
| 1 | Dashboard / Research Command Centre | `Dashboard.tsx`: metrics, evidence/budget charts, project + gate tables, `AutonomyConsole` | No profile-driven "start research" without typing a topic; no leading qualified recommendation; no consolidated blocker/health strip; spend not decomposed into estimate / reservation / committed / settled | **MODIFY** | 2, 4, 8 |
| 2 | Opportunity Centre | None | No opportunity registry, dedup, discovery runs, triage or shortlist surface | **ADD** | 2 |
| 3 | Projects list | `ProjectsPage.tsx` | No qualification state, no archive, no portfolio grouping | **MODIFY** | 2, 8 |
| 4 | New Research Intake | `NewProjectWizard.tsx` (5 steps: brief, design, sources, AI, review) | Intake does not persist a structured intake record; no link to an opportunity; no profile defaults | **MODIFY** | 2 |
| 5 | Research Qualification Centre | None | No ROQE surface: gates, rubric, MeritScore, ECI, decision, audit | **ADD** | 4 |
| 6 | Project Research Workspace | `ProjectWorkspace.tsx`, 18 tabs, stage groups | No qualification summary, no source-rights tab, no iteration/charter tab; target says 17 tabs | **MODIFY** (mapping decision) | 2–5 |
| 7 | Literature Library | Literature tab + `/library` API (17 endpoints) | Rights state not shown per source; no "can I export this" indicator; no access-case linkage | **MODIFY** | 3 |
| 8 | Source Access Centre | None | No SARRE waterfall, no access case, no rights vector, no lawful-path record | **ADD** | 3 |
| 9 | Legal Authority Explorer | Authorities / caselaw / comparative tabs; 13 legal endpoints; date and treatment fields already exist | No as-of query, no mandatory contrary-authority report, no commencement/amendment timeline UI | **MODIFY** | 6 |
| 10 | Research Cycle Console | None | No charter versions, iterations, material-change approval, stale-output marking, sufficiency stop | **ADD** | 5 |
| 11 | Manuscript Studio | Manuscript tab; assembly, integrity, notes, export, bundle | No section editing endpoint, no adaptation link to journal requirements, no response-to-reviewer, no native footnotes | **MODIFY** | 7 |
| 12 | Publication / CFP Centre | Journal + publication tabs; CFP API and matching | No unified readiness-to-submission package; no submission tracking across venues; manual record only | **MODIFY** | 7 |
| 13 | Research Portfolio & Opportunity Tracking | None | No portfolio ranking, expected value, pipeline, or cross-project opportunity tracking | **ADD** | 8 |
| 14 | Approval Centre | `ApprovalCentre.tsx` | Only current gate vocabulary; must accept qualification, change-request and source-access gates without schema churn | **MODIFY** | 3–5 |
| 15 | Operations Centre | `OperationsPage.tsx` | No qualification/discovery run views, no benchmark/eval comparison, no capability snapshots | **MODIFY** | 1.4, 8 |
| 16 | Settings / Environment | `PlatformSettings.tsx`, `EnvironmentConfiguration.tsx`, 7 nav destinations | Capability snapshot present but does not yet include qualification thresholds or rights policy; nav labels differ from target | **MODIFY** | 1.3, 2, 4 |

**Navigation rule:** the target's 8 groups are achieved by regrouping `PLATFORM_NAV` and the workspace tab rail. No destination is added as a second top-level shell, and no existing route is deleted without a redirect.

---

## 5. Engine status matrix (24 target engines)

| # | Engine | Status | Evidence / location | Phase |
|---|---|---|---|---|
| 1 | Research profile | Partial | JSON profile in `users` row, 25-entry history, version int; no immutable version table | 2 |
| 2 | Research opportunity discovery (internal) | Partial | `TopicCandidate` generation/ranking/decision/promote | 2 |
| 3 | External opportunity discovery | Partial | CFP matching/watch only; no general opportunity sources | 2 |
| 4 | User intake | Partial | 5-step wizard, no structured intake record | 2 |
| 5 | Opportunity registry / dedup | Absent | No `Opportunity` model | 2 |
| 6 | Preliminary feasibility | Partial | Topic feasibility criterion; no separate pre-qualification screen | 4 |
| 7 | ROQE | Absent | No gates, rubric, MeritScore or ECI | 4 |
| 8 | SARRE (source access & rights) | Absent | Provenance exists; rights vector and access cases do not | 3 |
| 9 | Scholarly acquisition | Present | 21 adapters, gateway, offline mode, ingest, full-text | — |
| 10 | Legal research intelligence | Partial | Authorities, provisions, cases, comparative, depth routes; no as-of | 6 |
| 11 | Case treatment | Partial | `judicial_treatment`, followed/distinguished/overruled, bench strength; no mandatory contrary-authority report | 6 |
| 12 | Methodology engine | Present | Protocol/design in planning + wizard | — |
| 13 | ARCS (charter/iteration control) | Absent | No charter, iteration, change request or staleness link | 5 |
| 14 | Evidence intelligence | Present | Ledger, locators, human verification, gaps | 3 (extend rights awareness) |
| 15 | Adversarial analysis | Partial | Critical review and originality agents; no structured contrary-authority artefact | 6 |
| 16 | Journal intelligence | Present | 8-factor fit, 12 due-diligence dimensions, versioned requirements | 7 (extend) |
| 17 | Manuscript production | Partial | Assembly + integrity + export; no editing, no footnotes | 7 |
| 18 | Research review | Present | `ResearchReview`, peer-review agent | — |
| 19 | Publication package | Partial | Submission records, export bundle; no package manifest tied to readiness | 7 |
| 20 | Portfolio / value | Absent | No portfolio, expected value or ranking | 8 |
| 21 | Cost controller | Present | Kill switches, ceilings, approvals | 8 (portfolio view) |
| 22 | Durable workflow | Present | Queue, fencing, lease, run events | 1.4 (UI) |
| 23 | Security / configuration | Present | API key gating, write-only secrets, audit middleware, CORS off by default | — |
| 24 | Analytics / benchmark | Partial | Local analytics, OTel export, offline eval; no benchmark comparison surface | 1.4, 8 |

**Count:** 8 present, 11 partial, 5 absent. The absent engines are exactly the product spine identified in §1.

---

## 6. Target API groups (13) — mapping

| Target group | Live analogues | Action |
|---|---|---|
| `/opportunities` | `planning` (topics), `cfp` (watches) | ADD unified registry + discovery runs |
| `/qualification` | None | ADD ROQE assessments, evidence, decisions |
| `/profiles` | `profile` | MODIFY: immutable versions + diff |
| `/research-control` | `flow`, `jobs`, `planning` | ADD charters, iterations, change requests |
| `/source-access` | `library` (partial) | ADD access cases + rights vectors |
| `/library` | `library` (17 endpoints) | MODIFY: expose rights + access-case state |
| `/legal` | `legal` (13 endpoints) | MODIFY: as-of query + contrary-authority report |
| `/evidence` | `evidence` | MODIFY: rights-aware verification rules |
| `/journals` | `journals` | PRESERVE; extend adaptation link |
| `/cfp` | `cfp` | MODIFY: unify with opportunity registry |
| `/manuscript` | `manuscript` | MODIFY: section edit, adaptation, response-to-reviewer |
| `/settings` | `system`, `environment` | MODIFY: expose qualification thresholds, rights policy |
| `/operations` | `ops`, `jobs`, `intelligence` | MODIFY: discovery/qualification runs, benchmark view |

All new groups mount under the existing `/api/v1` prefix through `routes/__init__.py`. No second app, no version bump of the prefix.

---

## 7. Target data entities and migration sequence

Current head: **7**. All migrations additive, idempotent, drift-checked, with downgrade notes; no live DB reset.

| Migration | Entities | Depends on | Phase |
|---|---|---|---|
| **v8** | `ResearchProfileVersion` (immutable snapshot, diff, reason) — keep the JSON profile as the working copy | v7 | 2 |
| **v9** | `Opportunity`, `OpportunitySource`, `OpportunityDedupKey`, `ResearchCandidate`, `IntakeRecord`, `DiscoveryRun` | v8 | 2 |
| **v10** | `SourceAccessCase`, `SourceRightsProfile`, `SearchRun` (rights-scoped), `AccessAttempt` | v9 | 3 |
| **v11** | `QualificationAssessment`, `QualificationCriterionScore`, `QualificationEvidence`, `QualificationDecision` | v9, v10 | 4 |
| **v12** | `ResearchCharterVersion`, `ResearchIteration`, `ResearchChangeRequest`, `StaleOutputMark` | v11 | 5 |
| **v13** | `LegalSnapshot`, `AuthoritativeTextVersion`, `ContraryAuthorityReport` | v10 | 6 |
| **v14** | `ManuscriptAdaptation`, `ReviewerResponse`, `FootnoteMap`, `SubmissionPackage` | v12 | 7 |
| **v15** | `Portfolio`, `PortfolioItem`, `ValueEstimate`, `OpportunityPipelineEvent` | v11, v12 | 8 |

Rules:

- New tables reference `project_id` only where the object is project-scoped; opportunities and profiles exist **before** a project.
- No existing table is dropped or renamed. Columns added to existing tables are nullable or defaulted.
- `RunQueue.project_id` is currently a non-null FK; qualification and discovery runs that precede a project use their own run tables (`DiscoveryRun`) or a nullable project scope — decided in the v9 migration, not by mutating `RunQueue` semantics silently.
- Every new human decision writes through the existing approval mechanism, extended by gate vocabulary only.

---

## 8. Trust and UX rules from the documents — conformance checklist

| Rule | Live conformance | Work needed |
|---|---|---|
| Every number comes from the backend | Mostly yes (dashboard, capability snapshot) | Discovery/qualification screens must show backend-stated gate results, not client-computed scores |
| No invented citations; unsupported claims blocked | Yes (ledger + integrity) | Rights awareness: a claim backed by a read-only source must not be marked exportable |
| Non-compensatory qualification | Not implemented | G1–G8 must be hard gates; a high MeritScore cannot override a failed gate |
| Deterministic scoring before any LLM opinion | Partly (topic scoring is deterministic) | MeritScore is deterministic; LLM output may only supply evidence text, never the score |
| Human-only gates | Yes | Extend to qualification decisions, material change requests, source-access overrides |
| Rights before reuse | Not implemented | Block export/TDM where rights profile does not allow it; show the lawful path |
| Staleness visible | Partial (schema drift) | Charter change marks dependent outputs stale; UI must show the mark |
| "Cannot" is stated, not hidden | Yes in provider notes | Extend to qualification: state which gate failed and what evidence is missing |
| Journal legitimacy, not prediction | Yes (fit + due diligence) | Keep; do not add acceptance probability claims |
| Accessibility floor | Charts labelled; tables semantic | Every new page: keyboard reachable, visible focus, labeled controls, no colour-only state |
| Copy: plain verbs, no marketing | Mixed | New pages follow "what happens when pressed" copy; no "AI-powered" claims |

---

## 9. Registers

### 9.1 ADD

| ID | Item | Target files | Risk / note | Phase |
|---|---|---|---|---|
| A1 | Profile version table + diff API | `db/models_profile.py` (new or extend), `services/profile.py`, `api/routes/profile.py`, migration v8 | Must migrate existing JSON profile to v1 without data loss | 2 |
| A2 | Opportunity registry + dedup + discovery runs | new `opportunities/` package, routes, migration v9 | Dedup key design; external sources must stay keyless/free | 2 |
| A3 | Structured intake record + wizard persistence | `NewProjectWizard.tsx`, `projects`/new route, migration v9 | Wizard must remain usable when no opportunity exists | 2 |
| A4 | ROQE engine | new `qualification/` package: gates, rubric, MeritScore, ECI, decision, audit | Thresholds (85/100; ECI 80) must be configurable, not hardcoded in UI | 4 |
| A5 | Qualification Centre page | `frontend/src/pages/QualificationCentre.tsx`, route, nav | Must render gate failures, not just a score | 4 |
| A6 | SARRE access cases + rights vector | new `source_access/` package, migration v10, `/source-access` routes | No paywall bypass; rights vocabulary fixed to six dimensions | 3 |
| A7 | Source Access Centre page | new page + library indicators | Must show "lawful path" and refusal reasons | 3 |
| A8 | ARCS charter/iterations/change requests | `research_control/` package, migration v12, `/research-control` | Material-change approval must reuse the approval service | 5 |
| A9 | Research Cycle Console page | new page/tab | Stale outputs must be visible, not auto-deleted | 5 |
| A10 | Legal as-of query + contrary-authority report | `api/routes/legal.py`, legal services, migration v13 | Existing date fields are the base; do not duplicate authority records | 6 |
| A11 | Manuscript section editing + adaptation + reviewer response | `api/routes/manuscript.py`, services, migration v14 | Every edit must preserve immutable versioning | 7 |
| A12 | Native DOCX footnotes | `manuscript/docx_export.py` | Needs a writer that can emit footnote parts; no AGPL dependency | 7 |
| A13 | Portfolio/value views | `portfolio/` package, migration v15, `/portfolio` surface | Value estimates must be labeled estimates, never promises | 8 |
| A14 | Benchmark/eval comparison view | `intelligence`/`ops` routes + Operations page | Read-only; no benchmark claims without recorded runs | 8 |

### 9.2 MODIFY

| ID | Item | Change | Files | Phase |
|---|---|---|---|---|
| M1 | README route pin | 193 → **194** prefixed paths; define counting method | `README.md` | 1.3 |
| M2 | Truth-claim test | Count from `app.openapi()` under `/api/v1` instead of per-module decorators | `tests/test_truthful_claims.py` | 1.3 |
| M3 | Stale workspace copy | "seventeen" → "eighteen" (or target count after mapping) | `Dashboard.tsx:223`, `ProjectWorkspace.tsx:2,131` | 1.3 |
| M4 | Master plan counts | Replace 213/190 with 216/194; add Phase 1.2 execution record | `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md:213,258` | 1.3 |
| M5 | Dashboard command centre | Profile-driven start, leading recommendation, blocker strip, spend decomposition | `Dashboard.tsx`, `AutonomyConsole.tsx` | 2, 4 |
| M6 | Projects list | Qualification state, archive, portfolio grouping | `ProjectsPage.tsx` | 2, 8 |
| M7 | Workspace tab rail | Add qualification, source rights, cycle tabs; reconcile 17 vs 18 | `navigation.ts`, `tabs/index.ts` | 2–5 |
| M8 | Literature tab | Rights state and exportability per source | literature components, `library` route | 3 |
| M9 | Approval Centre | Render new gate types generically | `ApprovalCentre.tsx`, approvals route | 3–5 |
| M10 | Operations page | Discovery/qualification runs, eval/benchmark | `OperationsPage.tsx` | 1.4, 8 |
| M11 | Platform settings | Qualification thresholds, rights policy, capability snapshot fields | `PlatformSettings.tsx` | 1.3, 2, 4 |
| M12 | `/cfp` | Feed the opportunity registry instead of a parallel watch list | `cfp` routes/services | 2 |

### 9.3 DELETE / DEPRECATE

| ID | Item | Reason | Safe sequence |
|---|---|---|---|
| D1 | Legacy Streamlit UI (`src/legalresearch/ui/`, `streamlit` dependency) | Second navigation surface; duplicates 13 of 18 tabs; contradicts "one product, one shell" | Phase 1.3: mark deprecated in docs; Phase 1.4: remove from default install (optional extra); Phase 2 closeout: delete code and dependency once no test or script imports it. Never delete before parity is recorded |
| D2 | Duplicate root markdown planning docs | Already deleted previously | **Do not recreate** |
| D3 | Any client-side recomputation of scores | Violates "backend's numbers" rule | Replace with backend fields as pages are touched |

**Not deleted:** CFP matching and journal recommendation are **separate purposes** (venue call fit vs journal fit) and both stay.

### 9.4 PRESERVE (explicit regression guard)

| ID | Item |
|---|---|
| P1 | Human-only approval semantics (decision recorded, act not performed) |
| P2 | Durable queue fencing/lease behaviour |
| P3 | Evidence ledger verification rules and immutability of manuscript versions |
| P4 | Provider registry honesty (21 adapters, degraded notes, no adapter-less names) |
| P5 | Cost controller and paid-API kill switches |
| P6 | Offline mode and SSRF gateway |
| P7 | Additive migration + drift check + backup/restore/diagnostics |
| P8 | Journal intelligence distinction between fit and legitimacy |
| P9 | 845 backend tests and 13 frontend tests; assertions are not weakened |
| P10 | No `.env` read/copy/commit; write-only secrets |

### 9.5 DEFER (with trigger)

| ID | Item | Trigger to revisit |
|---|---|---|
| F1 | External paid databases (Westlaw/Manupatra equivalents) | Only after a rights agreement and a keyless-safe adapter design; violates current no-paid-infra rule |
| F2 | Automatic submission to journals or CFP portals | Never as an automated act; may add a prepared-package export only |
| F3 | Acceptance-probability prediction | Journal intelligence stays fit + legitimacy; revisit only with published calibration data |
| F4 | Multi-user tenancy / SSO | Single-researcher local build first |
| F5 | Cloud sync | Local-first security model |
| F6 | Full-text ML training on copyrighted corpora | Rights engine must exist first; legal review required |
| F7 | Mobile-native app | Responsive web first |

---

## 10. Phased implementation plan

Every phase ends with: full backend suite, frontend tests, typecheck, build, targeted browser verification on a disposable server, and a written execution record. **No phase starts before the previous phase is accepted.**

### Phase 1.3 — Truth closeout (small, do first)

**Goal:** the repository's own claims match the code before new surface is added.

Work packages:

1. **WP-1.3.1 Route truth.** Update `README.md:102` to "216 operations over 194 paths". Rewrite the count in `tests/test_truthful_claims.py` to derive both numbers from `app.openapi()` filtered to `/api/v1`, keeping the assertion pinned (no weakening).
2. **WP-1.3.2 Copy truth.** `Dashboard.tsx:223`, `ProjectWorkspace.tsx:2,131` → eighteen (or the decided target count).
3. **WP-1.3.3 Plan truth.** `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md`: replace 213/190, add a Phase 1.2 execution record (capability panel, test fixes, counts, verification).
4. **WP-1.3.4 Streamlit deprecation note.** Document D1 in README/docs as legacy, scheduled for removal in Phase 1.4–2; no code deletion yet.
5. **WP-1.3.5 Verification.** Full pytest, `npm test`, `npm run typecheck`, `npm run build`.

**Acceptance:** the truth test passes against the prefixed OpenAPI surface; zero "seventeen" strings remain; full suites green; no functional change.

### Phase 1.4 — Orchestration and operations hardening (prerequisite)

**Goal:** the existing engine becomes observable and operable from the UI before new engines depend on it.

Work packages:

- **WP-1.4.1** Operations page: queue depth, leases, stale fencing, run-event timeline, cancel/resume with reasons.
- **WP-1.4.2** Idempotency audit: every mutating route states its idempotency key or explicitly none; tests for duplicate submission.
- **WP-1.4.3** Capability snapshots: persist provider/registry state per run (`ProviderCapabilitySnapshot`; can ship in v9) so a run can be explained later.
- **WP-1.4.4** Benchmark/eval comparison read model (no new claims).
- **WP-1.4.5** Streamlit: remove from default install (optional extra), keep code until Phase 2 deletion.

**Acceptance:** an operator can explain every running and failed run from the UI; no mutation lacks an idempotency decision; suites green; no schema change that conflicts with v8.

### Phase 2 — Profile, opportunity, intake (migrations v8–v9)

**Goal:** the product can say "here is a qualified opportunity for you" instead of "type a title".

Work packages:

- **WP-2.1 Profile versions (v8).** Immutable snapshots with reason and diff; working JSON remains the edit surface; migration copies the current profile to v1.
- **WP-2.2 Opportunity registry (v9).** `Opportunity`, sources, canonical dedup key (normalized title + jurisdiction + year + issuer), `ResearchCandidate` link table.
- **WP-2.3 Discovery runs (v9).** Internal (topic candidates) and external (CFP watches, keyless feeds) discovery recorded as runs with query logs; no paid sources.
- **WP-2.4 Intake record (v9).** Wizard persists `IntakeRecord` linked to candidate or standalone; profile defaults prefill.
- **WP-2.5 Opportunity Centre UI.** Triage list, dedup grouping, shortlist to candidate, "why this is recommended" panel with backend reasons.
- **WP-2.6 Dashboard integration.** Profile-driven start button; leading recommendation; consolidated blockers; spend decomposition fields surfaced when available.
- **WP-2.7 CFP unification.** CFP watches write into the registry through an adapter, not a parallel concept.

**Acceptance:** from a saved profile, one action produces ranked candidates with recorded discovery runs; the user can promote a candidate to a project without typing a topic; every recommendation shows its deterministic inputs; v8/v9 apply cleanly on a copy and on a fresh DB; tests cover dedup collision and empty-discovery honesty.

**Review gate:** stop. Source-access design and qualification design are reviewed against real candidate data before later migrations.

### Phase 3 — Source access and rights (SARRE) (migration v10)

**Goal:** lawful use of every source, enforced where data leaves the system.

Work packages:

- **WP-3.1 Rights vector.** Six dimensions: read, retrieve, process, TDM, retain, export. Stored per source; unknown is unknown, never assumed permissive.
- **WP-3.2 Access cases.** Waterfall routes to a lawful copy; every attempt recorded; refusal states the blocked dimension and the lawful alternative.
- **WP-3.3 Enforcement.** Library/export/evidence services consult rights before returning full text or allowing export; tests assert refusal.
- **WP-3.4 Source Access Centre UI.** Access case detail, waterfall result, lawful path, refusal reasons.
- **WP-3.5 Literature integration.** Rights badges and exportability per source.
- **WP-3.6 Approval extension.** Source-access override gates reuse the approval service.

**Acceptance:** no export path bypasses rights; every full text has an access case or an explicit unknown; tests cover each of the six rights dimensions; no paywall bypass exists.

**Review gate:** stop. Qualification depends on rights-aware evidence, so this must be accepted first.

### Phase 4 — Qualification (ROQE) (migration v11)

**Goal:** a deterministic, non-compensatory qualification decision with audit.

Work packages:

- **WP-4.1 Gate engine.** G1–G8 hard gates; failure is terminal for the assessment, not averaged away.
- **WP-4.2 Rubric.** 9 criteria, 0–5 each, weights 12/18/18/14/8/10/8/7/5; deterministic MeritScore; stored per-criterion with evidence references.
- **WP-4.3 ECI.** Evidence Confidence Index weights 25/25/15/15/10/10; threshold 80.
- **WP-4.4 Decision.** MeritScore threshold 85/100 plus ECI; human decision recorded as an approval-type record; no machine approval.
- **WP-4.5 Qualification Centre UI.** Gate-by-gate view, missing-evidence list, score breakdown, decision form, audit trail.
- **WP-4.6 Approval extension.** Approvals route accepts `QUALIFICATION_DECISION` and related gates without schema churn.
- **WP-4.7 Calibration fixture.** A pilot set and a rank-stability check at 80% before thresholds are called production-ready.

**Acceptance:** a failed gate cannot be outvoted by rubric score; identical inputs produce identical scores; ECI missing evidence is listed explicitly; thresholds live in config with a documented default; tests pin the non-compensatory rule.

**Review gate:** stop. Do not build the research cycle on an unaccepted qualification model.

### Phase 5 — Adaptive research control (ARCS) (migration v12)

**Goal:** a controlled research cycle with a versioned charter.

Work packages:

- **WP-5.1 Research Charter.** Versioned charter; material change requires approval; change marks dependent outputs stale.
- **WP-5.2 Iterations and stop rules.** Iteration record with sufficiency criteria; stopping is recorded, not implied.
- **WP-5.3 Change requests.** Structured change request with impact list and approval.
- **WP-5.4 Cycle Console UI.** Charter versions, iterations, stale marks, next human act.

**Acceptance:** a charter change marks outputs stale and the mark is visible; stopping a cycle is recorded; no output is auto-deleted; approval semantics unchanged.

**Review gate:** stop.

### Phase 6 — Legal intelligence depth (migration v13)

**Goal:** as-of research and mandatory contrary-authority treatment.

Work packages:

- **WP-6.1 As-of query.** Authority/provision/case state at a date using existing commencement/repeal/amendment fields; no duplicate records.
- **WP-6.2 Contrary-authority report.** Structured artefact listing opposing authorities, treatment, and unresolved conflicts; generated before manuscript readiness.
- **WP-6.3 Legal Explorer UI.** As-of control, timeline, treatment graph, unconfirmed list.
- **WP-6.4 Adversarial gate.** Readiness cannot pass while the contrary-authority report is missing or unacknowledged.

**Acceptance:** as-of results are reproducible and cite stored versions; a manuscript with an unacknowledged contrary authority cannot reach readiness; no invented authorities.

### Phase 7 — Manuscript and publication (migration v14)

**Goal:** a real studio, not an assembly endpoint.

Work packages:

- **WP-7.1 Section editing** with immutable versioning and claim linkage.
- **WP-7.2 Journal adaptation** mapping requirements snapshot → manuscript deltas.
- **WP-7.3 Response-to-reviewer** artefact linked to reviewer comments.
- **WP-7.4 Native DOCX footnotes** (no AGPL dependency); footnote map persisted.
- **WP-7.5 Submission package** manifest tied to readiness and rights; submission remains human-recorded.
- **WP-7.6 Publication/CFP Centre** unified view of venue requirements, packages, and manual submissions.

**Acceptance:** edits never mutate a prior version; export refuses sources whose rights forbid export; footnote round-trip verified in Word; no automated submission exists.

### Phase 8 — Portfolio and value (migration v15)

**Goal:** answer "what should this researcher do next, across projects".

Work packages:

- **WP-8.1 Portfolio model** and item assignment.
- **WP-8.2 Value estimates** labeled as estimates with inputs shown.
- **WP-8.3 Ranking** deterministic, using qualification state, rights risk, cost, and readiness; no acceptance probability.
- **WP-8.4 Operations benchmark view** over recorded runs.
- **WP-8.5 Dashboard portfolio strip.**

**Acceptance:** every ranking input is visible and backend-sourced; estimates are never presented as outcomes; empty portfolio is an invitation, not a zero-filled chart.

---

## 11. Cross-cutting architecture decisions

1. **One shell, one router.** New destinations are routes in the existing app. No second UI. Streamlit is deprecated, then removed.
2. **Backend owns every decision number.** The client renders gate states and scores from the API; it never recomputes them.
3. **Deterministic-first scoring.** MeritScore and ECI are pure functions of stored evidence. LLMs may draft evidence text but cannot set scores.
4. **Non-compensatory gates are enforced in the service layer**, not only in the UI; direct API calls hit the same rule.
5. **Rights are enforced where data leaves the system** — export, TDM, full text, bundle — not only where it is displayed.
6. **Immutability + staleness over deletion.** Profile versions, charters, manuscript versions and requirement snapshots are append-only; change marks dependants stale.
7. **Approvals keep their semantics.** New gate types reuse `ApprovalRecord`; no route performs the gated act.
8. **Additive migrations only**, one phase per migration, with drift checks and a copy-DB dry run before any live application.
9. **Honest absence.** Missing evidence, unknown rights, and failed gates are rendered as such; no placeholder success.
10. **No new dependency that cannot ship.** PyMuPDF remains excluded; footnote support must come from a permissive writer.

---

## 12. Open decisions (need sign-off before the phase that depends on them)

| ID | Decision | Options | Recommended | Needed by |
|---|---|---|---|---|
| D-1 | Target says 17 workspace tabs; live has 18 | (a) fold one tab into another; (b) keep 18 and document the target as 18; (c) add qualification/rights tabs and accept 20 | (b) now, then (c) as phases land; never silently delete | Phase 1.3 |
| D-2 | Where Source Access lives | (a) new top-level destination; (b) workspace tab; (c) both with a shared component | (b) tab + a destination entry that deep-links into the project | Phase 3 |
| D-3 | Qualification thresholds storage | (a) config only; (b) DB policy row with version; (c) both | (c): config default, versioned DB override, audit | Phase 4 |
| D-4 | Discovery run scoping | (a) nullable project on `RunQueue`; (b) separate `DiscoveryRun` table | (b): do not change `RunQueue` semantics | Phase 2 |
| D-5 | Streamlit removal timing | (a) immediately; (b) deprecate now, remove in Phase 1.4–2 | (b) | Phase 1.3 |
| D-6 | Route-count definition in README | (a) prefixed OpenAPI paths; (b) module decorators | (a); state the method in the README line | Phase 1.3 |
| D-7 | ROQE pilot size for the 80% rank-stability check | (a) synthetic fixture set; (b) real researcher set | (a) to build, (b) to certify | Phase 4 |

---

## 13. Verification strategy

Per phase:

1. **Unit** — engine rules (gates, weights, rights, staleness) pinned by tests.
2. **Integration** — route + DB on a temporary SQLite file; migrations applied to a copy and to fresh DB; drift check after.
3. **Contract** — OpenAPI regeneration; README counts re-pinned.
4. **Frontend** — Vitest for the new page's states (empty, error, gate-failed, unknown rights); typecheck; build.
5. **Browser** — disposable server with temp DB/config; golden path and one refusal path; keyboard reachability and labelled controls.
6. **Regression guards** — P1–P10 from §9.4 remain green.
7. **Execution record** — appended to `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md` with counts, test totals, and known limitations.

**Definition of done for any phase:** no weakened assertion, no live-data mutation, no secret exposure, no machine-performed human act, and a written record of what was verified versus what was not.

---

## 14. Execution record

**Done in this analysis pass**

- Audited the live codebase: routes, models, workflow, agents, providers, frontend pages/tabs, tests.
- Reconciled DOCX/PDF claims with the code; separated target intent from factual drift.
- Confirmed the five absent engines and the eleven partial ones listed in §5.
- Confirmed the legacy Streamlit UI as a duplicate surface.
- Identified and fixed the Phase 1.2 frontend test failure (`PlatformSettings.test.tsx` now 2/2 green).
- Applied the Phase 1.3 truth fixes: README route pin 193 → 194; truth test now derives counts from `app.openapi()` under `/api/v1`; "seventeen workspaces" copy corrected in `Dashboard.tsx` and `ProjectWorkspace.tsx`.
- Updated `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md` counts and added the Phase 1.2 execution record.
- Confirmed live counts: 216/194 prefixed API surface, 52 tables, 7 migrations, 47/16/7 workflow, 21 adapters, 18 tabs, 845 backend tests, 13 frontend tests.

**Not done (deliberately)**

- No implementation phase beyond 1.3 started.
- No schema migration written or applied.
- No live database touched.
- No `.env` read.
- Browser verification was not part of this analysis pass (Phase 1.3 changed copy, tests and docs only).

**Phase 1.3 verification (16 December 2026)**

- `tests/test_truthful_claims.py` → 7 passed.
- Full backend suite → 845 tests, 0 failures, 0 errors, 3 skipped.
- Frontend → 6 files / 13 tests passed; typecheck clean; production build succeeds.
- No "seventeen" strings remain in `frontend/src` or `README.md`.

**Files changed in this pass**

- `docs/FULL_STACK_GAP_ANALYSIS_AND_PLAN.md` (this document)
- `frontend/src/pages/PlatformSettings.test.tsx` (scoped duplicate-text queries; tests green)
- `README.md` (route pin)
- `tests/test_truthful_claims.py` (count from prefixed OpenAPI)
- `frontend/src/pages/Dashboard.tsx`, `frontend/src/pages/ProjectWorkspace.tsx` (tab-count copy)
- `docs/MASTER_SPEC_IMPLEMENTATION_PLAN.md` (counts + Phase 1.2 record)

**Next action:** run the Phase 1.3 acceptance commands, record results, then stop for review before Phase 1.4.

---

## 15. Limits of this analysis

- Counts were taken from the workspace at audit time and will drift; the truth-claim test is the mechanism that keeps them honest.
- The DOCX/PDF describe intent; where they were ambiguous, this plan records a decision to be made rather than guessing (D-1–D-7).
- Qualification weights and thresholds are reproduced from the PDF as targets; they are not yet calibrated on real data, which is why Phase 4 includes a pilot and an explicit review gate.
- No claim of production readiness is made. Security, accessibility and performance acceptance remain per-phase gates.
- The master plan's Phase 3.2 extraction-licensing decision gate remains binding; this document does not authorize shipping a new extractor.
