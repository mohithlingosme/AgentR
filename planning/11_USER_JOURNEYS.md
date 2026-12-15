# 11 — User Journeys

Each journey states what the person is trying to do, what the system does, where a human must decide, what evidence is produced, and where the current build fails or refuses. Journeys are written for the target product; the "current" note records what exists today.

---

## J1 — First run: create a project and start research

**Persona:** law student.
**Goal:** turn a rough idea into a running research project.

1. User opens the app. Dashboard lists projects and a "Start research" form.
2. Creates a project with title, research problem, jurisdiction and comparators.
3. System creates a `research_projects` row and a `FlowRun` in the single active slot.
4. System runs S01-scope, then topic scoring.
5. Directed flow stops at the topic decision.

**Human gate:** TOPIC_SELECTION. The machine may list and score topics; only a person chooses.

**Produced:** project row, flow run, scope record, scored topics.
**Current:** verified end-to-end offline. The console polls while live and shows the next action.
**Refusal:** if the title is under three characters the button is disabled; if offline, network steps skip with a reason.

---

## J2 — Topic to protocol

**Goal:** commit to a problem and a method before spending research effort.

1. User reviews scored topics, with rubric and inputs.
2. Selects/promotes one.
3. System drafts a 15-field protocol and research questions.
4. Directed flow stops at the protocol decision.

**Human gate:** RESEARCH_PROTOCOL. The person owns the method and scope.

**Produced:** topic decision, protocol version, questions.
**Current:** verified; protocol has version history.
**Failure:** if the chosen method needs human subjects, S22 later raises the HUMAN_SUBJECTS gate and no data is collected.

---

## J3 — Run the research pipeline

**Goal:** collect literature, statutes, cases and comparators without fabricating anything.

1. System runs pilot search, originality assessment, search plan, discovery, screening, dedup listing, citation network, statutory discovery, provision extraction, legal status, case discovery/analysis/treatment, comparative selection, methodology, themes, evidence extraction, ledger, synthesis, argument map.
2. External steps honour offline mode, provider pacing, robots and budget.
3. LLM steps use the configured model or a labelled deterministic fallback.
4. A chunk completes; the flow advances until a gate or a blocking failure.

**Human gates encountered:** ORIGINALITY_CONCLUSION, and conditionally DISPUTED_INTERPRETATION_SETTLED.
**Produced:** sources, provisions, cases, claims, evidence links, gaps, checkpoints, usage rows.
**Current:** verified offline. Live provider reachability is uneven; MCA, SSO, MeitY and MAS are blocked, e-Gazette search requires a session, and Semantic Scholar is unpaced relative to its keyless pool.
**Honesty rule:** a blocked provider is recorded blocked; no synthetic records are inserted.

---

## J4 — Review evidence and verify claims

**Goal:** decide which claims are true enough to carry into a manuscript.

1. User opens the Evidence ledger.
2. Filters unverified claims, reads quote, locator, URL, DOI and status.
3. Runs a quote check; the system reports matched, mismatch, or inconclusive.
4. User marks supported claims verified; leaves the rest unverified or rejects them.

**Human gate:** none in the enum, but `set_claim_verification` refuses any non-USER actor. This is the most important human act in the product.
**Produced:** verification transitions, audit rows, ledger CSV.
**Current:** verified. Quote checking only works against text the app extracted; scanned PDFs return inconclusive.
**Failure:** a user who skips this journey gets a manuscript whose integrity report is honest about being unverified — and which cannot be mistaken for submission-ready.

---

## J5 — Draft, review and finalise the manuscript

**Goal:** produce a manuscript whose every citation resolves to the ledger.

1. System drafts sections with `[[CLM-…]]` and `[[SRC-…]]` markers.
2. Citation integrity itemises unresolved markers, unsupported claims, missing pinpoints and unverified authorities.
3. Peer review produces a machine-derived report and a blocking-first revision checklist.
4. User edits and approves.
5. Directed flow stops at FINAL_MANUSCRIPT.

**Human gate:** FINAL_MANUSCRIPT. Code may produce a candidate; only a person may call it final.
**Produced:** manuscript versions, sections, integrity report, review report, exports.
**Current:** assembly and checks verified; DOCX uses endnotes; PDF is not exportable from this surface; revision application is partial.

---

## J6 — Choose a journal without inventing legitimacy

**Goal:** choose a venue with verified indexing and a known fee.

