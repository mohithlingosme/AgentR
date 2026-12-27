# Project workspace information architecture (LRAI-UX-005)

Parsed from source on 2026-12-17: `frontend\src\tabs\index.ts` (18 tabs), `frontend\src\navigation.ts` (13 research nav groups), `frontend\src\App.tsx` (20 routes), `src\legalresearch\domain\enums.py` (16 lifecycle stages).

## 1. The 17-versus-18 discrepancy: closed

The live set is **18 tabs**, and the code says so in three places: `TABS` renders them, `RESEARCH_NAV` groups all of them, and `navigation.test.ts` asserts `navSlugs.sort() == TABS.map(slug).sort()` -- so the grouped navigation cannot silently drift from the tab registry. `grep -ri seventeen frontend/src README.md docs/USER_GUIDE.md` returns **0 hits**; the copy fix recorded in `docs/FULL_STACK_GAP_ANALYSIS_AND_PLAN.md` sections 5 and 12 is real. The 17-count claim exists only in the master technical specification, which is not in this repository, so it cannot be reproduced or disputed from code: it is recorded as a documentation-side historical value, not a defect.

Nav groups: Research overview (1), Brief and protocol (3), Research library (1), Legal knowledge (3), Evidence and claims (2), Research analytics (1), AI agent monitor (1), Manuscripts (1), Peer review (1), Journal discovery (1), Publication packages (1), Readiness & gates (1), Project settings (1).

## 1.1 Live top-level destinations

| route | destination | purpose | disposition |
|---|---|---|---|
| `/` | Dashboard / Command centre | project list, money and gates for the whole machine | PRESERVE |
| `/projects` | Projects | the full list with stage and budget | PRESERVE |
| `/projects/new` | New research intake | the guided five-step brief | PRESERVE |
| `/workspace` | Project research workspace | project picker that lands inside the 18 tabs | PRESERVE |
| `/opportunities` | Opportunity centre | three intake engines and the Opportunity Register | PRESERVE |
| `/qualification` | Qualification centre | ROQE gates, weighted criteria, ECI, human decision | PRESERVE |
| `/portfolio` | Portfolio and opportunity tracking | verified records, typed value, opt-in monitoring | PRESERVE |
| `/library` | Literature library | cross-project identifier-first records and dedup | PRESERVE |
| `/source-access` | Source access centre | SARRE rights, ten-step waterfall, tool register | PRESERVE |
| `/legal` | Legal authority explorer | cross-project as-of snapshots, contrary authority | PRESERVE |
| `/research-cycles` | Research cycle console | ARCS charters, iterations, change requests, staleness | PRESERVE |
| `/manuscript` | Manuscript studio | cross-project OOXML footnote maps, adaptations, readiness | PRESERVE |
| `/publication` | Publication / CFP centre | package manifest, human approval, calls for papers | PRESERVE |
| `/approvals` | Approval centre | every gate on this machine waiting on a named person | PRESERVE |
| `/operations` | Operations centre | diagnostics, storage, backups, recovery | PRESERVE |
| `/platform` | Settings | providers, switches, budget defaults, database | PRESERVE |
| `/platform/environment` | Environment configuration | supported settings; secrets write-only | PRESERVE |

App.tsx declares 20 routes; 17 are inventoried above. Routes with no inventory row: ['/projects/:ident', '/projects/:ident/:tab']. Inventory rows with no route: none. (`*` is the catch-all redirect and is intentionally not a destination.)

## 1.2 The lifecycle view the code already ships

`STAGE_GROUPS` in `frontend/src/navigation.ts` lays the stored `StageId` vocabulary over the workspace sections. This script re-measures its own claim rather than trusting the comment: **12 sections, 16 stage placements over 16 stored stages, unplaced=none, placed twice=none** -- so no stage is renamed, merged or dropped, exactly as documented.

