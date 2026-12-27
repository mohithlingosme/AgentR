# Legal research and methodology guide

This guide describes how the platform behaves as a legal-research instrument and what the
researcher must still do. It is not legal advice.

## 1. Evidence discipline

- Every claim in the ledger is tied to a source with a pinpoint locator (section, paragraph,
  page). Extracted claims start `NOT_VERIFIED`.
- Verification is a **human-only** act with a verification reference. An LLM, an agent or a
  provider's agreement never raises a claim to `VERIFIED`.
- Quotation policy: quotes are checked against stored text; a quote that cannot be located is
  reported, not silently kept.
- Conflicting evidence is surfaced (contrary-authority reports, critical review step) rather
  than averaged away.
- "Never invent citations or claims": a provider returning nothing produces an honest
  `NOT_LOCATED`/empty result, not a fabricated citation.

## 2. Legal authority as of a date

- A snapshot records the instrument, provision reference, jurisdiction, as-of date, enactment
  date (optional), commencement date (optional), commencement source, amendments and repeal
  information.
- **Commencement is never inferred from enactment.** If the commencement date is not recorded,
  the state remains `UNKNOWN` and downstream checks treat it as unknown. The UI leaves the
  commencement field blank by default and shows the returned `in_force_state`.
- Repeal and savings are explicit; a repealed provision is not treated as current, and savings
  clauses are preserved in the snapshot notes rather than discarded.
- Historical statute research: always pass the relevant `as_of_date` so amendments after that
  date do not leak into the analysis.
- Case law: ratio decidendi is separated from obiter; bench strength, court hierarchy and
  treatment (followed/distinguished/overruled) are recorded in the precedent-treatment matrix.

## 3. Jurisdictions and comparative work

- Governing jurisdiction is part of qualification (G1 profile fit, G6 legal grounding) and the
  ECI jurisdictional-fit component (weight 15).
- Comparators (India, Singapore, European Union are seeded as example jurisdictions) are graded
  for comparability, and superficial comparisons are flagged rather than padded.

## 4. Methodology and limits

The chosen methodology and its limits are recorded at `METHODOLOGY_SELECTION`. Feasibility is
gated by G5 ("method feasible without fabrication") and G7 ("scope feasible within time and
budget"). The platform does not claim empirical work it could not perform.

## 5. Originality and the gap

- Originality is computed deterministically by overlap against the stored corpus; the
  originality conclusion is human-confirmed (gate A02).
- Pre-empted novelty (a paper already covering the gap) is a gate failure (G2), not a footnote.
- The Originality agent copies the engine's finding unchanged and rewrites absolute novelty
  claims; the rewrite is recorded.

## 6. Human gates in the research lifecycle

Topic qualification and commit; charter approval and material changes; gate approvals
(A01, A02, A04, A05, A06, A07, A08); clearing stale marks; claim verification; final package
approval. A machine-shaped actor is refused at each of these endpoints.

## 7. Research control (ARCS)

- The charter records the question, scope, method, constraints, outputs and stopping rules as
  immutable versions.
- Iteration outcomes tell the system whether to continue, reframe, review a change, hold for
  critical evidence, accept sufficiency with limitations, stop as no-go, or mark completed.
- A material charter change needs approval; affected outputs are marked stale and never deleted.
  Re-checking and clearing the mark is a human act.

## 8. Publication ethics and boundaries

- The platform assembles a package and checks readiness; it never submits, emails an editor or
  pays a fee.
- Artificial-intelligence use, conflicts, funding, data availability and ethics statements are
  required artifacts in the manifest.
- Predatory-venue checks (identity, ISSN, indexing against official registries) are evidence
  questions, not guarantees; venue choice is a human gate (A05).

## 9. What remains the researcher's responsibility

- The truth of every claim and the accuracy of every citation.
- The licence position of every source they rely on (see SARRE, `10_RIGHTS_SARRE_REPORT.md`).
- The ethics of their study, authorship, consent and data handling.
- Any decision to submit, contact an editor or pay a fee.