1. System discovers candidates from DOAJ/OpenAlex/Crossref and scores them.
2. Verification checks ISSN, Crossref journal record and DOAJ listing.
3. UGC-CARE, Scopus, WoS and SSCI are shown as manual checks, never inferred.
4. User reads caveats, checks the venue's own page, and selects.

**Human gate:** JOURNAL_SELECTION. Venue choice is authorial and financial.
**Produced:** journal records, requirements, legitimacy report, shortlist.
**Current:** verified for record-based checks; manual stubs are honest. No route verifies a UGC-CARE claim automatically because none exists.
**Refusal:** the system will not emit VERIFIED_LEGITIMATE or REJECTED; hard flags cap at QUESTIONABLE.

---

## J7 — Generate a submission package and submit manually

**Goal:** have everything ready to submit, without the tool submitting.

1. System generates anonymised manuscript, cover letter, highlights, checklist, citation report, source register, ledger CSV, review report, revision history, compliance report and a SHA-256 manifest.
2. Package is written locally.
3. User submits through the journal's own system.
4. User records the submission (date, reference) in the app.

**Human gates:** CONTACT_EDITOR, SUBMIT_PAPER, MAKE_PAYMENT.
**Produced:** package directory, submission record.
**Current:** package generation verified; submission endpoints always 409; recording is the only path that sets `submitted: true`.
**Refusal:** no email is sent; no fee is paid; no portal is automated.

---

## J8 — Run several projects in parallel

**Goal:** work on a seminar paper, a journal article and a comparative note at once.

1. User starts project A; a run occupies the active slot.
2. Starts project B; a second run is queued or runs if concurrency allows.
3. Dashboard should show both, with state and next action.
4. User switches between projects; evidence and settings do not leak.

**Current:** projects are isolated and duplicate start is prevented per project. There is **no cross-project queue view**, no position, priority, ETA or global pause. Concurrency is an environment variable. If a second process opens the same database, duplicate execution becomes possible.
**Target:** a queue that a busy student can read at a glance, backed by an atomic claim so parallelism is safe.

---

## J9 — Recover after a crash

**Goal:** reopen the app and continue where the work stopped.

1. Process dies mid-run.
2. On next start, recovery finds the `RUNNING` row.
3. Current behaviour: mark `PAUSED`; the user must press resume.
4. Target behaviour: a lease expires, the run is reclaimed exactly once, and the in-flight step is either completed idempotently or retried.

**Current:** parks PAUSED; step-level idempotency keys exist, but there is no atomic claim or lease.
**Risk:** resuming while another process still holds the run can duplicate work.

---

## J10 — Operate at zero spend

**Goal:** use the product without a chargeable call.

1. Defaults: paid APIs off, paid budget ₹0, per-call ceiling ₹0, approval required.
2. Model backend `none`; deterministic fallbacks run.
3. Local Ollama is optional and free but slow.
4. Any external model or paid provider requires an explicit human approval with a positive estimate.

**Current:** verified, with loopholes: a zero-estimate approval can cover a zero-estimate paid call, and a blank subject covers every provider. These are backlog P0 items because they undermine the product's central promise.

---

## J11 — Handling a blocked source

**Goal:** not be misled when a government site is unreachable.

1. Adapter attempts the documented route.
2. 403/TLS/JS-shell is classified as blocked or partial.
3. The row records the block reason and a human-facing URL.
4. The UI says "not checked", not "no results".

**Current:** verified for MCA, SSO, MeitY, MAS and e-Gazette search. India Code's DSpace REST was directly re-probed on 2026-12-13 and returned 200 `hal+json`, so the adapter's route remains live even though the public UI is an Angular shell.

---

## J12 — Build a portfolio instead of isolated papers

**Persona:** early-career academic.
**Goal:** see whether current and planned projects form a coherent, credible body of work.

1. User opens the Portfolio surface.
2. System proposes a class (recognition/financial/dual/foundation/rapid) for each project with reasons.
3. User confirms or changes the class and writes a rationale.
4. Dashboard shows outputs, gates, deadlines, confirmed outcomes and clearly separated estimates.
5. User drills into the next human action per project.

**Human gate:** portfolio classification is a human decision; the machine only proposes.
**Produced:** class and rationale per project, metric observations with source and state.
**Current:** missing; projects exist but there is no portfolio view or classification.
**Refusal:** a metric without a source and method is not displayed as a result.

---

## J13 — Evaluate a funded or commissioned opportunity

**Goal:** decide whether a grant, fellowship, commission or award is worth pursuing without inventing its value.

