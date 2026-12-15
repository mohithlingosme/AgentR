# Final baseline audit

Audit date: 2026-12-13. Evidence: repository contents, `.run/phase17-s02.json` … `s13.json`,
`.run/pytest-final.{log,xml}`, `.run/pytest-ops.xml`, the pilot SQLite database
`data/research.db` (project `PILOT-AGENTIC-AI-FS`), and `outputs/PILOT-AGENTIC-AI-FS/`.

This audit records what the code and artefacts actually show. It deliberately does not accept
module names, route registrations or green unit tests as proof that a feature performs its
end-to-end job.

> **Post-implementation note (2026-12-13).** This file captures the *pre-master-work* baseline.
> The gaps it records were then addressed: durable `flow_runs` with start/resume/cancel,
> restart recovery, automatic resume on approval, the CFP subsystem, the eight-factor
> recommendation with twelve due-diligence dimensions, the publication recommendation UI,
> manuscript readiness levels, and the SQLite write-lock fix. For the current state read
> [CURRENT_FEATURE_MATRIX.md](CURRENT_FEATURE_MATRIX.md),
> [FINAL_IMPLEMENTATION_REPORT.md](FINAL_IMPLEMENTATION_REPORT.md) and
> [FINAL_RESEARCH_WORKFLOW_REPORT.md](FINAL_RESEARCH_WORKFLOW_REPORT.md). The baseline rows
> below are preserved as history, not as current status.

## 1. Repository shape

| Layer | Reality |
| --- | --- |
| Backend | FastAPI app at `src/legalresearch/api/app.py`, 18 route modules under `src/legalresearch/api/routes/`, SQLite via SQLAlchemy 2.x, schema head 4, additive migrations. |
| Orchestration | `orchestration/engine.py` (`Orchestrator.plan/run/execute/resume`), 47-step workflow in 16 stages, `orchestration/handlers.py` step handlers, `orchestration/directed.py` seven-phase sequencer. |
| Agents | 12 agents (`llm/agents/`), local Ollama backend `qwen2.5:7b-instruct` on `127.0.0.1:11434`, deterministic fallback. |
| Providers | 19 free scholarly and legal providers behind `providers/http.py` `HttpGateway` (cache, rate limits, SSRF guard, usage records). |
| Frontend | React 19 + Vite + TypeScript, 7 pages, 17 project tabs, built `frontend/dist`; Streamlit UI retained. |
| Cost | INR 200 per-paper ceiling, paid APIs disabled, per-call paid ceiling INR 0. |
| Scheduler | Optional APScheduler with durable `ScheduledJob` rows; scheduler identity cannot approve or pay. |

## 2. What actually executed

The pilot ran as sequential one-shot CLI chunks, each producing an artefact:

| Run artefact | Steps completed | Terminal state | Last pending item |
| --- | --- | --- | --- |
| `phase17-s02.json` | 2 | BLOCKED | `A01-thesis` |
| `phase17-s03.json` | 3 | BLOCKED | `A01-thesis` |
| `phase17-s04.json` | 4 | BLOCKED | `A01-thesis` |
| `phase17-s05.json` | 5 | BLOCKED | `A01-thesis` |
| `phase17-s13.json` | 6 | BLOCKED | `A01-thesis` |

Every run stopped because the orchestrator halts on a pending human approval. This is correct
policy behaviour, but it also exposes the baseline gap: only an external loop of `continue`
calls advanced the project, and no run identity, heartbeat or lock was persisted.

## 3. Real inference vs deterministic work

| Stage | Mode | Evidence |
| --- | --- | --- |
| S02 topic scoring | Deterministic | Ten topics persisted, composite 1.35 each. |
| S03 research questions | Real Ollama inference | Three RQs produced, 219 s reported, `agent_status` non-deterministic in task row. |
| S05 legal analysis plan | Real Ollama inference | Model output persisted; later protocol approval recorded four missing fields, so the plan was incomplete. |
| S13 authority classification | Deterministic (model timed out at 600 s) | 46 authority rows, `agent_status=DETERMINISTIC`, limitation recorded in dossier. |

No stage produced a manuscript, claim ledger or peer-review record.

## 4. Stored data (pilot database)

