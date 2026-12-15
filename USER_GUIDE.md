# User guide

This guide describes the screens that exist in the built workbench. Every control listed
performs a real API call; none is a demonstration button.

## Global screens

### Dashboard
Project list with stage, spend against the INR ceiling, pending gates and sources. The
numbers come from the database, not from hardcoded values.

### New project
Creates a `ResearchProject` with title, jurisdiction, keywords, comparator jurisdictions
and a budget (default INR 200). Paid APIs remain disabled.

### Project workspace
One project, seventeen tabs. The header shows stage, recorded sources, claims, gates
waiting, spend and publication readiness. "Publication readiness" is the platform's own
signal, not a journal's verdict.

### Approval Centre
Every gate across projects. A gate is decided by a named human with a rationale. A machine
cannot decide. The gate types include thesis, originality, legal disputes, final manuscript,
journal selection, editor contact, submission and payment.

### Operations Centre
Backups, storage scan, cache cleanup, integrity check, recovery report, run reconciliation,
project export/import, platform maintenance jobs, diagnostics and version.

### Settings
Local AI backend and model, network switches, budget, scheduler state, log tail.

## The seventeen project tabs

| Tab | What it is for | What it writes |
|---|---|---|
| **Overview** | Stage, counts, budget, gates and the pipeline runner. | Run and resume rows; no research content. |
| **Topic discovery** | Candidate topics scored from the project's recorded signals. | `topic_candidates`; a decision needs a named human and a note. |
| **Research protocol** | The fifteen-field method plan, versioned. | New protocol versions; approval only by a human. |
| **Research questions** | What the project undertakes to answer, with jurisdiction and rationale. | `research_questions`. |
| **Literature** | Records, screening, full text, dedup candidates and citation network. | Sources, screening decisions, document rows. |
| **Legal authorities** | Statutes and instruments, with binding/commentary separation. | `legal_authorities`; in-force status starts `UNKNOWN`. |
| **Case law** | Judgments, holdings, treatment and conflicts. | `cases`; a judgment without a URL is not recorded. |
| **Comparative research** | Comparator jurisdictions and divergence findings. | Comparative analysis rows. |
| **Research gaps** | Gaps the literature and ledger cannot yet carry. | Gap rows with confidence and basis. |
| **Evidence ledger** | Every claim with support, locator and verification state. | Claims and evidence links; verification is human-only. |
| **Research synthesis** | Themes, coverage and methodology spread. | Synthesis rows and theme assignments. |
| **AI agent monitor** | Which agent ran, whether a model answered, latency and fallback. | Read-only over task/LLM rows. |
| **Manuscript** | Assembly, integrity, originality, citation checks and exports. | Manuscript versions and sections; final approval gate. |
| **Peer review** | Simulated reviewer reports, labelled machine-derived. | `research_reviews` and revision checklist. |
| **Journal discovery** | Candidate venues, ISSN checks, legitimacy findings, shortlist. | `journals`; verdicts require a human. |
| **Publication** | Submission package and human-recorded outcomes. | Package files; submission record written by a named human. |
| **Project settings** | Scope, budget, switches and deletion. | Project fields; deletion is confirmation-gated. |

## The evidence discipline in one paragraph

A claim is not "supported" because a model said so. A claim needs a source row and a
locator, and a person marks it verified after reading the source. The ledger refuses to
promote a claim on machine authority. The manuscript integrity step blocks citations that
do not resolve to ledger entries. Originality is reported as a bounded comparison and
never as a certificate.

## Publication work that does not exist yet

The Publication tab covers package preparation and recording what the author did. It does
not track editorial status over time, import reviewer reports, generate response-to-reviewer
documents, capture a DOI/publication record, maintain a post-publication archive or build an
academic profile. Those Phase 15 features are listed in `KNOWN_LIMITATIONS.md`. Do not
expect the UI to show them.

## Exporting

- Manuscript: Markdown, DOCX and PDF through the Manuscript tab.
- Submission package: files under the configured export directory.
- Project bundle: Operations → project export (checksummed zip).
- Diagnostic report: Operations → diagnostics export (secret-free).
- Evidence ledger and bibliography: CSV/Markdown from the ledger and manuscript tabs.

## Keyboard and layout

The workbench is responsive: the 17 tabs scroll horizontally below the `md` breakpoint and
wrap on desktop. No feature is desktop-only.