1. User records an opportunity from an official page, or the system imports one from a reviewed free source.
2. System stores eligibility, deadline, amount **as stated**, expenses, IP terms and every unknown field.
3. System scores fit and threshold criteria; it estimates probability and expected net value only when the amount is known.
4. User reviews the assessment history and decides whether to pursue.
5. System prepares a checklist and draft proposal for human review.

**Human gates:** `OPPORTUNITY_PURSUIT`; and `APPLICATION_SUBMISSION` only when the human records that they submitted outside the app.
**Produced:** opportunity row, assessment rows, checklist, draft, audit events.
**Current:** missing; the CFP model records calls but has no finance, probability or assessment fields.
**Refusal:** no application is sent, no terms accepted, no fee paid, and no amount is guessed.

---

## J14 — Derive several outputs without duplicate publication

**Goal:** get legitimate additional value from one research effort without misrepresenting the work.

1. User plans outputs: article, practitioner report, policy brief, conference paper, teaching note.
2. Each output states audience, purpose and contribution.
3. System computes local similarity to the core manuscript and shows matched passages.
4. User records the target venue's prior-publication, licence and disclosure terms.
5. Output moves to ready only when the overlap record is checked and non-conflicting.
6. When a real outcome occurs, the user records it; the profile/CV updates from confirmed rows only.

**Human gates:** output readiness and any simultaneous-submission decision.
**Produced:** `research_outputs`, `output_overlap_checks`, similarity report, confirmed status.
**Current:** missing; only one manuscript and its versions exist.
**Refusal:** a near-copy cannot be labelled a new contribution; a draft cannot be printed as published.

---

## J15 — Build a scholarly library without overreaching access

**Goal:** let the system discover widely and retrieve only what is open, licensed or user-supplied.

1. User enables acquisition for one project and states the topic, date range and database coverage wanted.
2. System runs bounded searches across the enabled connectors and shows each provider's access class and live-verification state.
3. Results are normalised into canonical works by DOI or title+year+author; near-duplicates are flagged, not silently merged.
4. Each item shows one access state: metadata only, abstract, open full text, licensed, user-imported, restricted, failed or unverified.
5. The resolver fetches a full text only when the item is open, licensed with an active entitlement, or user-imported; identity and licence are checked first.
6. Imported files (RIS, BibTeX, PDF, DOCX) enter the same library with provenance; unsupported formats are refused with a reason.
7. Screening, extraction and citation edges read the library; coverage and saturation are shown as inputs, not as "research complete".
8. Retention/deletion runs on schedule for assets whose licence requires it, and the deletion is audited.

**Human gates:** enabling a crawl, approving any paid or licensed connector, and confirming that a retrieved item is the intended version.
**Produced:** `scholarly_works`, `source_instances`, `publication_versions`, access-state rows, `crawl_runs`, extraction runs and access audit; library view.
**Current:** missing; discovery is project-scoped and captures at most two links per item.
**Refusal:** no paywall, login, CAPTCHA, cookie, proxy or rate-limit bypass; no bulk download of everything discovered; no abstract shown as full text; no commercial index called integrated without a probe artifact.

---

## J16 — One-button autonomous research (definitive vision; `VIS-01/02/03/10`)

**Goal:** begin serious research without supplying a topic, domain, methodology, journal or database.

1. User presses **START AUTONOMOUS RESEARCH** on the command centre.
2. System creates a default project (name editable), enqueues S01, and returns immediately with a queue identity.
3. If monitoring is enabled, existing evidenced candidates are ranked; otherwise the system derives candidates from the configured scope and current legal developments.
4. The machine selects and starts the strongest candidate, recording why the others were rejected.
5. The run proceeds through discovery, statutory and case research, comparative analysis, synthesis and drafting without routine prompts.
6. The first human pause is the thesis gate; later gates remain: originality conclusion, final manuscript, venue, contact, submission and payment.
7. The command centre reports what is actual, what is pending, what is estimated, and what remains unverified.

**Human gates:** unchanged; autonomy removes routine prompts, not consequential decisions.
**Produced:** project, queue row, topic decision records, run events, dashboard state.
**Current:** missing; `POST /pipeline/run` requires a project id and the user supplies scope.
**Refusal:** no automatic submission, payment, editor contact or claim of human verification; no fabricated opportunity or topic evidence.

---

## Journey quality bar

A journey is only "supported" when:

- the happy path completes on Windows with the packaged app;
- every refusal has a visible reason;
- no step invents a record to avoid an error;
- a human gate cannot be passed by a machine;
- the resulting files and rows are traceable to sources.
