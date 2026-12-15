# Research operating procedure

This is the working method for one paper on LexResearch AI. It follows the pipeline's gates
and the platform's refusal rules. Stages marked **PAUSE** require the researcher's explicit
decision before the next stage begins.

## 0. Before you start

- Confirm the project budget (default INR 200) and that paid APIs are off.
- Confirm Ollama is running if you want model-assisted steps.
- Create or select the project with title, jurisdiction, keywords and comparator
  jurisdictions.
- Record your own name in the actor field of every decision. Anonymous decisions are
  allowed only for non-consequential work.

## 1. Topic investigation — PAUSE for topic approval

1. Start topic discovery (`topics generate` or the Topics tab). Candidates are assembled
   from project rows and scored on the published rubric. A score is an ordering aid, not a
   claim of novelty.
2. Run the pipeline through scope, topic scoring and problem formulation:
   `run <PROJECT> --only S01-scope`, `S02-topic-scores`, `S03-problem`.
3. Run the pilot search (`S04-pilot-search`) and the originality reading
   (`S05-originality`). Both are allowed before the thesis gate.
4. Run legal discovery (`S13-legal-discovery`) to collect official instruments.
5. Review the dossier: candidate titles, questions, closest works, gaps, legal map and
   limitations. **Stop and obtain topic approval.**

Rules:
- Do not describe a topic as "novel" or "unexamined". Use "differentiated with
  qualifications" and state the search boundary.
- Treat lexical overlap scores as a reading list, not a finding.
- Do not promote a topic to a research question by machine; promotion is a named human act.

## 2. Research protocol — PAUSE for protocol approval

1. Write or generate the fifteen-field protocol.
2. Fill scope, exclusions, questions, objectives, thesis, methodology, legal framework,
   search strategy, inclusion/exclusion criteria and limitations.
3. Approve the protocol as a named human. Until then every draft says the thesis is pending.

## 3. Publication discovery — PAUSE for target approval

1. Run journal discovery against the project's topics.
2. Record venues found by hand; the row starts `UNVERIFIED`.
3. Run free legitimacy checks. Scopus, Web of Science, SSCI and UGC-CARE remain
   `NOT_CHECKED` unless a human records what they saw on the official list.
4. Read the shortlist as a reading order; select the target yourself behind the
   `JOURNAL_SELECTION` gate.
5. CFP discovery is not implemented. Search calls for papers manually and record them as
   notes or journals; do not assume the platform found them.

## 4. Full research — PAUSE at material evidence decisions

1. Run discovery, screening and dedup review.
2. Harvest citations and full text only where openly available. Never bypass a paywall.
3. Run legal discovery and provision extraction. Every authority starts `UNKNOWN` /
   `NOT_VERIFIED`; confirm in-force status against the official source.
4. Locate judgments; a judgment without a URL is not recorded. Analysis fields are
   machine-derived and marked so.
5. Extract claims with locators. A claim without support stays unverified.
6. Review the ledger. Verify only what you have read. **Pause when the evidence changes the
   argument or leaves a material gap.**

## 5. Complete manuscript — PAUSE at final approval

1. Generate the outline and word budget.
2. Draft sections; preserve claim and source identifiers.
3. Integrate literature, legal analysis, counterarguments and conclusions.
4. Build footnotes and bibliography; the integrity step blocks unsupported citations.
5. Run the privacy check (no manuscript left the machine) and the citation check.
6. Approve the manuscript as a named human.

## 6. Quality review

1. Run the simulated peer review. It is machine-derived; label it as such.
2. Turn the review into a revision checklist.
3. Revise into a new manuscript version. Never overwrite the previous version.
4. Re-run citation and integrity checks.

## 7. Final approval and export

Approve the final manuscript. Export Markdown, DOCX, PDF, abstract, keywords,
bibliography, cover letter, compliance checklist, source register, evidence report and the
project bundle.

## 8. Submission and tracking

1. Build the submission package.
2. Resolve `SUBMIT_PAPER` as a named human. Approval records your decision; it does not
   submit anything.
3. Open the publisher's own portal and submit personally.
4. Record the date, venue reference and status you actually saw.
5. Never contact an editor through the platform; editor contact is a separate human gate.
6. Never pay a fee through the platform. The platform has no payment path.

## 9. After publication

Record what exists: DOI, volume, issue, pages, date, licence. Verify the final record
against the publisher's page before treating it as published. Distinguish the accepted
manuscript from the version of record. Do not redistribute a restricted PDF.

## 10. If a run is interrupted

Run `resume`, or read `GET /ops/recovery`. Marking a run FAILED is a human judgement
(`confirm="RECONCILE"`). Do not delete a checkpoint to "fix" a run.

## 11. Record-keeping rules

- Every claim, citation and authority keeps its source identifier and locator.
- Every decision keeps the actor's name and a rationale.
- Every model output is marked machine-generated and requires human review.
- An AI-extracted finding is never presented as an author's statement.
- No machine may mark a fact verified, a gate approved or a paper submitted.
- No fabricated acceptance rates, indexing claims, credentials or editorial predictions.

## 12. Stop conditions

Stop the run and ask the researcher when:
- the model and the deterministic evidence disagree about a material claim;
- a provider returns an empty result that would read as "nothing exists";
- a legal authority's in-force status cannot be confirmed;
- a reviewer demands a change that would introduce a legally inaccurate proposition;
- the budget or a gate would be crossed.
