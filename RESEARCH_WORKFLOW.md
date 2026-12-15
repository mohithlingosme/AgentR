# Research workflow

The workflow is code, not prose: `orchestration/workflow.py` defines 47 steps as data, `handlers.py`
implements each one, `engine.py` runs them. `python -m legalresearch.cli workflow` prints this same list,
and `GET /api/v1/projects/{p}/pipeline` returns it as JSON, so this document cannot drift from the
implementation without the tests noticing.

```
47 steps · 16 stages · 19 deterministic · 11 model-dependent · 10 external fetches · 7 approval steps
```

A step is one of four kinds, and the kind decides what the engine does *before* calling the handler:

| Kind | Precondition the engine checks | If not met |
|---|---|---|
| `DETERMINISTIC` | nothing but its dependencies | runs |
| `LLM_ANALYTICAL` | a model backend answers | records `agent_status=DETERMINISTIC` and the limitation, then continues |
| `EXTERNAL_FETCH` | cost precheck: global switch, project network flag, allowance, single-call cap | `SKIPPED` offline, `BUDGET_HALTED` on money, `WAITING_APPROVAL` on a gate |
| `HUMAN_APPROVAL` | an `ApprovalRecord` decided by a person | `WAITING_APPROVAL`, forever, until someone decides |

## The stages, in order

**0 · Scope** — `S01` records the budget envelope, which providers are enabled, whether a key is
configured, and the request ceiling for the run. It is the step that makes "what could this system
have seen?" answerable six months later.

**1 · Topic and problem** — `S02` scores candidate topics on a published rubric (significance,
feasibility, originality room, data access) with the inputs beside each score; `S03` fixes the
research problem, the questions and the plan. `A01` then **stops the line**: the working thesis is
the researcher's position, and until a person accepts it, `thesis_state` stays `PENDING` while
drafting continues underneath.

**2 · Originality before effort** — `S04` runs a small pilot search, `S05` compares the intended
contribution against what was actually retrieved, and `A02` asks a human to confirm the conclusion.
An empty corpus reads as `INSUFFICIENT_EVIDENCE`, never as "novel". No certificate is issued at any
point; the report says so in its own text.

**3 · Literature discovery** — `S06` writes the search strategy into the record *before* searching
(queries, providers, ceilings), so the methods section can quote it. `S07` runs the rounds across
18-20 free adapters with per-provider pacing and an on-disk cache; `S08` fills bibliographic gaps
from DOI lookups; `S11b` fetches only openly available full text and extracts it into addressable
chunks.

**4 · Screening and dedupe** — `S09` applies the stated inclusion criteria; `S10` reports
near-duplicates for a human decision instead of merging them. Exact duplicates (same DOI, same
fingerprint) are folded automatically and the count is kept.

**5 · Citation network** — `S11` retrieves reference lists for the screened works, `S12` analyses
the network: who is cited, which authorities the field actually relies on, where the corpus is thin.

**6 · Statutes** — `S13` collects the instruments (India Code, e-Gazette, RBI, SEBI, IBBI, MCA,
MeitY), `S14` extracts section-level provisions from captured text, `S15` checks status, amendments
and commencement. **An authority's in-force state stays `LegalStatus.UNKNOWN` (verification `NOT_VERIFIED`) until a person confirms it
against the official source** — this is the single most important honesty rule in the legal path.
`A03` is where a disputed interpretation is settled: if a handler finds a reading the corpus does
not support, it raises `ApprovalRequired(DISPUTED_INTERPRETATION_SETTLED)` rather than asserting it.

**7 · Case law** — `S16` locates judgments on the provisions in issue, `S17` analyses ratio, obiter,
bench strength and how later courts treated the decision, `S18` builds the treatment matrix.

