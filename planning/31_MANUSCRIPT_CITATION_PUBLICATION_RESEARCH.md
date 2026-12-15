# 31 — Manuscript, Citation and Publication Research

**Status:** research only. No export code was modified, no manuscript was generated.
**Date:** 2026-12-13
**Scope:** citation rendering and integrity, DOCX/PDF production, true footnotes, tracked
changes, publication packaging, and journal/indexing claims.
**Companions:** `22_DATABASE_MIGRATION_PLAN.md` (`citation_verifications`),
`43_ACCEPTANCE_TEST_PLAN.md`, `42_RISK_REGISTER.md`.

---

## 1. What the codebase already does (verified by source reading)

| Capability | Evidence | Honest limitation |
| --- | --- | --- |
| Citation styles OSCOLA, Bluebook 21st (academic form), APA 7, CUSTOM template | `citation/record.py:18` `SUPPORTED_STYLES`; `citation/styles.py` | Hand-written renderers, not CSL; house styles beyond these need CUSTOM |
| Citation formatting never invents metadata | `citation/styles.py` module docstring: gaps come back as bracketed placeholders and in `CitationText.gaps` | A placeholder is still a draft state; it must block submission |
| Integrity checker with fixed issue codes | `citation/checks.py`: `MISSING_REFERENCE`, `UNREFERENCED_BIBLIOGRAPHY`, `DUPLICATE_BIBLIOGRAPHY`, `BAD_DOI`, `UNSUPPORTED_CLAIM`, `MISSING_PINPOINT`, `INCONSISTENT_CASE_NAME`, `INCORRECT_STATUTORY_CITATION`, `UNVERIFIED_AUTHORITY`, `STYLE_INCONSISTENCY` | It reports for a human; it does not fix |
| Note plan resolves `[[CLM-…]]`, `[[SRC-…: pinpoint]]`, `[^label]` | `manuscript/export.py` docstring; `manuscript/references.py` | Unresolved markers remain visible by design |
| Export formats: markdown, docx, bibliography, RIS, BibTeX, ledger, network | `manuscript/export.py` `FORMATS` | DOCX/PDF are readable drafts, not journal typeset |
| DOCX export uses **numbered endnotes**, not Word footnotes | `manuscript/docx_export.py` docstring and `FORMATTING_NOTE` | The code states the limitation and tells the reader to convert in Word |
| PDF export is plain paginated PyMuPDF output, Latin-1 fonts | `manuscript/pdf_export.py` docstring | Non-Latin-1 characters become `?` with a warning |
| Verification posture banner on exports | `manuscript/export.py` `BANNER`, `posture()` | No originality certificate is issued; stated explicitly |
| Submission package model, never auto-sent | `db/models_output.py:228` `PublicationSubmission` docstring: "Nothing here is ever sent automatically" | Manual hand-off only |
| Journal legitimacy checks separate verified from unverifiable | `journals/legitimacy.py` module docstring | Scopus/WoS/SSCI/UGC-CARE are `NOT_CHECKED`, never `NOT_INDEXED` |
| UGC-CARE wording rule | `journals/legitimacy.py`: UGC-CARE is a recognised list, not approval/accreditation/quality certification | Must not be described as UGC "approving" a journal |
| UGC-CARE list status | same file: login page HTTP 200 (not machine-queryable); 24.8 MB PDF verified 200, captioned "as on February 10, 2025" and described as discontinued | Current status must be confirmed with UGC before reliance |

This is a stronger integrity posture than most writing tools. The work below closes
production gaps without weakening it.

---

## 2. Gap summary

| # | Gap | Severity | Evidence |
| --- | --- | --- | --- |
| G1 | No true Word footnotes; endnotes require a manual Word conversion | High for law journals | `docx_export.py` docstring |
| G2 | No tracked-changes/redline output between manuscript versions | Medium | no `w:ins`/`w:del` writer in `manuscript/` |
| G3 | No persisted citation-verification record per citation | High for audit | no `citation_verifications` table in `db/models_*.py`; planned in file 22 |
| G4 | PDF font coverage limited to Latin-1 and layout is plain | Medium | `pdf_export.py` |
| G5 | PyMuPDF is AGPL-3.0-or-later while the product declares a proprietary licence | High legal/distribution risk | `pyproject.toml` license; PyMuPDF docs |
| G6 | No CSL engine; custom journals not covered by built-in styles | Medium | `SUPPORTED_STYLES` |
| G7 | Journal indexing cannot be machine-verified and UI could overstate it | High trust risk | `legitimacy.py`; see §7 |
| G8 | No submission package checksum; package can drift after preparation | Low/Medium | `PublicationSubmission` has `package_path` but no hash; file 22 adds one |

