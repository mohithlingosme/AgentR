# 10 — Product Requirements: Legal-Academic Research Paper Factory

**Product:** LexResearch AI v1.3.0 → v2 target
**Date:** 2026-12-13
**Status:** requirements for planning only; no implementation authorised by this document.

---

## 1. Product statement

LexResearch AI is a local-first workstation that takes a legal research idea through topic selection, protocol, literature and authority collection, evidence-ledger construction, manuscript drafting, journal selection and a locally generated submission package — with a human owning every decision that asserts truth, novelty, venue choice, contact, submission or payment.

The target is **not** an autonomous publisher. It is an **autonomous research factory with human quality gates**: the machine may do the labour, but it may not sign the claim, the manuscript, the editor email or the payment.

Within that boundary, the product may also plan several honest derivative outputs from one research effort, record financial and recognition opportunities with their sources, and show a portfolio and CV built from confirmed rows. It may not invent a prospect, treat an estimate as income, buy recognition, or perform the application or payment act.

---

## 2. Users and jobs

| Persona | Situation | Primary job | What success looks like |
|---|---|---|---|
| **Law student author** | One or two papers, limited time, limited budget | Turn a seminar idea into a submittable manuscript | A complete package with every claim traceable and every gate explainable |
| **Early-career academic** | Multiple projects, supervisor and institutional deadlines | Run several papers in parallel without losing evidence provenance | Project dashboard shows next human action for each project |
| **Supervisor / reviewer** | Must judge whether the work is real | Inspect evidence, pinpoints and verification states | Can reject an unsupported claim without reading code |
| **Methods-conscious researcher** | Cares about reproducibility | Re-run searches, see query strings and screening decisions | Methods section reconstructable from stored records |
| **Operator** | Installs, configures keys, owns the data | Keep credentials local and spend at zero | No secret in source; no chargeable call without approval |

**Explicit non-user:** a person who wants the software to submit to a journal, email an editor, or pay an APC. The product refuses that job.

---

## 3. Functional requirements

Priority: **P0** = required for a trustworthy multi-project release; **P1** = required for a credible paper factory; **P2** = valuable, can follow.

### 3.1 Project and lifecycle

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-001 | Create, list, open and archive multiple projects without cross-contamination of evidence or settings | P0 | verified CRUD; no archive/queue view |
| PR-002 | Each project exposes one next human action, computed from gate and task state | P0 | partial: console shows next action |
| PR-003 | A cross-project work queue shows position, state, priority and pause/resume | P1 | missing |
| PR-004 | A decision inbox unifies approvals and directed-flow decisions | P1 | partial/split |
| PR-005 | Deadlines and reminders are visible without opening a single project | P2 | missing |
| PR-006 | Audit history is browsable per project | P2 | missing (rows written, no route) |

### 3.2 Research execution

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-010 | A run survives app restart without duplicate execution | P0 | partial: parks PAUSED; no claim |
| PR-011 | Two processes sharing the DB cannot execute the same task | P0 | missing |
| PR-012 | Each step has a bounded wall-clock timeout and a recorded failure reason | P1 | missing |
| PR-013 | Runs can be paused/resumed per project and globally | P1 | per project only |
| PR-014 | Steps report truthful terminal states (`COMPLETED`/`SKIPPED`/`FAILED`/`BLOCKED`) | P1 | broken for S20/S34 |
| PR-015 | Conditional gates (A03 disputes, human subjects, external upload) appear in gate inventory and UI | P1 | partial/invisible |
| PR-016 | Work continues offline for deterministic steps and refuses external steps honestly | P0 | verified |

### 3.3 Sources and evidence

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-020 | Every source records canonical URL, retrieval time, status and access basis | P0 | verified in ledger/providers |
| PR-021 | Every claim has provenance, locator and verification state; no silent verification | P0 | verified |
| PR-022 | Claims can only be marked verified by a human, with recorded actor and time | P0 | verified |
| PR-023 | Scanned PDFs produce an explicit "needs OCR / cannot verify" state, never a guess | P1 | partial: inconclusive only |
| PR-024 | OCR (local, offline) can produce text with page locators for user-supplied scans | P2 | missing |
| PR-025 | Quotes are checked against the extracted source; mismatches are surfaced | P1 | verified for text sources |
| PR-026 | Legal status, amendment and commencement remain human-confirmed | P0 | verified by design |
| PR-027 | No paywall, CAPTCHA, 403 or robots restriction is circumvented | P0 | verified by design |

