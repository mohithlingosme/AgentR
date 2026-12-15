# Manuscript quality report

Status date: 2026-12-13. Covers §10–§12: drafting, citation integrity, readiness, peer review,
revision and packaging. This report separates what the machine can prove from what a named
person must still decide.

## 1. Drafting

- The writing agent (`src/legalresearch/llm/agents/writing.py`) drafts section by section from
  an adaptive outline, carrying research-question links, evidence and claim IDs, citations
  drawn only from stored source records, and a word allocation per section.
- Prose is requested as continuous academic prose; the prompt states the prohibited practices
  (invented authorities, unrequested hedging, detector evasion).
- Style is calibrated only from writer samples the researcher approved
  (`WritingSample.approved_for_style`); when none exist the agent says so
  (`style_profile()` returns *"style is not imitated from any third-party author"*).
- AI use is disclosed in the manuscript metadata and the run report; the software never
  impersonates the author.

## 2. Unresolved-verification markers

The drafter must emit, and the pipeline must preserve verbatim:

- `[SOURCE NEEDED]` — a statement that lacks a stored source;
- `[LEGAL VERIFICATION REQUIRED]` — a legal proposition not confirmed against a primary source;
- `[PINPOINT REQUIRED]` — a citation without a page/paragraph pinpoint.

Markers are machine-scanned by the integrity endpoint; they are never silently removed. An
unresolved marker forces the readiness level to **BLOCKING**.

## 3. Readiness levels (added this phase)

`GET /projects/{ident}/manuscript/integrity` now returns a `readiness` object
(`api/routes/manuscript.py`, `readiness()`):

| Level | Meaning |
| --- | --- |
| BLOCKING | unresolved marker, citation to an undefined footnote, or a critical/high citation-check finding |
| WARNING | medium findings, definitions without codes, cited-but-unverified claims, settled language over unverified claims |
| INFORMATION | low findings, style inconsistencies |
| CLEAR | no machine finding |

The note attached to every response states that these are machine findings, that BLOCKING does
not mean the law is wrong, and that named human approval is still required. There is no code
path that converts machine findings into a human verification.

Citation-check severities map deterministically: critical/high → blocking, medium → warning,
low → information (`src/legalresearch/citation/checks.py`).

The React Manuscript Studio renders the level, counts and up to thirty findings. During this
phase a pre-existing crash (`data.marker_scan.unresolved.length`) was found and fixed; the
panel was then verified live against the isolated test instance (BLOCKING, 1 blocking /
1 warning / 32 information on the labelled sample project, shown as sample data, never cited).

## 4. Citation integrity

- Citations are rendered from stored records only (`citation/bibliography.py`,
  `citation/renderers.py`, `styles.py`); styles are covered by tests, and an unsupported style
  is refused rather than approximated.
- Legal references keep instrument, provision, amendment and status fields; a pinpoint that
  was not recorded stays missing instead of being guessed.
- The checker reports referenced-without-definition and defined-without-code problems in both
  directions.
- No route marks a claim as verified except the human review route.

## 5. Peer review and revisions

- Peer review is a separate step (`S31-peer-review`) with its own findings; the reviewer is an
  internal agent, and its report is labelled as machine review, not external refereeing.
- `ManuscriptVersion` rows are immutable: *"Editing creates a new version, never a rewrite."*
  The revision step produces a new version and a revision report; earlier versions remain.
- The final human approval is a USER-only gate naming the version. The software cannot call a
  version final, and cannot approve its own peer review.

## 6. Packaging and exports

`manuscript/export.py` writes Markdown, DOCX, bibliography, RIS, BibTeX, ledger CSV and a
citation network. Honest formatting limits:

- The DOCX writer cannot create real Word footnote parts; citations are exported as numbered
  endnotes with a `formatting_note` telling the operator to convert them (References ▸ Convert
  to Footnotes) before submission. This is a **PARTIAL** result against a "footnotes" demand,
  stated in the artefact itself.
- The PDF export is a plain-typeset document with the same limitation and is labelled as such.

The publication package (`POST /projects/{ident}/journals/{id}/package`) contains the
anonymised body, cover-letter draft, highlights, an unchecked venue checklist, the styled
bibliography and a file that says do not submit automatically. It writes locally under the
export directory; `transmit: false` and `submit: false` are the only values this platform
sends.

## 7. What remains a human act

- Reading the paper and calling it final.
- Converting endnotes to footnotes if the venue demands it.
- Verifying every legal proposition and pinpoint.
- Deciding the venue, submitting, and paying any fee.

## 8. Test coverage

- `tests/test_api_areas.py::test_manuscript_readiness_levels_are_derived_from_machine_findings`
  — CLEAR / BLOCKING / WARNING / INFORMATION derivation and the human note.
- `tests/test_citation*.py` — style rendering, checker severities, fencing of unstored
  authorities.
- `tests/test_manuscript*.py` — assembly, export bundle, version immutability.
- Frontend `npm run typecheck` and `npm run build` pass after the Studio fixes.

A full machine-drafted manuscript on the live pilot has **not** been observed on this CPU-only
workstation (see `FINAL_RESEARCH_WORKFLOW_REPORT.md` §5). The quality machinery is exercised by
tests and by the seeded labelled sample; that distinction is deliberate.
