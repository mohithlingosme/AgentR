# 12 — Autonomy and Gate Matrix

**Question answered:** what may the machine do by itself, what must a human decide, and what may never happen at all?

---

## 1. Autonomy levels used in this plan

| Level | Definition | Example |
|---|---|---|
| **A0 — propose** | Machine may suggest; no record changes without a human | topic candidates |
| **A1 — prepare** | Machine may create drafts and packages that are clearly marked provisional | manuscript draft |
| **A2 — execute safe work** | Machine may run deterministic or read-only work and record results | screening, extraction, scoring |
| **A3 — collect external data** | Machine may fetch from documented providers within budget, robots and offline rules | OpenAlex search |
| **A4 — act outward** | Machine may contact, submit, pay or publish | **never granted** |

The target product operates at A3 for collection and A1 for authoring, with A0 at every truth claim and venue choice.

---

## 2. Gate inventory (17 enum values)

### 2.1 Declared gates (7) — attached to workflow steps

| Gate | Step | What it authorises | Opened by | Approver | Machine may perform the act? |
|---|---|---|---|---|---|
| FINAL_THESIS | A01 | the working thesis | machine (creates record) | USER | no (it is a belief) |
| ORIGINALITY_CONCLUSION | A02 | the novelty conclusion | machine | USER | no (no certificate) |
| FINAL_MANUSCRIPT | A04 | "this is final" | machine | USER | no |
| JOURNAL_SELECTION | A05 | venue choice | machine | USER | no |
| CONTACT_EDITOR | A06 | outbound contact | machine | USER | **no** (records intent only) |
| SUBMIT_PAPER | A07 | submission | machine | USER | **no** (records human act) |
| MAKE_PAYMENT | A08 | fee | machine | USER | **no** (records human act) |

### 2.2 Conditional gates (3) — raised by handlers

| Gate | Raised by | Condition | Consequence | Visibility today |
|---|---|---|---|---|
| DISPUTED_INTERPRETATION_SETTLED | A03-disputes | conflicts or disputed readings found | phase stops | not in `gates_in_workflow` |
| HUMAN_SUBJECTS | S22-methodology | method requires human subjects | no data collected | not in inventory |
| EXTERNAL_MODEL_UPLOAD | S30-privacy / LLM gateway | confidential text would leave the machine | external call refused | not in inventory |

### 2.3 Other enum gates (7) — used outside the 47-step DAG

| Gate | Used by | Act |
|---|---|---|
| TOPIC_SELECTION | directed flow, planning routes | choose a topic |
| RESEARCH_PROTOCOL | directed flow, planning routes | approve method |
| SHARE_CONFIDENTIAL | confidentiality routes | share uploads |
| PAID_API_SPEND | cost controller | authorise spend |
| OPPORTUNITY_PURSUIT | value engine (proposed) | commit effort to a grant, fellowship, commission, award or output |
| APPLICATION_SUBMISSION | value engine (proposed) | record that the human submitted outside the app |
| INCOME_CONFIRMATION | value engine (proposed) | record income, royalty, grant or fee as received |

**Total enum values: 17** (14 existing + 3 value-engine gates). The product documentation must
stop describing "7 gates" without qualification; it should say "7 declarative gates, 3
conditional gates, 4 route/flow decision gates, and 3 value-engine decision gates". Existing
rows store gate names as strings, so adding enum members is additive; tests that assert
"exactly 14" must be updated to assert the declared + conditional + decision sets explicitly.

The three value-engine gates are **decision records only**. No route transmits an application,
contacts an organisation, accepts terms or moves money.

---

## 3. Capability matrix

Legend: **Y** = allowed and implemented; **P** = partial or conditional; **N** = refused; **—** = not applicable.

