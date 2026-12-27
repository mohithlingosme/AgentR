# Manuscript and package manifest

Source of truth: `src/legalresearch/manuscript/publication.py` (`REVIEW_PASSES`,
`PASS_SEVERITIES`, `READINESS_STATES`, `MANUSCRIPT_STAGES`, `ARTIFACT_MANIFEST`), served at
`GET /api/v1/publication/spec` and rendered in `ManuscriptStudio.tsx` and `PublicationCentre.tsx`.

## 1. Manuscript stages

`EARLY_LANDSCAPE` (provisional compatibility), `PROVISIONAL_COMPATIBILITY`, `FINAL_VENUE`.
A neutral master manuscript is kept venue-independent; venue derivatives are separate
adaptations that record the venue, stage, changed items, format notes and body.

## 2. Footnotes

Footnote maps are stored per manuscript version and exposed as real OOXML footnotes at
`GET /api/v1/manuscript/footnote-maps/{id}/footnotes.xml` (true Word footnotes, not endnotes or
plain text). DOCX is generated with `python-docx`; PDF export uses the optional `agpl-pdf`
extra and is refused with an explanatory error when that extra is absent.

## 3. Ten review passes

| Key | Pass |
|---|---|
| `legal_correctness` | Legal correctness |
| `citation_integrity` | Citation integrity |
| `evidence_quality` | Evidence quality |
| `literature_coverage` | Literature coverage |
| `methodology` | Methodology |
| `originality` | Originality |
| `adversarial` | Adversarial review |
| `editorial` | Editorial quality |
| `ethics_authorship` | Ethics and authorship |
| `rights_confidentiality` | Rights and confidentiality |

Severities: `CLEAR`, `INFORMATION`, `WARNING`, `BLOCKING`. A missing pass makes readiness
`NOT_READY`.

## 4. Readiness states

| State | Meaning |
|---|---|
| `NOT_READY` | Blocking issue or missing pass |
| `MAJOR_REVISION` | Major issues remain |
| `MINOR_REVISION` | Minor issues remain |
| `SUBMISSION_READY_RECOMMENDED` | Machine recommendation only — never a human approval |
| `HUMAN_APPROVED_FINAL` | Set only by a named human approving a `SUBMISSION_READY_RECOMMENDED` package with its code |

## 5. Package artifact manifest (16 artifacts)

| Key | Label | Required | Conditional | Condition |
|---|---|---|---|---|
| `neutral_master_docx` | Neutral master manuscript (DOCX, editable footnotes) | yes | no | — |
| `venue_derivative_docx` | Venue-adapted manuscript (DOCX) | no | yes | a venue adaptation is approved |
| `cover_letter` | Cover letter to the editor | yes | no | — |
| `title_page_anonymised` | Anonymised title page | yes | no | — |
| `abstract` | Abstract | yes | no | — |
| `keywords` | Keywords | yes | no | — |
| `author_contributions` | Author contributions (CRediT) | yes | no | — |
| `conflicts_of_interest` | Conflicts of interest statement | yes | no | — |
| `funding_statement` | Funding statement | yes | no | — |
| `data_availability` | Data availability statement | yes | no | — |
| `ethics_statement` | Ethics / human-subjects statement | no | yes | the study involves human participants or sensitive data |
| `figures_and_tables` | Figures and tables list | yes | no | — |
| `supplementary_material` | Supplementary material | no | yes | supplementary files are supplied |
| `reviewer_response` | Response to reviewers | no | yes | a revision round exists |
| `footnote_map` | Footnote and citation map (JSON) | yes | no | — |
| `package_manifest` | Package manifest (JSON, hashed) | yes | no | — |

## 6. Status semantics inside the manifest

- A supplied artifact records its status and content reference.
- A conditional artifact not supplied records `NOT_APPLICABLE` **with a reason**.
- An artifact containing text from a restricted source (matched against `rights_blocked_tokens`)
  is recorded **`REFUSED_RIGHTS`** and its text is never exported. Regression note: assembly
  previously relabelled refused artifacts `NOT_APPLICABLE`; fixed in `publication.py` and covered
  by tests.

## 7. Package approval

- Assemble: `POST /projects/{ident}/publication/packages` (package id, manuscript version,
  journal, contents, rights-blocked tokens, review passes, readiness state).
- Approve: `POST /publication/packages/{id}/approve` with `{actor, confirm_code, note}` — the
  actor must be human and the confirmation code must equal the assembled `package_code`.
- Approval records a human decision only. Nothing is submitted, emailed or paid.

## 8. Live UI evidence

`screenshots/12-manuscript-studio.png` (footnote map, adaptation, readiness passes) and
`screenshots/13-publication-cfp.png` (16-artifact manifest table with required/conditional
columns). The portfolio realisation step, CFP list and package list are visible on
`screenshots/04-portfolio.png` and `13-publication-cfp.png`.
