# Audit and disposition report

Date: 2026-12-17. Scope: the working tree of `C:\Users\mohit\Desktop\agent_r` audited against the
final end-to-end implementation prompt. Disposition terms: **ADDED** (new in this pass or the
preceding implementation pass), **MODIFIED** (existing behaviour extended additively),
**DEPRECATED** (kept, off the default path), **REMOVED FROM DEFAULT INSTALL** (code stays,
dependency does not), **NOT DONE** (recorded as a limitation instead of claimed).

## 1. What existed before the growth-spine passes

- FastAPI `/api/v1` backend, SQLAlchemy 2.0 models, SQLite WAL, 15 additive migrations.
- 21 provider adapters (8 scholarly, 13 legal), 47-step / 16-stage workflow, 7 approval gates.
- Research profile, literature, legal authority, case-law, evidence ledger, manuscript,
  journals, cost ledger, budget, queue, scheduler, operations, settings, environment config.
- React 19 workbench with 18 project tabs and approval/platform/operations pages.
- Legacy Streamlit dashboard under `src/legalresearch/ui/` with 13 tabs.
- Existing reports in `docs/`: automation audit/architecture, end-to-end test report, performance
  baseline/results, provider configuration, user guide (Markdown + PDF), master-spec plan and
  full-stack gap analysis.

## 2. Growth-spine capabilities — disposition

| Capability from the brief | Disposition | Where (evidence) |
|---|---|---|
| Immutable ResearchProfileVersion, diff, verify | ADDED (existing pass) | migration 8; `/api/v1/profile/*`; `ResearcherProfile.tsx` |
| Three intake engines + Opportunity Register | ADDED | migration 9; `/api/v1/opportunities/*`; `OpportunityCentre.tsx` |
| Distinct Opportunity / ResearchCandidate / ResearchProject; no auto project | ADDED | `opportunities`, `research_candidates`, `research_projects`; commit endpoint requires human actor |
| Human topic approval + candidate decisions | ADDED | `decideCandidate`, `commitCandidate`; UI decision/commit panels |
| ROQE G1–G8 gates, 9 weighted criteria, 6 ECI components, thresholds, sensitivity | ADDED | migration 11; `/api/v1/qualification/*`; `QualificationCentre.tsx`; deterministic engine (caller cannot send scores) |
| SARRE six rights dimensions, 8 version kinds, 10-step waterfall, action-point enforcement | ADDED | migration 10; `/api/v1/source-access/*`; `SourceAccessCentre.tsx` |
| External tool registry with honest statuses | ADDED | `research_tools/registry.py`; `/api/v1/research-tools/*`; `LibraryPage.tsx` |
| ARCS charter versions, human approval, iteration outcomes, material-change approval, stale marks | ADDED | migration 12; `/api/v1/research-control/*`; `ResearchCycleConsole.tsx` |
| Legal as-of snapshots, UNKNOWN commencement, repeal/savings, contrary-authority reports | ADDED | migration 13; `/api/v1/legal/*`; `LegalAuthorityExplorer.tsx` |
| 10 review passes, readiness states | ADDED | migration 14; `/api/v1/publication/*`; `ManuscriptStudio.tsx` |
| Neutral master + venue derivatives, true OOXML footnote maps | ADDED | `manuscript_publication` tables; `ManuscriptStudio.tsx` footnote map |
| 16-artifact manifest, rights-blocked tokens, package approval with code + named human | ADDED | `/api/v1/publication/*`; `PublicationCentre.tsx` |
| Portfolio verified records only; typed value estimates | ADDED | migration 15; `/api/v1/portfolio/*`; `PortfolioPage.tsx` |
| 8 nav groups / 16 destinations in one shell | ADDED | `frontend/src/navigation.ts`, `Layout.tsx`, 10 new pages in `frontend/src/pages/` |
| OpenAPI pinned to README | MODIFIED | `tests/test_truthful_claims.py` — 304 operations over 268 paths |
| Provider/status honesty | MODIFIED | register notes refined; no adapter-less provider advertised |

## 3. Dependency and licensing disposition

| Item | Before | After | Reason |
|---|---|---|---|
| `streamlit>=1.35` | default dependency | `legacy-ui` extra | Deprecated after React parity on all 16 destinations |
| `pyarrow>=17.0` | default dependency | `legacy-ui` extra | Only used by the Streamlit dashboard tables |
| `pymupdf>=1.24` | default dependency | `agpl-pdf` extra | "PyMuPDF AGPL shipping refused" — installed only after a human accepts AGPL |
| `serve ui` | launched Streamlit | explains deprecation + extra, returns 1 when absent | Honest failure instead of `No module named streamlit` |
| `pdf_export.write_pdf` | bare `import pymupdf` | guarded import with AGPL/extra explanation | PDF export fails clearly; DOCX/Markdown still work |
| `src/legalresearch/extraction/text.py` | optional import, already guarded | unchanged | Returns `STATUS_FAILED` with reason when missing |
| `apscheduler` | default dependency | unchanged | Scheduler is an opt-in product feature (`LRP_ENABLE_SCHEDULER`) |

## 4. Deleted or deferred

- No application code or test was deleted. Existing assertions were preserved; new tests were
  added (navigation groups/destinations test; growth pages component tests; growth-spine backend
  tests in `tests/test_growth_spine.py`).
- Deletion of `src/legalresearch/ui/` and `tests/test_ui.py` is **deferred** until the owner signs
  off that React parity is complete. The dashboard is unreachable from a default install and
  clearly marked deprecated in README, CLI and pyproject.
- The pre-existing deleted root `*.md` files in the git working tree were **not** recreated.

## 5. Known gaps not closed in this pass

See `17_KNOWN_LIMITATIONS.md`. The material ones: external commercial tools remain
import/export-only, no live-network E2E was run in this pass, the desktop executable is unsigned,
and the agent roster exposes 12 named roles (director + 11 specialists + audit/originality
wrappers) rather than a separate 15th/16th standalone agent.