### 3.4 Citation and manuscript

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-030 | Citation markers resolve only from ledger records | P0 | verified |
| PR-031 | Missing reference, unsupported claim, missing pinpoint and unverified authority are itemised before export | P0 | verified structurally |
| PR-032 | The writer can export DOCX with true Word footnotes | P0 | missing (endnotes only) |
| PR-033 | The writer can export a PDF from the Manuscript surface | P1 | disconnected |
| PR-034 | At least OSCOLA and Bluebook formatting is applied from a CSL-style definition | P1 | note text only |
| PR-035 | A journal-specific house style can be applied without hand-editing | P2 | missing |
| PR-036 | Anonymised manuscript and cover letter can be generated as a package | P1 | partial |
| PR-037 | Originality is reported as local-corpus similarity, never as plagiarism-free certification | P0 | verified |
| PR-038 | A peer-review report is labelled machine-derived and never returns "accept" | P0 | verified |

### 3.5 Journals and publication

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-040 | Journal candidates are scored with stated factors and caveats | P1 | verified |
| PR-041 | Indexing claims are verified only against a real record; otherwise "not checked" | P0 | verified for DOAJ/Crossref; manual stubs |
| PR-042 | UGC-CARE, Scopus, WoS and SSCI are shown as manual checks, never inferred | P0 | verified |
| PR-043 | A submission package is generated locally with a manifest | P1 | verified |
| PR-044 | The product never submits, emails an editor, or pays | P0 | verified |
| PR-045 | A human can record that they submitted and track the outcome | P1 | partial: recording exists; no timeline |
| PR-046 | Editorial status history and revision deadlines can be tracked | P2 | missing |

### 3.6 Value maximisation (financial, recognition, portfolio)

Source: [13_VALUE_MAXIMISATION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/13_VALUE_MAXIMISATION_ENGINE.md).
The product may maximise legitimate value from one research effort; it may not buy recognition,
invent prospects or perform the outbound act.

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-060 | A financial/recognition opportunity register records type, organiser, eligibility, deadline, amount as stated, expenses, IP terms, source URL and check date; unstated fields stay unknown | P1 | missing (CFP model partial, no finance fields) |
| PR-061 | Opportunities are assessed against explicit criteria, weights and mandatory thresholds, with immutable assessment history and documented reasoning | P1 | missing |
| PR-062 | Portfolio classes A–E are proposed by the machine and chosen by a human, with rationale | P1 | missing |
| PR-063 | A portfolio dashboard derives metrics from stored rows and separates `MEASURED`, `REPORTED`, `ESTIMATED` and `CONFIRMED` values | P1 | missing |
| PR-064 | Every research project can plan multiple derivative outputs, each with a distinct audience, purpose and contribution | P1 | missing |
| PR-065 | A publication/copyright overlap register records prior-publication, licence and disclosure terms per output and venue | P1 | missing (journal policies only) |
| PR-066 | An output cannot be marked ready while its overlap check is unchecked or conflicting; simultaneous submission is never automated | P0 | missing |
| PR-067 | The machine may estimate probability and expected net value; only a human may confirm income, a grant, a royalty or a publication outcome | P0 | missing |
| PR-068 | A profile/CV is assembled only from evidenced or human-confirmed entries; drafts and submissions are never printed as published | P1 | missing |
| PR-069 | The machine may prepare application material and a deadline/expense checklist; it may not submit, contact, accept terms or pay | P0 | missing (journal submission refusals verified) |
| PR-070 | Opportunity discovery uses reviewed free official sources or manual entry only; no login/CAPTCHA/paywall bypass and no paid database | P1 | missing |
| PR-071 | Every financial estimate shows its inputs, assumptions, currency and unknowns; a missing amount is never rendered as zero | P0 | missing |
| PR-072 | Value scoring cannot override the originality, methodology, evidence, legal-accuracy or ethics thresholds | P0 | missing |
| PR-073 | Every assessment, override, pursuit decision, application record and confirmation is audited with actor and time | P1 | missing |

### 3.7 Scholarly acquisition

