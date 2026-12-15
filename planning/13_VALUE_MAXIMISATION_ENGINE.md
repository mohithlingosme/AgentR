# 13 — Value Maximisation Engine

**Source:** operator brief attached 2026-12-13, "Value Maximisation Engine — Financial Return,
Scholarly Recognition and Research Output".
**Status:** planning only. No table, route, screen or agent in this document exists.
**Scope:** define how LexResearch AI can maximise legitimate value from one research effort
without weakening any existing research-integrity, spending or human-gate rule.

---

## 1. Interpretation and one direct conflict

The brief asks the product to operate as an "autonomous intellectual-work and
scholarly-publication business engine" with three outcomes:

| Outcome | What the product may do | What it may never do |
|---|---|---|
| A. Financial value | discover, record and score opportunities; estimate value with visible assumptions; prepare application material | submit an application, accept terms, contact an organisation, pay a fee, or state that income is received |
| B. Recognition | discover venues and awards; verify what can be verified; build a portfolio and CV from evidence | fabricate indexing, citations, awards, affiliations, degrees or acceptance |
| C. Research output | plan multiple distinct derivative outputs; check overlap and disclosure; track their real status | present a draft as published, or republish the same article as if it were new work |

**Direct conflict to resolve in favour of the existing product rule.** The brief's acceptance
test says the system "independently discovers and selects a strong legal research topic".
LexResearch AI already has a `TOPIC_SELECTION` human gate and the binding principle "human
truth, machine labour" ([10_PRODUCT_REQUIREMENTS.md](file:///C:/Users/mohit/Desktop/agent_r/planning/10_PRODUCT_REQUIREMENTS.md) §5;
[12_AUTONOMY_GATE_MATRIX.md](file:///C:/Users/mohit/Desktop/agent_r/planning/12_AUTONOMY_GATE_MATRIX.md) §2.3).
The machine may **discover, score and recommend** a topic autonomously; a named human still
**selects** it. The same applies to opportunity pursuit, venue choice, publication status and
income. A version that removes this gate is out of scope regardless of the value it promises.

The brief is also not investment, tax or legal advice. The product records estimates and their
method; it does not promise a return.

---

## 2. Current state (verified)

| Capability | Evidence | Status |
|---|---|---|
| Project-scoped call/venue opportunity record with organiser, eligibility, fees, deadlines, evidence and `unknown_fields` | [models_cfp.py:21-80](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_cfp.py#L21-L80) | verified model; no dedicated UI |
| CFP feed/watch records | [models_cfp.py:83+](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_cfp.py#L83) | verified model |
| Journal candidate, requirements snapshots, legitimacy state, APC fields, indexing claims/checks | [models_output.py:134-225](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_output.py#L134-L225) | verified |
| Prepared submission package, never auto-sent | [models_output.py:228-267](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_output.py#L228-L267) | verified; routes return 409 |
| Index integrity: indexing claims cannot become VERIFIED without an authoritative record | `journals/legitimacy.py`; `legitimacy.py:1062` raises `PermissionError` | verified by design |
| Local-corpus originality report; no certificate | `manuscript/export.py:72` posture | verified |
| One manuscript per project with version history and sections | [models_output.py:18-64](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/db/models_output.py#L18-L64) | verified |
| Financial opportunity register | none | **missing** |
| Weighted value assessment and probability reasoning | none | **missing** |
| Portfolio classification A–E and dashboard | none | **missing** |
| Derivative-output plan and overlap/copyright register | none | **missing** |
| Publication CV / profile entries | none | **missing** |
| Time or effort log for revenue-per-hour | none | **missing** |
| Opportunity/portfolio frontend | no `CFP` UI; no portfolio route | **missing** |

No code exists for financial opportunity discovery, probability estimation, portfolio scoring,
derivative-output planning, overlap checks or CV assembly. Do not infer them from the CFP model.

---

## 3. Design principle: extend, do not duplicate

The brief asks for a financial opportunity register, a publication/copyright overlap register
and a portfolio dashboard. The repository already has the first two *concepts* in partial form:

| Requested register | Existing base | Decision |
|---|---|---|
| opportunity register | `cfp_opportunities` (calls, conferences, chapters, competitions) | **extend** with value and finance fields; do not add a second opportunities table |
| publication/copyright overlap register | `journals` policies, `journal_requirements`, `publication_submissions` | **extend** with explicit output-overlap checks; do not add a second journal table |
| portfolio dashboard | `research_projects`, `manuscript_versions`, `publication_submissions`, `journals`, `api_usage` | **derive** from stored rows plus a small metric-observation table |
| publication CV | none | **new** `profile_entries`, because a CV is not a manuscript and must not be inferred from one |

This mirrors the queue decision in [22_DATABASE_MIGRATION_PLAN.md](file:///C:/Users/mohit/Desktop/agent_r/planning/22_DATABASE_MIGRATION_PLAN.md):
one canonical row per concept, additive columns, history tables only where history is needed.

---

## 4. Opportunity model

### 4.1 What counts as an opportunity

| Type | Examples | Default base |
|---|---|---|
| `JOURNAL_ARTICLE` | peer-reviewed law review, interdisciplinary journal | `journals` |
| `CALL_FOR_PAPERS` | special issue, edited collection, conference | `cfp_opportunities` |
| `GRANT` | research grant, project funding | `cfp_opportunities` extended |
| `FELLOWSHIP` | visiting researcher, residential fellowship | `cfp_opportunities` extended |
| `COMMISSION` | paid research report, regulatory study | `cfp_opportunities` extended |
| `AWARD` | essay prize, early-career award | `cfp_opportunities` extended |
| `BOOK` | monograph proposal, chapter call, royalties | `cfp_opportunities` extended |
| `POLICY` | think-tank, parliamentary or regulator contribution | `cfp_opportunities` extended |
| `LICENSING` | dataset, software or tool licence | `cfp_opportunities` extended |

`JOURNAL_ARTICLE` stays in `journals`; every other type uses the CFP row so that one code
path records organiser, eligibility, deadline, source evidence and unknowns.

### 4.2 Fields required on every opportunity

- official source URL and `last_checked_at`;
- eligibility text, with `unknown_fields` naming what the page did not state;
- amount **as text**, plus a normalised numeric value only when a currency and amount are explicit;
- application deadline and timezone, or `unknown`;
- effort and direct-expense notes, both optional and never guessed;
- IP/licence conditions;
- verification state: `UNCHECKED`, `EVIDENCE_RECORDED`, `EXPIRED`, `BLOCKED`;
- a human-readable reason for every state.

**No amount is inferred.** "Funding available" without a figure is stored as text, and the
numeric value remains null. An unknown amount is rendered "not stated", never ₹0.

### 4.3 Proposed additive columns on `cfp_opportunities` (schema v7)

| Column | Type | Purpose |
|---|---|---|
| `value_class` | TEXT default `''` | `FINANCIAL`, `RECOGNITION`, `DUAL`, `FOUNDATION`, `RAPID` |
| `payment_basis` | TEXT default `''` | `DIRECT_INCOME`, `FUTURE_INCOME`, `INDIRECT`, `COST` |
| `amount_text` | TEXT default `''` | verbatim amount/prize/funding statement |
| `amount_inr` | REAL nullable | normalised only when explicit and convertible |
| `currency` | TEXT default `''` | source currency |
| `direct_expenses_text` | TEXT default `''` | stated or user-entered costs only |
| `ip_terms` | TEXT default `''` | copyright, licence, moral-rights or work-for-hire terms |
| `application_url` | TEXT default `''` | official application route, recorded not automated |
| `probability` | REAL nullable | 0–1 estimate; null when no defensible basis |
| `probability_basis` | TEXT default `''` | documented reasoning; never a promise |
| `expected_net_inr` | REAL nullable | probability × amount − stated expenses; null if amount unknown |
| `assessment_state` | TEXT default `'UNASSESSED'` | `UNASSESSED`, `MACHINE_ASSESSED`, `HUMAN_REVIEWED` |

All are nullable/defaulted, so existing CFP rows remain valid. No existing column is renamed.

### 4.4 Assessment history (new table)

`opportunity_assessments` stores one immutable row per assessment, because weights and
reasoning change and a dashboard must show what was believed on which date.

```
id, project_id, opportunity_id,
method_version, weights_json, criteria_json,
threshold_state, probability, expected_net_inr,
rationale, assessed_by ('machine'|user), created_at
```

A later assessment never edits an earlier one. The opportunity row carries the latest summary
for query speed; the history table is the evidence.

### 4.5 Mandatory thresholds before ranking

The brief sets initial weights of 35% financial, 35% recognition, 30% quality-adjusted output.
Those weights are a **starting policy**, stored in `weights_json`, not a law of nature.

Before any weighted rank, a candidate must pass minimum thresholds on:

| Gate | Proposed default | Override |
|---|---|---|
| Originality | ≥ 70/100 against the local corpus | human may record a reason; never auto-pass |
| Methodology | ≥ 70/100 with a stated design | human review required below threshold |
| Evidence quality | ≥ 70/100 and no unsupported load-bearing claim | human review required |
| Legal accuracy | ≥ 80/100; status/amendment/commencement human-confirmed | no machine override |
| Research ethics | pass/fail; human-subjects or confidentiality gate must resolve | no machine override |

Below-threshold work may still be pursued as `FOUNDATION` or `RAPID`, but it must not be ranked
as a high-value opportunity and must not be described as publication-ready.

### 4.6 Probability and expected value

```
expected_net_inr = probability × amount_inr − direct_expenses_inr
```

Rules:

- probability is an estimate in `[0, 1]` with written basis; it is never presented as a fact;
- if `amount_inr` is null, `expected_net_inr` is null and the UI says "amount not stated";
- expenses come from recorded `api_usage` cost or operator-entered receipts, not imagination;
- the dashboard separates **confirmed income**, **reported pending income**, and
  **estimated opportunity value**; they are never summed into one "earnings" figure;
- a human may override an estimate, but the machine assessment remains in history.

No currency conversion is invented. If a rate is needed, the operator supplies the rate and
date; otherwise the value stays in the source currency and is not ranked against INR items.

---

## 5. Portfolio model

### 5.1 Classes

Add to `research_projects` (v7): `portfolio_class` (TEXT default `''`) and
`portfolio_rationale` (TEXT default `''`).

| Class | Meaning | Required evidence |
|---|---|---|
| `HIGH_RECOGNITION` | substantial original work aimed at a respected venue | originality, method, evidence and venue suitability recorded |
| `HIGH_FINANCIAL` | genuine demand with a plausible paid route | opportunity row with source, eligibility and amount state |
| `HIGH_DUAL` | both of the above | both evidence sets |
| `FOUNDATION` | builds expertise or a distinctive profile | stated capability goal; no revenue claim |
| `RAPID` | smaller but meaningful output | scope and quality floor stated; no cut corners on integrity |

Classification is a human decision. The machine proposes a class with reasons.

### 5.2 Dashboard metrics

`portfolio_metrics` stores observations, not a mutable dashboard blob:

```
id, project_id nullable, metric_code, value_num, value_text, unit,
period_start, period_end, state, source, method, recorded_at,
confirmed_by, note
```

`state` vocabulary:

| State | Meaning | Who may set it |
|---|---|---|
| `MEASURED` | computed from stored rows (e.g. manuscripts exported, sources verified) | machine |
| `REPORTED` | entered by the operator with a source (e.g. downloads from a publisher page) | user |
| `ESTIMATED` | model estimate with method (e.g. probability-weighted value) | machine |
| `CONFIRMED` | human-confirmed with evidence (income received, award granted) | user only |

Rules:

- confirmed and estimated values are displayed in separate columns and never aggregated;
- a metric without a source and method is invalid;
- citations and downloads are shown only when a named source exists; Google Scholar scraping is
  not a source;
- "revenue per research hour" is `N/A` until effort observations exist;
- no metric can mark itself `CONFIRMED`.

### 5.3 Profile and CV

`profile_entries` (new):

```
id, kind, title, organisation, year, identifier, source_url,
state, linked_project_id, linked_manuscript_id, confirmed_by, confirmed_at, note
```

`kind`: `DEGREE`, `AFFILIATION`, `PUBLICATION`, `AWARD`, `ORCID`, `ROLE`, `OTHER`.

- `state`: `UNVERIFIED`, `EVIDENCED`, `CONFIRMED`; only a human sets `CONFIRMED`;
- a publication entry may link to a `publication_submissions` row only when a human has recorded
  the real outcome; `PREPARED`, `SUBMITTED` and `ACCEPTED` are distinct statuses;
- the CV export prints state and source; it never upgrades a draft to "published";
- the AI cannot claim authorship beyond the user's recorded contribution.

---

## 6. Research-to-multiple-assets model

### 6.1 Output kinds

`research_outputs` (new):

```
id, project_id, code, kind, audience, purpose, contribution,
status, distinctness_note, overlap_state, manuscript_id, artifact_id,
opportunity_id, effort_hours nullable, created_at, updated_at
```

Kinds: `ARTICLE`, `EXTENDED_PAPER`, `PRACTITIONER_REPORT`, `POLICY_BRIEF`,
`EXECUTIVE_SUMMARY`, `CONFERENCE_PAPER`, `BOOK_PROPOSAL`, `BOOK_CHAPTER`,
`PUBLIC_ARTICLE`, `TEACHING_MATERIAL`, `DATASET_TOOL`.

Statuses: `PLANNED`, `DRAFT`, `READY`, `PACKAGED`, `PUBLISHED_CONFIRMED`, `ABANDONED`.

### 6.2 Distinctness rule

Every non-article output must state audience, purpose and contribution in its own right. The
system computes local similarity against the core manuscript and shows the percentage and
matched passages. It does not decide that a derivative is "sufficiently different"; a human
does, with the overlap register in view.

### 6.3 Overlap and disclosure register

`output_overlap_checks` (new):

```
id, output_id, venue_kind, venue_name, journal_id nullable, policy_url,
prior_publication_terms, licence_terms, disclosure_required,
state, checked_at, evidence_hash, notes
```

`state`: `UNCHECKED`, `CHECKED`, `UNKNOWN`, `REFUSED`, `CONFLICT`.

Rules:

- a derivative cannot move to `READY` with `UNCHECKED` or `CONFLICT`;
- simultaneous submission is not automated and is recorded as a human decision only where the
  publisher expressly permits it;
- the register records the policy version/hash, not just a score;
- no licence text is invented; if the policy cannot be read, state `UNKNOWN` and stop.

### 6.4 Application preparation

The machine may prepare, for human review:

- a requirement checklist from the opportunity row;
- a tailored proposal or cover letter grounded in the project's verified evidence;
- a fit statement linking the opportunity to the portfolio;
- a deadline and expense plan.

It may not submit, accept terms, disclose personal data, contact the organisation or pay.
Any generated application carries a banner naming unresolved fields.

---

## 7. Gates and autonomy

### 7.1 New decision gates (proposed enum values)

| Gate | Authorises | Machine may pass it? |
|---|---|---|
| `OPPORTUNITY_PURSUIT` | commit effort to an opportunity | no |
| `APPLICATION_SUBMISSION` | record that the human submitted outside the app | no |
| `INCOME_CONFIRMATION` | record income, royalty, grant or fee as received | no |

The enum grows from 14 to 17 values. This is a code-level additive change; existing rows store
strings and are unaffected. Any test asserting "exactly 14 gates" must be updated to assert
"14 existing + 3 value gates" rather than deleted.

The app still transmits nothing. `APPLICATION_SUBMISSION` and `INCOME_CONFIRMATION` are
decision records with actor and timestamp, exactly like `SUBMIT_PAPER` and `MAKE_PAYMENT`.

### 7.2 Autonomy levels

| Activity | Level |
|---|---|
| discover candidates from reviewed, free sources | A3 |
| score, classify, estimate and draft | A2/A1 |
| choose topic, pursuit, venue, output mix | A0 |
| verify claim, confirm income, confirm publication, confirm award | A0 |
| submit application, contact organisation, accept terms, pay | never |

### 7.3 Refusals

The value engine must refuse to:

- invent a grant, amount, deadline, eligibility rule or award;
- mark an opportunity "verified" from an advertisement alone;
- recommend a venue because it promises fast or guaranteed acceptance;
- call an estimate a confirmed return;
- treat an unpublished draft as a publication;
- prepare a derivative that is a superficial copy;
- bypass a login, CAPTCHA, paywall or robots restriction to discover opportunities;
- let commercial value displace a mandatory integrity threshold.

---

## 8. Workflow

```
Portfolio review
  → discover/record opportunity (official source, evidence, unknowns)
  → machine assessment (weights, thresholds, probability, expected value)
  → human OPPORTUNITY_PURSUIT
  → link to project and plan outputs
  → output planner: audience, purpose, contribution, similarity
  → overlap/disclosure check per venue
  → prepare application or manuscript package
  → human review; human submits outside the app
  → APPLICATION_SUBMISSION record
  → outcome recorded when real
  → INCOME_CONFIRMATION / publication confirmation
  → portfolio dashboard and CV refresh from confirmed rows only
```

Every arrow is an audited event. A crash between steps never creates a confirmed outcome.

---

## 9. Data model summary (schema v7)

| Object | Kind | Purpose |
|---|---|---|
| `cfp_opportunities` | extend | canonical opportunity row for all non-journal types |
| `opportunity_assessments` | new table | immutable assessment history |
| `research_projects` | add columns | `portfolio_class`, `portfolio_rationale` |
| `research_outputs` | new table | planned and produced derivative assets |
| `output_overlap_checks` | new table | prior-publication, licence and disclosure evidence |
| `portfolio_metrics` | new table | measured/reported/estimated/confirmed observations |
| `profile_entries` | new table | CV and profile facts with evidence state |

Reused, not duplicated: `journals`, `journal_requirements`, `publication_submissions`,
`manuscript_versions`, `export_artifacts`, `api_usage`, `approval_records`.

No table stores a "score" without the inputs that produced it. No table stores an amount
without a source and a state.

---

## 10. UI surfaces

| Surface | Content | Must not |
|---|---|---|
| Portfolio dashboard | class mix, next human action, confirmed vs estimated value, output pipeline | show one blended "earnings" number |
| Opportunity register | type, organiser, eligibility, amount state, deadline, verification state, source | show unknown amount as zero |
| Assessment panel | criteria, weights, thresholds, probability basis, expected value, history | present a probability as a fact |
| Output planner | kind, audience, purpose, contribution, similarity, overlap state | mark READY with an unchecked overlap |
| Profile/CV | entries with state and source, export | list a draft as published |
| Decision inbox | pursuit, submission record, income confirmation | bulk approve |

Dashboard reads stored rows only. It does not infer income from a journal's APC or a grant's
advertised maximum.

---

## 11. Backlog

| ID | Priority | Item | Depends | Evidence today | Acceptance |
|---|---|---|---|---|---|
| VM-01 | P1 | Extend `cfp_opportunities` with value/finance columns; assessment service | DATA-08 | model exists, routes partial | unknown amount stays null; evidence retained |
| VM-02 | P1 | Threshold + weighted assessment engine with history | VM-01 | none | below-threshold work cannot rank high; history immutable |
| VM-03 | P1 | Portfolio classes + dashboard from stored rows | VM-01, DATA-05 | none | confirmed/estimated never blended; every metric has source |
| VM-04 | P1 | Output planner + similarity view | MSC-02, VM-01 | none | each output has distinct audience/purpose; similarity shown |
| VM-05 | P1 | Overlap/disclosure register | VM-04 | journal policies exist | READY blocked on UNCHECKED/CONFLICT |
| VM-06 | P1 | Profile/CV with evidence states and export | VM-03 | none | draft never prints as published; human-only CONFIRMED |
| VM-07 | P1 | Opportunity/portfolio frontend (register, assessment, dashboard) | VM-02, UI-01 | no CFP UI | keyboard accessible; no overclaim copy |
| VM-08 | P2 | Discovery feeds from reviewed free official sources | SRC-04, VM-01 | CFP watch model exists | every row has source; blocked source recorded blocked |
| VM-09 | P2 | Financial report (expenses, confirmed vs estimate) | VM-03 | `api_usage` exists | no invented amount; export states method |
| VM-10 | P2 | Application pack generator (checklist, draft, fit statement) | VM-04, MSC-02 | package generation exists for journals | unresolved fields banner; nothing sent |
| VM-11 | P2 | Recognition metrics import (citations/downloads with named source) | VM-03 | none | source required; no scraping |
| VM-12 | P2 | CV/portfolio print and data export | VM-06 | export pipeline exists | reproducible from rows; state preserved |

Estimated effort: VM-01 3 d, VM-02 3 d, VM-03 3 d, VM-04 3 d, VM-05 2 d, VM-06 2 d,
VM-07 4 d, VM-08 5 d+, VM-09 2 d, VM-10 3 d, VM-11 2 d, VM-12 1 d.

---

## 12. Acceptance tests

| ID | Test | Pass condition |
|---|---|---|
| VM-A1 | Unknown amount | opportunity with "funding available" and no figure stores null amount; UI says "not stated" |
| VM-A2 | Probability discipline | every expected value has probability, basis, expenses and method; null inputs produce null output |
| VM-A3 | Threshold block | work below originality/method/evidence/legal/ethics threshold cannot be ranked `HIGH_DUAL` |
| VM-A4 | Human-only confirmation | machine actor cannot set `CONFIRMED` on income, publication, award or profile entry |
| VM-A5 | No fabrication | fixture with missing eligibility lists it in `unknown_fields`; no guessed value appears |
| VM-A6 | Derivative distinctness | two outputs with near-identical text are flagged; READY blocked until human resolves |
| VM-A7 | Overlap conflict | venue policy conflicting with prior publication blocks READY |
| VM-A8 | Dashboard separation | confirmed income and estimated value render in separate fields and never sum |
| VM-A9 | Status truth | `PREPARED`/`SUBMITTED`/`ACCEPTED`/`PUBLISHED_CONFIRMED` are distinct; CV prints each truthfully |
| VM-A10 | No outbound act | no route or worker performs application submission, contact or payment; tests assert refusal |
| VM-A11 | Indexing honesty | a venue advertised as "Scopus indexed" remains `NOT_CHECKED` without a record |
| VM-A12 | Audit | every assessment, override, pursuit, submission record and confirmation has actor and time |

---

## 13. Risks introduced by this engine

| Risk | Why it is real | Mitigation |
|---|---|---|
| Predatory venue promoted by a value score | financial weighting can reward pay-to-publish | legitimacy checks precede scoring; no fast/guaranteed-acceptance signal; human venue gate |
| Estimate read as income | probability-weighted value looks like a forecast | separate states; "estimate" label; no blended total |
| Fabricated opportunity | LLM summarises an advert and invents an amount | source URL + evidence + `unknown_fields`; machine cannot confirm |
| Duplicate publication | derivative outputs look like new work | overlap register; similarity report; human confirmation |
| Commercial bias displaces scholarship | 35% financial weight | mandatory thresholds; portfolio balance rule; human class decision |
| CV inflation | draft or submitted work printed as published | `profile_entries` states; human-only CONFIRMED; export prints state |
| Scraping pressure | grants/awards often live on portals | only reviewed free sources; no login/CAPTCHA bypass; manual entry always allowed |
| Privacy | applications contain personal data | local-only; no outbound; explicit redaction; no auto-fill |
| Currency error | mixing currencies or stale rates distorts value | store source currency and rate/date; null when unconvertible |

Add these to [42_RISK_REGISTER.md](file:///C:/Users/mohit/Desktop/agent_r/planning/42_RISK_REGISTER.md)
as R-48…R-56.

---

## 14. Unknowns and non-claims

- No opportunity portal was probed for this document. Specific grant, fellowship, award or
  commission feeds are unknown until an adapter review exists.
- No probability model has been calibrated. Any number is a documented estimate, not evidence.
- No currency conversion source is approved.
- No time-tracking data exists, so revenue per hour is `N/A` in the current build.
- Indexing verification remains limited to record-based checks; UGC-CARE/Scopus/WoS/SSCI stay
  manual.
- No claim is made that the value engine increases income, citations or acceptance.
- No claim is made that the product can discover every relevant opportunity.

**Candidate authoritative portals for a later adapter review (not probed, not endorsed):**
UGC (ugc.gov.in), ICSSR (icssr.org), SERB (serb.gov.in), DST (dst.gov.in), ORCID (orcid.org),
DOAJ (doaj.org), Crossref (crossref.org), COPE (publicationethics.org), Think.Check.Submit.
(thinkchecksubmit.org), ICMJE (icmje.org). Access date for this list: 2026-12-13; availability
and terms must be checked before any integration.

---

## 15. Mapping to the brief's acceptance test

| Brief requirement | Plan response |
|---|---|
| discover and select a strong topic | discover and score automatically; human `TOPIC_SELECTION` remains |
| rigorous, evidence-supported manuscript | existing evidence ledger and citation gates; no change |
| identify verified publication opportunities | record-based checks only; manual indexing stays manual |
| identify financial/professional opportunities | opportunity register with source, eligibility, amount state |
| multiple derivative outputs without unethical duplication | output planner + overlap register + similarity |
| portfolio entry | `research_outputs` + `profile_entries` |
| realistic costs and potential value | `api_usage` + stated expenses; probability model labelled |
| distinguish actual from potential income | `CONFIRMED` vs `ESTIMATED` states, never blended |
| never invent achievements/indexing/citations/awards/credentials | machine cannot confirm; evidence and `unknown_fields` mandatory |

The engine is acceptable only if every row above can be demonstrated with stored evidence. A
demo that produces a polished portfolio without those rows fails this plan.