| Record | Count | Notes |
| --- | --- | --- |
| Topic candidates | 10 | `TOP-0004` approved; the others remain candidates. |
| Research protocols | 1 | `PRO-0001` v1 APPROVED at 12:43, fields `research_questions`, `objectives`, `hypothesis`, `legal_analysis_plan` missing. |
| Journals / venues | 20 | Discovery and shortlist only; no contact. |
| Sources | 75 | Fetched/attempted source register. |
| Legal authorities | 46 | All `verification_status=NOT_VERIFIED`. |
| Claims | 0 | Evidence harvest (S24) never reached. |
| Manuscript versions | 0 | Writing agent never reached (S28+). |
| Approval records | 4 | TOPIC_SELECTION 6 APPROVED, RESEARCH_PROTOCOL 7 APPROVED, JOURNAL_SELECTION 8 APPROVED, ORIGINALITY_CONCLUSION 9 PENDING. |
| Spend | INR 0 | Paid APIs off; no chargeable call. |

Provider outcomes recorded in the dossier: 29 scholarly records accepted, 46 authorities derived
from 75 sources, RBI RAAI Guidance read directly. e-Gazette bulk endpoints returned TLS errors,
India Code SSO returned 403, MCA returned a blocked response; these are documented as provider
limitations, not successes.

## 5. Directed flow behaviour

- `GET /projects/{ident}/flow` derives seven phases and a single next action from stored rows.
- `POST /flow/advance` runs one bounded chunk (`max_steps` ≤ 40), opens gates and stops at the
  first unresolved gate. It never loops across human decisions.
- Human routes (`/flow/target`, `/flow/evidence-review`, topic/protocol/gate decisions) validate
  the signer and refuse machine identities with `human_actor_required`.
- The UI button issued one `advance` call and reloaded. Reaching the manuscript therefore
  required repeated manual clicks in a browser, against the one-click requirement.

## 6. Manuscript pipeline baseline

- `llm/agents/writing.py` holds an 8-section outline but `ScholarlyWriting.run` drafts at most
  three sections per call: `requested[: max(1, min(3, len(requested)))]`.
- `_persist` appends sections to the latest manuscript version; abstract and keywords are not
  generated.
- Unknown citations are fenced as `[AUTHOR INPUT NEEDED …]`; this is honest but leaves the
  draft incomplete.
- The S28 handler passes an empty outline payload, so the three-section cap was never even
  exercised end to end in the pilot.

## 7. Missing or partial capabilities against the master specification

| Area | State |
| --- | --- |
| Persistent autonomous run with lock, heartbeat, cancellation, restart recovery | Missing |
| Backend auto-resume after human approval | Missing |
| CFP engine (`src/legalresearch/cfp/`) | Missing |
| Eight-factor publication fit scoring and top-three recommendation | Partial (five-factor discovery score only) |
| Full-length manuscript generation, abstract/keywords, versioned revision | Missing/partial |
| Consolidated approval inbox and live execution console | Missing |
| Manuscript Studio | Missing |
| Venue requirement versioning and compliance adaptation | Partial |
| Package export with all §12 artefacts | Partial |

## 8. Tests and lint

- `.run/pytest-final.xml`: 642 collected, 640 passed, 2 xfailed, 0 failed, 0 errors,
  131.344 s; `.run/pytest-final.log` ends `EXIT=0`.
- `.run/pytest-ops.xml`: 11 operational tests pass.
- `ruff check src/legalresearch tests scripts` passes after ten lint fixes.
- Tests do not prove live providers, live model quality, or UI behaviour; no live network suite
  was part of the baseline run.

## 9. Existing blockers carried into this phase

1. Chunk-based flow with no durable run record.
2. Three-section manuscript cap and empty outline payload.
3. No CFP subsystem.
4. Node availability checks in the tool host were transiently unavailable during this audit;
   repository inspection used the filesystem directly. No code change depends on that tool.
5. Provider-side blocks (e-Gazette TLS, India Code SSO, MCA) remain external limitations.

## 10. Conclusion

The repository contains genuine infrastructure: orchestration, agents, providers, evidence
records, approvals, cost control, backups and a working UI shell. It does **not** yet deliver the
one-button autonomous experience: execution is externally driven in chunks, manuscript
generation is capped, CFPs are absent, and publication scoring is incomplete. Those are the
implementation targets; the audit itself is not the deliverable.