Source: [45_SCHOLARLY_ACQUISITION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/45_SCHOLARLY_ACQUISITION_ENGINE.md).
Discovery may be broad; retrieval is limited to what is open, licensed or user-supplied.

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-074 | Every provider exposes a capability/access manifest (access class, official API, metadata/abstract/fulltext/TDM support, key or entitlement need, live-verification state) and the UI matches it | P1 | missing (adapter attributes partial) |
| PR-075 | Works are identified by exact DOI/repository id, or title+year+first author; a title-only similarity is flagged, never merged; every provider record is retained | P1 | partial (dedupe by key, no version/instance layer) |
| PR-076 | Each asset carries one access state (metadata-only, abstract, OA full text, licensed, user-imported, restricted, failed, unverified); an abstract or preview is never counted as full text | P1 | partial (`RetrievalAccess` only) |
| PR-077 | A resolver verifies asset identity (DOI or title+year+author) and licence/entitlement before storing; a mismatch or failure is recorded, not stored as the work | P1 | missing |
| PR-078 | The system never bypasses a paywall, login, CAPTCHA, rate limit or download limit, never reuses cookies/proxies to impersonate a user, and never stealth-scrapes | P0 | policy only; no code path |
| PR-079 | Any licensed retrieval requires an active entitlement and licence record; retention/deletion is scheduled and audited, and a licence breach is refused before the call | P1 | missing |
| PR-080 | RIS, BibTeX, EndNote XML, NBIB and CSV imports parse with per-row rejection reasons; malformed rows never silently disappear | P1 | missing |
| PR-081 | OAI-PMH and ETag/Last-Modified incremental harvest is opt-in per project, queue-backed, quota- and disk-bounded, with no always-on global crawler | P2 | missing |
| PR-082 | Backward/forward/related citation snowballing records its discovery method; coverage and saturation are reported as inputs, never as "research complete" | P2 | partial (citation map exists) |
| PR-083 | A judgment or statute cannot be stored as an academic article; primary legal authority and scholarly literature stay separate | P0 | partial (`SourceKind`/`SourceType`) |
| PR-084 | The library UI shows provenance, version, licence, access state and verification state per item, and filters on them | P2 | missing |

### 3.8 Operations and trust

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-050 | Paid APIs are off by default; a paid call requires explicit human approval within a per-project ceiling | P0 | verified with loopholes |
| PR-051 | No secret is stored in source; operator owns credentials | P0 | verified |
| PR-052 | Backups do not omit uploads or research records by default | P1 | verified |
| PR-053 | Migrations are additive and refuse destructive statements | P0 | verified |
| PR-054 | Every mutating request is audited | P1 | verified (write side) |
| PR-055 | A user can see what a run cost, what it fetched and what is unverified | P1 | partial: run report exists |
| PR-056 | The desktop build is signed and installable on a clean Windows machine | P1 | missing/untested |

### 3.9 Definitive vision completion

