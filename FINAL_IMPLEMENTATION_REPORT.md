# Final implementation report

Status date: 2026-12-13. This report records what was actually built or fixed in the master
implementation, with the evidence that it works. For the honest boundary of the delivery read
`KNOWN_LIMITATIONS.md`; for per-feature status read `CURRENT_FEATURE_MATRIX.md`.

## 1. What this delivery is

A one-button autonomous legal-research workflow in the existing LexResearch AI repo: React 19 +
FastAPI + SQLite + the 47-step/16-stage orchestration engine. Nothing was rebuilt from scratch;
the existing providers, approvals, cost controller, backups, exports and Streamlit app are
reused.

`POST /projects/{ident}/flow/start` (the **START AUTONOMOUS RESEARCH** button) launches a
background run that advances machine steps, stops at seven human decisions, and resumes
automatically when a named human approves a gate.

## 2. Changes made in this implementation phase

| Change | Why | Files | Verification |
| --- | --- | --- | --- |
| Commit the RUNNING marker before a step handler | A long local-model call held the SQLite write lock inside an open transaction; seeding and approvals failed with *"database is locked"* | `orchestration/engine.py` | Regression test `test_a_running_step_does_not_hold_the_database_write_lock`; `legalresearch seed` succeeded afterwards |
| Target gate payload carries evidence | The approval inbox must show what/why/recommendation/sources/limitations for the venue decision (§9, §13) | `orchestration/directed.py` | Payload assertions in `tests/test_directed_flow.py`; DB row confirmed |
| Inbox renders recommendation, sources, limitations | Same | `frontend/src/components/Gates.tsx` | UI inspected; typecheck |
| Manuscript readiness endpoint | A machine verdict must be visible and must not masquerade as human verification (§10) | `api/routes/manuscript.py` (`readiness()`) | `test_manuscript_readiness_levels_are_derived_from_machine_findings`; Studio rendered live |
| Readiness panel in the Studio | Same | `frontend/src/tabs/ManuscriptTab.tsx`, `api/types.ts` | Live AX read: BLOCKING, counts, findings; console clean |
| Fixed Studio crash (`marker_scan.unresolved.length`) | API returns `unresolved_markers` and `counts`, not the shape the JSX assumed | `ManuscriptTab.tsx`, `types.ts` | White screen → page renders; no console errors |
| Publication recommendation UI | §13 requires a recommendation surface; the endpoint existed but no tab used it | `PublicationTab.tsx`, `api/client.ts`, `api/types.ts` | Live probe: panel, scores, rationale, weights, CFPs, never-claimed list; typecheck/build |
| Recommendation GET is read-only | The GET wrote match scores; on SQLite that collided with a live run and returned 500 | `journals/discovery.py` (`persist=False`), `journals/recommendation.py`, `cfp/service.py` | Journal/CFP suites pass; endpoint returns 200 during a live run |
| CFP read path `persist=False` | Same | `cfp/service.py` | `tests/test_cfp.py` |
| Hosted model declared free tier | The owner asked to use a web model; a free key was still refused as a paid call, so the only hosted option was "turn paid APIs on" | `config.py`, `llm/gateway.py`, `api/routes/system.py`, `frontend/src/api/types.ts`, `.env(.example)` | Three gateway tests: free tier runs and books 0; undeclared stays refused; manuscript gate unchanged |
| Hosted health check | §17: a live web model must be proven, not assumed | `scripts/check_web_ai.py` | Refuses this machine's current local-only config with exit 2 and no network call |
| §18 reports | Delivery evidence | this file and siblings | — |

## 3. Autonomy delivered

- Durable `flow_runs`, one active slot per project, duplicate start returns the same run.
- Daemon worker with bounded chunks (`MAX_STEPS_PER_ADVANCE=40`), per-step retries, 600 s model
  timeout, heartbeat per chunk.
- Start / resume / cancel routes; restart recovery marks dead runs `PAUSED` with an explicit
  reason and never resumes by itself.
- Every human decision resumes the waiting run; every decision requires a human signature.
- Budget halt; paid APIs off; no auto submission, contact or payment.

Live evidence: run `FLOW-19b7dfb161` on the isolated test instance was started from the UI,
approved through topics, protocol and publication target by a named human, entered research,
and survived two backend kills with the designed pause-and-resume behaviour. It runs against
`.run/ui-check/ui.db`; the real `data/legalresearch.sqlite3` was not touched.

## 4. Test and build state

| Check | Result |
| --- | --- |
| Backend `pytest` (full suite) | **672 collected, 670 passed, 0 failed, 0 errors, 2 xfailed**, 192.63 s (`.run/pytest-web.xml`) |
| `ruff check src tests` | clean |
| `npm run typecheck` | passes |
| `npm run build` | passes |
| Browser verification | Publication recommendation panel (200 during a RUNNING step), Manuscript Studio readiness panel, profile page and approval inbox inspected against the isolated instance |

## 5. Honest boundaries

- The live run is CPU-bound: each model call is capped at 600 s and the `topic_discovery` call
  timed out and fell back deterministically. A full one-session gate-to-package run was **not**
  demonstrated on this hardware; the remaining phases are covered by tests and the labelled
  sample project.
- Legal-source depth, claim extraction at scale, the complete §12 package manifest and a
  dedicated CFP management UI remain partial.
- No private-IP SSRF guard; no multi-user auth; SQLite is unencrypted at rest.
- DOCX/PDF use numbered endnotes, not true Word footnotes (the export states this).

## 6. How to run

See `USER_OPERATING_GUIDE.md`. Short version: `install_and_launch.ps1`, open
`http://127.0.0.1:8030`, fill the researcher profile once, then press START AUTONOMOUS
RESEARCH.

## 7. Credentials

No credentials, API keys or secrets were hardcoded in this work. Configuration comes from
environment variables and `.env`; missing keys disable providers instead of being invented.