---

## 3. True Word footnotes (G1)

### 3.1 Why python-docx cannot do it

`python-docx`'s public API covers paragraphs, runs, styles, tables, sections and headers, but
not footnote parts. This is not a bug in the app; the app states it plainly in
`docx_export.py`. Word footnotes are a separate OOXML part linked from the document part.

### 3.2 What a valid footnote requires (OOXML)

A DOCX with real footnotes needs, at minimum:

1. `word/footnotes.xml` containing separator footnotes (conventionally id `-1` separator and
   id `0` continuationSeparator) and the real notes with ids ≥ 1.
2. A relationship in `word/_rels/document.xml.rels` of type
   `http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes`.
3. A content-type override in `[Content_Types].xml` for the footnotes part.
4. In `word/document.xml`, each reference is a run containing `<w:footnoteReference w:id="n"/>`
   at the marker position, with footnote text in the footnotes part.
5. Optional but important: footnote text/reference character styles so Word does not fall back
   to defaults.

The package must remain internally consistent or Word shows a repair prompt. LibreOffice is
more forgiving, so **LibreOffice opening successfully is not sufficient evidence** — the
acceptance test must open the file in Microsoft Word.

Reference: ECMA-376 (Office Open XML) Part 1, WordprocessingML footnotes; Microsoft Open XML
SDK `Footnote`/`FootnoteReference` documentation.

### 3.3 Options

| Option | How | Pros | Cons / risks | Verdict |
| --- | --- | --- | --- | --- |
| A. Template DOCX with a footnote part | Ship a minimal `.docx` template that already contains `footnotes.xml`; python-docx opens it, writes body + references, and the app edits the footnotes part through the OPC package | No new runtime dependency; full control; works offline; MIT-compatible | Requires careful XML/OPC work and a Word-based test matrix | **Recommended** |
| B. Post-process the generated DOCX as a zip | Unzip, inject `footnotes.xml`, rels, content types, reference runs; rezip | Same as A without a template | Fragile ordering/relationship ids; easy to corrupt | Not recommended |
| C. `python-docx` internals only | Reach into `document.part` and add parts via its OPC layer | Cleaner than raw zip | Private-ish API; must pin python-docx version and test upgrades | Acceptable as the implementation mechanism for A |
| D. Pandoc conversion | Produce Markdown with `[^n]` and run Pandoc to DOCX | Handles footnotes and references well | GPL-3.0-or-later; bundling in a proprietary installer needs legal review; large external binary; output styling differs | Hold; do not bundle without counsel |
| E. LibreOffice headless conversion | Build DOCX/ODT then convert | Already a candidate for PDF; MPL-2.0 | Conversion of endnotes to footnotes is not a guaranteed one-step mapping; adds a heavy runtime; Windows install complexity | Not for footnotes; possible for PDF only |
| F. Word automation (COM) | Drive installed Word | Perfect fidelity | Requires a Word licence on every machine; server-side automation is unsupported by Microsoft; fails on machines without Word | **Rejected** |

### 3.4 Recommended design

1. Add `manuscript/footnotes.py` that:
   - takes the existing `NotePlan` (ordered notes with ids and text),
   - writes a `footnotes.xml` part with the two separator notes and one note per marker,
   - inserts `<w:footnoteReference>` runs at marker positions instead of superscript `[n]`,
   - registers the part, relationship, and content type through the python-docx OPC package,
   - returns warnings if any note text is unresolved (do not silently drop).
2. Keep endnote export as an explicit fallback selected by a parameter, not as the default
   once footnotes pass Word acceptance.
3. If footnote injection fails for any reason, fall back to endnotes **and** return the
   existing `FORMATTING_NOTE`; never produce a corrupted file.
4. Do not change the citation text itself. Footnotes change placement, not content.

### 3.5 Acceptance (must be performed on Windows)

- Open in Microsoft Word 2016+ (or Microsoft 365): no repair prompt, notes appear in the
  footnote pane, numbering is continuous and matches body order.
- 25+ notes, including one with italics/bold and one with a pinpoint.
- Save, close, reopen: notes persist.
- LibreOffice opens it as a secondary check only.
- `unzip -t` passes; all XML parts well-formed; content types include footnotes.
- A test asserts the DOCX zip contains `word/footnotes.xml`, the relationship, and exactly
  N `footnoteReference` elements for N notes.

