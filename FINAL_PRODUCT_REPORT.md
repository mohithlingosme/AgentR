# Final product report — LexResearch AI 1.3.0

Handover date: 2026-12-12. Platform: Windows 11, Python 3.11, SQLite, local Ollama.
Scope: the single-user installation on this workstation. Every claim below was checked
against the live source tree, the database at `data/legalresearch.sqlite3`, or a run on this
machine. Feature development is frozen as instructed; the Phase 17 pilot is research use, not
a new development phase.

## 1. Verdict

The product is usable for real legal research on this machine. It starts with one command,
serves the React workbench and the API from one origin, stores projects in SQLite, calls free
providers and a local model, and keeps human approval gates between research and publication.
The pilot project has genuine persisted data, genuine provider calls and genuine model calls.

It is **not** a complete publication-lifecycle product. Five capabilities named in the Phase 16
audit were never built or are only partial, and they are listed in §4 rather than papered over.
No journal was contacted, no fee was paid, no manuscript was submitted, and pilot spend is
INR 0.00.

## 2. Verified inventory

| Layer | What exists | Evidence |
|---|---|---|
| Interface | React 19 + TypeScript workbench built into `frontend/dist`; 7 pages and 17 project workspaces served on port 8030 | `frontend/dist/index.html`; `tests/test_ui.py` |
| API | FastAPI `/api/v1`, 18 route modules, OpenAPI at `/api/v1/docs` | route-by-route tests in `tests/test_api_areas.py`, `test_planning_api.py`, `test_journals.py`, `test_ops.py` |
| Database | SQLite in WAL mode, foreign keys on, schema head 4, additive migration ledger | `tests/test_migrations.py`, `test_relationships.py`; live DB at 9.6 MB |
| Providers | 21 free adapters behind one HTTP gateway with cache, pacing, robots.txt and per-call audit | `tests/test_providers_scholarly.py`, `test_providers_legal_2.py`, `test_providers_zotero.py` |
| Agents | 12 agents (research director + 11 specialists) over one local/remote gateway | `tests/test_agent_roster.py`, `test_local_ai.py` |
| Workflow | 47 steps over 16 stages, checkpoints, retries, 7 human approval gates | `tests/test_workflow.py`, `test_directed_flow.py` |
| Evidence | Claims linked to sources with pinpoints; verification only by a named human | `tests/test_evidence.py` |
| Manuscript | Assembly, citation integrity, DOCX/PDF/Markdown export, originality assessment | `tests/test_citations.py`, `test_review_agent.py` |
| Journals | Discovery, deterministic shortlist, package build, human-recorded submission | `tests/test_journals.py` |
| Money | INR 200 project ceiling, paid APIs off, per-call paid ceiling 0 | `tests/test_costs.py`; live `.env` |
| Operations | Backup, verify, restore, diagnostics, project bundle export/import, cache cleanup | `tests/test_ops.py` |
| Launch | `install_and_launch.ps1` with install, update, status, restart, backup, diagnose switches | Phase 13 UAT; `WINDOWS_QUICK_START.md` |

## 3. Verification evidence

- **Automated suite:** 642 collected, 640 passed, 2 xfailed, 0 failed, 0 errors. Exact run
  details, duration and the two recorded defects are in
  [FINAL_TEST_REPORT.md](FINAL_TEST_REPORT.md).
- **Lint:** `ruff check src/legalresearch tests scripts` passes with no findings after the
  Phase 16 cleanup removed ten unused imports/locals in `ops/`.
- **Security:** [FINAL_SECURITY_REPORT.md](FINAL_SECURITY_REPORT.md) — no hardcoded
  credentials, `.env` excluded, keys redacted, paid calls blocked, human-only gates enforced,
  backup/restore tested, residual risks stated.
- **Feature truth:** [FEATURE_COMPLETION_MATRIX.md](FEATURE_COMPLETION_MATRIX.md) — 30
  capabilities with status and evidence; five gaps at the end.
- **Pilot, Stage 1 (2026-12-12):**
  - 10 topic candidates stored and scored on the published rubric.
  - 3 model-written research questions from `S03-problem` (Ollama, 219 s, `LLM_ENRICHED`,
    no fallback).
  - 29 scholarly records from OpenAlex and Crossref; DOAJ empty and recorded as empty.
  - Originality reading `DIFFERENTIATED_WITH_QUALIFICATIONS`, confidence low, with the
    not-a-certificate disclaimer.
  - 46 legal authority records from 75 sources across RBI, SEBI, IBBI, India Code, Supreme
    Court and other providers. `S13`'s model call timed out at 600 s; the rows came from
    deterministic classification and all are `NOT_VERIFIED`.
  - The RBI RAAI Guidance 2026 was retrieved and read directly; its autonomy, accountability
    and reconstructability paragraphs anchor the pilot direction.
  - Spend INR 0.00; paid APIs disabled; no submission or editor contact.

## 4. What is not complete

These are carried forward as limits, not hidden:

1. **CFP discovery and monitoring** — no module, route, table or tab exists.
2. **Research intelligence and benchmarks (Phase 14)** — no analytics engine, benchmark suite,
   preference learning or improvement proposals.
3. **Publication lifecycle (Phase 15)** — venue records, package, human-recorded submission and
   a free-text status exist. Editorial status history, reviewer-report import, per-comment
   response documents, DOI capture and a post-publication archive do not.