**8 · Comparison** — `S19` selects and justifies the comparator jurisdictions (Singapore, the EU in
the brief's project), `S20` retrieves the foreign primary instruments through EUR-Lex and the local
regulators, `S21` grades each comparison for superficiality — a comparison that only lists section
numbers is reported as thin.

**9 · Methodology and synthesis** — `S22` chooses the methodology and states its limits; `S23`
classifies the corpus into themes; `S24` extracts claims and attaches evidence with locators and
pinpoints; `S25` produces the evidence ledger and the gap report; `S26` synthesises findings that
the ledger can carry.

**10 · Adversarial read** — `S27` makes an agent argue against the assembled position. Its output is
a set of objections, each tied to the claim it attacks.

**11 · Drafting** — `S28` drafts the sections, `S29` checks every citation against the ledger
(unresolved markers are reported, never filled in), `S30` confirms that no confidential text left the
machine by reading the `llm_calls` log, and `A04` asks a person to approve the manuscript as final.

**12 · Review, venue, package** — `S31` writes a referee-style review, `S32` turns it into a revision
checklist, `S33` finds candidate venues, `S34` verifies ISSN/indexing/publisher identity (an indexing
claim is a claim until checked), `S35` ranks the shortlist with its caveats, `A05` has a human choose
the journal, `S36` assembles the submission package **locally**, `S37` exports manuscript,
bibliography and ledger, `S38` writes the run report with the cost statement and the list of
decisions still pending.

Then three gates that the platform will never walk through by itself: `A06` contact an editor,
`A07` submit the paper, `A08` pay a fee. Approving any of them records a decision and nothing else.

## Reading a run back

A run ends in one of four states, and each is visible from the CLI without opening the database:

`legalresearch run <PROJECT>` reaching its boundary looks like the acceptance run recorded in
`CHANGELOG.md`: 39 of 47 steps done, 4 gates parked at `WAITING_APPROVAL`, and the 4 steps that sit
behind those gates left `PENDING`. `BLOCKED` there means *waiting for a person*, not *broken*.

- **Every terminal step mirrors into the project snapshot** (`status`, `headline`, `error`,
  `attempts`), which is what `legalresearch status` and the Task management tab read. A step that did not
  run shows its reason, not a blank: `S29-citation-integrity` is `SKIPPED` with
  *"no manuscript version exists to check"* because `S28` legitimately wrote no text from an empty
  ledger. The reason is stored, so a skip cannot quietly become indistinguishable from a pass.
- **A gate parked in front of a step says what it stalls.** `workflow.gates_in_workflow()` gives
  each gate a `blocks_note`: the step codes it holds, or the plain statement that deciding it stalls
  nothing and the act it covers — contacting an editor, submitting, paying — is simply never
  performed by this platform. Without that note, `blocks: []` reads like a bug in the graph.
- **Retrying is a named act.** A step that exhausts its attempts stays failed for that run. Planning
  a run under a **new `--run-name`** resets exhausted steps to `PENDING` and records which ones in the
  run notes and audit row; continuing the same run never refills a budget, so an infinite retry loop
  against a rate-limited provider is not the default behaviour.
- Resumability is per step: `--resume` replays from the last checkpoint, and a step whose handler
  already wrote its rows is recognised by its idempotency key rather than run twice.

## The whole graph

<!-- generated from build_workflow(); do not hand-edit -->

| Step | Name | Stage | Kind | Depends on | Gate | Agent |
|---|---|---|---|---|---|---|
| S01-scope | Confirm scope, budget envelope and provider availability | TOPIC_DISCOVERY | DETERMINISTIC | — |  |  |
| S02-topic-scores | Score candidate research topics transparently | TOPIC_DISCOVERY | LLM_ANALYTICAL | S01-scope |  | topic_discovery |
| S03-problem | Fix the research problem, questions and plan | PROBLEM_FORMULATION | LLM_ANALYTICAL | S02-topic-scores |  | research_director |
| A01-thesis | Accept the working thesis | PROBLEM_FORMULATION | HUMAN_APPROVAL | S03-problem | FINAL_THESIS |  |
| S04-pilot-search | Pilot search to size the existing literature | ORIGINALITY_ASSESSMENT | EXTERNAL_FETCH | S03-problem |  |  |
| S05-originality | Assess originality against the collected corpus | ORIGINALITY_ASSESSMENT | DETERMINISTIC | S04-pilot-search |  |  |
| A02-originality | Confirm the originality conclusion | ORIGINALITY_ASSESSMENT | HUMAN_APPROVAL | S05-originality | ORIGINALITY_CONCLUSION |  |
| S06-search-plan | Write the search strategy into the record | LITERATURE_DISCOVERY | DETERMINISTIC | S05-originality |  |  |
| S07-discovery | Search scholarly and legal repositories | LITERATURE_DISCOVERY | EXTERNAL_FETCH | S06-search-plan |  |  |
| S08-enrich | Complete bibliographic fields from DOI lookups | LITERATURE_DISCOVERY | EXTERNAL_FETCH | S07-discovery |  |  |
| S09-screening | Screen records against stated criteria | LITERATURE_SCREENING | DETERMINISTIC | S07-discovery |  |  |
| S10-dedup-review | Report near-duplicate records for a human decision | LITERATURE_SCREENING | DETERMINISTIC | S09-screening |  |  |
| S11-citation-harvest | Retrieve reference lists for screened works | CITATION_NETWORK | EXTERNAL_FETCH | S09-screening |  |  |
| S11b-fulltext | Find and extract openly available full text | LITERATURE_DISCOVERY | EXTERNAL_FETCH | S09-screening |  |  |
| S12-citation-network | Analyse the citation network | CITATION_NETWORK | DETERMINISTIC | S09-screening |  |  |
| S13-legal-discovery | Collect statutory and regulatory instruments | STATUTORY_RESEARCH | EXTERNAL_FETCH | S03-problem |  | indian_legal_research |
| S14-provisions | Extract section-level provisions from captured text | STATUTORY_RESEARCH | DETERMINISTIC | S13-legal-discovery |  |  |
| S15-legal-status | Check status, amendments and commencement | STATUTORY_RESEARCH | DETERMINISTIC | S14-provisions |  |  |
| A03-disputes | Settle any disputed legal interpretation | STATUTORY_RESEARCH | DETERMINISTIC | S15-legal-status |  |  |
| S16-case-discovery | Locate judgments on the provisions in issue | CASE_LAW_ANALYSIS | EXTERNAL_FETCH | S15-legal-status |  | case_law_analyst |
| S17-case-analysis | Analyze ratio, obiter, bench and treatment | CASE_LAW_ANALYSIS | LLM_ANALYTICAL | S16-case-discovery |  | case_law_analyst |
| S18-case-treatment | Build the precedent-treatment matrix | CASE_LAW_ANALYSIS | DETERMINISTIC | S17-case-analysis |  |  |
| S19-comparators | Select and justify comparator jurisdictions | COMPARATIVE_RESEARCH | LLM_ANALYTICAL | S14-provisions, S18-case-treatment |  | comparative_research |
| S20-foreign-instruments | Retrieve the foreign primary instruments | COMPARATIVE_RESEARCH | EXTERNAL_FETCH | S19-comparators |  |  |
| S21-comparison-depth | Grade each comparison for superficiality | COMPARATIVE_RESEARCH | DETERMINISTIC | S19-comparators |  |  |
| S22-methodology | Choose the methodology and its limits | METHODOLOGY_SELECTION | LLM_ANALYTICAL | S09-screening, S19-comparators |  | research_director |
| S23-themes | Classify the corpus into themes | LITERATURE_SYNTHESIS | DETERMINISTIC | S09-screening |  |  |
| S24-evidence | Extract claims and attach evidence with locators | LITERATURE_SYNTHESIS | LLM_ANALYTICAL | S23-themes, S17-case-analysis |  | academic_literature |
| S25-ledger | Produce the evidence ledger and gap report | LITERATURE_SYNTHESIS | DETERMINISTIC | S24-evidence |  |  |
| S26-synthesis | Synthesise the literature into findings | LITERATURE_SYNTHESIS | LLM_ANALYTICAL | S25-ledger, S21-comparison-depth |  | academic_literature |
| S27-argument-map | Challenge the assembled position | LEGAL_ANALYSIS | LLM_ANALYTICAL | S26-synthesis, S18-case-treatment, S15-legal-status |  | critical_review |
| S28-draft | Draft the manuscript sections | MANUSCRIPT_DRAFTING | LLM_ANALYTICAL | S27-argument-map, S22-methodology |  | scholarly_writing |
| S29-citation-integrity | Check every citation against the evidence ledger | MANUSCRIPT_DRAFTING | DETERMINISTIC | S28-draft |  |  |
| S30-privacy | Confirm no confidential text left the machine | MANUSCRIPT_DRAFTING | DETERMINISTIC | S28-draft |  |  |
| A04-final-manuscript | Approve the manuscript as final | MANUSCRIPT_DRAFTING | HUMAN_APPROVAL | S29-citation-integrity | FINAL_MANUSCRIPT |  |
| S31-peer-review | Referee-style review of the draft | PEER_REVIEW | LLM_ANALYTICAL | S29-citation-integrity |  | peer_review |
| S32-revisions | Turn the review into a revision checklist | PEER_REVIEW | DETERMINISTIC | S31-peer-review, S27-argument-map |  |  |
| S33-journal-discovery | Find candidate venues | JOURNAL_DISCOVERY | EXTERNAL_FETCH | S31-peer-review |  | journal_discovery |
| S34-journal-verify | Verify ISSN, indexing and publisher identity | JOURNAL_DISCOVERY | EXTERNAL_FETCH | S33-journal-discovery |  |  |
| S35-shortlist | Rank the shortlist and record the caveats | JOURNAL_DISCOVERY | DETERMINISTIC | S33-journal-discovery |  |  |
| A05-journal | Select the submission journal | JOURNAL_DISCOVERY | HUMAN_APPROVAL | S35-shortlist | JOURNAL_SELECTION |  |
| S36-package | Prepare the submission package locally | PUBLICATION_PREPARATION | DETERMINISTIC | S35-shortlist, A04-final-manuscript |  |  |
| S37-exports | Export manuscript, bibliography and evidence ledger | PUBLICATION_PREPARATION | DETERMINISTIC | S29-citation-integrity, S31-peer-review |  |  |
| S38-run-report | Write the run report, cost statement and pending decisions | PUBLICATION_PREPARATION | DETERMINISTIC | S37-exports, S32-revisions, S35-shortlist |  |  |
| A06-contact-editor | Approve contacting an editor | PUBLICATION_PREPARATION | HUMAN_APPROVAL | S36-package | CONTACT_EDITOR |  |
| A07-submit | Approve submission of the paper | PUBLICATION_PREPARATION | HUMAN_APPROVAL | A06-contact-editor | SUBMIT_PAPER |  |
| A08-payment | Approve any publication fee | PUBLICATION_PREPARATION | HUMAN_APPROVAL | A07-submit | MAKE_PAYMENT |  |