---

## 4. Citation styles and CSL (G6)

Current renderers are deliberate and tested (`tests/test_citations.py`). Replacing them with a
CSL engine is not justified unless a real journal requires a style the custom template cannot
express.

| Path | When | Assessment |
| --- | --- | --- |
| Keep hand-written OSCOLA/Bluebook/APA7 + CUSTOM | Default | Lowest risk; already tested; no new dependency |
| Add citeproc-py + CSL styles | A journal's style cannot be expressed by CUSTOM | Adds dependency and style-data maintenance; must verify licence and pin style versions; output still needs legal citation review |
| Use Pandoc citeproc | Batch conversion only | GPL and external binary; same legal review as §3.3 D |

Rules that must survive any change:

- Missing metadata produces a visible placeholder and a `gaps` entry; never a guessed author,
  year, page or pinpoint.
- `IBID`/short forms must remain correct across footnote order; a CSL engine does not remove
  the need for a human check.
- A citation is not "verified" because it rendered. Verification is a separate record (§6).
- OSCOLA and Bluebook are style guides, not datasets; do not imply official endorsement.

References: CSL specification `https://docs.citationstyles.org/en/stable/specification.html`;
CSL styles repository `https://github.com/citation-style-language/styles` (accessed
2026-12-13). Licence of any style file must be checked before redistribution.

---

## 5. DOCX and PDF production (G4, G5)

### 5.1 DOCX

- Use a reference template with defined styles (Title, Heading 1–3, Body, Quote, Footnote
  Text, Bibliography) instead of python-docx defaults, so margins, fonts and spacing are
  consistent and journal-checkable.
- Add page numbers and a header with "Working draft — not for submission" until the
  `FINAL_MANUSCRIPT` gate is approved. This is a formatting expression of the existing banner.
- Word count: compute from body text deterministically; exclude notes or report both, and
  state which.
- Non-Latin scripts: DOCX handles Unicode fine; the PDF path is the constraint, not DOCX.

### 5.2 PDF and the PyMuPDF licence

`pyproject.toml` declares `license = { text = "Proprietary" }` and depends on `pymupdf>=1.24`.
PyMuPDF is offered under **AGPL-3.0-or-later** or a commercial licence from Artifex. Shipping
an AGPL library inside a proprietary desktop application generally triggers AGPL obligations.
This is a distribution-risk finding, not legal advice; counsel must decide.

Options, in order of risk:

1. **Obtain a commercial PyMuPDF licence** and keep the current extractor/exporter. Lowest
   engineering cost, real monetary cost.
2. **Separate PDF rendering from extraction.** Keep PyMuPDF only if a compliant path is
   chosen; render PDFs with a permissive library. `reportlab` (BSD-style) can produce the
   simple paginated output this app needs, including embedded TTF fonts for Unicode. This
   removes the AGPL dependency from the shipped renderer but does not solve extraction.
3. **LibreOffice headless** for DOCX→PDF (MPL-2.0), preserving one source of truth. Heavy
   install, slower, needs a pinned version and a profile directory; output fidelity depends on
   the template. Acceptable if a bundled LibreOffice is already acceptable to the operator.
4. **WeasyPrint** (HTML/CSS→PDF) has its own Windows native-library requirements; evaluate
   only if HTML layouts are wanted.

Do not use PyMuPDF's AGPL build in a proprietary installer without a legal decision. Record
the decision in the risk register and in `THIRD_PARTY_NOTICES` (which does not currently exist
— add it with the release work).

PDF acceptance:

- Unicode smoke test (Devanagari, Greek, em dash, curly quotes) renders or fails loudly; no
  silent `?` substitution.
- Page count, margins, page numbers, and note numbering stable across two runs.
- Text extraction from the produced PDF returns the body text (a proxy for searchable output).
- No network access during export.

---

## 6. Citation verification (G3)

Rendering is not verification. The platform needs a persisted, per-citation record of what was
checked and when, so an export can state its posture without guessing.

Proposed record (DDL in `22_DATABASE_MIGRATION_PLAN.md`, version 6):

`citation_verifications(id, project_id, source_id, authority_id, citation_code,
provider, query, result, record_id, canonical_url, checked_at, detail_json)`

Result vocabulary:

