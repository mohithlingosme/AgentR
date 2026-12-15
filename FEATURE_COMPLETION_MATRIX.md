# Feature completion matrix

Audit date: 2026-12-12. Version 1.3.0. Evidence is drawn from the live source tree, the
database at `data/legalresearch.sqlite3` (schema head 4, zero pending migrations), the
17-tab React workbench, 18 API route modules, and the automated suite
(`.run/pytest-phase16.xml`).

Status vocabulary, exactly as requested:

- **Complete** — implemented and covered by automated tests or a verified live run.
- **Live-verified, test-light** — the code path exists and was exercised against this
  workstation, but has fewer automated assertions than the Complete rows.
- **Partial** — a working subset exists; the named remainder does not.
- **Not implemented** — no module, route, table or UI control exists.
- **External block** — implemented, but a provider or credential is unavailable here.

| # | Capability | Status | Evidence / boundary |
|---|---|---|---|
| 1 | React frontend | Complete | `frontend/src` (Vite + React 19 + TS); `frontend/dist` built; 7 pages, 17 project workspaces. `tests/test_ui.py` checks the tab wiring. |
| 2 | FastAPI backend | Complete | 18 router modules under `api/routes`, mounted at `/api/v1`; route-by-route contract tests in `tests/test_api_areas.py`, `test_planning_api.py`, `test_journals.py`, `test_ops.py`. |
| 3 | SQLite persistence | Complete | WAL, `foreign_keys=ON`, ordered additive migrations v1–v4; `tests/test_migrations.py`, `test_relationships.py`. |
| 4 | Local AI (Ollama) | Live-verified, test-light | `qwen2.5:7b-instruct` present at `127.0.0.1:11434`; S03/S05 of the pilot run returned `LLM_ENRICHED` with `fallback_used=false`. `tests/test_local_ai.py` covers the client, not model quality. |
| 5 | 12 specialised agents | Complete | `research_director`, `topic_discovery`, `academic_literature`, `indian_legal_research`, `case_law_analyst`, `comparative_research`, `evidence_auditor`, `originality_position`, `critical_review`, `peer_review`, `scholarly_writing`, `journal_discovery`. Roster test: `tests/test_agent_roster.py`. |
| 6 | 47-step workflow | Complete | `orchestration/workflow.py` (47 steps, 16 stages); `tests/test_workflow.py`, `test_directed_flow.py`. |
| 7 | Autonomous orchestrator + resume | Complete | `orchestration/engine.py` with checkpoints; `tests/test_workflow.py`; interrupt/resume exercised in Phase 13 UAT. |
| 8 | Topic selection | Complete | `planning/topics.py` deterministic scoring; `topics` CLI and Topics tab; A01 thesis gate is human-only. |
| 9 | Research-gap assessment | Complete | `evidence/gaps` + Gaps tab; gap rows carry confidence and basis. |
| 10 | Research protocol | Complete | `planning/protocol.py`, versioned rows, human APPROVED state; `tests/test_planning_api.py`. |
| 11 | CFP discovery and monitoring | **Not implemented** | No module, route, table or tab. Journal discovery exists; calls for papers do not. Stage 3 of the first pilot will use journal discovery and manual CFP verification. |
| 12 | Academic literature research | Complete | OpenAlex/Crossref/DOAJ/Semantic Scholar/arXiv adapters; dedup and enrichment; `tests/test_providers_scholarly.py`. DOAJ returned nothing for the pilot queries (recorded, not hidden). |
| 13 | Indian legal research | Complete | India Code, RBI, SEBI, IBBI, MCA, MeitY, e-Gazette adapters; `tests/test_providers_legal_2.py`. e-Gazette TLS fails on this machine and the run records that. |
| 14 | Evidence verification | Complete | Claims require locators; verification is a human act; `tests/test_evidence.py`. The ledger refuses machine verification. |
| 15 | Journal discovery | Complete | OpenAlex sources + DOAJ; `journals/discovery.py`; `tests/test_journals.py`. |
| 16 | Journal integrity checks | External block (partial) | Free checks run; Scopus/WoS/SSCI/UGC-CARE are `NOT_CHECKED` with official URLs because no free machine route exists. This is deliberate and shown in the UI. |
| 17 | Publication matching | Complete | `journals/shortlist.py` deterministic ranking with published weights; ranks are reading order, not endorsement. |
| 18 | Manuscript generation | Complete | `manuscript/` assembly + integrity; `tests/test_citations.py`, `test_review_agent.py`. |
| 19 | Citation and bibliography | Complete | `citation/` validators, style profiles, Word/PDF/Markdown export; citation-integrity step blocks unsupported citations. |
| 20 | Independent peer review | Complete (simulated) | `ResearchReview` is machine-derived and labelled so; `tests/test_review_agent.py`. It is not external peer review. |
| 21 | Manuscript revision | Partial | S32 turns a review into a deterministic revision checklist; there is no Revision Studio, no per-comment revision matrix and no response-to-reviewers generator. |
| 22 | Publication lifecycle management | **Partial** | Present: venue records, submission package, `PublicationSubmission`, human-recorded submission and status string, approval gates. Absent: editorial status history, reviewer-report import, per-comment response documents, DOI/publication records, post-publication archive, academic profile, publication analytics. |
| 23 | Approval engine | Complete | `ApprovalRecord`, named human actor, literal confirmation strings for destructive operations; machine actor refused; `tests/test_workflow.py`, `test_ops.py`. |
| 24 | Backup and recovery | Complete | SQLite online backup, verification, safety backup before restore, run reconciliation; `tests/test_ops.py`; exercised live in Phase 13. |
| 25 | Research intelligence / benchmarks | **Not implemented** | Phase 14 was specified but not built: no analytics engine, benchmark suite, preference learning or improvement proposals. |
| 26 | Cost controls | Complete | INR 200 ceiling, paid APIs off by default, per-call ceiling 0, budget gate; `tests/test_costs.py`. |
| 27 | Scheduler | Complete | Durable `ScheduledJob` rows, APScheduler off by default, SYSTEM actor cannot approve; `tests/test_scheduler.py`. |
| 28 | Windows one-command launch | Complete | `install_and_launch.ps1` (`-Update`, `-Status`, `-Stop`, `-Restart`, `-Backup`, `-Diagnose`); verified in Phase 13 UAT. |
| 29 | Legacy Streamlit dashboard | Complete | `serve ui`; compatibility retained; covered by `tests/test_ui.py`. |
| 30 | Project portability | Complete | Checksummed bundle export/import with FK remapping; `tests/test_ops.py`; real 13.6 MB bundle round-tripped in Phase 13. |

## Controls that exist in the UI but are not placeholders

Every write control on the 17 tabs calls a FastAPI route that writes a row or a file:
topic decisions, protocol approval, gate decisions, screening, verification, manuscript
approval, journal verdicts, package creation, submission recording, job creation, backup
and restore. There are no hardcoded dashboard metrics: counts come from
`GET /projects/{ident}/overview` and the per-tab list routes.

## Explicitly demonstration-only data

Only the `seed` sample project (`PRJ-SAMPLE-AGAI-DL` and the pilot seed) is labelled
sample/demo; every seed row carries `is_sample_data=true` and the UI marks it. Nothing
created by the pilot run in Phase 17 is sample data.

## Gaps that Phase 16 must not paper over

1. **Publication lifecycle** stops at submission recording. Editorial tracking, reviewer
   reports, revision-response management, DOI capture and the post-publication archive
   were specified in Phase 15 and are not present.
2. **CFP discovery** does not exist, despite being listed in the Phase 16 audit list.
3. **Research intelligence** (Phase 14) does not exist, including the benchmark suite.
4. Peer review is an in-platform simulation, not a journal's review.
5. Journal indexing membership cannot be machine-verified on this workstation.

These five rows are carried into `KNOWN_LIMITATIONS.md` and the final report.