4. **Manuscript revision workflow** — S32 produces a deterministic checklist, but there is no
   Revision Studio, per-comment revision matrix or response-to-reviewers generator.
5. **Journal indexing verification** — Scopus, Web of Science, SSCI and UGC-CARE are
   `NOT_CHECKED` because no free machine route exists. The UI shows those checks as
   not-checked with official URLs; it never claims indexing.

Peer review in the platform is an internal, machine-derived simulation and is labelled as
such. It is not a journal's peer review.

## 5. Remaining configuration

| Item | State on this machine | Action |
|---|---|---|
| `LRP_RESEARCHER_EMAIL` | blank | Optional identity for provider courtesy; set it in `.env` if desired. It is not a secret. |
| Local model | `qwen2.5:7b-instruct` via Ollama at `127.0.0.1:11434` | Keep `ollama serve` running; `OLLAMA_KEEP_ALIVE=30m` avoids reloads. |
| Paid APIs | `LRP_ALLOW_PAID_APIS=false`, per-call ceiling 0, project ceiling INR 200 | Leave off for this paper. Any change needs an explicit human decision. |
| Network providers | Some providers block or return metadata only from this machine (e-Gazette TLS error, SSO 403, MCA blocked) | Treat as provider boundaries; the run records them. |
| Port | 8030, bound to 127.0.0.1 | Change with `-Port` if occupied. |
| Data | `data/legalresearch.sqlite3`, uploads, cache, `outputs/`, `logs/` | Back up before upgrades; never delete. |

## 6. Windows launch and first use

From the project directory:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
```

Already installed:

```powershell
powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -SkipInstall
```

The browser opens `http://127.0.0.1:8030`. First use:

1. Confirm the header reports backend, database, local AI, provider count and budget.
2. Open **Projects**, then the pilot project `PILOT-AGENTIC-AI-FS` (or create a project).
3. Read the Overview stage track and the pending approval cards.
4. Set the actor name in the header before signing any human decision.
5. Open the dossier at `outputs/PILOT-AGENTIC-AI-FS/STAGE1_TOPIC_DOSSIER.md` and decide the
   six items in its §9.
6. Only then continue the guided flow; each gate pauses for a named human.

The practical procedure, stage by stage, is in
[RESEARCH_OPERATING_PROCEDURE.md](RESEARCH_OPERATING_PROCEDURE.md). Screen-by-screen guidance
is in [USER_GUIDE.md](USER_GUIDE.md).

## 7. Backup and recovery

- UI/API: **Operations** tab, or
  `POST /api/v1/ops/backup` (human actor required), then `.../backup/verify`.
- CLI/desktop: `install_and_launch.ps1 -Backup`; status with `-Status`.
- Restore requires the literal confirmation string and creates a safety backup first.
- Project-level portability: bundle export/import with checksum and FK remapping.
- Backups from today's UAT are on disk under `data/backups/` (one launcher run, one Phase 13
  UAT, one pre-restore safety copy), each with a manifest and `manifest.sha256`.
  `init_schema()` is additive and drops nothing, so the Phase 16 audit did not modify the
  schema.

Full sequence, including lost-machine recovery and the never-delete list, is in
[BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md).

## 8. Boundaries the code enforces

- Paid calls are refused before the request and the refusal is written to `api_usage`.
- `VERIFIED` requires a `USER` actor and, for claims, captured evidence; a machine signer gets
  a 403.
- `POST .../submit` returns 409 `submission_not_automated` with the manual steps.
- Citations resolve against stored records; unresolved markers stay unresolved.
- Originality reports a bounded finding and explicitly issues no certificate.
- Project deletion needs the project code as a literal confirmation; schema init only adds.
- Secrets live in `.env`, are never defaulted in code, and are redacted in responses and logs.

## 9. Handover checklist

| Requirement | Status | Where to check |
|---|---|---|
| Reliable Windows start | Verified on this workstation | `WINDOWS_QUICK_START.md`; Phase 13 UAT |
| Local AI operational | Verified with real calls | `ENV_SETUP_REPORT.md` §3; `llm_calls` |
| Autonomous workflow with human gates | Verified; run stops at `A01` | `test_workflow.py`; pilot run |
| Topic and journal discovery | Verified (journals; no CFP module) | Feature matrix rows 8, 15, 16 |
| Traceable research and evidence ledger | Verified | `test_evidence.py`; pilot rows |
| Complete manuscript generation | Implemented and tested, not yet exercised on the pilot | `test_citations.py`; Stage 5 |
| Independent review | Internal simulation only | Feature matrix row 20 |
| Version and approval history | Present for manuscripts and approvals | `tests/test_relationships.py` |
| Package and submission tracking | Package and manual record only | Feature matrix row 22 |
| Data protection and recovery | Backup/restore tested; residual risks stated | `FINAL_SECURITY_REPORT.md` |
| Budget enforcement | Verified, INR 0 spent | `test_costs.py`; live `.env` |

## 10. Next action

The pilot is paused at the end of **Stage 1** awaiting the researcher's topic approval. On
approval, Stage 2 (research protocol) begins and pauses again. No Stage 2 work has started.

The project already carries two earlier human approvals from 2026-12-12: `TOP-0004`
(`TOPIC_SELECTION`) and `PRO-0001` (protocol v1, approved with four fields still missing).
Neither is treated as approval of the refined direction in the Stage 1 dossier; an approved
protocol will be versioned rather than edited in place.