| Capability | Machine | Human | Evidence |
|---|---|---|---|
| Read project and research records | Y | Y | all GET routes |
| Create project | Y | Y | `POST /projects` |
| Delete project | N | Y (confirmation code) | `projects.py` |
| Score topics | Y | — | S02 / planning |
| Choose topic | N | Y | directed flow, TOPIC_SELECTION |
| Draft protocol | Y | Y | planning routes |
| Approve protocol | N | Y | RESEARCH_PROTOCOL |
| Run deterministic steps | Y | — | engine |
| Fetch from documented providers | Y (A3) | Y | HttpGateway |
| Bypass robots/CAPTCHA/paywall | N | N | design; no code path |
| Verify a claim | N | Y | `ledger.set_claim_verification` |
| Mark output human-verified | N | Y | provenance fields |
| Declare originality certificate | N | N | not issued |
| Approve final thesis/manuscript | N | Y | A01/A04 |
| Select journal | N | Y | A05 |
| Classify portfolio project (A–E) | P (proposes with reasons) | Y | OPPORTUNITY_PURSUIT / project setting |
| Assess opportunity fit and value | Y (labelled estimate) | Y (override with reason) | value engine |
| Confirm income, grant, royalty or fee received | N | Y | INCOME_CONFIRMATION |
| Confirm publication, award or acceptance | N | Y (with source) | `profile_entries` / submission outcome |
| Approve a financial estimate as fact | N | N | state vocabulary; estimates stay estimates |
| Plan derivative outputs | Y | Y | `research_outputs` |
| Mark a derivative output ready | N | Y (after overlap check) | `output_overlap_checks` |
| Prepare a grant/fellowship/award application | Y (draft only) | Y | value engine |
| Submit that application | N | Y (outside app) | APPLICATION_SUBMISSION records only |
| Generate submission package | Y | Y | S36 / shortlist |
| Contact editor | N | Y (outside app) | A06 records, transmits nothing |
| Submit manuscript | N | Y (outside app) | routes return 409 |
| Pay a fee | N | Y (outside app) | A08 records |
| Spend on paid API | N (without approval) | Y (approval + estimate) | cost precheck |
| Discover metadata across enabled free connectors | Y (A3, opt-in crawl) | Y | planned SA-12 |
| Retrieve open-access full text | Y (A3, identity + licence checked) | Y | planned SA-06 |
| Retrieve licensed full text | Y only with an active entitlement | Y (states entitlement) | planned SA-13 |
| Import a user-supplied full text | Y | Y | existing upload/ingest |
| Bypass paywall, login, CAPTCHA, cookie, proxy or rate limit | N | N | design; no code path |
| Bulk-download every discovered item | N | N | per-item capture only |
| Record an entitlement or licence | N (uses it only) | Y | planned SA-13 |
| Mark a provider live-verified | Y only with a probe artifact | Y | planned SA-02 |
| Schedule retention deletion | Y (policy-driven) | Y (sets policy) | planned SA-14 |
| Store a provider credential in the DB or a log | N | N | DPAPI/env only |
| Start research with no topic, journal or database chosen | Y (A2/A3, VIS-01) | Y | planned VIS-01 (contract file 46 §3.9) |
| Monitor court/legislature feeds and propose topics | Y (A3, opt-in VIS-02) | Y | planned VIS-02 |
| Select the strongest topic | P (ranked, reasoned) | Y (FINAL_THESIS) | VIS-03 |
| Declare a precedent overruled/distinguished without evidence | N | N | VIS-06 |
| Run the nine internal reviews | Y (labelled AI-assisted) | Y (final editorial) | VIS-09 |
| Mark a manuscript `SUBMISSION_READY` | N | Y (after mandatory checks) | VIS-09 |
| Read the law as at a stated past date | Y (returns applicable text or `UNKNOWN`) | Y (states the research date) | planned VIS-04 |
| Treat commentary or a digest as binding authority | N | N | planned VIS-05 (contract file 46 §3.8) |
| Declare originality from a search with no recorded queries | N | N | planned §3.12 |
| Declare a manuscript ethically clean without an ethics review | N | Y (human sign-off on a report) | planned §3.13 |
| Sign off the final editorial review | N | Y | planned §3.14 |
| Pass evidence review without a contrary-authority report | N | N (report is required) | planned VIS-07 |
| Mark a package complete with a required artefact missing | N | N | planned VIS-08 |
| Display an estimated or inferred figure as actual | N | N (actual/pending/estimate separated) | planned VIS-10 |
| Count a fixture-only or mocked run as the end-to-end proof | N | N (recorded real-source run only) | VIS-11 (46 §3.15) |
| Send text to external model | N (without approval) | Y | gateway gate |
| Restore backup | N | Y | ops routes |
| Apply migration | Y (additive only) | Y | migrations guard |

---

## 4. Gate enforcement matrix