| section | tab it opens | stages | progress derived from |
|---|---|---|---|
| Research briefing | `overview` | TOPIC_DISCOVERY, PROBLEM_FORMULATION, METHODOLOGY_SELECTION | stage |
| Literature and sources | `literature` | LITERATURE_DISCOVERY, LITERATURE_SCREENING, CITATION_NETWORK | stage |
| Legal research | `authorities` | STATUTORY_RESEARCH, LEGAL_ANALYSIS | stage |
| Case law analysis | `caselaw` | CASE_LAW_ANALYSIS, COMPARATIVE_RESEARCH | stage |
| Evidence assessment | `ledger` | - | the ledger / reports, not current_stage |
| Synthesis | `synthesis` | LITERATURE_SYNTHESIS | stage |
| Originality check | `manuscript` | ORIGINALITY_ASSESSMENT | stage |
| Critical review | `gaps` | - | the ledger / reports, not current_stage |
| Manuscript development | `manuscript` | MANUSCRIPT_DRAFTING | stage |
| Peer review | `peer-review` | PEER_REVIEW | the ledger / reports, not current_stage |
| Journal discovery | `journals` | JOURNAL_DISCOVERY | stage |
| Publication preparation | `publication` | PUBLICATION_PREPARATION | stage |

Three sections (`Evidence assessment`, `Critical review`, `Peer review`) deliberately carry no stage of their own: their state comes from counts, not from `current_stage`. That is the mechanism TASK-05 asks for -- research-intelligence surfaced contextually instead of as another tab -- already present in the shipped navigation.

## 2. Live tab set and its unique responsibility

| tab | label | lifecycle stage(s) | nav group | overlaps a centre | disposition |
|---|---|---|---|---|---|
| `overview` | Overview | TOPIC_DISCOVERY PROBLEM_FORMULATION METHODOLOGY_SELECTION | Research overview | - | PRESERVE |
| `topics` | Topic discovery | TOPIC_DISCOVERY PROBLEM_FORMULATION | Brief and protocol | - | PRESERVE |
| `protocol` | Research protocol | METHODOLOGY_SELECTION | Brief and protocol | - | PRESERVE |
| `questions` | Research questions | PROBLEM_FORMULATION | Brief and protocol | - | PRESERVE |
| `literature` | Literature | LITERATURE_DISCOVERY LITERATURE_SCREENING CITATION_NETWORK | Research library | Literature library (/library) | PRESERVE |
| `authorities` | Legal authorities | STATUTORY_RESEARCH LEGAL_ANALYSIS | Legal knowledge | Legal authority explorer (/legal) | PRESERVE |
| `caselaw` | Case law | CASE_LAW_ANALYSIS COMPARATIVE_RESEARCH | Legal knowledge | - | PRESERVE |
| `comparative` | Comparative research | COMPARATIVE_RESEARCH | Legal knowledge | - | PRESERVE |
| `gaps` | Research gaps |  | Evidence and claims | - | PRESERVE |
| `ledger` | Evidence ledger |  | Evidence and claims | - | PRESERVE |
| `synthesis` | Research synthesis | LITERATURE_SYNTHESIS | Research analytics | - | PRESERVE |
| `agents` | AI agent monitor | (cross-stage) | AI agent monitor | - | PRESERVE |
| `manuscript` | Manuscript | MANUSCRIPT_DRAFTING | Manuscripts | Manuscript studio (/manuscript) | PRESERVE |
| `peer-review` | Peer review | PEER_REVIEW | Peer review | - | PRESERVE |
| `journals` | Journal discovery | JOURNAL_DISCOVERY | Journal discovery | - | PRESERVE |
| `publication` | Publication | PUBLICATION_PREPARATION | Publication packages | Publication / CFP centre (/publication) | PRESERVE |
| `readiness` | Readiness & gates | PUBLICATION_PREPARATION | Readiness & gates | Approval centre (/approvals) | COMBINE-WITH-CANDIDATE |
| `settings` | Project settings | (project control) | Project settings | - | PRESERVE |

### 2.1 Why the centre/tab overlaps are not duplicate functionality