| Result | Meaning |
| --- | --- |
| `MATCH` | The identifier resolved and title/author/year agree within declared tolerance |
| `NO_MATCH` | The identifier resolved to a different work, or did not resolve |
| `INCONCLUSIVE` | Multiple plausible matches or missing metadata |
| `BLOCKED` | The source refused automated access; a human must check |

Verification sources, cheapest first:

1. DOI resolution via Crossref (`https://api.crossref.org/works/{doi}`), then OpenAlex.
2. Canonical URL reachability (HEAD/GET) with scheme/host validation.
3. Court/statute identifier checks against stored `LegalAuthority`/provision rows.
4. Human confirmation recorded with actor and timestamp; this is the only path to
   "verified by a person".

Hard rules:

- A `MATCH` from Crossref verifies metadata, not the proposition cited. Claim support remains
  the evidence ledger's job (`UNSUPPORTED_CLAIM` in `checks.py`).
- Never overwrite a human verification with an automated one.
- Never mark a citation verified because it is in the bibliography.
- No full-text scraping to "prove" a pinpoint.

---

## 7. Journal selection, indexing and UGC-CARE (G7)

The existing `journals/legitimacy.py` already encodes the correct posture. The research task
is to keep it that way under product pressure.

Verified facts carried by the module (recorded 2026-12-11):

- The UGC-CARE search application answers HTTP 200 with a **login page**; it is not
  machine-queryable.
- A UGC-hosted PDF snapshot (`Final_list_of_UGC-CARE_journals.pdf`) answered 200, is captioned
  "as on February 10, 2025", and is described as discontinued.
- Scopus's searchable source list requires institutional access (403 Cloudflare).
- Web of Science Master Journal List is public but must be searched manually per journal.
- DOAJ and Crossref records can be checked automatically; Crossref journal records can be
  junk ("Test s Publication"), so presence alone proves little.

Product rules:

1. UI wording: `NOT_CHECKED` is not "not indexed". Never render an index as a green tick
   without a human-confirmed record for that exact title+ISSN and coverage year.
2. UGC-CARE: say "recognised list", never "approved by UGC". State the list date and that
   current status must be confirmed.
3. Do not claim journal impact factors, acceptance rates, or turnaround times unless the
   journal's current official page states them and the retrieval date is stored.
4. Predatory-journal signals are advisory; never a definitive accusation.
5. No editor contact, no email, no payment, no submission API. The platform prepares a package
   and a checklist; the human submits.

`PublicationSubmission` already models `PREPARED`, approval state, manual submission date and
reference, expected fees. Add a `package_sha256` (file 22) so the reviewed package is provably
the one the human submits.

---

## 8. Tracked changes / redline (G2)

| Approach | Feasibility | Recommendation |
| --- | --- | --- |
| OOXML `<w:ins>`/`<w:del>` writer | Technically possible; must handle runs, footnote text, and move ranges | High effort, high corruption risk; only if journals demand Word redlines |
| Markdown diff report | Simple, deterministic, no dependency | **Do this first.** Emit a version-to-version diff alongside exports |
| LibreOffice compare documents | Not a stable CLI contract; scripted macros are brittle | Do not promise |
| Word automation | Requires Word licence; unsupported server-side | Rejected |

Recommendation: ship a Markdown/HTML diff between `ManuscriptVersion` rows and label it
"change report, not a Word redline". Defer OOXML tracked changes until a real journal requires
it and a Word-based acceptance test exists.

---

## 9. Target export pipeline

```
ManuscriptVersion.body_markdown
  → references.build_note_plan (existing)
  → citation renderers (existing, style + custom template)
  → integrity checks (existing, blocking severities)
  → citation verification lookup (new table)
  → DOCX: template + body + true footnotes (new) + posture banner
  → PDF: Unicode-capable renderer (licence decision pending)
  → package manifest: files, sha256, style, posture, unresolved items
  → PublicationSubmission (PREPARED) + checklist + cover letter
  → human approval gate → human submits outside the app
```

Nothing in this chain may set an approval itself, send anything, or contact a journal.

---

## 10. Test plan