| Enforcement | Mechanism | Where | Test evidence |
|---|---|---|---|
| Non-human cannot approve | signed actor check | `api/deps.py:278-286`; 31 guard sites | `test_directed_flow`, `test_api_areas` |
| Non-USER cannot verify claims | domain refusal | `evidence/ledger.py:367` | `test_evidence.py` |
| Directed flow cannot choose target/review evidence | actor check | `directed.py:294-412` | `test_directed_flow.py` |
| Approval does not perform the act | explicit flag | `approvals.py:141` | API tests |
| Submission always refused | hard 409 | `journals.py:1089,1179` | `test_api_areas` |
| A08 pays nothing | handler records only | `handlers.py:1914-1948` | `test_directed_flow` |
| Paid call without approval refused | precheck | `cost/ledger.py:162-247` | `test_costs.py` |
| External manuscript text refused without approval | gateway gate | `llm/gateway.py:370-418` | `test_local_ai`, `test_costs` |
| Indexing verdict cannot be VERIFIED | PermissionError | `legitimacy.py:1062` | `test_journals.py` |
| Income cannot be CONFIRMED by a machine | actor check on confirmation route | value engine (planned) | VM-A4 |
| Output cannot be READY with unchecked overlap | state transition guard | value engine (planned) | VM-A6/A7 |
| Application cannot be transmitted | no outbound code path; record-only route | value engine (planned) | VM-A10 |
| Licensed asset without active entitlement refused | resolver entitlement check | acquisition (planned, SA-13) | planned `test_scholarly_acquisition` |
| Restricted/failed retrieval never becomes full text | normalised state guard | acquisition (planned, SA-05) | planned `test_scholarly_acquisition` |
| Title-only similarity never merges works | exact-identifier identity guard | acquisition (planned, SA-03) | planned `test_scholarly_acquisition` |
| Provider "live" claim requires a probe artifact | manifest + probe state | acquisition (planned, SA-01/02) | planned `test_scholarly_acquisition` |
| `SUBMISSION_READY` needs every mandatory check and a human | readiness state machine; score is advisory | vision (planned, VIS-09; contract file 46 §3.7) | planned `test_readiness.py` |
| Treatment assertion needs a located later case and a court/bench that can displace the cited one | citator write guard; a row without a locator stays `NOT_VERIFIED` | vision (planned, VIS-06; contract file 46 §3.6) | planned `test_citator.py` |
| Historical lookup with no applicable version returns `UNKNOWN` | date-aware query guard | vision (planned, VIS-04) | planned `test_point_in_time.py` |
| Commentary cannot fill a binding-authority slot | weight guard; unchecked edition/page stays `NOT_VERIFIED` | vision (planned, VIS-05; contract file 46 §3.8) | planned `test_commentary.py` |
| Draft cannot pass evidence review without a contrary-authority report that records its queries and coverage | evidence-review precondition refuses absent report, zero queries, or "no contrary authority" without coverage | vision (planned, VIS-07; contract file 46 §3.4) | planned `test_adversarial_report.py` |
| Topic approval with a flagged cross-project overlap needs a named human override | overlap check plus decision guard | vision (planned, VIS-03; contract file 46 §3.5) | planned `test_topic_control.py` |
| Package completeness asserted before `READY` | manifest guard; a `partial` or `missing` row blocks readiness | vision (planned, VIS-08; contract file 46 §3.10) | planned `test_package.py` |
| A substantive question is reported answered with a failed or unknown legal-accuracy check | fifteen-check report guard | vision §9 (planned; contract file 46 §3.11) | planned `test_reasoning_checks.py` |
| Originality conclusion recorded without a prior-art search record naming its queries | A02 precondition | vision §11 (planned; contract file 46 §3.12) | `test_originality.py` |
| Ethics review with any `FAIL`/`UNKNOWN` cannot reach `SUBMISSION_READY` | readiness guard; human sign-off required | vision §13.3/§14 (planned; contract file 46 §3.13) | planned `test_readiness.py` |
| A nine-review matrix row that is missing, `FAIL`, uncleared `CONDITIONAL` or a reasonless `NOT_RUN` cannot reach `SUBMISSION_READY` | matrix guard | vision §14 (planned; contract file 46 §3.14) | planned `test_readiness.py` |
| A `VIS-11` pass is recorded without a frozen evidence bundle, or with a fixture or metadata-only row in its evidence path | evidence-bundle manifest check; no run state can self-certify | vision §22 (planned; contract file 46 §3.15) | planned `test_vision_journey.py` |
| Every dashboard number traces to rows | read-model test | vision (planned, VIS-10) | planned `test_command_centre.py` |

---

## 5. Gate behaviour that needs correction

| Issue | Why it matters | Required decision |
|---|---|---|
| A03 is declared deterministic, raises a gate, and is documented as a gate | users and reports disagree about whether a gate exists | define it as a conditional gate; add to inventory; update docs and tests |
| S22 and S30 conditional gates are invisible to `gates_in_workflow` | a project can appear gate-free while a gate is pending | include conditional gates in inventory and UI |
| A01/A02/A05/A08 block no downstream step | the UI can imply blocking that the DAG does not enforce | either attach dependencies or state that they are decision records |
| `gates_in_workflow` is asserted as exactly 7 | the count is wrong once conditional gates are counted | change the test to assert declared + conditional |
| Approving a gate has no expiry or revocation | a stale approval can authorise later work | define validity window and re-approval rule |
| Zero-estimate paid approval and blank subject | spend control bypass | require positive estimate and explicit provider/subject |
| Probability shown with false precision | a 72% acceptance estimate can read as a prediction | show band, inputs and basis; never a guarantee; store method/version |
| Portfolio class chosen by machine | commercial bias could displace scholarship | machine proposes; human confirms; mandatory thresholds |
| "Submitted" or "accepted" inferred from a package | CV/publication inflation | outcome recorded only by a human with a source |

---

## 6. What "autonomous paper factory" means under this matrix

The machine can autonomously:

- score topics, draft a protocol, plan searches, discover literature and law, screen, extract claims, build a ledger, synthesise, draft, check citations, prepare a review, discover journals, generate a package, and report cost.

The machine cannot autonomously:

- declare a claim true;
- declare a gap novel;
- call a manuscript final;
- choose a journal;
- contact an editor;
- submit;
- pay;
- certify originality;
- verify UGC-CARE/Scopus/WoS/SSCI;
- choose a portfolio class or an opportunity to pursue;
- treat a probability or expected value as confirmed income;
- confirm income, a grant, a royalty, an award or an acceptance;
- transmit a grant/fellowship/award application;
- mark a derivative output ready over an unchecked overlap.

That is the intended boundary. A plan that removes any of those refusals is out of scope regardless of how much labour it saves.