Source: [46_DEFINITIVE_VISION_TRACEABILITY.md](file:///C:/Users/mohit/Desktop/agent_r/planning/46_DEFINITIVE_VISION_TRACEABILITY.md).

| ID | Requirement | Priority | Current state |
|---|---|---|---|
| PR-085 | `VIS-01` One action starts research without a mandatory topic, domain, methodology, journal or database; it creates a default project and enqueues S01 | P1 | missing |
| PR-086 | `VIS-02` Opportunity monitoring is opt-in, scheduled through the durable queue, and writes candidates only with a source URL and check date | P2 | missing |
| PR-087 | `VIS-03` Topic selection records rationale, checks cross-project duplication/overlap, and revisits a topic when material law changes | P1 | partial (model only) |
| PR-088 | `VIS-04` A statutory provision can be read as at a date; versions, commencement, amendment and repeal are explicit, and unknown applicability is refused rather than guessed | P1 | partial (instrument dates only) |
| PR-089 | `VIS-05` Commentary, digests and treatises are recorded with author, publisher, edition, year and page, and can never satisfy a binding-authority requirement | P1 | partial (types only) |
| PR-090 | `VIS-06` Subsequent judicial treatment is harvested where accessible, typed, paragraph-located, and guarded by court/bench hierarchy; good-law status is never asserted without evidence | P1 | partial (per-case fields) |
| PR-091 | `VIS-07` Every substantive question carries an adversarial contrary-authority report that states what was searched and what was not found | P1 | missing |
| PR-092 | `VIS-08` A journal-adapted article is derived from, but does not replace, the master paper; the outlet requirement checklist and all supporting artefacts are part of the package | P1 | partial |
| PR-093 | `VIS-09` Nine review reports exist; `NOT_READY`, `MAJOR`, `MINOR` and `SUBMISSION_READY` are explicit; a failed mandatory check overrides any score; human approval is required | P1 | partial |
| PR-094 | `VIS-10` One command-centre view separates actual, pending and estimated states and traces every number to stored rows | P2 | partial |
| PR-095 | `VIS-11` The ultimate end-to-end vision test runs on real sources with a recorded artefact; mocked or fixture-only runs are labelled and never counted | P0 | not tested |

---

## 4. Non-functional requirements

| ID | Requirement | Target | Current |
|---|---|---|---|
| NFR-001 | Local-first | All research records and manuscript text stay on the workstation unless a human authorises external model use | met |
| NFR-002 | Offline behaviour | Deterministic pipeline and all reads work offline; external steps skip with a reason | met |
| NFR-003 | Durability | A killed process loses at most one step's work and never duplicates a completed step | not met |
| NFR-004 | Concurrency | One active run per project; safe behaviour with two processes | not met |
| NFR-005 | Performance | 679-test suite under 3 minutes; UI tab switch under 300 ms on the reference machine | suite ~136 s; UI unmeasured |
| NFR-006 | Storage | SQLite under 1 GB for 10 projects and 2,000 sources | unmeasured |
| NFR-007 | Accessibility | WCAG 2.2 AA for primary flows, keyboard-only operation | untested |
| NFR-008 | Security | No SSRF to loopback/private ranges from user-supplied URLs | not met |
| NFR-009 | Reproducibility | Every search and screening decision reconstructable from stored rows | met in design |
| NFR-010 | Honesty | No fabricated citation, provision, judgment, quote, pinpoint or index status | enforced in code |
| NFR-011 | Localisation | English UI; Indian legal citation conventions | met |
| NFR-012 | Installability | Signed installer, upgrade path preserving data, uninstall that does not delete research | not met |
| NFR-013 | Value integrity | No opportunity amount, income, award, acceptance or CV entry is `CONFIRMED` without a named human and a source; estimates are labelled and never treated as income | not met |
| NFR-014 | Acquisition integrity | No provider is shown as live-integrated without a probe artifact; no licensed asset exists without an entitlement; no credential in DB, log or prompt; storage and retention are bounded and audited | not met |

---

## 5. Product principles (binding)

1. **Human truth, machine labour.** A machine may propose; only a named human may assert.
2. **No claim without a locator.** If the text cannot be located, the claim is unsupported.
3. **No certificate.** Originality is a similarity report, not a guarantee.
4. **No outbound act.** Draft, package, and stop.
5. **No hidden spend.** Paid is off; approval is explicit; the ledger records the human.
6. **No invented source.** A blocked provider is reported blocked.
7. **Additive data.** Never delete a source, manuscript version or research record.
8. **Local text stays local.** External model use is an explicit, gated act.
9. **One meaning per status.** A skipped step must not read as completed.
10. **The operator owns the keys.** The product never ships a credential.
11. **An estimate is not income.** Probability-weighted value is labelled and never blended with confirmed money.
12. **No purchased recognition.** No fee buys an index entry, citation, award or acceptance.
13. **One effort, many honest outputs.** Derivatives must be distinct, disclosed and checked against venue policy.

---

## 6. Out of scope

- automatic journal submission, editor email, or payment;
- plagiarism certification or a guarantee of originality;
- legal advice or a claim that an interpretation is correct;
- bypassing paywalls, CAPTCHAs, 403s or robots restrictions;
- multi-tenant cloud collaboration in this release;
- replacing Word or a reference manager;
- indexing verification for UGC-CARE/Scopus/WoS/SSCI without an authoritative record;
- claims of production readiness without Windows installation and live-journey tests;
- purchasing indexing, citations, awards or guaranteed acceptance;
- predatory or pay-to-publish venue recommendations;
- financial, investment, tax or legal advice, or any guarantee of income;
- automatic grant, fellowship, award or commission applications;
- treating an estimate or probability as a confirmed financial result.

---

## 7. Release acceptance themes

A release may be described as "credible multi-project paper factory" only when:

1. Two processes cannot double-execute a task (PR-011).
2. A killed process resumes without human intervention or duplicate work (PR-010).
3. Every gate, including conditional ones, is visible and blocks what it claims to block (PR-015).
4. DOCX has true footnotes and PDF is exportable from the Manuscript tab (PR-032, PR-033).
5. The submission package is generated locally and still cannot be transmitted (PR-043, PR-044).
6. The frontend has automated smoke, accessibility and regression tests (NFR-007).
7. A clean Windows install, upgrade and uninstall are demonstrated (NFR-012).
8. No documentation claims a capability the code does not have (PR-014, and the drift register in `01_REPOSITORY_AUDIT.md`).
9. Confirmed income, reported pending income and estimated opportunity value are visibly separate, and every value/recognition claim traces to a source (PR-063, PR-067, PR-071).
10. No derivative output can be marked ready with an unchecked or conflicting overlap record, and no profile entry prints a draft as published (PR-066, PR-068).

Anything less may be a useful internal build. It is not the target product.