| ID | Test | Type |
| --- | --- | --- |
| M-T1 | DOCX contains `word/footnotes.xml`, rels, content type, N reference runs for N notes | unit (zip/XML assertions) |
| M-T2 | Word opens without repair; notes in pane; numbering correct | manual, Windows, Word |
| M-T3 | Unresolved marker produces a visible unresolved note, not a dropped citation | unit |
| M-T4 | Bibliography dedupe and `BAD_DOI` still fire after footnote change | regression |
| M-T5 | Citation verification `MATCH` requires identifier + title agreement; `NO_MATCH` on wrong DOI | unit with fixtures |
| M-T6 | Human verification is never overwritten by an automated check | unit |
| M-T7 | PDF Unicode smoke test; no silent substitution | unit/manual |
| M-T8 | Export runs offline; no socket opened | monkeypatched socket |
| M-T9 | Package sha256 changes when any file changes | unit |
| M-T10 | Index claims: `NOT_CHECKED` never rendered as indexed; UGC wording snapshot test | unit/UI text |

`tests/test_citations.py` and `tests/test_manuscript_completeness.py` already exist and must
keep passing. New tests belong beside them.

---

## 11. Backlog

| ID | Priority | Item | Depends on | Effort | Migration |
| --- | --- | --- | --- | --- | --- |
| MSC-01 | P0 | Counsel decision on PyMuPDF AGPL vs commercial licence vs replacement; record in risk register | — | 1–3 d + legal | none |
| MSC-02 | P0 | Persist `citation_verifications` + verification service (additive v6) | 22 D-02 | 3 d | v6 |
| MSC-03 | P0 | True DOCX footnotes via template + OPC, Word acceptance test | — | 4 d | none |
| MSC-04 | P1 | Reference DOCX template with styles, headers, page numbers | MSC-03 | 2 d | none |
| MSC-05 | P1 | Markdown version-diff report | — | 1 d | none |
| MSC-06 | P1 | Unicode PDF path after licence decision | MSC-01 | 3 d | none |
| MSC-07 | P1 | `package_sha256` + manifest verification before submission | 22 D-04 | 1 d | column add |
| MSC-08 | P2 | Evaluate citeproc-py only if a real journal style is unsupported | MSC-01 | 3 d | none |
| MSC-09 | P2 | OOXML tracked changes | demand-driven | 5 d+ | none |
| MSC-10 | P2 | `THIRD_PARTY_NOTICES` generation in the installer | MSC-01 | 1 d | none |

---

## 12. Unknowns and non-goals

Unknowns:

- Whether Word 365 and Word 2016 behave identically for the generated footnote part; test both
  if both are supported.
- Whether PyMuPDF commercial licensing is acceptable to the operator; not assumed.
- Whether any target journal requires Word tracked changes; ask before building.
- Current UGC-CARE list status after the "discontinued" snapshot; must be confirmed with UGC.

Non-goals:

- No journal submission, editor email, or fee payment by the software.
- No claim of peer review, indexing, or UGC-CARE approval without a human-verified record.
- No fabricated citation, pinpoint, quotation, or judgment.
- No "human verified" label on machine output.
- No manuscript text leaving the machine unless the operator explicitly authorises it.
- No derivative-output eligibility decision, overlap clearance or CV assertion is made here.
  Those are planned separately in [13_VALUE_MAXIMISATION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/13_VALUE_MAXIMISATION_ENGINE.md),
  and they reuse the manuscript/package rows rather than creating a second manuscript store.

---

## 13. Sources

Accessed 2026-12-13:

- ECMA-376 Office Open XML — https://ecma-international.org/publications-and-standards/standards/ecma-376/
- Microsoft Open XML SDK, `Footnote` — https://learn.microsoft.com/dotnet/api/documentformat.openxml.wordprocessing.footnote
- python-docx documentation — https://python-docx.readthedocs.io/
- Pandoc manual (licence and DOCX writer) — https://pandoc.org/MANUAL.html
- LibreOffice licences — https://www.libreoffice.org/about-us/licenses/
- PyMuPDF licence — https://pymupdf.readthedocs.io/en/latest/about.html
- CSL specification — https://docs.citationstyles.org/en/stable/specification.html
- CSL styles repository — https://github.com/citation-style-language/styles
- UGC-CARE portal — https://ugccare.unipune.ac.in/
- UGC list PDF — https://www.ugc.gov.in/e-book/Final_list_of_UGC-CARE_journals.pdf
- DOAJ API — https://doaj.org/api/v3/docs
- Crossref API — https://www.crossref.org/documentation/retrieve-metadata/rest-api/

Repository evidence: `src/legalresearch/citation/*`, `src/legalresearch/manuscript/*`,
`src/legalresearch/journals/legitimacy.py`, `src/legalresearch/db/models_output.py`,
`pyproject.toml`.

This document is engineering research, not legal advice. Licensing and indexing decisions
require the operator and, where indicated, counsel.