Five tabs share a domain with a top-level route (Approval centre (/approvals), Legal authority explorer (/legal), Literature library (/library), Manuscript studio (/manuscript), Publication / CFP centre (/publication)). They are not the same page twice: tab = single project, opened from /projects/{ident}/{tab}, inherits the project header, budget and gate state; centre = cross-project over every project on the machine. Each centre answers the machine-wide question (`which of my projects has an unread source?`, `what is waiting on me anywhere?`) and each tab answers the project-scoped one. The responsibilities differ in the data they read, and the headers in `frontend/src/pages/*` and `frontend/src/tabs/*` state that difference explicitly (e.g. `PublicationCentre.tsx`: package assembly and human approval, `PublicationTab.tsx`: this project's package plus the refusal guard).

### 2.2 Navigation bloat: the count is bounded by structure, not by taste

- `20` top-level routes across `13` nav groups (`NAV_GROUPS`, asserted as 8 in `navigation.test.ts`), 16 primary destinations plus one non-destination (`/platform/environment`).
- `18` tabs, all reachable only inside a project and all grouped into `13` research sections, so the workspace never shows 18 undifferentiated buttons.
- The charter's TASK-05 asks that Source Rights and the Research Cycle be exposed through contextual subviews or research-intelligence navigation **instead of adding tabs**. That is exactly the shipped shape: `/source-access` and `/research-cycles` are members of the Research Intelligence group and are **absent from `TABS`**. No tab needs to be added for them, and no tab needs removing.

### 2.3 Deep links, refresh and failure states (measured from source)

| behaviour | code | assessment |
|---|---|---|
| `/projects/{ident}` with no tab | `App.tsx:59` `<Navigate to="overview" replace />` | preserved |
| `/projects/{ident}/{tab}` | `App.tsx:60` -> `ProjectWorkspace` | every tab is directly linkable |
| unknown tab slug | `ProjectWorkspace.tsx:63` `TABS.find(...) ?? TABS[0]` | **renders Overview silently.** Compatible, but a mistyped deep link reads as a working page showing the wrong section; WP-06 should keep the fallback and name the unknown slug in a banner |
| unreadable project | `ProjectWorkspace.tsx:69-85` `showMissing` -> `ErrorState` with retry | handled, and the API returns 404 `{error:{code,...}}` for an unknown project code (`deps.project_by_ident`) |
| brand-new empty project | `ProjectWorkspace.tsx:103-114` `justCreated` panel | states plainly that nothing has run and no record was invented |
| permission-denied | API-level 403 `human_actor_required` envelope + `Gates.test.tsx` | no per-tab permission model exists: this is a single-user local tool, so "permission denied" means *the actor was not a named human*, not *the user lacks a role* |
| browser back/forward, refresh | `react-router-dom` v7 `useParams`/`useLocation` + lazy tab chunks (`tabs/index.ts:14`) | each tab is its own chunk; refresh reloads only the active one |

## 3. Classification against the target lifecycle

All 16 documented stages have a home: TOPIC_DISCOVERY, PROBLEM_FORMULATION, ORIGINALITY_ASSESSMENT, LITERATURE_DISCOVERY, LITERATURE_SCREENING, CITATION_NETWORK, STATUTORY_RESEARCH, CASE_LAW_ANALYSIS, COMPARATIVE_RESEARCH, METHODOLOGY_SELECTION, LITERATURE_SYNTHESIS, LEGAL_ANALYSIS, MANUSCRIPT_DRAFTING, PEER_REVIEW, JOURNAL_DISCOVERY, PUBLICATION_PREPARATION.

Disposition totals: COMBINE-WITH-CANDIDATE 1, PRESERVE 17.

**The one non-`PRESERVE` row is deliberate.** `readiness` is the only destination whose purpose substantially overlaps another (the Approval centre). It is classified as a combine-candidate, not a removal: merging them would move machine-wide signing into a project tab, which the charter's approval model argues against. Recorded so a future IA change is a decision with an evidence trail rather than a deletion.

## 4. Gaps this audit cannot close (kept honest)

- **TASK-06 is only partly covered by tests.** `navigation.test.ts` proves the tab<->nav equivalence, active-route resolution, 8 groups and 16 destinations. No frontend test drives project switching, refresh, or browser back/forward on `/projects/{ident}/{tab}`, and none asserts the unknown-tab fallback or the archived-project state. That is WP-06 work with named test ids, not something this document may claim as done.
- **`archived` is not a distinct workspace state.** No route, tab or `ProjectWorkspace` branch keys on an archived flag; a hidden/archived project disappears from lists. Whether archival is even a product concept is an undecided item -- recorded, not assumed.
- **The 17-tab specification itself is not in the repository**, so its per-tab responsibilities cannot be diffed against the live 18.

## 5. Reproduce

```
.venv/Scripts/python.exe docs/charter/build_workspace_ia.py
```

Consistency checks run by this script: every tab in exactly one nav group (duplicates: none); every nav slug still a tab (stale: none); every tab grouped (ungrouped: none); stage count 16.
