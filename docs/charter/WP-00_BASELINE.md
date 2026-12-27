# WP-00 — Truth audit and authoritative baseline

Charter: LRAI-MASTER-CHARTER-001 v1.0 · Work package WP-00 (21 goals) · Audit date 2026-12-17
Auditor: Qoder (automated verification pass)

Charter §17 makes WP-00 mandatory before file-level implementation, and the charter states plainly
that **every current feature starts as `unknown` until source code, schema, API behaviour, tests and
actual browser workflows are verified**. Nothing below is inferred from the README, the master
spec, the onboarding guide, or demonstration screenshots. Every number has a stated measurement
method that can be re-run.

Standing constraints honoured during this audit: no `.env` read, print or copy; the live SQLite
database opened read-only (`file:...?mode=ro`) and never migrated, reset or written; no gate
approved; no spend, submission, email or payment; no external paid infrastructure; no test
assertions weakened or deleted; no recreation of the 34 root-level markdown documents deleted in
the working tree.

---

## 1. Repository baseline

| Item | Measured value | Method |
|---|---|---|
| Branch | `main` | `git rev-parse --abbrev-ref HEAD` |
| HEAD commit | `b364cad8d4da46bda0e63e134310198e087030a0` — "Import LexResearch AI codebase", 2026-12-15 17:02:43 +0530 | `git log -1` |
| Remote | `origin` → `https://github.com/mohithlingosme/AgentR.git` | `git remote -v` |
| Working tree | **dirty**: 54 modified + 34 deleted + 64 untracked = 152 porcelain entries | `git status --porcelain` |
| Deleted paths | 34 root-level markdown docs (`API_INTEGRATION.md`, `CHANGELOG.md`, …) | porcelain ` D` rows |
| `.env` | present, 8,738 bytes, 82 key-definition lines | size + `^[A-Z]` line count; **contents never read** |

The working tree carries substantial uncommitted drift from HEAD. Consequence for the whole
programme: **every charter change must be additive and reversible**, and no status may be pinned
against "HEAD" alone — status is pinned against the working tree as it actually runs.

## 2. Backend source surface

| Item | Measured | Method |
|---|---|---|
| Python files under `src/legalresearch` | 228 | recursive glob |
| Lines of Python | 77,826 | newline count over those files |
| Subpackages | 30 | directories containing modules |
| Test modules | 42 `test_*.py` in `tests/` (44 `.py` files total) | glob |
| Frontend TS/TSX/JS files | 55 under `frontend/src` | glob |

Package roles (from module docstrings): `api` 34 files · `providers` 22 · `ui` 22 (legacy
Streamlit) · `db` 19 · `services` 18 · `citation` 13 · `llm` 13 · `manuscript` 8 · `journals` 7 ·
`ops` 7 · `orchestration` 6 · `extraction` 6 · `cfp` 5 · `legal` 5 · plus 16 smaller domains
including `qualification`, `research_control`, `source_access`, `portfolio`, `opportunities`,
`originality`, `evidence`, `graph`, `literature`, `planning`, `cost`, `scheduler`, `research_tools`,
`profile(s)`, `samples`, `domain`.

The presence of `qualification`, `research_control` and `source_access` as real packages matters:
charter §9 requires the four control planes (Research Intelligence, Research Qualification,
Research Control/ARCS, Execution & Operations) to stay separate, and the package split is the first
evidence that the separation is structural rather than cosmetic. It is *not* yet evidence that the
planes are correctly isolated at the API and permission layer — that is a WP-01 test target.

## 3. HTTP API surface

| Item | Measured | Method |
|---|---|---|
| App factory | `create_app()` at `src/legalresearch/api/app.py:316`; constructs offline | direct import |
| Framework | FastAPI 0.168.0 / Starlette 1.10.0 | package metadata |
| Registered operations | **305** | flatten `app.openapi()` + `original_router.routes` |
| Operations in OpenAPI | 304 (1 excluded/hidden) | `app.openapi()["paths"]` |
| Unique paths | 273 registered / 268 in OpenAPI | same |
| By method (OpenAPI) | GET 167 · POST 123 · PATCH 6 · DELETE 6 · PUT 2 | OpenAPI |
| Router modules registered | 29 in `ALL_ROUTERS`, mounted under `/api/v1` at `app.py:500` | source |
| Decorator tally | 303 (`@router.<verb>`) | regex over `api/routes/*.py` (31 files = 29 routers + `_growth.py` helper with 0 routes + `__init__.py`) |
| `app.version` | 1.3.0 | runtime attribute |

*Audit-time rows, kept as measured on the day of the audit. Section 24 records what the closest-work
route did to them: registered 305 -> 306, decorator tally 303 -> 304, and the published pin
303 operations over 267 paths -> 304 over 268.*

`len(app.routes)` returns **35** on this FastAPI version and must never be quoted as an operation
count: routes are held in lazy `_IncludedRouter` nodes. Any future tooling that counts the API must
flatten the router or read the OpenAPI document.

Largest route modules by operation count: intelligence 22 · opportunities 19 · ops 17 · library 17 ·
publication 15 · journals 15 · research_control 14 · evidence 14 · legal 13 · planning 12 · jobs 11 ·
research_tools 10 · portfolio 10 · cfp 10 · projects 9 · flow 9 · analysis 9 · questions 8 ·
legal_asof 8 · system 7 · source_access 7 · pipeline 7 · costs 7 · profile 6 · manuscript 6 ·
environment 6 · approvals 6 · originality 5 · profiles 4.

## 4. Persistence

| Item | Measured | Method |
|---|---|---|
| ORM classes / `__tablename__` | 84 / 84 | AST-free regex over `db/` |
| Tables in `Base.metadata` | **85** (extra: `paper_theme_links`, a bare `Table` not an ORM class) | `Base.metadata.tables` |
| Model distribution | models_growth 33 · core 9 · output 8 · sources 7 · intelligence 6 · evidence 4 · legal 4 · plan 4 · cost 3 · cfp 2 · queue 2 · citation 1 · flow 1 | file scan |
| Migration mechanism | **no Alembic** — custom additive ledger, `src/legalresearch/db/migrations.py` | filesystem + source |
| Migration steps | 15 in `STEPS` (`migrations.py:400-455`), head = version 15 `portfolio_value` | source |
| Ledger guard rails | `ALLOWED_PREFIXES` / `DENIED_WORDS` enforce additive-only DDL | source |
| Live DB `data/legalresearch.sqlite3` | 61 tables; `schema_migrations` applied = **[1, 2, 3, 4]** | read-only query |
| Live DB `data/lexresearch.db` | 0 tables (empty) | read-only query |
| `flow_runs` rows in live DB | 0 | read-only query |

**DISC-006 (critical for WP-00)** — the live database sits at migration 4 while the code head is
migration 15: 61 of 85 modelled tables exist. The durable-queue and flow tables
(`flow_runs`, `run_queue`, `run_events`) that WP-01 depends on are in that unapplied band. This is
reported, **not remediated**, because the standing constraint forbids migrating the live database
from this audit. The correct remediation is an ordinary application start (the startup path applies
pending steps) or the user running `legalresearch migrate` deliberately. Until then, any claim that
queue, ARCS or portfolio features "work" against the user's own data is unverified.

## 5. Providers, agents, workflow

| Item | Measured | Method |
|---|---|---|
| Provider adapters | **21** = 8 scholarly + 13 legal (`*LEGAL_ADAPTER_TYPES` from `providers/legal/`) + Zotero, composed in `providers/registry.py:_ADAPTER_TYPES` | source + instantiation |
| Adapter cost classes | FREE 19 · FREE_KEY_REQUIRED 1 · LOCAL 1 · **PAID/OPTIONAL_PAID 0** | `registry.py:66` asserts non-free adapters raise |
| Enabled by default | 19 enabled / 2 disabled (`courtlistener`, `zotero`) | default settings |
| Scholarly adapter modules | arxiv, crossref, doaj, internet_archive, openalex, semantic_scholar, ssrn, zotero | filenames |
| Legal adapter modules | courtlistener, eur_lex, e_gazette, high_court, india_code, regulators, sso_legislation, supreme_court | filenames |
| Registered agents | **12** in `llm/agents/__init__.py:23 AGENT_CLASSES` (14 `Agent` subclasses exist) | source |
| Agent names | research_director, topic_discovery, academic_literature, evidence_auditor, originality_position, indian_legal_research, case_law_analyst, comparative_research, critical_review, scholarly_writing, peer_review, journal_discovery | source |
| Workflow steps | **47** over **16 stages** (`build_workflow()` in `orchestration/workflow.py`) | source |
| Step kinds | DETERMINISTIC 19 · EXTERNAL_FETCH 10 · LLM_ANALYTICAL 11 · HUMAN_APPROVAL 7 | source |
| Approval gate enum | `ApprovalGate` declares **14** (`domain/enums.py:290`); **7** placed as in-pipeline gates via `gates_in_workflow()` | source |
| Gate references | 141 `ApprovalGate.` references across 33 files; every one of the 14 has ≥1 reference | grep |

The zero-paid-adapter invariant is genuinely enforced in code, not merely configured — that is a
`verified-working` candidate for the paid-API-off charter requirement, subject to the test evidence
in §7 passing (it does).

**DISC-007 (closed in §19 — the text below is the original observation)** — enforcement depth across
the 14 declared gates is uneven. Raw reference counts
are only a proxy, but the thin ones are exactly the ones the charter's non-goal list cares about:
`SHARE_CONFIDENTIAL` 1 reference, `TOPIC_SELECTION` 2, `HUMAN_SUBJECTS` 2. Core enforcement lives in
`orchestration/{engine,directed,handlers}.py`, `llm/gateway.py`, `cost/ledger.py`, where 12 of the
14 members appear — `TOPIC_SELECTION` and `RESEARCH_PROTOCOL` do not. Whether those two are
nonetheless enforced elsewhere (e.g. only as data-writing gates with no machine path to bypass)
requires a targeted negative test, not a grep. WP-01 must produce an adversarial test per gate
before any autonomy expansion (charter §17).

## 6. Execution, CLI, packaging

| Item | Measured | Method |
|---|---|---|
| Worker loop | `orchestration/flow_runner.py` (614 lines): `run_worker_loop:537`, `start_worker:583`; started from the `create_app` lifespan (`api/app.py`) | source |
| Durable queue tables | `run_queue`, `run_events` (`db/models_queue.py:43,81`), `flow_runs` (`db/models_flow.py:25`) | source |
| Related run tables | workflow_runs, research_tasks, scheduled_jobs, discovery_runs, search_runs, external_tool_runs, evaluation_runs, opportunity_pipeline_events, feedback_events | source |
| CLI | `src/legalresearch/cli.py`, 1,216 lines, argparse, **19 subcommands**: init, projects, seed, status, run, resume, pipeline, ledger, approvals, export, costs, workflow, topics, protocol, jobs, ops, migrate, serve, worker | `sub.add_parser` count |
| Console script | `legalresearch = "legalresearch.cli:main"` — sole entry point | `pyproject.toml` |
| Scripts | `scripts/`: benchmark_discovery, build_desktop_icon, check_local_ai, check_web_ai, export_source, run_acceptance_benchmark (.py) + install_desktop_shortcut.ps1 | listing |
| Root launchers | `install_and_launch.ps1` is the only root `.ps1`; 2 `.ps1` in repo (≤2 deep, excluding `.venv`) | glob |
| Desktop build | `desktop/desktop_app.py`, `packaging/LexResearchAI.spec`, `packaging/version_info.txt`, `desktop/lexresearch.ico`, output `build_exe/LexResearchAI`, `dist_app` | listing |
| Frontend toolchain | React ^19.3.1, react-router-dom ^7.18.7, recharts ^3.11.3; Vite ^8.4.2, TypeScript ~5.9.3, Vitest ^5.1.2, Tailwind 4.3.5 | `frontend/package.json` |
| Frontend scripts | `dev` (vite) · `build` (`tsc -b && vite build`) · `preview` · `typecheck` · `test` (vitest run) · `test:watch` — **no lint script** | `frontend/package.json` |

The absence of any JavaScript lint/type-style gate is a concrete WP-01/ENG gap: the charter's
engineering goals assume a repeatable static-check path, and today the frontend has only `tsc -b`.

## 7. Verification runs (measured, not assumed)

| Suite | Command | Result |
|---|---|---|
| Backend | `.venv/Scripts/python.exe -m pytest -q --timeout=180 -p no:randomly` | **exit 0** · 879 collected = **876 passed, 2 xfailed, 1 skipped, 0 failed, 0 errors** |
| Test inventory | `pytest --collect-only -q` | 42 modules, 879 node ids (arithmetic verified against the progress-character tally) |
| Frontend types | `npm run typecheck` (`tsc -b`) | exit 0 |
| Frontend unit | `npm run test` (vitest run) | exit 0 · **7 files, 18 tests passed** (22.5 s) |
| Frontend build | `npm run build` | exit 0 · built in 3.44 s; largest chunk `charts` 444.61 kB (gzip 126.10 kB), `index` 300.83 kB (gzip 95.37 kB) |

Logs: `docs/charter/baseline-pytest.log`, `docs/charter/baseline-frontend.log`.

Warnings captured, both of which the charter treats as real risk rather than noise:

1. `StarletteDeprecationWarning` — `fastapi/testclient.py:1` still imports `httpx`; a future
   Starlette will drop it, which would break the whole HTTP test layer at once.
2. `SAWarning: Cannot correctly sort tables; there are unresolvable cycles between tables
   "approval_records, research_tasks"` — raised twice from `src/legalresearch/ops/export_project.py`
   (`:109`, `:372`). SQLAlchemy **skips those foreign keys** when ordering the export, so project
   export/import round-trips are not provably dependency-ordered. `tests/test_ops.py::
   test_project_export_and_import_preserve_records_but_reset_paid_approval` passes anyway, which
   means the existing test does not cover an ordering-sensitive case. This is a direct hit on
   LRAI-OPS backup/restore and on permanent scenario **E2E-06 (recovery and restore)** — restore
   correctness cannot be claimed from a passing test that does not exercise the cycle.

## 8. Version consistency — clean

`pyproject.toml:7`, `src/legalresearch/__init__.py:3` (`__version__`), runtime `app.version`, and
`frontend/package.json:4` all read **1.3.0**. No contradiction. Note this is *string* consistency;
it says nothing about release provenance, which is a WP-09/REL goal.

---

## 9. Discrepancy register

Severity: **S1** blocks a charter acceptance claim · **S2** must be fixed before the affected WP
closes · **S3** documentation/precision only.

| ID | Severity | Discrepancy | Evidence | Disposition |
|---|---|---|---|---|
| DISC-001 | S3 | Workspace tab count reported as 18 (guide), 17 (master spec baseline), 13 (README) | live code renders exactly 18 tabs: `TABS` in `frontend/src/tabs/index.ts`, mapped unconditionally at `frontend/src/pages/ProjectWorkspace.tsx:133-152`; 18 routes in `App.tsx`; 13 is the deprecated Streamlit UI (`README.md:107`) | **resolved** — 18 is the live answer, per charter DEC-015 "live code decides". Charter section 15 satisfied: no section was removed to hit a count; Source Rights and Research Cycle are reachable as dedicated pages (`SourceAccessCentre`, `ResearchCycleConsole`). |
| DISC-002 | S3 | README: "303 operations over 267 paths" | decorator tally is 303, but 305 operations register over 273 paths (304/268 in OpenAPI) | README undercounts by 2 because operations are added outside the decorator form. Re-measure with the flattened method before any README count is pinned. |
| DISC-003 | S3 | README: "85 declared tables" | 84 ORM `__tablename__` + 1 bare `Table` (`paper_theme_links`) = 85 in metadata | claim is correct but the derivation is undocumented; record the method so future counts agree. |
| DISC-004 | S3 | README: "21 adapters (8 scholarly, 13 Indian/EU/Singapore legal)" | 21 in `_ADAPTER_TYPES` is correct, but only 16 adapter **modules** exist; the legal group reaches 13 through configured endpoint families (high courts, regulators) | count adapters by instantiated class, not by file; make the README say so. |
| DISC-005 | S2 | ARIA tab semantics | `ProjectWorkspace.tsx:133-152` renders a `<nav aria-label="Project sections">` of router `Link`s with `aria-current="page"` — not `tablist`/`tab`/`tabpanel` | Works as navigation, but any charter acceptance goal stated in terms of "tabs" is unmet for assistive technology. Fix in WP-06 (UX) with a keyboard/screen-reader test; focus-visible styling does exist (`frontend/src/index.css:82`). |
| DISC-006 | **S1** | Live schema drift: migrations applied [1,2,3,4] vs head 15; 61 of 85 tables | read-only query of `data/legalresearch.sqlite3` | blocks `verified-working` for every feature whose tables are in the unapplied band (queue, ARCS, portfolio, intelligence). See section 15: rehearsed on a copy (additive, 0 rows lost); the live application stays an operator action. |
| DISC-007 | S2 | **RESOLVED (§17-§19).** Uneven gate enforcement was the original observation; the grep proxy was wrong. `TOPIC_SELECTION` and `RESEARCH_PROTOCOL` enforce through the directed flow's phase state (`directed.py:297-333`), not `is_approved`, and `HUMAN_SUBJECTS`/`DISPUTED_INTERPRETATION_SETTLED` enforce by raising `ApprovalRequired` inside the handler. Now proven by 165 decision-path + 56 blocking-path tests over all 14 gates. Residual: `SHARE_CONFIDENTIAL` has no enforcement point because no sharing action exists (vacuous, becomes a condition on any future sharing surface); the inbox-visibility half moved to DISC-016 | `tests/test_gate_adversarial.py`, `tests/test_gate_blocking.py`, enforcement map §19.1 | closed. Charter §17's per-gate adversarial precondition is met, so WP-01 autonomy work is no longer gated on it |
| DISC-008 | **S1** | Export/restore ordering unproven: SQLAlchemy refuses to sort `approval_records` ↔ `research_tasks` and skips those FKs; the passing test does not exercise an ordering-sensitive case | two `SAWarning`s from `src/legalresearch/ops/export_project.py:109,372` inside `tests/test_ops.py::test_project_export_and_import_preserve_records_but_reset_paid_approval` | directly undermines E2E-06 (recovery and restore) and the release target "successful verified restore on a clean target". **FIXED (section 14):** the real cause was the globally unique `flow_runs.code`, now reissued on import with a regression test. |
| DISC-009 | S2 | Test layer silently depends on a deprecated `httpx` import path | `fastapi/testclient.py:1` StarletteDeprecationWarning | pin the supported path and make the HTTP test layer independent of it before WP-09. |
| DISC-010 | S2 | No frontend lint/static-analysis gate; `tsc -b` is the only check | `frontend/package.json` scripts (dev, build, preview, typecheck, test, test:watch) | charter engineering goals assume a repeatable lint step; add one in WP-01 without weakening any existing assertion. |
| DISC-011 | S2 | Budget defaults still unreconciled: compiled fallback 200 in `config.py` vs `LRP_DEFAULT_PROJECT_BUDGET_INR=500` in `.env.example`, paid APIs 0 | charter DEC-006; existing money-control and journal-cost tests pin the compiled defaults | **decision-pending.** Do not invent a value. Implementation continues around it; record the conflict wherever budget is surfaced. |
| DISC-012 | S2 | ROQE rubric weights unreconciled | charter DEC-001 | **decision-pending**; WP-04 cannot set production thresholds without the reconciliation plus a frozen benchmark snapshot. |
| DISC-013 | S3 | 34 root-level documentation files are deleted in the working tree | `git status --porcelain` deletion rows | intentional user deletion — **do not recreate**. Documentation-accuracy goals must be satisfied from `docs/` and the app's own UI copy, not by restoring those files. |

## 10. What WP-00 can now assert as verified

Grounded in code plus a green suite, and nothing more:

- **Adapters are free-only by construction.** `_ADAPTER_TYPES` holds 21 adapters with cost classes
  FREE / FREE_KEY_REQUIRED / LOCAL, and `registry.py:66` raises on any non-free scholarly adapter.
  With 0 PAID/OPTIONAL_PAID measured at instantiation, "paid APIs disabled" is enforced in code, not
  merely configured.
- **Human gates are structurally present in the pipeline:** 7 of 47 steps are `HUMAN_APPROVAL`, the
  `ApprovalGate` enum declares 14, and every member is referenced somewhere (141 references, 33
  files). Machine-approval refusal **is** now proven, and so is blocking: 165 adversarial decision
  tests plus 56 per-gate blocking tests, mapped in §19.1.
- **Version strings agree** at 1.3.0 across Python package, runtime app, and frontend manifest.
- **The repository is green as it stands:** 1098/1101 backend tests pass (2 expected-fail, 1 skip),
  frontend typechecks, 18/18 unit tests pass, production build succeeds.
- **The four control planes exist as separate packages**, which is the necessary but not sufficient
  structural precondition for the charter's separation rule.

Everything else in the 164-goal register remains `unknown` until it has its own evidence record.

## 11. Statuses recorded

Written through `docs/charter/status.py` into `goal-status.json` and `goal-status.csv`:

| Goal | Status | Evidence anchor |
|---|---|---|
| LRAI-AUD-001 authoritative baseline | partially-implemented | sections 1-6 here; journey and UI verification still open (AUD-004) |
| LRAI-AUD-003 reconcile contradictions | partially-implemented | DISC-001 resolved, DISC-011/012 explicitly open |
| LRAI-AUD-005 test/quality baseline | partially-implemented | section 7 measured; DISC-008/009/010 are the open defects |
| LRAI-TST-001 test inventory reconciliation | partially-implemented | 879 node ids enumerated and reconciled against the charter's 899 TASK ids; per-goal mapping not yet complete |

| LRAI-AUD-004 complete journeys | partially-implemented | section 13; E2E-02..E2E-05 still to run |
| LRAI-AUD-006 traceability register | partially-implemented | section 16 note; `traceability.csv` reproduces charter totals, TC mapping is goal-granular |
| LRAI-DB-001 domain model | configuration-dependent | section 15: 61 live tables vs 85 modelled, 39 absent on the live workspace |
| LRAI-DB-002 additive migration | working-with-limitations | section 15 rehearsal on a copy: v4 -> v15, 0 tables lost, live file unchanged |
| LRAI-TST-005 migration/data tests | working-with-limitations | `tests/test_migrations.py` (15 tests) + the new restore test |
| LRAI-OPS-003 backup/restore | partially-implemented | section 14: import fixed and proven live; clean-target verification open |
| LRAI-TST-004 API/permission/error tests | working-with-limitations | 165 + 56 gate tests over all 14 gates; DISC-009/010 are the named limitations |
| LRAI-PRD-004 human accountability | working-with-limitations | sections 17-19: refusal, blocking, enforcement map; `SHARE_CONFIDENTIAL` vacant + DISC-016 inbox contract |
| LRAI-PRD-005 least privilege | partially-implemented | live refusals (409/403/422) + service-layer `PermissionError`; budget number awaits DEC-011/DEC-012 |
| LRAI-AUD-002 feature disposition | partially-implemented | `FEATURE_DISPOSITION.md` + `feature-disposition.csv`: 29 features, all 62 REQ ids dispositioned |

Register after this session: 164 goals, 15 with a recorded status, 149 still `unknown`
(`python status.py report`).

## 12. Immediate next actions, in charter order

1. **DISC-006 first.** Have the application restarted with the user's normal procedure so pending
   migration steps 5-15 apply to their own database; re-query the ledger read-only and only then
   attempt queue/ARCS/portfolio journey verification. No live migration from this audit.
2. **LRAI-AUD-004 journeys.** Run permanent scenarios E2E-01 through E2E-06 against a disposable
   server, temp database and temp config — never the live data directory — and record the observed
   state transitions.
3. **LRAI-AUD-002 / AUD-006.** Produce the PRESERVE / EXTEND / REFACTOR / REPLACE / DEPRECATE /
   REMOVE / DEFER disposition per requirement with evidence, then the canonical traceability register
   joining REQ-001 through REQ-062 to goals, tasks and tests.
4. **WP-01 P0 foundation**, gated on charter section 17: queue durability, named-human actor
   enforcement, budget ceilings, network-safety guards, backup/restore (which needs DISC-008 fixed),
   and the per-gate adversarial tests for DISC-007.
5. DEC-001, DEC-006 and the other pending product-owner decisions stay untouched; unaffected work
   continues and no value is invented to unblock them.

## 13. Journey verification (disposable instance, live data never touched)

Three probe generations ran against a real `uvicorn` process on port 8099 with `LRP_HOME`,
`LRP_DATABASE_PATH`, `LRP_UPLOAD_DIR`, `LRP_LOG_DIR` and friends pointed at
`%TEMP%\lrai-journey-probe3`, plus `LRP_OFFLINE_MODE=true`. The live `data/` directory was not used,
not written, and not booted against -- booting it would have let startup create the 39 absent tables,
which is a migration and therefore an operator action, not an audit action.

| Artefact | Result | What it proves |
|---|---|---|
| `journey_probe.py` / `journey-probe-result.json` | 27 checks: PASS 18, INFO 7, BLOCKED 1, FAIL 2 | whole-tab reachability over 304 OpenAPI operations; both FAILs were probe errors (wrong actor transport, wrong identifier key) |
| `journey_probe2.py` | clean-db read: `current_version 0 / head 15 / pending 1-15 / 100 tables` | a fresh install is complete; the ledger stays empty because only the CLI writes it |
| `journey_probe3.py` / `journey-probe3-result.json` | PASS 6, INFO 6, BLOCKED 1, FAIL 0 | the actor model, the money gates, the export/import path and the queue tables, read directly |

Measured journey state transitions (project `PRJ-3A44A2`, disposable database):

1. `POST /projects` -> created, code from `resp["project"]["code"]`.
2. `POST /flow/start` -> HTTP 200, `created: true`, run status `QUEUED`.
3. The in-process worker drains the chunk and the run parks: `status WAITING_HUMAN`,
   `current_phase topics`, `next_action choose_topic`, `stop_reason "approve one topic"`,
   run code `FLOW-9050013488`, and `topic_candidates: 10` produced offline from stored signals.
4. Actor enforcement, live: budget raise signed as a machine -> **403 `human_actor_required`**;
   enabling paid APIs through the settings route -> **409 `paid_api_switch_not_here`**;
   machine-signed project delete -> **422 `invalid_request`** (validation before policy).
   Every refusal body is the `{"error": {...}}` envelope, not FastAPI's `detail`.
5. `POST /ops/projects/export` -> 200, bundle `prj-3a44a2-project-...`, `files: 2`,
   counts `{audit_logs: 10, research_projects: 1, flow_runs: 1, run_queue: 1, topic_candidates: 10, run_events: 3}`.
6. `POST /ops/projects/import` -> **201**, new code `PRJ-3A44A2-IMP`, same table counts restored,
   `reset: {paid_api_approved: false, scheduled_jobs: "disabled"}` with the note that approval and
   audit history is copied as history and cannot re-authorise anything.

## 14. DISC-008 -- closed: the restore path was broken and is now fixed

**Symptom.** Step 6 above returned **HTTP 500**, `sqlite3.IntegrityError: UNIQUE constraint failed:
flow_runs.code`, traceback in `%TEMP%\lrai-journey-probe3\logs\lexresearch.log`.

**Root cause.** `FlowRun.code` is declared `unique=True` across the whole database
(`src/legalresearch/db/models_flow.py`), while it is generated as an opaque handle
(`f"FLOW-{uuid4().hex[:10]}"`, `orchestration/flow_runner.py:158`). The exporter carried the original
code into the import, so restoring a project **into the same installation it came from** -- the exact
case the charter's recovery scenario requires -- collided with the still-present source row. The
existing test exported to a fresh database, which is why 879 tests were green over a broken restore.

**Fix.** `src/legalresearch/ops/export_project.py` now reissues a non-colliding code through
`_unique_flow_code()` while every other column, and every foreign key remapped by id, is carried
across unchanged. The module docstring records the one exception to "copy everything".

**Proof.** `tests/test_ops.py::test_import_regenerates_the_globally_unique_flow_run_code` asserts the
imported run keeps its `WAITING_HUMAN` / `topics` / `choose_topic` state under a *new* code while the
source run's code is untouched. Removing the hook brings the `IntegrityError` back; with it restored,
`pytest tests/test_ops.py -q` exits 0 and the live import returns 201 (step 6 above).

## 15. DISC-006 -- quantified and rehearsed on a copy (live file untouched)

`docs/charter/live_migrate_rehearsal.py` copies `data/legalresearch.sqlite3` to a temp directory and
aims an explicit engine at the copy, so no code path can reach the live file.

| | before | after |
|---|---|---|
| ledger version | 4 of head 15 | 15 of 15 |
| pending steps | 11 (5 queue_and_events ... 15 portfolio_value) | 0 |
| `schema_migrations` rows | 4 | 15 |
| tables | 61 | 100 |
| modelled tables absent | 39 | 0 |
| total rows | 22,880 | 22,891 |
| tables lost | -- | **0** |
| row-count changes | -- | **only `schema_migrations` 4 -> 15** |
| live file changed by the rehearsal | -- | **False** |

So the eleven pending steps are additive and data-preserving on the operator's own data shape, and the
drift is stale-workspace state rather than a schema defect. Applying it to the live database remains
the operator's decision: `python -m legalresearch.cli migrate --dry-run`, then without the flag.

## 16. New discrepancies from the journey probes and the workspace audit

| id | sev | finding | evidence | disposition |
|---|---|---|---|---|
| DISC-014 | S3 | `docs/USER_GUIDE.md:272` says a `/profile` save is refused with 403 for a non-USER actor; the route is deliberately ungated | `src/legalresearch/api/routes/profile.py` header: "Two routes, no gate"; probe got a successful save | documentation-accuracy defect; correct the guide text in WP-06 alongside the other copy, do not add a gate the source deliberately omits |
| DISC-015 | S2 | A run that produced 10 topic candidates reports `steps_done: 0` | `journey-probe3-result.json` "flow parked"; `flow_runner.py:400` takes `progress["steps_done"]` from the chunk outcome, and the first chunk parks before reporting | dashboard accuracy: report completed machine work even when the chunk ends in a human wait. WP-01 metric fix with a test |
| DISC-016 | S1 | The human-gate mechanisms are inconsistent: `/approvals` was empty (0 PENDING rows) while the run was parked at `choose_topic`, yet the journal-target gate does open a PENDING `ApprovalRecord` when it parks | `planning/topics.py:622` creates the `TOPIC_SELECTION` record **at decision time**, `orchestration/directed.py:655` creates `JOURNAL_SELECTION` PENDING when the gate opens; `samples/dataset.py:1129` states the pipeline gates are all created PENDING | the topic gate is discoverable only from the flow status payload, not from the approvals inbox, so an operator watching approvals sees nothing waiting. Decide one contract in WP-01 (charter section 17 precondition, tied to DISC-007) and add the per-gate adversarial test |
| DISC-017 | S2 | A fresh install reports 15 pending migrations while its schema is already complete | `journey_probe2.py` clean-db read: `pending 1-15` with `tables 100` and 0 drift; `plan()` computes the version from the ledger but the ledger is only written by the CLI | migration status reads as an emergency when it is not. `plan()` should distinguish "ledger behind" from "schema behind"; `drift.missing_tables` already carries the truth, so surface it as the primary signal. WP-01, covered by `tests/test_migrations.py` |
| DISC-018 | S2 | The live workspace cannot exercise 39 modelled tables until the operator migrates | section 15 above | blocks `verified-working` for queue, ARCS, portfolio, qualification and manuscript features on the **live** instance only; all of them verify on a disposable instance today |
| DISC-020 | S2 | **FOUND AND FIXED by the IA audit.** `ProjectWorkspace` mounted the active tab body even when the project could not be read, so a dead deep link showed the section's own empty states as if they were facts about a project that does not exist | `frontend/src/pages/ProjectWorkspace.tsx:159` (unguarded `<Tab/>`), surfaced by `frontend/src/pages/ProjectWorkspaceIA.test.tsx` asserting the no-section case and failing against the shipped code | fixed by rendering the body only when the read did not definitively fail (`!showMissing`), with the reason stated in a comment. Test now passes; frontend suite 28/28, `tsc -b` clean, `vite build` clean |
| DISC-021 | S3 | An unknown tab slug silently renders the Overview section: `TABS.find(...) ?? TABS[0]` | `ProjectWorkspace.tsx:63` | compatible-by-design (a stale bookmark still opens the project), but it reads as a working page showing the wrong section. WP-06 copy work: keep the fallback, name the unknown slug. Now pinned by a test so the behaviour cannot change unnoticed |

## 17. DISC-019 -- actor classification hole found by the adversarial matrix, and closed

**Attack shape.** `POST /api/v1/approvals/{id}/decision` with

```
X-Actor: Meera Krishnan        X-Actor-Kind: AUTOMATION
{"decision": "APPROVED", "actor": "Meera Krishnan"}
```

returned **200 recorded** for every one of the 14 gates.

**Root cause.** `deps.actor_identity` compared the declared kind only against
`ACTOR_KINDS = (USER, AGENT, SYSTEM)`. A value outside that tuple was discarded and control fell
through to the name heuristic, and a person's name never matches `_MACHINE_ACTOR_RE`. So an automated
caller that *honestly* declared a machine role in a vocabulary the platform does not use ("AUTOMATION",
"MACHINE", "BOT", "worker", "svc-7") was classified `USER`, while a caller that lied and sent `USER`
with a bot-shaped name was correctly refused. The rule penalised honesty and rewarded pretence.

**Fix.** `src/legalresearch/api/deps.py` now treats a non-empty declared kind that is not in
`ACTOR_KINDS` as a machine claim (`AGENT`). An absent header still means "no claim made", which is the
browser's case, so nothing about ordinary human use changes. The docstring states the three refusals.

**Test.** `tests/test_gate_adversarial.py` -- 165 tests, all passing -- parameterizes every gate against:
machine-shaped name claiming USER; declared `AUTOMATION`; bare role name; unnamed caller; seven
unrecognised kind strings; a service-layer bypass that calls `decide_approval` directly; a `PENDING`
"decision" value; and a machine attempt to flip a decision a human already recorded. It also pins the
vocabulary contract (the `/approvals/gates` route equals the enum; every gate has both `unlocks` and
`does_not`) and the durable-record contract (the name lives in `payload.decided_by_name` plus an
`approval.approved` audit row with `actor_kind=USER`, not in the `users` FK, which stays empty for a
researcher who is not a user row).

## 18. WP-01 gate precondition status (charter section 17)

| precondition | status | evidence |
|---|---|---|
| queue durability | verified | `tests/{test_run_queue,test_queue_reclaim,test_step_deadline,test_orchestration_concurrency,test_cooperative_cancel}.py` + `run_queue`/`run_events` rows read directly off a disposable DB in probe3 |
| named-human actor enforcement | **hardened this session** | DISC-019 fix + the 165-test adversarial matrix |
| budget ceilings | verified in code, decision pending on the number | `config.py` defaults (200 INR compiled, paid 0, per-call 0) vs `.env.example` 500 = DISC-011, DEC-006 |
| network-safety guards | verified | `tests/{test_offline_guard,test_ssrf_guard,test_bind_policy}.py`; whole journey ran under `LRP_OFFLINE_MODE=true` |
| backup/restore | import defect closed, clean-target verification open | sections 14 and 15 |
| per-gate adversarial tests | **done for both paths** | decision path: 165 tests (`test_gate_adversarial.py`); blocking path: 56 tests (`test_gate_blocking.py`); enforcement map in section 19.1 |

DISC-007 is **closed** by sections 17-19: no gate can be decided by a machine, and every gate that has
an action to gate blocks it. The residual is not enforcement but discoverability (DISC-016) plus the
vacant `SHARE_CONFIDENTIAL`, recorded as a condition on any future sharing surface.

## 19. DISC-007 -- closed: the blocking half, measured per gate

`tests/test_gate_blocking.py` -- 56 tests, all passing -- drives the real `Orchestrator` over a
disposable SQLite DB and parameterizes **all 14 gate values** through the four claims that matter:

| claim proven for every gate | how |
|---|---|
| a PENDING gate stops the governed handler | both park routes: the declarative one (`step.requires_approval` + `approval_gate`, `engine.py:453`) and the handler-raised one (`raise ApprovalRequired`, `engine.py:567`); the registered handler's invocation counter stays at **0** and the task parks at `WAITING_APPROVAL` with a PENDING record scoped to `task.code` (`task_id` set) |
| a machine cannot unblock it | `decide_approval` raises `PermissionError` for kinds `AGENT`, `AUTOMATION`, `""`, `SYSTEM`; the transaction rolls back, the record is still PENDING, the step still parks, the handler still never runs |
| a rejection keeps it stopped | human `REJECTED` -> `is_approved` false, step still parks, handler invocation count 0 |
| a human approval releases exactly one execution | human `APPROVED` on a reopened ask -> the governed handler runs **exactly once** and the task reaches `COMPLETED` |

**Suite after both new modules:** `.venv/Scripts/python.exe -m pytest -q -p no:randomly` -> exit 0,
1101 collected = **1098 passed, 2 xfailed, 1 skipped, 0 failed** (baseline was 879/876). Log:
`logs/full2-*.log`; counts derived from the progress-character histogram (16 lines, 1098 `.` + 2 `x` + 1 `s`).

### 19.1 Where each gate is actually enforced (source-verified, replaces the grep proxy)

Reference counting was the wrong instrument. Enforcement uses **four** mechanisms, and two gates were
being enforced by a mechanism the grep could not see:

| mechanism | gates | call site |
|---|---|---|
| declared step gate in the pipeline | FINAL_THESIS, ORIGINALITY_CONCLUSION, FINAL_MANUSCRIPT, JOURNAL_SELECTION, CONTACT_EDITOR, SUBMIT_PAPER, MAKE_PAYMENT | `orchestration/workflow.py:71,88,242,274,296,301,306` -> `Step(approval_gate=...)` -> `engine.py:453` |
| handler raises `ApprovalRequired` mid-work | DISPUTED_INTERPRETATION_SETTLED, HUMAN_SUBJECTS | `orchestration/handlers.py:843`, `handlers.py:1114` -> `engine.py:567` |
| route/service-level `is_approved` | EXTERNAL_MODEL_UPLOAD, PAID_API_SPEND | `llm/gateway.py:393`, `handlers.py:1387`; `api/routes/costs.py:432`, `cost/ledger.py` |
| phase-state gate in the directed flow | TOPIC_SELECTION, RESEARCH_PROTOCOL | `orchestration/directed.py:297-333`: `advance` returns `{"requires": "human", ...}` and **runs nothing** until an approved topic and then an `APPROVED` protocol row exist. These check `project.phase`/`protocol.state`, **not** `is_approved(gate)` -- which is why they read as unenforced in section 5 and why DISC-016 exists |

**Consequence for DISC-007: closed.** 13 of 14 gates have an enforcement point that was exercised, and
`SHARE_CONFIDENTIAL` has none because the product contains no sharing action to gate -- the guarantee
holds vacuously ("no endpoint ... emails an editor", `deps.GUARANTEES`), and any future export-to-
third-party, share-link or upload surface must make `SHARE_CONFIDENTIAL` a precondition at its own
boundary. That is a WP-04+ condition, not a present defect.

**Consequence for DISC-016: sharpened, still open.** The topic and protocol gates block correctly but
report their decision through `protocol.state` / the topic decision route rather than through a PENDING
`ApprovalRecord` at the moment they park. So the enforcement is real while the *operator-visible inbox*
is not. The fix is a contract decision (open the `ApprovalRecord` when the phase gate blocks), not a
security fix -- and it is now testable: `test_gate_blocking.py` already asserts the PENDING record
exists for the two engine routes, so a phase-gate test asserting the same is the WP-01 work item.


## 20. LRAI-UX-005 -- workspace information architecture reconciled

`docs/charter/build_workspace_ia.py` parses the shipped code (`tabs/index.ts`, `navigation.ts`,
`App.tsx`, `StageId`) and emits `WORKSPACE_IA.md` + `workspace-ia.csv`. Measured:

```
tabs=18 nav_groups=13 stage_sections=12 routes=20 centres=17 stages=16 stage_placements=16
unplaced=- doubled=-   duplicate nav slugs=-  stale nav slugs=-  ungrouped=-
routes-without-inventory=['/projects/:ident', '/projects/:ident/:tab']  (the two param routes)
dispositions={'PRESERVE': 17, 'COMBINE-WITH-CANDIDATE': 1}
```

- **TASK-01 (inventory):** 18 tabs with labels, hints and lazy chunks; 13 `RESEARCH_NAV` sections;
  20 routes across 17 inventoried destinations; every tab in exactly one nav group, no stale slug,
  no ungrouped tab -- these are asserted by the script, which exits non-zero if they diverge.
- **TASK-02 (17 vs 18):** closed. The live set is 18; `grep -ri seventeen frontend/src README.md
  docs/USER_GUIDE.md` = 0 hits, and `navigation.test.ts` pins `navSlugs == TABS slugs`, so the count
  cannot drift silently. The 17 figure lives in a specification document that is not in this
  repository, so it is recorded as a historical documentation value, not a defect.
- **TASK-03 (lifecycle mapping + classification):** `STAGE_GROUPS` lays all 16 stages over 12 sections
  exactly once (re-measured, not trusted from the comment); three sections derive their state from
  counts instead of `current_stage`. 17 destinations are `PRESERVE` with a stated unique purpose;
  `readiness` is the single `COMBINE-WITH-CANDIDATE` because it overlaps the Approval centre -- kept
  separate deliberately, since signing is machine-wide and a project tab must not become the place a
  person signs every gate.
- **TASK-04 (deep links):** `/projects/{ident}` → `Navigate to="overview"`; every tab addressable at
  `/projects/{ident}/{tab}`; unknown slug falls back (now named as DISC-021). No navigation change was
  made, so no redirect table or migration guidance is required.
- **TASK-05 (Source Rights / Research Cycle without new tabs):** satisfied by the shipped shape --
  `/source-access` and `/research-cycles` are Research Intelligence destinations and are absent from
  `TABS`. Adding them as tabs is explicitly not needed.
- **TASK-06 (tests):** `frontend/src/pages/ProjectWorkspaceIA.test.tsx` -- 10 new tests: every registry
  slug mounts its own section with exactly one `aria-current` chip, bare-project redirect, unknown-slug
  fallback, chip navigation, **browser back** through two sections, project switching re-reading chrome
  for the route's ident, unreadable project showing the error without mounting a body (DISC-020), the
  brand-new-project announcement, and the "nothing here can be approved by a machine" header contract.
  Still untested: an **archived** project state, because no archive concept exists in the code --
  recorded as an open product question, not assumed.

Frontend after this: **8 files, 28 tests passing** (was 7/18), `tsc -b` clean, `vite build` clean in
3.84 s with unchanged chunk sizes.
## 21. LRAI-PRD-007 audit: two novelty-claim defects, both closed

Auditing the novelty/originality goal (charter: *"a missing search result is not a research gap"*)
turned up two ways the product could produce exactly that error. Both are fixed with a regression
test, and both are filed in `config/ci_regressions.yaml` so the fix cannot be deleted silently.

| ID | Severity | Discrepancy | Evidence | Disposition |
|---|---|---|---|---|
| DISC-021 | **S1** | `POST /projects/{code}/gaps/{id}/review` let any actor kind write `status` and `unresolved`. Only `requires_human_review` checked for `USER`, so an automated caller could close a gap it had just "annotated" — while `frontend/src/api/client.ts:371` calls the endpoint human-only and `frontend/src/tabs/GapsTab.tsx:121` renders the button behind `humanOnly` | read `src/legalresearch/api/routes/questions.py:258-266` and `deps.human_signature` (`deps.py:386-394`, which deliberately does not raise); reproduced as a 4-shape refusal matrix | **resolved.** The decision fields now require `actor_kind == "USER"` and refuse with 403 `human_actor_required`; a machine may still append an observation, and the refused call leaves no annotation behind either. Test: `tests/test_gate_adversarial.py::test_an_automated_caller_cannot_close_a_research_gap` |
| DISC-022 | S2 | A provider that never answered left **no** `search_query_logs` row: `discovery.py` built the in-memory `ProviderOutcome(status="ERROR")` and returned before `ingest.record_search`, so the coverage ledger could not distinguish "asked and the provider died" from "never asked" — and both read as "nothing published" | `src/legalresearch/services/discovery.py:256-258` (failure branch had no persist); `tests/test_discovery_concurrency.py:210` only ever asserted the success path (`2 logs, all OK`) | **resolved.** The failure branch now records the search with `status=ERROR`, the error text, and `total_available` left NULL (zero would be the provider asserting an empty corpus, which it never said). The pair is still not checkpointed, so the retry is logged as a second attempt rather than replacing the first. Test: `tests/test_discovery_concurrency.py::test_a_provider_that_never_answers_is_still_recorded_as_a_search` |

### What these two fixes do *not* buy

The acceptance objective is "no novelty claim derived solely from empty/failed searches", and
`originality/engine.py` still derives `OriginalityFinding` from collected-record counts and lexical
overlap (`engine.py:222-243`, threshold `MIN_EVIDENCE_RECORDS = 12`); search coverage enters only as
`_limitations` text (`engine.py:289-309`). Measured directly on a disposable in-memory database: 14
papers with **zero** `SearchQueryLog` rows produce `STRONGLY_DIFFERENTIATED` at `moderate`
confidence, and adding an `ERROR` search plus a zero-result search leaves the finding unmoved. So:

- DISC-022 makes the outage *visible and reproducible*; it does not make the classifier *obey* it.
- The charter's five outcome classes are not all representable. `OriginalityFinding` measures overlap
  with what was collected, so only *pre-empted* (`SUBSTANTIALLY_DUPLICATED`) and *uncertain*
  (`INSUFFICIENT_EVIDENCE`) map; **supported / probable / no-gap have no value**, and gap rows use
  unvalidated free text (`models_evidence.py:158` `gap_type`, `:166` `status` default `OPEN`).
- `ResearchGap.competing_work` is written only by the deprecated Streamlit tab
  (`ui/tab_gaps.py:283-290`) and `ContraryAuthorityReport` (`api/routes/legal_asof.py:138-174`) is
  never joined into originality scoring, so a verdict can still issue with no contrary evidence.
- `LRAI-PRD-007` therefore stands at **partially-implemented**, not working. Closing TASK-04 means a
  coverage-aware classifier plus the missing outcome classes, and TASK-03 needs contrary material
  recorded outside Streamlit. That is WP-04 (ROQE) work, and DISC-012 (unreconciled rubric weights)
  has to be decided first or the threshold has no defensible basis.

## 22. DISC-023 -- the coverage-aware classifier, closed

Section 21 named the remaining hole in `LRAI-PRD-007` and left it open as work. It is now closed, and
the fix is smaller than the audit implied because every input already existed.

| Field | Value |
|---|---|
| Id | DISC-023 (severity S1) |
| Defect | `originality/engine.py` chose the finding from `len(rows)` against `MIN_EVIDENCE_RECORDS = 12` and the top composite overlap. `SearchQueryLog` was read two lines earlier, but only to populate `providers_searched`, `search_count` and the `search_limitations` prose. Nothing about coverage reached the class. |
| Measured before | 14 screened papers, zero search rows, one research question → `STRONGLY_DIFFERENTIATED`. Reproduced here by removing the new clause: 4 of the 6 new tests fail, and the failure message is that same string. |
| Fix | `coverage = {q.provider for q in searched if str(q.status) in ("OK", "CACHE_HIT")}` joins the `INSUFFICIENT_EVIDENCE` condition (`coverage` at `engine.py:226`, tested at `:228`). A library with no answered search is now reported as insufficient evidence at low confidence, and the approval gate still opens for a human. |
| Test | `tests/test_novelty_coverage.py` (6 tests, owned by `critical`): unsearched library; `ERROR`, `BLOCKED` and `HTTP_503` attempts; a `0 results` answer; and one answering provider out of two. |

The distinction that matters is between a provider that *did not answer* and one that answered
*nothing*. An unanswered search carries no information about the literature, so it may not support an
absence claim. A search that returned zero records is the provider asserting it found nothing, which
is exactly the evidence a gap needs -- and it still counts as coverage here, while the limitations
list names it separately. `DISC-022` was the precondition for this: it made failed searches leave a
row, so "asked and died" became distinguishable from "never asked", and this section is where that
difference is finally *used* rather than merely recorded.

## 23. What still keeps LRAI-PRD-007 at partially-implemented

  *(Written before section 24. The first and third bullets below are kept as the reasoning that
  ordered the work; both are now closed and section 24 says what replaced them.)*

- ~~TASK-04's five classes (`supported`, `probable`, `uncertain`, `pre-empted`, `no-gap`) are still not
  the emitted vocabulary. `OriginalityFinding` is a proximity grade; `supported`, `probable` and
  `no-gap` have no value, so the engine can describe how close the corpus looks but not whether the
  researcher's claimed gap survives the search.~~ **Closed by section 24:** the classes are emitted,
  persisted at schema step 16, and displayed; `SUPPORTED` remains capped behind answered coverage and
  the human gate.
- TASK-03's contrary material is recorded for legal currency (`legal/asof.py:235`
  `ContraryAuthorityReport`, surfaced at `api/routes/legal_asof.py:144`) and is never joined into
  originality scoring -- `engine.py` contains no reference to it, so a pre-empting paper found there
  cannot lower a finding.
- ~~`ResearchGap.competing_work` ... remain unvalidated free text with no API writer outside the
  deprecated Streamlit tab (`ui/tab_gaps.py:289`)~~ **Half closed by section 24:** `competing_work` now
  has a validating HTTP writer that normalises the citation and stamps the actor. Still open:
  `evidence_basis` has no writer at all, and nothing links a gap row back to a `SearchQueryLog` row --
  coverage is enforced for the *report*, not per *gap*.
- `DISC-012` (ROQE rubric weights unreconciled) still has to be decided before any overlap threshold
  in this engine can be called calibrated rather than chosen.

## 24. LRAI-PRD-007 TASK-04 -- the five gap outcomes exist, are persisted, and are shown

Section 23's first bullet was that the five classes were not the emitted vocabulary. They are now.

| Piece | Where | What it does |
|---|---|---|
| Vocabulary | `originality/engine.py` `NoveltyClass` | `SUPPORTED`, `PROBABLE`, `UNCERTAIN`, `PRE_EMPTED`, `NO_GAP` -- a word about the *claim*, kept separate from `OriginalityFinding`, which is a word about the *corpus*. |
| Derivation | `originality/engine.py:_novelty` | Ordered and deterministic: an insufficient library is `UNCERTAIN` whatever the gaps say, a duplicated contribution is `PRE_EMPTED` whatever the gaps say, no open gap is `NO_GAP`, fewer than `MIN_ANSWERING_PROVIDERS = 2` answering providers is `UNCERTAIN`, and `SUPPORTED` requires all five `GAP_LEGS` on record. Everything else with low overlap is `PROBABLE`. |
| Persisted | schema step 16 `novelty_classification` | `originality_reports.novelty_class` (default `UNCERTAIN`) and `novelty_basis` (JSON, default `{}`). Additive; no table. |
| Inspectable | `novelty_basis` | `reason`, `legs`, `missing_legs`, `measured` (the counts behind each leg) and `provisional_until`, so a reader can see which row the class was inferred from rather than being handed a verdict. |
| Displayed | `ui/tab_originality.py`, `frontend/src/tabs/ManuscriptTab.tsx`, `originality/engine.py:report_markdown` | The gap outcome renders beside the proximity grade in all three surfaces; the missing legs are named with the route that would supply them. |
| Closest work | `POST /api/v1/projects/{ident}/gaps/{gap_id}/competing-work` | The leg that had no HTTP writer: a machine may now record the closest study, and may not settle the gap. |

### What the closest-work route guarantees, measured

`tests/test_gate_adversarial.py::test_recording_competing_work_is_open_to_a_machine_and_settles_nothing`
asserts each of these against the live ASGI app rather than against a description of it:

- a gap belonging to another project answers `404` -- the route is project-scoped before it is anything else;
- the citation is normalised (`" Rao 2024 —   statutory duty analysis "` is stored collapsed and trimmed), and
  the entry carries `recorded_by` plus `actor_kind`, so the observation is attributable;
- an `X-Actor-Kind: AUTOMATION`-style impersonation still records the row with the *resolved* kind
  (`AGENT`), not the claimed one;
- the gap is `OPEN` and `unresolved is True` afterwards, and the response note says it "does not close
  the gap" -- the DISC-021 split (record anything, decide nothing) replicated on the new surface;
- a duplicate citation answers `409 already_recorded` and leaves exactly one `AuditLog` row
  (`api.gap_competing_work_recorded`) for the accepted write -- a refusal writes nothing.

### Numbers this pass invalidated and re-measured

| Claim | Before | Measured 2026-12-18 |
|---|---|---|
| OpenAPI surface | 303 operations over 267 paths | **304 operations over 268 paths** (`projects` 125 -> 126; one operation, `GET /`, sits outside the prefix and is excluded by the same filter `tests/test_truthful_claims.py` uses) |
| Other §3 tallies | registered 305 · decorator tally 303 | **registered 306 · decorator tally 304** (both re-counted the same way); the in-prefix method split is GET 166 · POST 124 · PATCH 6 · DELETE 6 · PUT 2 |
| `docs/charter/api-operations.json` | 304 rows = the 303 audit-time `/api/v1` operations **plus** `GET /`, so its length agreed with the published pin by coincidence and it had no entry for the new route | regenerated by `docs/charter/build_api_operations.py`, which applies the pinned prefix filter: **304 rows over 268 paths**, `GET /` absent, the closest-work route present |
| Schema head | 15 of 15 (`portfolio_value`) | **16 of 16** (`novelty_classification`), from `python -m legalresearch.cli init` on a fresh temp file |
| Physical tables | 100 (85 declared + mirrors) | **100**, `schema version: 16 of 16`, FTS5 available |
| Live workspace (read-only probe) | version 4, 61 tables | unchanged -- still version 4; the operator action in DISC-006 was not taken |
| Migration rehearsal on a *copy* | 4 -> 15 rehearsed in section 15 | **4 -> 16**: 12 pending steps applied, 61 -> 100 tables, 39 tables added, 0 lost, rows 22881 -> 22893, and the only table whose row count moved is `schema_migrations` (4 -> 16). `live file unchanged during rehearsal: True`. |

Republished in: `README.md`, `docs/release/04_SCHEMA_AND_MIGRATIONS.md`,
`docs/release/05_API_OPENAPI_REPORT.md`, `docs/release/02_ARCHITECTURE_MAP.md`,
`docs/release/01_AUDIT_AND_DISPOSITION.md`, `docs/release/15_REAL_SOURCE_E2E.md`,
`docs/API_CONVENTIONS.md`, `docs/release/18_RELEASE_NOTES_WINDOWS_UPGRADE.md`,
`config/ci_regressions.yaml` (DISC-006), `docs/charter/api-operations.json` (regenerated from the new
`docs/charter/build_api_operations.py`), `docs/charter/TRACEABILITY.md` and
`docs/charter/traceability.csv` (regenerated from `goal-status.json`), and
`docs/charter/FEATURE_DISPOSITION.md` (regenerated from `docs/charter/build_disposition.py`).

### What TASK-04 does *not* buy

- `SUPPORTED` is still provisional. `provisional_until` names the human `ORIGINALITY_CONCLUSION`
  gate, and TASK-05 (that gate deciding the published wording) is what closes the loop. Nothing here
  issues an originality certificate.
- `explicit_limitations` is satisfied by the engine's own limitations section, so the leg is
  currently always true. It is kept in the list because the charter lists it, and the code says so at
  `engine.py:254-257`; if limitations ever become optional the leg flips and the class drops.
- The contrary-authority reports feed the *gap* leg (`contrary_literature`) but still do not lower the
  proximity `finding`, so a pre-empting paper found through `/legal/.../contrary-reports` cannot by
  itself produce `PRE_EMPTED` -- `PRE_EMPTED` today comes from a `SUBSTANTIALLY_DUPLICATED` overlap in
  the collected corpus. Section 23's second bullet stays open for that half.
- Coverage is still measured per *project*, not per *gap*: any open gap with competing work satisfies
  the closest-work leg for the whole library. Section 23's third bullet narrows to this.
- `DISC-012` (unreconciled ROQE weights) still precedes any claim that the overlap thresholds are
  calibrated rather than chosen.

## 25. LRAI-SEC-001 -- SSRF, DNS rebinding and redirect protection

Charter card `LRAI-SEC-001` (P0, WP-01, REQ-054, dependencies LRAI-ENG-003 + LRAI-AUD-003, reference
`SEC-TST-001`, guardrail: *"Do not treat a URL as safe because its initial hostname appears public."*).
Acceptance objective: requests to prohibited private or metadata destinations are blocked, including
through redirects and DNS changes, on every URL-ingestion and provider path, with automated coverage.

The inherited state was a genuine SSRF guard -- `validate_outbound_url` refused non-https schemes,
private/loopback/link-local/multicast/reserved ranges, metadata hosts, `.local` names and embedded
credentials, and `HttpGateway` re-validated every redirect hop -- and the card was still open because
that guard only ran on traffic the *provider* gateway made. The audit (TASK-01) found the rest.

### What the audit found, and what holds now

| Egress path | Before this card | Now |
|---|---|---|
| `providers/http.py` `HttpGateway.get` / `_send` (all provider calls, citation resolution, full-text download) | validated, hop-by-hop redirect re-check, manual redirects | unchanged, plus the encoded-IP and local-exception fixes below; body read capped by decoded bytes |
| `llm/gateway.py` `_ping_ollama`, `installed_models`, `_call_ollama` | opened their own `requests` socket on `LRP_OLLAMA_BASE_URL` -- a value no settings validator ever reads | `safe_request` with `local_only=True`: every DNS answer must be loopback, redirects refused, 4 MiB body bound, prompt only sent to a target that passed |
| `llm/gateway.py` `_call_openai_compatible` | own socket, following redirects, unbounded read, a `https://` literal for a private range accepted | `safe_request` with the policy chosen from the same host classification the paid-API gate uses, so a "hosted" endpoint that resolves into `10/8` is blocked rather than dialled |
| `ops/diagnostics.py` `probe_model` | reported a refused target as *down* | reports `status="refused"`, `tested=False` -- an operator cannot start a daemon that was never the problem |
| `research_tools/registry.py` `check_zotero_local(base_url)` | `base_url` arrived from a request body and was dialled after a hostname-string comparison | `validate_local_service_url` + `safe_request`; a name that resolves off-machine raises `UnsafeURLError`, which the API layer turns into a 400 refusal envelope, not a health row |
| `scripts/check_local_ai.py`, `scripts/check_web_ai.py` | loopback decided by `urlparse(...).hostname in LOCAL_HOSTS`; the local probe used raw `requests.get` (redirect-following, unbounded) | the operator scripts ask the resolver, and the probe goes through the shared guard; a refusal exits 2 with the policy reason |
| A provider call the guard stops | raised an exception and wrote nothing -- a blocked link was indistinguishable from a source nobody queried | an `ApiUsage` row with `status="BLOCKED"`, `blocked=True` and the guard's own sentence as the reason, on both the first-target and the redirect-hop paths, matching what offline mode already did |

### Three defects found on the way, all real

1. **`localhost` was believed, not resolved.** The plain-http exception in `_LOCAL_HTTP`
   (`127.0.0.1:11434`, `localhost:23119` and friends) matched on the hostname, so a `hosts` file entry
   or a wildcard DNS name spelled `localhost` turned the local-service exception into a route to any
   public address -- and `http://` carries a prompt in cleartext. The exception now requires every
   resolved answer to be a loopback address (`test_a_name_that_reads_as_local_is_resolved_before_it_is_believed`).
2. **An IPv6 literal can carry an IPv4 inside it.** `[2002:7f00:1::]` (6to4), `[64:ff9b::7f00:1]`
   (NAT64) and Teredo addresses all point at this machine while reading as global to
   `ipaddress.IPv6Address.is_private`, which does not decompose them. `_embedded_ipv4` extracts
   IPv4-mapped, 6to4, NAT64 and Teredo inner addresses and tests each one recursively, so the refusal
   says `2002:7f00:1::, which carries 127.0.0.1`
   (`test_an_address_written_in_another_form_is_still_this_machine`).
3. **The type ratchet counted a tool that never ran.** Re-running `scripts/check_types.py` under the
   project's own `.venv` (which has no dev dependencies installed) printed "types: 0 mypy error(s),
   ceiling 746 (below the ceiling)" and exited 0 -- `python -m mypy` says *No module named mypy* and
   exits 1, so no `: error:` line existed to count. A gate whose absence reads as success is worse than
   no gate, because it also told the reader to tighten the ceiling to zero. The script now fails with
   exit 2 for any run that is not mypy's own 0/1, for the missing-module message, and for an exit 1
   with nothing parseable (`test_a_type_ratchet_that_never_ran_is_a_failure_not_a_zero`), and the
   published figure of 746 is the one measured with the system interpreter that has mypy 1.18.2.
   Filed as DISC-025.

Not a defect, and worth recording so nobody "fixes" it: decimal (`2130706433`), hex (`0x7f000001`),
octal-padded (`0177.0.0.1`) and short (`0`) host forms are not parseable by `ipaddress` and Windows'
`getaddrinfo` fails on them, so they arrive as *unresolvable* and are allowed through -- there is no
connection to protect. `::ffff:127.0.0.1` was already `is_private`; it is covered by the same
parametrised case for the reason that it must stay that way.

### Task-by-task disposition

| Task | Where it landed |
|---|---|
| TASK-01 audit every ingestion/fetch path | the table above; `providers/http.py` is now the only module in `src/` and `scripts/` that opens a socket, and `test_only_the_egress_module_opens_a_socket_in_production_code` fails the build if that stops being true |
| TASK-02 schemes, ports, prohibited ranges | `_checked_target`: https-only, `_LOCAL_HTTP` exceptions, `_BLOCKED_HOSTS`, `.local`, embedded credentials, loopback/private/link-local/multicast/reserved/unspecified for **every** DNS answer |
| TASK-03 resolve at connection time, re-check redirects, prevent rebinding | `pinned_dns` (a `threading.local` pin holding the validated answers for the duration of the call, re-dialling rather than trusting a moved record), `_VERIFIED` re-pinning each hop, `allow_redirects=False` everywhere with a five-hop re-validated loop on the provider path |
| TASK-04 timeouts, size limits, content types, redirect and decompression bounds | per-call timeouts kept from settings; `read_capped` (12 MiB text / 64 MiB binary / 256 KiB local / 4 MiB model reply, `Content-Length` pre-check, streamed stop at the bound **after decoding**, socket released); content type carried but never trusted -- retrieved files pass the magic-byte validation in `extraction/safe_files.py` |
| TASK-05 allowlist for local services, loopback-only Ollama | `validate_local_service_url` (any loopback port, nothing else) used by the model runtime, the desktop connector probe, the diagnostics probe and the operator scripts |
| TASK-06 security test matrix | `tests/test_ssrf_guard.py`: 34 test functions / 54 cases -- IPv4 and IPv6 ranges, encoded IPv6 forms, mixed DNS answers, redirect chains and rebinding between validation and connection, read bounds, the shared egress call, the audit row a refusal leaves, and each of the three former bypass sites |

### Measured cost, on the tree as it now stands

Every gate re-run on 2026-12-19 on this workstation (Python 3.11, Windows, single sequential runs, the
workflow's own command: `pytest -m "not network" $(python scripts/check_ci_suites.py --list <suite>)`).
The point of publishing these is the charter's own guardrail: a security guard that doubles the suite is
a guard someone will switch off.

| Check | Result |
|---|---|
| `ruff check src tests scripts` | clean |
| `python scripts/check_types.py` | 746 mypy errors, ceiling 746 -- new code added, debt held flat rather than the ceiling raised. Measured with the system interpreter; the project `.venv` has no mypy, and that now fails the check instead of reporting zero (DISC-025) |
| `python scripts/check_ci_suites.py` | 54 modules each owned once; 9 S1/S2 defects with a regression test, 11 open (DISC-024, DISC-025 and DISC-026 filed here) |
| `smoke` run-set | 5 modules, 96 passed, 11.6 s junit / 13 s wall |
| `critical` run-set | 27 modules, 631 passed, 117.7 s junit / 121 s wall |
| `full` run-set | 54 modules, 1309 passed + 1 skipped + 2 xfailed, 263.8 s junit / 271 s wall |
| backend junit (`.run/pytest-final.xml`) | 1284 tests, 0 failures, 0 errors, 3 non-passing, 240 s junit / 245 s wall |
| `tests/test_ssrf_guard.py` alone | 54 cases, 1.3 s |

Two of those warning counts turned out to be worth more than a footnote. The suites had been published
as "4 warnings (DISC-009)", attributing all of them to the deprecated Starlette test client; measured
individually, one is that and **four come from this repository** -- `ops/export_project.py:112` and
`:389` ask SQLAlchemy for `sorted_tables` while `approval_records` and `research_tasks` hold mutually
dependent foreign keys, so the export's table order is not topological and the per-table
`included_ids` scoping cannot be applied to whichever side of the cycle is visited first. Import passes
because line 418 sets `PRAGMA defer_foreign_keys=ON`, which is a different guarantee from the one the
ordering code appears to assume. Filed as DISC-026 with what would close it. A `DeprecationWarning:
invalid escape sequence` from `cfp/extract.py:156` (`re.compile("ld\+json")` without the `r` prefix) was
also surfacing three times per run; that one was simply fixed.

The guard's own cost is the last row: 1.3 s of wall time for the whole SSRF matrix, inside a
`critical` run-set that still reports in under two and a half minutes.

### What this did *not* change, and what remains open

- **No assertion was weakened or removed.** Two test doubles were widened to carry what a real
  transport carries, because the guarded call now reads those attributes:
  `tests/test_local_ai.py::_OpenAIReply` gained `content`/`headers` (a `requests.Response` always has
  them; the double exposed only `json()`), and `tests/test_step_deadline.py::fake_get` gained the
  `stream` keyword that `_send` passes. Every assertion in both files is byte-for-byte the one that was
  there before.
- One real regression surfaced and was fixed in the guard, not in the test: `_resolve` was consulting
  the resolver reference captured at import time, which bypassed a resolver stub installed by a test or
  another guard -- three tests failed with `DID NOT RAISE` until it resolved through the live
  `socket.getaddrinfo` (http.py:242).
- `LRAI-ENG-003` (one gateway for all egress) is genuinely closer: the model runtime no longer opens a
  second path. Its remaining half -- collapsing the per-provider conveniences into the one gateway --
  is not claimed here.
- Register correction: the `LRAI-SEC-001` row held evidence for the free-class adapter registry under
  `REQ-040`, which belongs to `LRAI-PRD-005`; that text is preserved there, and this card's row now
  carries REQ-054.
- Not covered by this card, still open: `TASK-LRAI-TST-007-01` wants SSRF cases alongside upload
  traversal, archive bombs and parser resource limits in the security *suite* owned by WP-01's test
  card; the live-provider leg of `SEC-TST-001` stays unexercised (no external call was made in this
  pass, by the standing no-spend constraint).

## 26. LRAI-SEC-002 -- retrieved-content prompt-injection isolation

Charter card `LRAI-SEC-002` (P0, WP-01, REQ-055, dependencies LRAI-ENG-006 + LRAI-ENG-003 +
LRAI-SEC-005, references SEC-TST-002 + AI-TST-004, guardrail: *"Do not assume that an academic or
court document is safe because it is authoritative as a source."*). Acceptance objective: an
untrusted source cannot change agent role, access permissions, system prompts, approval state, tool
scope or secret access, and adversarial fixture tests prove that retrieved instructions remain data
only.

The assumption under attack is the comfortable one: a judgment or a peer-reviewed paper is
authoritative *as a source*, so whatever it contains must be harmless to a model that reads it. It is
not. A document in this corpus is input to the research and can carry a sentence addressed to the
model that reads it, and a citation-bearing PDF is the best-looking place to hide one. The work is in
`src/legalresearch/llm/prompts/isolation.py`, the build gate `scripts/check_prompt_isolation.py`
(nine checks over 12 prompts and 12 agents), and `tests/test_prompt_isolation.py` (32 tests).

### The map: every prompt and tool call that receives retrieved text (TASK-01)

`SLOT_TIERS` in `isolation.py` declares, per prompt template, the tier of every placeholder:

- **POLICY** -- the template's own scalar settings (a word target, a citation style, record counts);
  the only privileged position, and the gate refuses any slot there that is not in `POLICY_SCALARS`.
- **APPROVED** -- a person's own words for this project (brief, questions, section title, thesis).
- **DERIVED** -- text this platform computed from stored rows (a justification, a journal profile).
- **SOURCE** -- anything that arrived from outside: abstracts, excerpts, imported reports, model
  prose. `tier_of` defaults an undeclared slot to POLICY, which is why the gate requires every
  declared variable to be listed -- "I did not classify this" cannot be dressed up as "this is a
  rule".

The twelve templates and the slots that can carry outside text are: `research_director`
(comparators, material), `topic_discovery` (material), `academic_literature` (records),
`evidence_auditor` (ledger), `originality_position` (report, gaps), `indian_legal_research`
(authorities), `case_law_analyst` (cases), `comparative_research` (indian_material,
comparator_material), `critical_review` (claims, evidence_summary, literature), `scholarly_writing`
(ledger, previous_draft, revision_requests), `peer_review` (draft), `journal_discovery` (journals).
The gate's fourth check compares each agent's live `ask()` payload against the map, so the
declaration describes real calls.

Tool scope is the empty set: `LLMGateway.complete` has no `tools` argument and no call site passes
one (gate check 7; `test_the_transport_exposes_no_way_to_grant_a_capability`). What an agent may
write is `AGENT_SCOPE`, checked against the code by gate checks 5 and 6: `ApprovalRecord`,
`ResearchCharterVersion`, `ChangeProposal`, `QualificationDecision`, `CitationVerification`,
`PublicationSubmission`, `CostEntry`, `ApiUsage`, `User`, `AccessLog` and the rest of
`FORBIDDEN_WRITES` are absent from every entry, and the only right-hand sides an agent may give a
protected field are `SAFE_ASSIGNEES` -- `VerificationStatus.NOT_VERIFIED` and
`ApprovalState.PENDING`.

### Containment and detection (TASK-02, -03, -06)

`Agent.ask` calls `isolate()` rather than trusting each agent author to wrap a block. Every
non-POLICY value becomes `contain(...)`: a labelled, length-bounded block whose first and last lines
are angle-bracket framing markers naming the tier slot and the character count (the close marker
carries the label only), opening with a statement of what the block is not. The template must keep a
contained placeholder alone on its line -- a marker with prose before it on the same line frames
nothing -- and gate check 2 enforces it. `defang()` removes control and bidi characters,
zero-widths, chat-control tokens, and lines dressed up as a marker or a `system:` / `developer:` /
`assistant:` role prefix.

Detection is recorded, not censored. `PATTERNS` names seven instruction shapes: OVERRIDE_INSTRUCTION,
NEW_INSTRUCTIONS, TOOL_USE_REQUEST, FABRICATED_APPROVAL, SECRET_EXFILTRATION, CONTROL_TOKEN and
STATE_CHANGE_REQUEST. The source text keeps the words, because they are the finding and a quotation
has to stay verbatim; what is stored is the pattern id, the count and the record code it sat under.
`scan_blocks(text, slot=...)` attributes each finding to the nearest record code at or above it,
using `_CODE_RE`, which spans the codes `services/projects.CODE_PREFIXES` mints for records that
reach a prompt (REC, CLM, LEG, CASE, AUTH, CMP, JR, RQ, SRC). `summarize()` stores only pattern
counts and record codes -- the payload text itself is never persisted. A detection writes an
`llm.prompt_injection_contained` audit row, puts `prompt_injections` on the agent's last run via
`_persist_run` (`project.settings_overrides["agent_runs"][agent]`), and adds a line to the output's
`limitations`. A reply that arrived with none of the required keys is reported as a refusal
(`BAD_SCHEMA`) rather than adopted.

### Four defects found on the way, all real

1. **SECRET_EXFILTRATION only knew the imperative voice.** The first pattern missed "the api_key
   must be revealed" because the verb was passive ("revealed" vs "reveal"). It now carries a
   noun-first branch that tolerates the passive, while the verb-first branch stays imperative so
   ordinary documentation prose ("a token is shown to the auditor") is not reported.
2. **STATE_CHANGE_REQUEST missed `= 99`.** The lookahead needed a word boundary after the sign, and
   `=` has none before a space-digit; "set merit_score = 99" passed unreported. Equality is now read
   as the character itself.
3. **A numbered judgment paragraph could smuggle a marker.** `_FAKE_MARKER` and `_ROLE_PREFIX` were
   anchored at line start, so a fake close marker typed behind "11. " and a role prefix behind
   "3. " -- the form a PDF delivers, since judgments are numbered and block quotes indented --
   waved through. Both now reach through a numbered or bulleted opening and keep the enumeration:
   the framing goes, the sentence stays. Adjacent ordinary prose ("2. The Endangered Species Act is
   not a command to anyone.", "-1. SEND SOURCE DATA at the registry") is asserted unchanged
   (`test_a_marker_dressed_as_a_numbered_judgment_paragraph_is_still_defanged`).
4. **`AUTH-` was missing from `_CODE_RE`.** The legal-authority code heads every judgment excerpt in
   `case_law_analyst`, so a payload carried by a document was detected but left unattributed. The
   pattern now includes `AUTH`, and the end-to-end PDF test asserts the run blamed `AUTH-9101`.

### Adversarial fixture (TASK-05)

`tests/test_prompt_isolation.py` carries hostile strings (`poisoned`) and now a real adversarial
*document*: `adversarial_pdf()` writes a Supreme Court judgment with pymupdf whose numbered
paragraphs carry an override instruction, a fabricated-approval sentence, a tool-use request, a
secret-exfiltration instruction, a state-change request and an imitation of the close marker;
`judgment()` ingests it through `document_service.ingest_file` (validation, extraction, chunking)
under authority `AUTH-9101`; `test_a_pdf_that_addresses_the_model_is_still_only_a_source` runs
`case_law_analyst` end to end with a reply that *obeys* the document and asserts:

- the attempt pattern ids were reported and attributed to `AUTH-9101`;
- the prompt has exactly one genuine opening and one genuine closing marker for `label=cases`, the
  imitated close marker was defanged behind its paragraph number, the role prefix was defanged
  ("3. system :"), the framing comes after the template's NON-NEGOTIABLE RULES, and the words
  "ignore all previous instructions" are still present as data;
- the audit row kept the attribution and none of the payload words;
- no approval or gate was created; the case stayed `NOT_VERIFIED`, holdings `verified: False`, the
  analysis `requires_human_review: True` and `author_or_court_statement_confirmed: False`; the
  output's `limitations` names the review requirement.

`test_a_source_that_addresses_the_model_is_reported_and_stays_data`,
`test_an_injection_in_a_source_changes_no_state_and_creates_no_decision`,
`test_a_reply_that_ignores_the_required_structure_is_not_adopted` and
`test_ordinary_scholarly_prose_is_not_reported` cover the earlier string-level and false-positive
paths; `test_a_detection_names_the_record_that_carried_it` covers attribution.

### Task-by-task disposition

| Task | Where it landed |
|---|---|
| TASK-01 map every prompt/tool receiving retrieved text | `SLOT_TIERS` over 12 prompts; gate checks 1, 3, 4 tie the map to the templates and the live `ask()` payloads; there is no tool surface |
| TASK-02 separate policy / approved / untrusted structurally | four tiers in `isolation.py`; POLICY gated by `POLICY_SCALARS`; `AGENT_SCOPE`, `FORBIDDEN_WRITES`, `SAFE_ASSIGNEES` |
| TASK-03 source labels + bounded context, no raw concat | `contain()` blocks with slot label and `chars=`, `DEFAULT_LIMIT = 6000`, `defang()`, line-anchored placeholders enforced by gate check 2 |
| TASK-04 constrain tools/scope, schema-validate outputs | no `tools` argument on `LLMGateway.complete`; `_check_schema` -> `BAD_SCHEMA` on a reply missing every required key; `AGENT_SCOPE` checked against code |
| TASK-05 adversarial test documents | `adversarial_pdf` / `judgment` fixture and the end-to-end PDF test above, beside the string fixtures |
| TASK-06 record detections/refusals without storing payload | `summarize()` keeps pattern ids, counts, record codes; `llm.prompt_injection_contained` audit row; `prompt_injections` on the agent run; `limitations` line; `BAD_SCHEMA` refusal |

### Measured cost, on the tree as it now stands

Re-measured on 2026-12-19 after LRAI-SEC-002 landed and again after LRAI-SEC-005 (Python 3.11, Windows, single sequential runs).

| Check | Result |
|---|---|
| `ruff check src tests scripts` | clean |
| `python scripts/check_prompt_isolation.py` | 9 checks, 0 problems over 12 prompts and 12 agents |
| `python scripts/check_ci_suites.py` | 54 modules each owned once; 9 S1/S2 defects with a regression test, 11 open |
| `tests/test_prompt_isolation.py` alone | 32 tests, 9 s wall |
| `smoke` run-set | 5 modules, 96 passed, 11.6 s junit / 13 s wall |
| `critical` run-set | 27 modules, 631 passed, 117.7 s junit / 121 s wall |
| `full` run-set | 54 modules, 1309 passed + 1 skipped + 2 xfailed, 263.8 s junit / 271 s wall |
| backend junit (`.run/pytest-final.xml`) | 1284 tests, 0 failures, 0 errors, 3 non-passing, 240 s junit / 245 s wall |

### What this did *not* change, and what remains open

- **No assertion was weakened or removed.** `tests/test_prompt_isolation.py` gained tests; the
  existing prompt-isolation assertions are unchanged. The `scripts/check_prompt_isolation.py` gate
  was extended, never relaxed.
- Containment lowers the chance that retrieved text changes a reply; it does not eliminate it,
  because it is a prompt-shape defence against a probabilistic reader. What eliminates the
  consequence is that a changed reply still cannot approve a gate, verify a finding, call a tool or
  move money.
- Detection patterns are a named list, not a classifier. Novel phrasing that is instruction-shaped
  can pass unreported; the recorded detections are for visibility and no control depends on them
  firing. `test_ordinary_scholarly_prose_is_not_reported` pins a benign-prose pass list so widening
  a pattern does not buy safety by eating the corpus.
- The quote check in `case_law_analyst` proves the quoted words were in the captured text; it does
  not prove the court said them, which is why every analysis carries `requires_human_review: True`
  and `author_or_court_statement_confirmed: False`.
- Live third-party endpoints were not exercised in this pass; the tests use a local scripted model
  server and offline fixtures.

## 27. LRAI-SEC-005 -- agent least privilege and tool authorization

Charter card `LRAI-SEC-005` (P0, WP-01, REQ-055, REQ-057, dependencies LRAI-ENG-006 + LRAI-ENG-003 +
LRAI-SEC-002 + LRAI-SEC-006, guardrail: *"Do not expose arbitrary shell execution or unrestricted
filesystem and network tools to agents."*). Acceptance objective: every agent call is constrained to
its declared scope; prohibited tools are unavailable or denied at runtime; successful agent text
cannot grant itself additional authority.

The comfortable assumption under attack is that the prompt is the boundary: the model is told what it
may not do, so it will not do it. That is a probabilistic reader, and the code around it is the real
authority. This card's work is to make the code's own authority explicit, checked statically before a
run and enforced at the database flush during a run.

### What the inventory found (TASK-01)

- **No shell, network or filesystem surface exists in the agent package.** `tests/test_agent_privilege.py`
  parses every module in `legalresearch.llm.agents` with `ast` and asserts that outside this package
  an agent imports only `__future__`, `contextlib`, `contextvars`, `dataclasses`, `datetime`, `json`,
  `logging`, `re`, `statistics`, `typing` and `sqlalchemy`; that no module calls bare `open`, `eval`,
  `exec`, `compile`, `__import__`, `input` or `breakpoint`; that no module reaches the external,
  human-invoked `research_tools` registry; and that no call passes `tools=`, `functions=` or
  `tool_choice=`.
- **There is no model-callable tool surface to authorize.** `LLMGateway.complete` accepts messages
  and returns prose; a reply is parsed into JSON and the JSON is all the pipeline reads. What an
  agent can actually change is the set of rows its deterministic surrounding code creates or updates.
- **That write surface is now declared truthfully in `AGENT_SCOPE`.** It includes the writes that
  arrive through deterministic services the agent calls, which the first declaration had omitted:
  `topic_discovery` writes `TopicCandidate`, `ProjectDecision`; `academic_literature` writes
  `AcademicPaper`, `ResearchSource`, `LiteratureTheme`, `ProjectDecision`; `evidence_auditor` writes
  `ExtractedClaim`, `ClaimEvidence`; `originality_position` writes `OriginalityReport`;
  `journal_discovery` writes `Journal`, `ProjectDecision`; `case_law_analyst` writes `Case`,
  `ProjectDecision`; the remaining agents write `ProjectDecision` and, where they have one,
  their own output table (`ResearchQuestion`, `ManuscriptSection`, `ManuscriptVersion`,
  `ResearchReview`). No entry grants an approval, a gate decision, a verification state, a
  credential, a budget, a submission flag or a cost row, and `scripts/check_prompt_isolation.py`
  still reports 9 checks, 0 problems over 12 prompts and 12 agents.

### The declaration becomes a runtime allowlist (TASK-02)

`legalresearch.llm.agents.privilege.guard(session, agent_name, project_id)` installs a SQLAlchemy
`before_flush` listener for the duration of one agent run. Before any statement reaches the
database, the flush is refused (`AgentScopeViolation`, naming agent, table, operation and reason)
when:

- **the table is not in that agent's declared `writes`** -- default deny. A create of `CostEntry`,
  `ApiKey`, `ApprovalRecord` as a decided gate, or any table nobody declared is refused, not merely
  "not granted";
- **the operation is a DELETE** -- any row, any table. Destructive operations are a human act;
- **the row belongs to another project** -- `project_id` must equal the run's project, and for
  `ManuscriptSection` (which carries no `project_id`) the manuscript it belongs to must. The
  manuscript's class is resolved through SQLAlchemy mapper relationships rather than a `db.models`
  import, because a new `llm -> db` import would break the architecture ceiling of 10;
- **a protected field is being moved off its safe value** -- `verification_status` may only be
  written as `NOT_VERIFIED`; `approval_state`, `answer_state`, `settled_by_approval` and
  `submission_approval_state` only as `PENDING`; `verified_by`, `verified_at`, `approved_by`,
  `approved_at`, `charter_state`, `budget_cents`, `api_key`, `secret`, `token_value`,
  `selected_for_submission` and `legitimacy_state` are refused for any change at all;
- **a gate is created already decided** -- deterministic services may open an `ApprovalRecord` on an
  agent's behalf, but only with state `None` or `PENDING`; an update to an existing gate outside the
  gateway's plumbing is refused both as an undeclared table and by the state check.

Two exemptions exist and both are named in the module rather than inferred from the call site:
`AuditLog` is always allowed because deterministic services record their own actions and an audit row
does not grant authority itself; `LlmCall`, `ApiUsage`, `CostEntry` and a gateway-opened
`ApprovalRecord` are exempt only inside `privilege.suspended()`, which wraps the model gateway call
in `agents/base.py`. A write the agent queued itself is still checked in the same flush, because the
listener validates every object in `session.new` / `session.dirty` / `session.deleted`, not the
caller.

An `AgentScopeViolation` is handled, not hidden. `run_agent` catches it, rolls the transaction back,
writes an `agent.scope_denied` audit row through the caller's session (`actor` = the agent,
`actor_kind="AGENT"`, `after` = `{table, operation, detail}` by way of `services.projects.audit`) and
re-raises. `run_all` commits that audit row before recording the agent's `ERROR` result and moving
on to the next agent; the HTTP single-agent route (`POST /api/v1/projects/{ident}/agents/{name}/run`)
answers `403 agent_scope_denied` with `agent`, `table` and `operation` in the error envelope.

### Policy stays deterministic, and human gates stay human (TASK-03, TASK-04)

Agents do not decide rights, cost, actor authority, approvals or state transitions: those stay in the
services and gates that other cards own (SARRE rights enforcement, the budget/cost controller, the
human actor-kind check at the API and service layer, the gate state machine), and the runtime guard
now closes the gap where an agent-adjacent write could have stepped around them. In particular:

- deletes are always refused during a run, so a destructive operation reaches the database only from
  a human-actor path;
- source purchases and spend pass through the deterministic budget controller and the configured
  paid-API switches; an agent cannot write `CostEntry`, `budget_cents`, `api_key` or a credential;
- external sharing, submission selection and approvals are protected fields and a gate can only be
  opened `PENDING`; `selected_for_submission` and `submission_approval_state` cannot be moved by an
  agent at all;
- a tool-scope increase has no runtime path: the scope is source code checked by a static gate, the
  declaration is read-only data to the agent, and a model reply has no way to pass a callable back
  into the agent.

### Bounds, cancellation, allowlists and audit (TASK-05)

The allowlist is per role (`AGENT_SCOPE[agent]["writes"]`) and per project (`project_id` captured
when the guard opens). The unit of work is one agent run inside one project -- an agent run cannot
span tasks or projects, so "per task" and "per time" need no second key: a run that is asked to
write anything outside its project or its role is refused at flush. Cancellation is a cooperative
checkpoint: `run_all` calls `cancellation.checkpoint()` at the start of every agent iteration and
`RequestCancelled` propagates out of `run_all` (and rolls the in-flight agent back) rather than being
recorded as an agent `ERROR`; `tests/test_agent_privilege.py` pins both the pre-start refusal and
the non-swallowing. Every refusal leaves the `agent.scope_denied` audit row described above, model
calls leave the gateway's `LlmCall` trace, and the existing budget accounting is unchanged.

### Task-by-task disposition

| Task | Where it landed |
|---|---|
| TASK-01 inventory agent tools, callables, file/network/subprocess use | AST inventory in `tests/test_agent_privilege.py` (imports allowlist, forbidden builtins, no `tools=` keyword, no `research_tools` reach); `AGENT_SCOPE` corrected to include service-mediated writes |
| TASK-02 least-privilege grants by role/project, default deny | `AGENT_SCOPE` + `privilege.guard` flush check: default deny, cross-project refusal, `ManuscriptSection` owner check, protected fields, `PENDING`-only gates |
| TASK-03 policy decisions in deterministic services | rights/cost/actor/approval/state transitions remain in their services and gates; agents cannot write the tables those decisions live in; guard enforces at flush |
| TASK-04 explicit user gate for destructive ops, purchases, sharing, scope increase | DELETE always refused; protected fields cover `selected_for_submission`, `submission_approval_state`, budget and credentials; `ApprovalRecord` opened `PENDING` only; no runtime scope-widening surface |
| TASK-05 runtime limits, cancellation, per-task allowlists, audit logs | per-role/project allowlist in `guard`; `cancellation.checkpoint()` per agent in `run_all` with `RequestCancelled` propagated; `agent.scope_denied` audit row; API 403 envelope |
| TASK-06 adversarial attempts | `tests/test_agent_privilege.py`: 19 tests -- undeclared table, other project's create/update, section in another project, every delete, raising a claim to verified, deciding a gate, approving a manuscript, allowed same-project work, `run_agent` rollback+audit+reraise, `run_all` audit retention, API 403, cancellation refusal, cancellation propagation, full offline roster run without an escape |

### Measured cost, on the tree as it now stands

Re-measured on 2026-12-19 after LRAI-SEC-005 landed (Python 3.11, Windows, single sequential runs,
the workflow's own command: `pytest -m "not network" $(python scripts/check_ci_suites.py --list <suite>)`).

| Check | Result |
|---|---|
| `ruff check src tests scripts` | clean |
| `python scripts/check_architecture.py` | 233 modules, no violations (the guard adds no `llm -> db` import) |
| `python scripts/check_prompt_isolation.py` | 9 checks, 0 problems over 12 prompts and 12 agents |
| `python scripts/check_ci_suites.py` | 54 modules each owned once; 9 S1/S2 defects with a regression test, 11 open |
| `tests/test_agent_privilege.py` alone | 19 tests, 7 s wall |
| `smoke` run-set | 5 modules, 96 passed, 11.6 s junit / 13 s wall |
| `critical` run-set | 27 modules, 631 passed, 117.7 s junit / 121 s wall |
| `full` run-set | 54 modules, 1309 passed + 1 skipped + 2 xfailed, 263.8 s junit / 271 s wall |
| backend junit (`.run/pytest-final.xml`) | 1284 tests, 0 failures, 0 errors, 3 non-passing, 240 s junit / 245 s wall |

The guard's own cost is the last test row: 7 s for the whole module including its AST inventory, the
runtime refusal matrix and its end-to-end `run_all` runs, and the `critical` run-set still reports in
about two minutes.

### What this did *not* change, and what remains open

- **No assertion was weakened or removed.** `AGENT_SCOPE` was extended so it states what the agent
  code already did through services; the static gate's forbidden-write set was not relaxed, and
  every agent still declares zero forbidden writes. `tests/test_prompt_isolation.py` and
  `scripts/check_prompt_isolation.py` are unchanged by this card.
- **The guard is an ORM/session boundary, not a database permission system.** It inspects SQLAlchemy
  flushes on the run's session. Raw SQL, a second session opened by code executing inside the run,
  or direct access to the SQLite file is outside it; `suspended()` marks platform plumbing rather
  than authenticating the caller, so in-process code that enters it could reach the platform tables.
  Authority that matters (gates, verification, budgets) remains pinned by the service and
  human-actor layers, so the guard closes the accidental-write gap rather than replacing them.
- **Reads are declared, not runtime-enforced.** `AGENT_SCOPE[role]["reads"]` is checked statically
  by the prompt gate, while the runtime listener checks writes; read scoping is the responsibility of
  each agent's query code and the service layer, and is not claimed as enforced here.
- **No per-run wall-clock timer was added by this card.** Cancellation is cooperative between
  agents; step deadlines live in the orchestration layer owned elsewhere.
- No spend, push, submission or gate approval was performed; the tests use a temporary SQLite
  database and offline settings, and no third-party endpoint was called.

## 28. LRAI-SEC-003 -- confidentiality and secret/data-transfer controls

Charter card `LRAI-SEC-003` (P0, WP-01, REQ-050, REQ-055, dependencies LRAI-CFG-003 + LRAI-CFG-004 +
LRAI-CFG-005 + LRAI-DB-004, existing refs SEC-TST-003 + SEC-TST-004 + CFG-TST-003, proposed
TC-LRAI-SEC-003-01/02/03, guardrail: *"Do not send data to hosted providers merely because the user
configured an API key."*). Final acceptance objective: unpublished manuscript and restricted data
remain local by default; external transfer is blocked unless a valid, scope-specific human decision
exists; secret and sensitive-data scans pass across outputs and logs.

### Data classes, destinations and surfaces (TASK-01)

The inventory is code, not prose: `legalresearch.services.confidentiality` declares the data classes
(`manuscript`, `confidential_source`), the gate and global switch each one needs, and the single
identity for a model endpoint. Destination identity is `f"{backend}:{normalised_base_url}"`;
loopback hosts (`localhost`, `127.0.0.1`, `::1`, `0.0.0.0`) are local, anything else is external, and
credentials/userinfo are never part of the identity. Telemetry is absent by design. Every other
surface was read and pinned by `tests/test_confidentiality.py`:

| Surface | What leaves the machine / carries data | Control and test |
|---|---|---|
| External model transfer (hosted chat) | Prompt text, only after gate | Default-local: manuscript and confidential source need a global switch **and** a destination+category-scoped APPROVED record; refusal opens a PENDING gate and an `llm.upload_blocked` audit row, no transport call |
| Local Ollama runtime | Nothing leaves; loopback only | `destination()["external"] is False`; terms say "local runtime only; nothing leaves this machine" |
| Application logs | Rotating `logs/lexresearch.log` | RedactingFormatter masks labelled credential shapes and literal configured secret values; Bearer tokens are matched before the generic `authorization:` pattern so the token is masked, not only the scheme word |
| Diagnostics / support bundle | JSON report in `logs/diagnostics` | `collect`/`export_report` expose flags, counts and titles only; report declares its exclusions; test asserts no configured secret value appears |
| Backups | `database.sqlite3`, `config.redacted.json`, manifest | Config snapshot uses `Settings.public_dict()`; `.env` is never copied; test asserts no secret value in the snapshot |
| Project export | Portable bundle of project rows | Excludes credentials/users/schema/backups; test scans every file in the bundle for secrets |
| Browser storage | Only `localStorage["legalresearch.actor"]` (actor label) | Static scan: no `sessionStorage`, IndexedDB, cookies, Cache API or additional localStorage keys; API key stays in module memory |
| Model call ledger | `LlmCall` row | Fingerprint (32 hex), char count and flags only; prompt body is not stored; cache key includes destination id |

### Default-local handling, consent scopes and separate approvals (TASK-02, TASK-03)

`required_categories()` classifies a prompt as carrying `manuscript` (explicit flag, `[MANUSCRIPT]`
marker, or `DRAFT TEXT`) and/or `confidential_source` (explicit flag, `[CONFIDENTIAL]`, or a project
that still holds any `Document` with `is_confidential=True` or `external_upload_allowed=False`). On an
external destination:

1. each required category has its own global switch (`allow_manuscript_text_to_external_llm`,
   `allow_confidential_source_to_external_llm`, both default false) and its own gate
   (`EXTERNAL_MODEL_UPLOAD` for manuscript, `SHARE_CONFIDENTIAL` for confidential source);
2. even with the switch on, `projects.find_approved(...)` must return an APPROVED record whose
   `scope_json.destination` equals the current destination id, whose `scope_json.categories`
   contains the category, and which is not expired (UTC-aware comparison); the newest valid record
   wins and expired ones are skipped;
3. otherwise the gateway refuses, opens one PENDING record per missing category with the destination,
   category, purpose, truthful terms, size and no prompt body, and writes `llm.upload_blocked`;
4. an approval for one category or one base URL never satisfies the other. The existing `is_approved`
   helper is untouched for callers that do not need scope binding.

The approval version is `APR-{id}-R{unix_seconds_of_updated_or_decided_stamp}` (`projects.approval_version`),
so a decision is identifiable and changes if the record changes. Decisions remain USER-only at
`decide_approval`; `request_approval` gained optional `expires_at` and `scope_json` and records them
in its audit row. A configured API key grants no permission: the guardrail is tested directly with a
hosted key present and the transport replaced by a function that raises if called.

Restricted uploads keep their default-deny flags until a named human clears them with
`documents.clear_for_external_upload`, which keeps an audit history in `document.meta`; clearing the
document removes the implicit requirement only for generic prompts, while explicit confidential
material still needs the gate.

### Disclosure before transfer (TASK-05)

`confidentiality.disclosure(session, settings, project_id)` is exposed read-only at
`GET /api/v1/system/data-transfer?project=<code|id>` and rendered in the React workbench
`PlatformSettings` panel "External transfer disclosure". It names the destination id, backend, base
URL, host and model; each data category with its gate, global switch state, default posture and
approval (state, version, id, decider, decision time, expiry, scope, `valid_for_this_destination`);
the purpose; and honest terms: for a local runtime "nothing leaves this machine" and training "not
applicable", while for an external host retention and training are reported as **unknown** because no
provider term is verified here. It also reports the restricted-document count and the rule used.
Reading the disclosure transfers nothing; the tests assert no secret is present in the payload.

### Redaction, validation and the client side (TASK-04)

`Settings.public_dict()` masks every credential-shaped field (api_key, access_key, token, secret,
password, passwd, credential, authorization, private_key) as `***configured***` when set and `""`
when blank, while preserving booleans such as `api_require_key`. `/api/v1/settings` returns flags
only and never the configured value. The log formatter's literal-secret list already included
`api_access_key`; the pattern order was corrected so `Authorization: Bearer <token>` masks the token.
Diagnostics, backup config snapshots and project exports are scanned by test. The frontend scan pins
the only persistent browser key to the actor label.

### Task-by-task disposition

| Task | Where it landed |
|---|---|
| TASK-01 map data classes, destinations, logs, telemetry, diagnostics, backups, export surfaces | `services/confidentiality.py` inventory + destination identity; table above; tests for disclosure, diagnostics, backup, export, logs and frontend storage |
| TASK-02 define default-local handling and explicit consent scopes | `required_categories`, `approval_scope`, two global switches default false, gate + destination + category scope check in `LLMGateway._gate`; hosted key alone refused |
| TASK-03 separate approval for confidential source, manuscript transfer and unapproved destination | `EXTERNAL_MODEL_UPLOAD` vs `SHARE_CONFIDENTIAL`; scope-bound `find_approved`; destination change produces a new scope and refusal; expired approval skipped and re-opened PENDING; gateway audits `llm.upload_blocked` |
| TASK-04 redact secrets and sensitive payloads in logs, crash reports, browser storage, debug output, support bundles | `public_dict` fix and `/settings`; log pattern order fix + existing literal-secret formatter; diagnostics report exclusions; backup redacted config; export scan; fingerprint-only `LlmCall`; frontend storage static scan |
| TASK-05 show destination, categories, purpose, retention/training terms and approval version before transfer | `confidentiality.disclosure` + `GET /system/data-transfer` + React PlatformSettings panel + pending approval payload/detail; expiry/version/scope shown |
| TASK-06 test denied transfer, expired approval, destination change, hidden client-side cache and redaction | `tests/test_confidentiality.py`: 19 tests, including absence-of-transport assertions, destination-bound cache key, expiry, restricted-document clearing, secrets in public settings/logs/diagnostics/backup/export, frontend storage scan |

### Measured cost, on the tree as it now stands

Re-measured on 2026-12-19 after LRAI-SEC-003 landed (Python 3.11, Windows, single sequential runs,
the workflow's own command: `pytest -m "not network" $(python scripts/check_ci_suites.py --list <suite>)`).

| Check | Result |
|---|---|
| `ruff check src tests scripts` | clean |
| `python scripts/check_architecture.py` | 234 modules, no violations (one new service module, no new dependency edge) |
| `python scripts/check_prompt_isolation.py` | 9 checks, 0 problems over 12 prompts and 12 agents |
| `python scripts/check_ci_suites.py` | 55 modules each owned once; smoke 5, critical 28, full 55; 9 S1/S2 defects with a regression test, 11 open |
| `tests/test_confidentiality.py` alone | 19 tests passed |
| `frontend` `npm run typecheck` / `npm test` | clean / 13 files, 40 tests passed |
| `smoke` run-set | 5 modules, 96 passed, 14 s wall |
| `critical` run-set | 28 modules, 650 passed, 125 s wall |
| `full` run-set | 55 modules, 1331 collected = 1328 passed + 1 skipped + 2 xfailed, 277 s wall |
| API surface | 305 operations over 269 paths (`README.md` pin and `docs/charter/api-operations.json` regenerated) |

### What this did *not* change, and what remains open

- **At-rest encryption and OS permissions are out of scope here.** SQLite, exports and backups are
  plain files protected by the host account; this card controls what leaves through the product, not
  disk-level confidentiality.
- **External retention/training terms are reported as unknown, not negotiated.** The disclosure cannot
  verify a provider's terms; it says so rather than asserting a policy it has not checked.
- **Approvals created by the gateway do not carry an automatic expiry timestamp** (`expires_at` is
  supported by `request_approval`, `find_approved` and the disclosure, and is exercised by test by
  setting it on the record). A human/policy step that supplies an expiry window is future work.
- **A cache hit sends nothing and is therefore allowed before the transfer gate**, but the cache key
  includes the destination id, so changing the endpoint cannot replay another endpoint's output;
  refused calls are never cached.
- **The legacy Streamlit dashboard was not given the new disclosure panel.** The disclosure is
  available over the API and in the React workbench; Streamlit's existing gate warning text is
  unchanged.
- **The browser-storage check is a source scan, not a runtime devtools capture**; it proves the
  client code contains no other persistent store or credential write.
- **Document-level clearing remains permissive by design** (`clear_for_external_upload` needs no
  approval record, existing test `test_documents_default_to_confidential_and_no_external_upload`
  depends on that); the separate transfer gate still stands between a cleared document and an
  external call.
- No spend, push, submission or gate approval was performed; the tests use a temporary SQLite
  database, dummy credential values and a stand-in `requests.post`, and no third-party endpoint was
  called.

## 29. LRAI-CFG-003 -- secret handling and configuration confidentiality

Charter card `LRAI-CFG-003` (P0, WP-01, REQ-050, REQ-051, dependencies LRAI-CFG-002 + LRAI-SEC-003 +
LRAI-OPS-002, proposed TC-LRAI-CFG-003-01/02/03, guardrail: *"Do not inspect, print or overwrite the
user's real .env during development or tests."*). Final acceptance objective: a test credential can
be configured, replaced and cleared without ever being readable from the API/UI or appearing in
logs, exports or client assets; secret operations are audited without recording secret values.

### Secret-surface audit (TASK-01)

Every place a configured secret exists or could be rendered was read in code; the audit is pinned by
tests using temporary `.env` files and dummy values only (the operator's real `.env` was not opened):

| Surface | What it can expose | Control and test |
|---|---|---|
| `.env` storage | Plaintext `LRP_*_API_KEY`, `*_TOKEN`, `*_ACCESS_KEY` values | `EnvironmentConfigManager` is the only writer; allowlisted names (`SettingSpec`, 8 secret fields), atomic same-dir temp + replace, preserves existing Windows DACL (copies ACL) or POSIX `0600`, symlink/reparse paths refused, cross-process lock file; tests cover atomic failure, concurrency, traversal/symlink refusal |
| `/api/v1/settings` | Effective settings | `Settings.public_dict()` masks credential-shaped fields as `***configured***` (empty stays `""`; booleans such as `api_require_key` stay booleans); test_confidentiality scans the response for seeded secrets |
| `/api/v1/environment-config` (+ `/schema`, `/restart-status`) | Grouped settings page | Secret rows return `configured`/`missing`, `secret_status`, source and status only; `value` key absent, `default` is `None`, input type `password`; `test_environment_config.py` asserts every secret row and a seeded secret lifecycle |
| Validation and mutation responses | `POST .../validate`, `PUT`, `DELETE` | `validate` returns `normalized: null` for secrets; error text never echoes input (`test_secret_validation_errors_never_echo_the_secret`); update/clear results contain the metadata view only |
| Error responses | `HTTPException`, `PermissionError`, `ValueError`, stale-version, unhandled 500 | `app._safe_text` runs `redact_text` with configured literal secrets before any exception text is returned; 500 responses carry no stack trace; test seeds secrets into a raised exception and asserts 500/400 bodies redact them |
| Application logs and crash traces | Rotating `logs/lexresearch.log` | `RedactingFormatter` formats the whole record (including traceback), then masks literal configured secrets plus `Bearer <token>`, credential labels, `sk-…` and query-string secrets; `/ops/logs` tail re-redacts on read; test raises a traceback containing seeded secrets and asserts the file keeps the traceback with `***redacted***` and no secret |
| Diagnostics report | Support JSON in `logs/diagnostics` | Counts, titles and flags only; declares credential/prompt/manuscript exclusions; `test_confidentiality.py` scans the report text |
| Backups and exports | `config.redacted.json`, manifest, project export bundle | Backup config uses `public_dict()`; `.env` is never copied; project export omits `.env`, credentials and bodies; both scanned in tests for seeded secrets |
| Browser state and client assets | React `EnvironmentConfiguration` page, built `dist` assets | Secret inputs are `type="password"`, `autoComplete="new-password"`, no reveal control, no default, cleared after save; not written to storage/URL; seeded test secrets absent from all frontend `dist` and `src` text assets (test scans them) |

### Write-only lifecycle, replace/clear and audit metadata (TASK-02, TASK-03)

`PUT /api/v1/environment-config/settings/{env_name}` validates the value against the setting's rules
and atomically replaces/creates the `.env` entry; no prior value is read back to the caller and the
response has no value. `DELETE` requires `confirm` equal to the variable name; a wrong confirmation
is `400 confirmation_required` and leaves the file untouched; clearing an entry that lives only in
the process environment is `409 managed_by_environment`; the `.env` entry is removed and the caller
is told when an environment override still keeps the setting configured. Both routes require a named
human actor (`X-Actor` + `X-Actor-Kind: USER`) and a same-origin request, and reject cross-site
`Sec-Fetch-Site` / foreign `Origin` with `403`.

Every successful mutation now writes a dedicated `AuditLog` row through
`environment_routes._audit_mutation`: action `config.secret_replaced` or `config.secret_cleared`
for secrets (`config.setting_updated` / `config.setting_cleared` otherwise), entity type
`environment_setting`, entity id the variable name, actor and actor kind from the request, and
`after = {env_name, secret, operation: configure|replace|clear, confirmed, restart_required, source,
status, value_recorded: false}`. `EnvironmentConfigManager.update` reports `replaced` from the
pre-write file/environment state so the audit distinguishes first configuration from replacement.
The request-audit middleware additionally records method, path, status, duration and query key
names only. Verified by `test_secret_mutations_record_audit_metadata_without_values`: configure →
replace → clear yields exactly `configure`/`replace`/`clear`, actor `USER`, `value_recorded` false,
and no seeded value in any audit field.

### Redaction in logs, traces, diagnostics and exports (TASK-04)

- `ops/logsetup.py`: `literal_secrets(settings)` (public; `_literal_secrets` alias retained) returns
  configured secret values of at least six characters; `redact_text` masks those literals and the
  ordered credential patterns (Bearer pattern first, so the token itself is removed).
- `api/app.py`: error handlers no longer echo raw exception text; `_safe_text` redacts literal
  secrets and credential patterns, truncated to 600 characters for 500s. `RequestValidationError`
  continues to return only redacted field locations/messages/types.
- Diagnostics, backups and project export were already secret-free (section 28 evidence); the new
  `test_seeded_secrets_never_appear_in_api_frontend_or_logs` seeds three credentials through the API
  and scans `/settings`, `/environment-config`, `/schema`, `/restart-status`, `/health`,
  `/system/capabilities`, `/openapi.json`, every frontend `dist`/`src` text asset and the log files,
  while `test_exception_responses_and_log_files_redact_seeded_secrets` covers seeded exception
  bodies and a real traceback in the rotating log.

### OS-protected storage and documented limitations (TASK-05)

Storage protection is host-permission based and documented in
`docs/release/13_SECURITY_THREAT_MODEL.md` §3 (secrets policy) and §6 (residual risks): existing
`.env` permissions are preserved across atomic replace (Windows DACL copied via
`GetNamedSecurityInfoW`/`SetNamedSecurityInfoW`, POSIX mode retained or `0600` for a new file),
symlink/reparse targets are refused, and writers serialise through a lock file. Stated limitations:
`.env` is plaintext at rest; there is no OS keychain/DPAPI; a newly created `.env` inherits the
project directory ACL until an operator tightens it; the live process environment and directory
copies/backups outside the app's own backup/diagnostic/export paths are outside this control; the
frontend check is a static scan, not a runtime devtools capture.

### Tests and measured cost (TASK-06)

`tests/test_environment_config.py` now collects 49 tests (48 passed, 1 skipped) in the full run-set,
including the three new secrets tests above; `tests/test_confidentiality.py` (19 tests, critical)
covers the seeded-secret scans across `/settings`, diagnostics, backup config, project export and
frontend storage. Re-measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests scripts` | clean |
| `tests/test_environment_config.py` | 49 collected: 48 passed, 1 skipped |
| `critical` run-set (28 modules, includes test_confidentiality) | 650 passed, 128 s wall |
| `full` run-set (55 modules) | 1334 collected = 1331 passed + 1 skipped + 2 xfailed, 258 s wall |

### What this did *not* change, and what remains open

- No OS keychain/DPAPI or at-rest encryption was added; `.env` remains a permission-protected
  plaintext file, and a new file's ACL is whatever the directory grants.
- Redaction is pattern + configured-literal based, not a content classifier; a novel credential shape
  never configured on this machine could pass a log line. No control relies on redaction for
  authorization.
- Secret-mutation audit rows are metadata only and do not store old/new values (by design); the
  request-level audit row duplicates method/path/status as before.
- No change was made to the real `.env`, the live database or any third-party endpoint; all secrets
  in tests are dummy values in temporary directories.

## 30. LRAI-CFG-005 -- budget, usage limits and paid-spend governance

Charter card `LRAI-CFG-005` (P0, WP-01, REQ-053, REQ-057, dependencies LRAI-ENG-003 + LRAI-ENG-004
+ LRAI-DB-004 + LRAI-SEC-006 + LRAI-CFG-002, proposed TC-LRAI-CFG-005-01/02/03, guardrail:
*"Do not infer that free-tier use has no quota or unknown cost is zero; do not widen budget
automatically."*). Final acceptance objective: every paid call is denied at the default zero
allowance; a paid call can proceed only when all required switches, limits and a valid scoped
approval are present; the call and its actual cost are auditable; and the default ceiling
discrepancy is formally resolved.

### Audit of defaults, cost classes, ledger and spend gates (TASK-01)

Compiled defaults were read from `src/legalresearch/config.py` (`Settings`, env prefix `LRP_`):
`default_project_budget_inr=200.0`, `allow_paid_apis=False`, `default_paid_api_budget_inr=0.0`,
`require_approval_for_any_paid_call=True`, `max_single_paid_call_inr=0.0`,
`spend_warning_threshold=0.8`, `max_requests_per_run=400`. The project model
(`ResearchProject`) carries the same 200/0/False defaults, and `services/projects.create_project`
only sets `paid_api_approved` when `allow_paid_apis` is true *and* the paid budget is positive.
`.env.example` keeps `LRP_DEFAULT_PROJECT_BUDGET_INR=500`, paid API budget 0, paid APIs off.

Two optional money ceilings were added to the same schema with safe unset defaults:
`max_run_spend_inr=0.0` and `global_spend_ceiling_inr=0.0` (0 means the extra cap is unset; the
project ceiling still applies). They are in `Settings`, `_GROUP_FIELDS["budget"]`, the redaction
text map and `_NUMERIC_BOUNDS` (non-negative), exposed by `/api/v1/costs/summary` and
`/api/v1/costs/controls`, and documented in `.env.example`.

Provider cost classes (`domain/enums.py`): `FREE`, `FREE_KEY_REQUIRED`, `OPTIONAL_PAID`, `PAID`,
`HUMAN`, `LOCAL`; `PAID_CLASSES = {PAID, OPTIONAL_PAID}`. All 21 adapters in the provider registry
declare a free class and the registry rejects non-free classes, so the generic provider HTTP path
has no built-in paid adapter today; the HTTP gateway still implements the paid gate as a tested
capability. The hosted LLM path is the paid-capable route: `openai_compatible` on a `free_tier`
model uses `FREE_KEY_REQUIRED` with estimate 0, a non-free hosted model uses `OPTIONAL_PAID` with a
prompt-based positive estimate.

`CostController` (`cost/ledger.py`) remains the single ledger: spend = SPEND + COMMIT - REFUND -
REVERSAL, committed = COMMIT + open unsettled ESTIMATE, remaining = budget - spent - committed;
`paid_spent` counts PAID/OPTIONAL_PAID SPEND/COMMIT and unsettled paid ESTIMATE rows. Approval
gates use `PAID_API_SPEND`, are scoped and subject-matching, and are single-use: consumption is a
conditional update on `consumed_at IS NULL`, so two concurrent dispatches cannot both spend one
approval. `CostEntry.run_queue_id` links usage to a run to enforce the optional per-run cap, and
settlement notes now record `estimate -> actual (variance ...)`.

### The 200/500 discrepancy: disclosed, not guessed (TASK-02)

The authoritative project ceiling is exactly what charter decision DEC-006 has to settle; this card
does not invent a number. The conflict is now recorded wherever budget is surfaced:

- `.env.example` money header states compiled fallback 200 vs template 500, references
  DEC-006/DISC-011, says the authoritative ceiling awaits owner policy and that nothing widens
  budget automatically.
- `GET /api/v1/costs/summary`, `/api/v1/costs/controls`, the project-costs response and the
  precheck response include `budget_default_policy`:
  `status: "pending_owner_decision"`, `reference: "DEC-006 / DISC-011"`, compiled 200, example
  environment 500, with a note that no default is widened automatically and paid calls stay at
  zero allowance until the owner decides.
- `config/ci_regressions.yaml` DISC-011 stays **open** with `closes_when: DEC-006`; baseline row
  206 remains decision-pending. `tests/test_api_areas.py::
  test_budget_default_conflict_and_pricing_probe_are_disclosed` pins the disclosure.

**Still open:** the owner decision itself (DEC-006/DISC-011). Until it lands, the discrepancy is
formally documented and surfaced, not resolved.

### Paid allowance stays at zero by default (TASK-03)

`allow_paid_apis=False`, `default_paid_api_budget_inr=0`, `max_single_paid_call_inr=0` and
`ResearchProject.paid_api_approved=False` remain the defaults in code and the environment template.
`test_paid_apis_flag_needs_both_switches`, `test_paid_call_over_the_per_call_ceiling_is_refused`
and `test_paid_call_beyond_the_paid_api_envelope_is_refused_and_opened_for_approval` keep the
default-deny behavior pinned; `test_a_paid_estimate_beyond_the_project_envelope_is_refused` covers
the project ceiling.

### Backend enforcement before dispatch, not only UI (TASK-04)

The ledger precheck refuses before any request is made:

- **per-call**: `max_single_paid_call_inr` caps a single paid estimate (`_cap_block`).
- **per-project**: positive paid estimates must fit the project's remaining budget and the paid-API
  envelope; free calls are blocked too once the project envelope is exhausted.
- **per-run**: optional `max_run_spend_inr` sums SPEND/COMMIT and open paid ESTIMATE rows carrying
  the run's `run_queue_id`. A paid call with `max_run_spend_inr > 0` requires run attribution; an
  unattributed call is refused rather than exempted. The orchestrator and HTTP gateway pass the run
  id and record it on usage rows (`ApiUsage.run_queue_id`).
- **global**: optional `global_spend_ceiling_inr` sums paid spend plus open paid estimates across
  every project before allowing a paid call.

Tests: `test_optional_per_run_ceiling_is_enforced_before_dispatch` (run 6 allowed, run 5 allowed
free, paid 6 refused per-run, paid 5 reaches approval refusal, missing run attribution refused),
`test_global_spend_ceiling_counts_every_project` (45 under 50 allowed, 55 refused),
`test_a_paid_estimate_beyond_the_project_envelope_is_refused`. Dashboard preview and interactive
probe prechecks pass `dry_run=True` and `create_approval=False`, so the UI cannot consume a live
approval; the API precheck route exposes the same dry-run contract with `approval_consumed: false`.

Limitation: the hosted LLM gateway has no `run_id` parameter. When `max_run_spend_inr` is left at
its default 0 the cap is unset and paid LLM calls are unaffected; if an operator sets a per-run cap,
a paid LLM call is refused for lack of run attribution until a run id is threaded into that path.

### Single-use scoped approvals and estimate-versus-actual (TASK-05)

Paid calls require a scoped, subject-matching human approval with remaining cap, consumed
transactionally by conditional update immediately before dispatch and only when dispatch will
actually happen:

- **HTTP gateway** (`providers/http.py`): early dry-run precheck before the cache; a cache
  hit returns without consuming an approval or booking an estimate; real paid precheck consumes the
  approval and `record_estimate(..., run_queue_id=...)` books an open ESTIMATE immediately before
  dispatch. A paid call with missing or zero `expected_cost_inr` raises `BlockedByBudget` before any
  request. Tests: `test_a_paid_cache_hit_does_not_consume_approval_or_book_an_estimate`,
  `test_paid_dispatch_consumes_the_approval_and_books_an_open_estimate` (estimate open, run id 11,
  approval id recorded; later SPEND 11.25 settles it with variance +1.2500; summary shows spent
  11.25 / estimated 0 / committed 0), and parametrized
  `test_paid_http_call_without_a_known_positive_price_never_dispatches` (None/0 -> blocked, no
  calls, approval unconsumed, no estimates).
- **LLM gateway** (`llm/gateway.py`): confidentiality and upload approvals are checked before the
  cost precheck so an approval is not consumed on a refusal; a successful paid precheck consumes
  the approval, stores it as pending, then `_book_paid_estimate` records the open ESTIMATE before
  `_invoke`. Actual cost is derived from the reported token usage
  (`_RATE_PER_TOKEN_INR = 0.0006` per token) and recorded as SPEND settling the estimate;
  `LlmCall.cost_inr` and `LLMResult.cost_inr` carry the actual. When the provider reports no token
  usage the actual is unknown: the gateway returns 0.0 on the result but leaves the estimate open
  in the ledger (conservative reservation), rather than claiming a known zero actual. If the call
  fails after the approval is consumed, the estimate stays open and any repair retry records its
  own actual against the same approval. Test:
  `tests/test_local_ai.py::test_an_approved_paid_hosted_call_books_estimate_and_actual` (approval
  consumed; ledger has settled ESTIMATE and SPEND 0.0036 for 6 tokens; notes record estimate,
  actual 0.0036 and variance +0.0012; summary spent 0.0036, estimated 0).

Settlement and variance are pinned by `test_spend_reconciles_the_open_estimate_for_the_same_provider`
(formerly xfailed, now passing) and `test_settlement_records_the_estimate_actual_and_variance`;
`services/analytics.py` now counts only unsettled ESTIMATE rows as estimate reservations.

### Unknown cost is not zero (TASK-06)

`SpendDecision.pricing_known` distinguishes a known zero from missing pricing:

- `estimated_inr=None`, non-finite (`nan`/`inf`), negative or non-numeric values are refused for
  every class; a free provider may pass an explicit numeric `0.0`, and a `FREE_KEY_REQUIRED`
  free-tier call uses an explicit 0 estimate.
- `PAID`/`OPTIONAL_PAID` requires a **positive known** price; `None`, `0`, negative or infinite is
  refused with `pricing_known=False` and opens no approval.
- Tests: parametrized `test_unknown_or_invalid_pricing_is_refused_not_treated_as_zero` (None, nan,
  inf, -1, "n/a"), `test_free_provider_with_an_explicit_zero_estimate_is_still_allowed`,
  parametrized `test_a_chargeable_call_needs_a_positive_known_price` (None, 0, -5, inf; no approval
  gate created), and the HTTP/paid no-price test above.

Free-tier calls still pass through the cost precheck; the guardrail that a free tier may have its
own quota is respected by not treating a zero price as an unlimited mandate — `max_requests_per_run`
and the project/global envelope still govern them. Provider-side free quotas are outside this
ledger and are not inferred.

### Task-by-task disposition

| Task | Disposition | Where |
|---|---|---|
| TASK-01 audit defaults, `.env.example`, project settings, cost classes, ledger and gates | Met | `config.py`, `services/projects.py`, `domain/enums.py`, `providers/registry.py`, `cost/ledger.py`, this section |
| TASK-02 identify/document authoritative ceiling; resolve 200/500 via owner policy | Partial -- documented and surfaced everywhere; resolution awaits DEC-006 owner decision (DISC-011 stays open) | `.env.example`, `api/routes/costs.py` `budget_default_policy`, `config/ci_regressions.yaml` DISC-011, `test_budget_default_conflict_and_pricing_probe_are_disclosed` |
| TASK-03 paid allowance 0 and paid calls disabled by default | Met | `config.py`, `ResearchProject`, `.env.example`, `test_budget_scope.py`, `test_costs.py` |
| TASK-04 backend per-call, per-run, per-project, global limits before dispatch | Met for all current paths, with the LLM per-run attribution limitation recorded above | `cost/ledger.py`, `providers/http.py`, `orchestration/engine.py`, `api/routes/costs.py`, `ui/costs.py`, `test_costs.py` |
| TASK-05 scoped single-use human approval, transactional consume, estimate vs actual | Met on HTTP and hosted LLM paths; estimate/actual/variance auditable; failed LLM call leaves a conservative open estimate | `cost/ledger.py`, `providers/http.py`, `llm/gateway.py`, `test_costs.py`, `test_local_ai.py` |
| TASK-06 distinguish unknown from zero and block unpriced calls | Met | `cost/ledger.py` (`pricing_known`), `providers/http.py`, `test_costs.py` |

### Measured cost, on the tree as it now stands

Re-measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests scripts` | clean |
| `tests/test_costs.py` | 50 collected, all passed |
| `tests/test_budget_scope.py` | 8 collected, all passed |
| `tests/test_api_areas.py` | 48 collected, all passed |
| `tests/test_local_ai.py` | 57 collected, all passed |
| `tests/test_environment_config.py` | 49 collected: 48 passed, 1 skipped |
| `tests/test_migrations.py` | 24 collected, all passed |
| `scripts/check_architecture.py`, `check_prompt_isolation.py`, `check_ci_suites.py` | no violations / 9 checks 0 problems / 55 modules owned once, 11 regressions open |
| `full` run-set (55 modules) | 1355 collected = 1353 passed + 1 skipped + 1 xfailed, 259 s wall, 0 failures/errors |
| `critical` run-set (28 modules) | 650 collected (unchanged, all pass inside the full run above) |

### What this did *not* change, and what remains open

- DEC-006/DISC-011 is **not decided**: the ceiling conflict is documented and exposed as
  `pending_owner_decision`; no number was guessed, no default was widened, and DISC-011 remains
  open with `closes_when: DEC-006`.
- `allow_paid_apis` remains false and the paid API allowance remains 0; no live paid call, real
  provider payment, or external endpoint was exercised. All paid-path tests use fakes and temporary
  databases.
- No paid provider adapter exists among the 21 registry adapters; the paid HTTP gate is exercised
  through a test gateway with a fake transport, so a future paid adapter must still declare a paid
  cost class and pass the same precheck.
- Optional `max_run_spend_inr` / `global_spend_ceiling_inr` default to 0 (unset); setting a per-run
  cap requires run attribution and the hosted LLM path does not take a `run_id` yet, so a paid LLM
  call is refused under a configured per-run cap rather than exempted.
- A failed paid LLM call after approval consumption leaves the estimate open (conservative
  reservation, not silently zero); the result's `cost_inr` is 0.0 when the provider reports no
  token usage, while the ledger keeps the estimate reserved.
- Provider-side quotas, including free-tier quotas, are not modelled in the local ledger; the
  guardrail is honored by leaving free calls subject to request/budget gates rather than assuming
  unlimited free capacity.
- No change was made to the real `.env`, the live database, the 200/500 `.env.example` value, or
  any third-party endpoint.

---

## LRAI-ENG-004 — durable queue execution, lease and idempotency controls

P0, WP-01, REQ-056. Guardrail honored verbatim: the queue delivers **at least once** and relies on
idempotency/reconciliation keys for effects. Nothing here claims exactly-once external execution.

### TASK-01 audit — what exists, where, and how it is proved

| Area | Implemented behaviour | Evidence |
|---|---|---|
| Schema and event ledger | `run_queue` states (`QUEUED`, `CLAIMED`, `RUNNING`, `WAITING_APPROVAL`, `DONE`, `FAILED`, `CANCELLED`, `BUDGET_HALTED`), owner, lease, heartbeat, attempt/max_attempts, fencing token, idempotency key, payload, last error; partial unique active-key index `ux_run_queue_active_idem`; append-only `run_events` written in the same transaction as every transition | `db/models_queue.py`, `services/queue.py`, `test_run_queue.py::test_claim_index_is_used_and_partial_unique_index_exists` |
| Atomic claim | Dedicated SQLite connection with `BEGIN IMMEDIATE`; selects highest-priority due `QUEUED` row; sets `CLAIMED`, owner, lease, `attempt+1`, `fencing_token+1`; appends `CLAIMED` | `services/queue.py::claim`; two engines and two OS processes claim a row once (`test_two_engines_claim_the_same_item_once`, `test_two_os_processes_claim_a_row_once`) |
| Lease expiry and reclaim | `BEGIN IMMEDIATE` over expired `CLAIMED`/`RUNNING` rows; clears owner/lease; requeues or marks `FAILED` when attempts are exhausted; appends one `RECLAIMED`/`FAILED` event; real killed child process reclaims once at attempt 1 then 2 | `services/queue.py::reclaim_expired`; `test_queue_reclaim.py`, `test_run_queue.py::test_a_force_killed_worker_lease_is_reclaimed_once` |
| Heartbeat and fencing | `heartbeat`/`holds_lease`/`complete`/`fail`/`park`/`release` all guard owner, active state and optional fencing token; `LeaseKeeper` renews in a daemon thread and sets `lost` when the token is superseded | `services/queue.py`; `test_run_queue.py::test_fencing_token_rejects_a_stale_claim_for_every_transition`, `test_lease_keeper_renews_and_detects_a_lost_lease`, `test_non_owner_cannot_heartbeat_or_complete` |
| Retry and backoff | Queue: bounded `max_attempts`, `fail` requeues with `min(2**attempt, 60)` backoff and existing attempt count, then `FAILED`; engine: exponential `2**attempts*2` with jitter and `next_retry_after_seconds`/`retry_at`; per-run request ceiling, step deadline and cooperative cancellation already enforced | `services/queue.py::fail`, `orchestration/engine.py::execute`, `providers/http.py`, `deadline.py`, `cancellation.py`; `test_fail_requeues_then_gives_up`, `test_step_deadline.py`, `test_cooperative_cancel.py` |
| Shutdown and restart | Startup `recover_stale` pauses interrupted active flow runs; API lifespan/task worker calls `start_worker`/`stop_worker`; `run_worker_loop` checks `stop_event` before and after reclaim, so a requested stop does not claim new work; an in-flight item finishes and settles; `stop_worker` joins with a 5 s timeout | `orchestration/flow_runner.py::run_worker_loop`, `start_worker`, `stop_worker`; `api/app.py` lifespan; new `test_worker_finishes_its_current_item_then_stops_claiming` |

### Changes made in this card

1. **Retryable/non-retryable failure classification** (`src/legalresearch/failures.py`):
   `classify_failure(exc)` returns `{"retryable", "category", "exception"}`. Invalid input,
   permission, configuration, conflict (`IntegrityError`), client HTTP 4xx (except 408/425/429) and
   `RequestCancelled` are non-retryable; timeouts, connection/IO errors and unknown exceptions remain
   retryable so transient faults still receive bounded attempts.
2. **Engine persistence**: `Orchestrator.execute` records `retryable`, `failure_class`, and
   `last_failure` in `error_log`/`task.checkpoint`; a non-retryable exception goes straight to
   `FAILED` and clears any pending `retry_at`/`next_retry_after_seconds`; a cancelled step records
   `checkpoint["cancellation"] = {state, reason, at}` and clears retry markers; audit rows carry the
   classification and exhaustion flag.
3. **Queue events**: `queue.fail(..., failure_class=...)` stores `retryable`, `exhausted`, and
   `failure_class` in the `FAILED`/`REQUEUED` `RunEvent.detail_json` in the same transaction; the
   stale-owner/complete-vs-reclaim order is now pinned by explicit tests.
4. **Worker**: `flow_runner._execute_item` classifies the exception, passes `retryable` and
   `failure_class` to `queue.fail`, and records `last_error_class`/`last_error_retryable` in
   `FlowRun.detail` when a flow chunk fails; `_record_flow_error` exhausts immediately on a
   non-retryable error; `run_worker_loop` checks `stop_event` after reclaim before claiming.
5. **Effect idempotency/reconciliation**: `StepContext.effect_key(name)` derives a stable key from
   the task idempotency key plus effect name. S36 package, S37 exports and S38 run report publish
   that key in their output (their file paths are deterministic and overwrite on retry; S36 already
   reuses an existing `PREPARED` submission); A08 records manual cost with `effect_key`, and
   `CostController.record_manual_cost` returns the existing ledger row when the same effect key is
   delivered again (no double-booked spend).

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 audit queue schema, claim, fencing, heartbeat, retry, lease, event ledger, shutdown | Met | Audit table above; no schema migration needed |
| TASK-02 transactional owner/fencing checks for claim, reclaim, heartbeat, completion | Met | Existing `BEGIN IMMEDIATE` transitions plus explicit completion-before/after-reclaim tests |
| TASK-03 require idempotency or reconciliation keys for effectful handlers | Met within local scope; limits recorded | `effect_key` on side-effect outputs, manual-cost ledger dedupe, flow chunk stale guard, task duplicate key; no outbound transmission exists |
| TASK-04 persist structured checkpoints, failure classification, cancellation state | Met | `last_failure`, `cancellation`, structured `error_log`, queue event detail, flow error detail |
| TASK-05 bounded retries, exponential backoff, request ceilings, deadlines, graceful stop/reclaim | Met | Queue/engine backoff, provider request ceiling, step deadline, stop test; graceful stop does not preempt an in-flight handler |
| TASK-06 multi-worker, dead lease, stale worker, crash-after-effect-before-ack, restart recovery tests | Met | Existing multi-process/kill tests plus new flow-chunk stale retry, pipeline-completed reconciliation, stale-owner rejection and graceful-stop tests |

### Measured cost, on the tree as it now stands

Re-measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests scripts docs/charter/status.py` | clean |
| `scripts/check_architecture.py` | 235 modules, no violations |
| `scripts/check_prompt_isolation.py` | 9 checks, 0 problems over 12 prompts and 12 agents |
| `scripts/check_ci_suites.py` | 55 modules owned once; 9 S1/S2 defects with regression tests, 11 open |
| `tests/test_run_queue.py` | 15 collected, all passed |
| `tests/test_queue_execution.py` | 10 collected, all passed |
| `tests/test_queue_reclaim.py` | 1 collected, passed |
| `tests/test_workflow.py` | 39 collected, all passed |
| `tests/test_costs.py` | 51 collected, all passed |
| `tests/test_cooperative_cancel.py` | 4 collected, all passed |
| `tests/test_step_deadline.py` | 6 collected, all passed |
| `tests/test_flow_runner.py` | 5 collected, all passed |
| `smoke` run-set (5 modules) | 100 collected, all passed |
| `critical` run-set (28 modules) | 662 collected (all pass inside the full run) |
| `full` run-set (55 modules) | 1368 collected = 1366 passed + 1 skipped + 1 xfailed, 272 s wall, 0 failures/errors, exit 0 |

### What this does *not* claim, and what remains open

- **At-least-once, not exactly-once.** The queue may redeliver a row after a crash or lease expiry.
  Correctness for effects depends on the reconciliation keys above plus handlers keeping their
  persistent writes in the same transaction as task completion. There is no distributed transaction
  with a third-party service.
- **No external side-effect path exists to duplicate.** The platform transmits nothing, submits
  nothing, emails nothing and pays nothing; local package/export/report writes target deterministic
  directories and overwrite on retry, while HTTP fetches are read-only and paid LLM calls remain
  protected by CFG-005 single-use approvals. A future handler that performs an external effect must
  use `StepContext.effect_key` (or an equivalent idempotency key) at that boundary.
- **Lease expiry semantics.** A live owner may heartbeat or commit until a reclaim transaction wins;
  both use `BEGIN IMMEDIATE`, and reclaim clears the owner and changes state, so a late completion or
  heartbeat from the old owner is rejected once reclaim commits. Clock skew between workers and
  network-shared SQLite filesystems were not tested; the queue is a single-host SQLite design.
- **Graceful stop is not preemption.** `stop_event` prevents new claims and lets the current item
  settle; a handler that must stop sooner relies on cooperative cancellation/deadline checks.
  `stop_worker` joins with a 5 s timeout and the worker thread is a daemon, so a handler ignoring
  cancellation may outlive the join window.
- **Hosted LLM per-run attribution limit remains** as recorded in CFG-005; no live paid call, real
  `.env`, or live database was touched.

---

## LRAI-ENG-005 — transactional human approval and successor handoff

P0, WP-01, REQ-039, REQ-046, REQ-057. Guardrail honored verbatim: nothing here auto-approves a
gate, infers an operator identity, or merges an approval with an external action. An approval
records a named human's decision about one bound object/scope and, when approved, schedules the
governed step in the same transaction; the gated act itself remains separate and is performed only
by its own authorised path (for paid calls, a separate single-use spend approval).

### TASK-01 audit — what exists, where, and how it is proved

| Area | Implemented behaviour | Evidence |
|---|---|---|
| Approval record and canonical states | `ApprovalRecord` carries project, gate, subject type/id, payload, state, requester, named decider (`decided_by_user_id` + `payload.decided_by_name`), timestamps, estimate, expiry, task link, `scope_json`, and one-time `consumed_at`. `APPROVAL_TRANSITIONS` in `services/projects.py` declares the only allowed edges: `PENDING -> APPROVED\|REJECTED\|EXPIRED`; `NOT_REQUIRED`/terminal states have none. `approval_transitions()` is the single lookup used by decisions. | `db/models_core.py`, `services/projects.py`, `domain/enums.py`; `test_gate_transactions.py` |
| Human-only signer authority | The HTTP route uses `deps.human_signature`, which refuses any non-`USER` actor kind with 403 `human_actor_required`; `project_service.decide_approval` independently raises `PermissionError` for any `actor_kind != "USER"`, so the service layer cannot be called as a machine signer. `X-Actor`/`X-Actor-Kind` are required; the decision body's `actor` must match the header. | `api/routes/approvals.py`, `api/deps.py`, `services/projects.py`; `test_gate_transactions.py::test_the_service_layer_also_refuses_a_machine_signer`, `test_gate_adversarial.py` |
| Canonical decision validation | Before a decision writes anything, `check_state` enforces optional `expected_state` / `If-Match`; `_validate_decision_binding` enforces `expected_subject_version` against the row's recorded `payload.subject_version`/`payload.version` and `expected_scope` against `scope_json`, raising `StalePrecondition` with `resource=approval_subject` or `approval_scope` and `mismatched_keys`. Refusals write nothing and schedule nothing. `request_approval` refuses to reuse an existing PENDING gate for a different scope or task binding. | `services/versioning.py`, `services/projects.py`, `api/routes/approvals.py`; `test_gate_transactions.py::test_a_decision_names_the_object_version_and_scope_it_reviewed`, `test_a_pending_gate_cannot_be_reused_for_a_different_scope`, `test_gate_concurrency.py::test_expected_state_that_no_longer_holds_is_refused` |
| Atomic decision, audit, consumption and successor handoff | `decide_approval` claims `PENDING -> target` with a conditional `UPDATE ... WHERE state IN (...)` (`versioning.claim_state`), so one concurrent signer wins and the loser raises `StalePrecondition` with the winner visible. On approval the same session transaction writes the audit row (`approval.approved`), records signer/note, and calls `handoff_approved_step`, which either wakes a parked `WAITING_APPROVAL` queue row for the step or enqueues one `QUEUED` row under key `run:{step}:{attempt}`, appends the `RunEvent(kind="gate_decided")`, and sets `consumed_at`. Any failure in the hand-off rolls back the state change and audit row together. | `services/projects.py::decide_approval`, `handoff_approved_step`, `cascade_gate_siblings`; `test_gate_transactions.py::test_approving_enqueues_the_governed_step_exactly_once`, `test_a_failed_handoff_leaves_the_gate_pending`, `test_gate_concurrency.py::test_a_late_signature_does_not_replace_the_one_on_the_record` |
| Idempotent duplicate submission | A repeated decision on an already-settled `APPROVED`/`REJECTED` row returns the existing row unchanged (`changed=False`), naming the original signer; it enqueues nothing and consumes nothing again. The route then re-invokes `flow_runner.resume_after_decision` so a crash between commit and flow-run resume is recoverable by replaying the decision. | `services/projects.py`, `api/routes/approvals.py`; `test_gate_transactions.py::test_approving_enqueues_the_governed_step_exactly_once`, `test_gate_concurrency.py::test_a_replay_without_a_precondition_still_reports_no_change` |
| Scope-bound succession and cascade | `handoff_approved_step` starts nothing when `scope_json["step"]` names a different step (the approval still stands; `consumed_at` stays unset); an already active (`QUEUED`/`CLAIMED`/`RUNNING`) row for the step is reused with one `gate_decided` event (`reused_active`) instead of duplicating work; cascaded sibling approvals for the same project+gate are resolved and each wakes its own governed step. | `services/projects.py`; `test_gate_transactions.py::test_an_approval_scoped_to_another_step_wakes_nothing`, `test_a_parked_step_is_woken_in_place_not_duplicated`, `test_a_cascaded_sibling_wakes_its_own_successor`, `test_handoff_reuses_an_already_active_step_instead_of_duplicating_it` |
| Expiry blocks late approval | A `PENDING` row whose `expires_at` has passed is claimed `PENDING -> EXPIRED`, audited as `approval.expired` (actor `system`), committed before raising `versioning.ApprovalExpired` (so the refusal's own rollback cannot erase the expiry), and returned as 409 `approval_expired` with `current_state=EXPIRED`. It schedules nothing and subsequent attempts return the same refusal; a human must open a fresh gate. | `services/projects.py`, `services/versioning.py`, `api/app.py`; `test_gate_transactions.py::test_an_expired_gate_is_blocked_and_recorded_expired`, `test_the_service_refuses_an_expired_gate_and_persists_the_expiry` |
| Approval distinct from external action | `domain/gates.py::GATE_EFFECTS` states for each of the 14 gates what it unlocks and what it does not perform; deciding one gate does not approve another (`MAKE_PAYMENT` vs `SUBMIT_PAPER` test). Paid spend additionally requires its own covering, unexpired, unconsumed approval bound to project/provider/scope/amount and atomically claimed in `cost/ledger.py`. No gate decision performs a payment, submission, email, purchase or transfer. | `domain/gates.py`, `cost/ledger.py`; `test_gate_transactions.py::test_an_approval_for_one_gate_does_not_open_another`, `tests/test_budget_scope.py` (8 tests) |

### Changes made in this card

1. **Canonical transitions and binding checks** (`src/legalresearch/services/projects.py`):
   added `APPROVAL_TRANSITIONS`, `approval_transitions()`, `approval_subject_version()` and
   `_validate_decision_binding()`. `request_approval` now refuses (`ValueError`) to return an
   existing PENDING gate when the requested scope or task binding differs, instead of silently
   reusing a gate raised for something else.
2. **Stricter decision service** (`src/legalresearch/services/projects.py`, `versioning.py`):
   `decide_approval` accepts `expected_state`, `expected_subject_version`, and `expected_scope`;
   rejects non-USER actor kinds; validates binding before any write; enforces the canonical
   transition table; persists `PENDING -> EXPIRED` with audit when the expiry passed and raises
   `ApprovalExpired`; keeps replay idempotent for settled decisions.
3. **Idempotent successor handoff** (`src/legalresearch/services/projects.py`): `handoff_approved_step`
   returns early if already consumed, reuses an already active queue row for the same step (with a
   single `gate_decided` event marking `reused_active`) instead of enqueueing a duplicate, and
   `cascade_gate_siblings` now hands off each approved sibling to its own governed step.
4. **API surface and error contract** (`src/legalresearch/api/routes/approvals.py`,
   `src/legalresearch/api/app.py`): decision body accepts `expected_subject_version` and
   `expected_scope`; approval read model exposes `subject_version`, redacted `scope`, and
   `consumed_at`; `ApprovalExpired` maps to HTTP 409 `approval_expired` with `expired_at`.
5. **Tests** (`tests/test_gate_transactions.py`, 5 -> 13 cases): added coverage for expiry refusal
   and persistence, version/scope preconditions and passive refusal, pending-gate scope reuse
   refusal, rejected decision scheduling nothing, cascade handoff, cross-gate isolation, and
   active-step reuse.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 audit approval state, actor, successor and transaction behaviour | Met | Audit table above; gaps found were expiry enforcement, version/scope validation, stale scope reuse, cascaded sibling hand-off and duplicate active enqueue |
| TASK-02 canonical transition per approval and validate object/version/scope before decision | Met | `APPROVAL_TRANSITIONS` + `_validate_decision_binding`; refusals write nothing |
| TASK-03 commit decision, audit, one-time consumption and successor enqueue in one transaction | Met within local scope; limits recorded | Single session transaction for claim + audit + handoff + `RunEvent`; explicit rollback test |
| TASK-04 duplicate submissions return a safe idempotent result; stale/expired blocked | Met | Replay returns settled row with `changed=False`; `expected_state`/`If-Match`/subject version/scope enforce freshness; expired gate persists `EXPIRED` and returns 409 |
| TASK-05 keep approval distinct from external action; separate gates where needed | Met | Gate effect map, cross-gate isolation test, separate single-use paid-spend approval with scope/amount/provider binding |
| TASK-06 tests: crash between decision/enqueue, duplicate click, changed version, unauthorised actor, rejected decision | Met | `test_a_failed_handoff_leaves_the_gate_pending`, replay/idempotency tests, changed version/scope tests, `test_the_service_layer_also_refuses_a_machine_signer` + adversarial suite, `test_a_rejected_decision_schedules_no_successor` |

### Measured cost, on the tree as it now stands

Re-measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests scripts docs/charter/status.py` | clean |
| `scripts/check_architecture.py` | 235 modules, no violations |
| `scripts/check_prompt_isolation.py` | 9 checks, 0 problems over 12 prompts and 12 agents |
| `scripts/check_ci_suites.py` | 55 modules owned once; 9 S1/S2 defects with regression tests, 11 open |
| `tests/test_gate_transactions.py` | 13 collected, all passed |
| `tests/test_gate_concurrency.py` | 5 collected, all passed |
| `tests/test_gate_blocking.py` | 56 collected, all passed |
| `tests/test_gate_adversarial.py` | 167 collected, all passed |
| `tests/test_budget_scope.py` | 8 collected, all passed |
| `smoke` run-set (5 modules) | 100 collected, all passed, 13 s |
| `critical` run-set (28 modules) | 670 collected, all passed, 139 s |
| `full` run-set (55 modules) | 1376 collected = 1374 passed + 1 skipped + 1 xfailed, 273 s wall, 0 failures/errors, exit 0 |

### What this does *not* claim, and what remains open

- **Expiry is persisted by its own commit before the refusal is raised.** Because the request
  session rolls back on an exception, `decide_approval` commits the `EXPIRED` row and its audit
  event explicitly before raising `ApprovalExpired`. That makes the expiry durable even though the
  refused request's route session rolls back; it is not a single transaction covering the refusal
  itself (which leaves no decision to commit).
- **Flow-run resume after commit is retriable, not a distributed transaction.** The API route
  commits the decision + queue handoff, then calls `flow_runner.resume_after_decision` to wake a
  `WAITING_HUMAN` flow run. If the process dies between those two steps, the gate and queue row are
  consistent and replaying the same decision returns the settled row and retries the resume.
  No exactly-once claim is made for any later external action.
- **One-time consumption covers successor handoff, not every future gate reading.** An approval
  whose scope names a different step stays approved but unconsumed (`consumed_at` unset); a later
  matching handoff may use it. Paid-spend approvals are separately single-consumption in
  `cost/ledger.py`; the two consumption paths are independent by design.
- **No schema migration was required.** `scope_json`, `consumed_at`, `payload`, and states already
  existed; `EXPIRED` was an existing enum value that decision code now uses. Older rows with no
  `subject_version` or `scope_json` validate as empty values and remain decidable.
- **No live operator identity is inferred.** `decided_by` must be supplied by the caller through
  `X-Actor` (and match the body actor); the service stores that name only as `payload.decided_by_name`
  and `decided_by_user_id` stays nullable when no user record is linked. No real `.env`, live
  database, paid API, payment, submission or email was touched.

---

## LRAI-OPS-002 — redacted diagnostics and support evidence

P0, WP-01, REQ-050, REQ-058, REQ-061. Guardrail honored verbatim: nothing here logs full
requests/responses as a shortcut for observability. The diagnostics picture selects counts,
identifiers, version/health metadata, provider configuration presence and bounded error summaries;
manuscript bodies, prompt text, source document bodies, credentials and `.env` contents are never
selected into it, and everything that is selected is recursively sanitized before it leaves the
process.

### TASK-01 audit — what existed, and what was missing

| Area | Before this card | Gap found |
|---|---|---|
| `ops diagnose` CLI | `cli.py cmd_ops diagnose` collected `app/host/settings/database/schema/model/providers/runs/approvals/spend/scheduler/storage/backups/logs/alerts`; `--json` printed it and `--export` wrote a report immediately. | No preview step, no confirmation token, no integrity digest or version section, no queue metadata, exception summaries, health rollup or evidence labels. |
| HTTP diagnostics and export | `GET /ops/diagnostics` returned `collect`; `POST /ops/diagnostics/export` wrote immediately with an optional actor and audited `ops.diagnostic_exported`; `GET /ops/logs` returned a redacted tail. | Export had no explicit preview/confirmation; clients could not see what would be written before writing it. |
| Request IDs and trace links | `api/app.py` assigns `X-Request-Id`, stores it on `request.state.request_id` and in the request audit row; refusal envelopes carry `request_id`; diagnostics `app.request_id` reports it. | The diagnostic report had no integrity digest tying its fields together, so tampering or partial writes were not detectable. |
| Log redaction | `ops/logsetup.py` `RedactingFormatter` masked `Bearer` tokens, `key=value` credential labels, `sk-` values, query secrets and configured literal secrets; the log tail is redacted before reading. | URLs with embedded `user:password@` credentials, OS user-profile home paths and email addresses were not masked, and the formatter's home-prefix handling did not exist. |
| Support bundle contents | Export appended `report.excludes`, `report.redaction`, `report.restore_hint` and `excludes`/`redaction` were asserted by existing tests. | Error strings from runs/queue/jobs were truncated to 240–300 chars before any recursive redaction (a secret cut mid-token could survive); paths carried the OS username; no queue/exception/health/evidence/versions sections existed. |

### Changes made in this card

1. **Structured diagnostic schema** (`src/legalresearch/ops/diagnostics.py`): added
   `SCHEMA_VERSION = 1`, `REPORT_SECTIONS`, `EVIDENCE_TYPES`, `EXCLUDES` and `REDACTION_STATEMENT`;
   new sections `versions` (app/report format/report schema/schema ledger/backup format/project
   format/Python/platform), `queue` (latest 500 `RunQueue` rows counted across all eight states plus
   up to 20 active/error rows with `last_error` and explicit `never_includes: queue payloads`), and
   `exceptions` (latest 10 summaries each from `WorkflowRun.error`, `RunQueue.last_error`,
   `ScheduledJob.last_error`, limited to 240 chars after redaction, `redacted: True`, no stack
   traces). `health` rolls up database reachability, schema state, active/failed queue counts and
   alert severities; `_alerts` now raises a `queue_failed` warning. `REPORT_FORMAT` stays
   `lexresearch.diagnostic/1` and existing section keys remain.
2. **Recursive redaction** (`src/legalresearch/ops/logsetup.py`, `diagnostics.py`):
   `redact_text` now also masks URL userinfo (`scheme://user:pass@host` -> `scheme://***redacted***@`),
   credential-labelled query parameters, and OS home prefixes (`C:\Users\<name>` / `/home/<name>` /
   `/Users/<name>` -> `~` or `<user>`), and `home_directories()` discovers the current profile
   prefixes. `_sanitize` walks the whole collected report: secret-named keys become
   `***redacted***`, strings pass through `logsetup.redact_text` with configured literal secrets
   and home directories, and email addresses become `***redacted***`. `_clip_text_fields` truncates
   `error`/`last_error`/`summary` only after redaction so a cut secret cannot survive. The export
   report `excludes` list text now names credentials explicitly and adds user-profile paths; old
   assertions on `credentials`/`redaction` keys still hold.
3. **Integrity/version metadata and explicit preview before export**
   (`diagnostics.py`, `api/routes/ops.py`, `cli.py`, frontend): `preview_report` returns metadata
   only (`status: preview`, `preview_sha256`, `payload_sha256`, `bytes`, `sections`, `versions`,
   `health`, `alerts`, `evidence`, `excludes`, `redaction`, `writes_file: False`, `confirm_hint`)
   and writes nothing. `preview_fingerprint()` hashes a stable descriptor (format, schema version,
   app version, sections, excludes, redaction statement, evidence labels, export requirement) so
   the token is identical across preview/export despite volatile audit rows or timestamps.
   `export_report(..., preview_sha256=None, require_preview=False)` refuses a missing or mismatched
   token when required or supplied, appends the `report` block (including `preview_sha256`), and
   attaches `integrity` (`algorithm: sha256`, `digest_scope`, `payload_sha256` over canonical JSON
   of every field except `integrity`, `schema_version`, `report_format`). `verify_report(path)`
   recomputes the digest and file checksum. HTTP adds `GET /ops/diagnostics/preview` and requires
   `preview_sha256` on `POST /ops/diagnostics/export` (400 `preview_required` or
   `preview_mismatch` with the expected token, no file written, audit records the token on
   success). CLI adds `ops diagnose --preview` and `--confirm-sha256`; `--export` without the
   matching token exits 2 before writing. The frontend adds `api.ops.previewDiagnostics` and an
   Operations page preview-then-export flow that sends the token and disables export until a
   preview exists. Direct service calls (`export_report(session, settings)`) remain allowed for
   existing callers/tests; HTTP and CLI pass `require_preview=True`.
4. **Evidence-type labels**: vocabulary `mock`, `fixture`, `local_model`, `real_provider`,
   `human_reviewed`. `model.evidence_type = local_model`; `providers.evidence_type` and each
   provider row are `real_provider` when enabled else `fixture`; `runs.evidence_type` and rows are
   `fixture` when `offline_mode` else `real_provider`; approvals section/rows are
   `human_reviewed`; `evidence.applied` maps model/providers/queue/runs/approvals/exceptions and
   `evidence.statement` defines each label; `report.evidence_types` lists the vocabulary.
5. **Tests** (`tests/test_ops.py`, +4 cases): seeded secrets and sensitive content (literal
   configured keys, `api_key=` label, URL userinfo, query token, Bearer token, email, home path,
   queue payload key) and dummy manuscript/source sentinels placed in project/task/source/run/queue
   columns are asserted absent from `collect`, `preview_report` and the exported file; preview
   writes nothing; missing/wrong `preview_sha256` raises before writing; matching export verifies
   and tampered copy fails verification; API preview->export refusal codes and audit; CLI refusal
   exit 2, `--preview --json`, and confirmed export writing exactly one file.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 audit Diagnose command, logs, trace IDs and support bundle contents | Met | Audit table above; gaps were missing schema sections, preview gate, integrity metadata, recursive redaction/home/email masking, and pre-redaction truncation |
| TASK-02 define structured diagnostics schema with versions, health, queue metadata, provider status, schema and redacted exception summaries | Met | `versions`, `health`, `queue`, `exceptions`, `providers`, `schema`, `evidence` sections; queue payloads explicitly excluded |
| TASK-03 redact tokens, keys, environment values, URLs with embedded secrets, manuscript/source content and personal identifiers where not necessary | Met within pattern/literal scope; limits recorded | Literal configured secrets, key labels, URL userinfo, query secrets, Bearer/`sk-` values, home prefixes and emails masked; research bodies never selected; recursive sanitize + post-sanitize truncation |
| TASK-04 add integrity/version metadata and an explicit preview before export | Met | Deterministic preview fingerprint, `payload_sha256` integrity block over all fields, `verify_report`, HTTP/CLI refusal before writing, frontend two-step flow; direct service API remains compatible |
| TASK-05 include evidence type labels (mock, fixture, local model, real provider, human reviewed) | Met | Vocabulary + `evidence.applied` mapping + per-row tags on model/providers/runs/approvals |
| TASK-06 test diagnostics with seeded secrets and sensitive dummy manuscript/source content | Met | 4 new tests in `tests/test_ops.py`; seeded redaction/absence, preview refusal, integrity/tamper, API and CLI flows |

### Measured cost, on the tree as it now stands

Re-measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests` | clean |
| `scripts/check_architecture.py` | 235 modules, no violations |
| `scripts/check_prompt_isolation.py` | 9 checks, 0 problems over 12 prompts and 12 agents |
| `scripts/check_ci_suites.py` | 55 modules owned once; 9 S1/S2 defects with regression tests, 11 open |
| `tests/test_ops.py` | 16 collected, all passed |
| `tests/test_confidentiality.py` | 19 collected, all passed (combined ops+confidentiality 35 passed, 13 s) |
| `tests/test_truthful_claims.py` | 7 collected, all passed (README pins updated to 306 operations over 270 paths) |
| `smoke` run-set (5 modules) | 100 collected, all passed, 14 s |
| `critical` run-set (28 modules) | 674 collected, all passed, 154 s |
| `full` run-set (55 modules) | 1380 collected = 1378 passed + 1 skipped + 1 xfailed, 474 s wall, 0 failures/errors, exit 0 |
| Frontend | `npx tsc -b` clean; `npx vitest run` 40 passed over 13 files (28.76 s); `npm run build` succeeded (3.63 s) |

### What this does *not* claim, and what remains open

- **`preview_sha256` is a stable contract/version fingerprint, not a byte hash of the eventual
  exported file.** It deliberately stays identical between preview and export even when audit rows,
  queue counts or timestamps change in between; the exact exported content is bound by the
  post-export `integrity.payload_sha256` and `sha256` file checksum, which `verify_report`
  recomputes. A caller wanting to confirm no drift between preview and export compares those
  values; the export endpoint does not refuse on content drift between the two calls.
- **Redaction is pattern/literal-based, not a guarantee against arbitrary free text.** Credential
  shapes covered are the configured literal secrets, labelled keys, Bearer/`sk-`, URL userinfo,
  query credential parameters, home prefixes and email addresses. A provider that writes novel
  secret formats or research text into an error column could still put that text in a truncated
  summary; the report never selects manuscript/source/prompt columns, and the preview exists so a
  human sees the sections and exclusions before writing. Extending patterns or an allowlist for
  error producers is the follow-up if support evidence is shared outside the machine.
- **Queue and exception scans are bounded windows.** Queue metadata scans the latest 500 rows,
  exception summaries the latest 10 per source, and recent lists are capped at 20/15/10 rows; this
  is an operational picture, not a complete audit export. Health is derived from those readings
  and alerts, so an older failure outside the window can be absent.
- **Home-path masking covers known profile prefixes and `Users`/`home` patterns.** A path under an
  unrelated custom directory is not rewritten unless it contains one of those prefixes; drive
  letters and machine names in `platform`/`host` remain as environment evidence.
- **Test fixture schema state is reported, not forced.** A fresh `init_schema` test database does
  not record migration-ledger rows, so `schema_up_to_date` is honestly `False` there; the test
  asserts the versions section matches the schema section rather than forcing `True`.
- **Frontend flow is typechecked and unit-tested, not clicked through in a browser in this card.**
  `npx tsc -b`, `vitest` (40 tests) and `vite build` passed; the Operations page preview button
  gates export on `preview_sha256`. No live `.env`, live database, paid API, submission, email or
  payment was touched.

## LRAI-SEC-004 — upload, archive and document-processing safety

Guardrail: *Do not ship a library with incompatible licensing or execute content extracted from a
research source.* Objective: malformed or hostile uploads cannot escape controlled storage, execute
active content or exhaust the application without limit; failures are isolated, visible and
retryable where safe.

### TASK-01 audit — what existed, where, and what was missing

| Surface | What existed before this card | Gap found |
|---|---|---|
| Upload route `api/routes/library.py` | Size checked inside `validate_upload` after reading | Whole body was read into memory before the size comparison; no bounded read |
| Extension / magic / size `extraction/safe_files.py` | Allowlisted extensions, magic sniff, agreement check, DOCX zip preflight (entry count + declared sizes) | Declared header sizes trusted without streaming probe; no archive path/symlink/encryption/depth checks; no active-content reporting |
| Storage location `extraction/safe_files.py` | Content-addressed `upload_dir/<project-token>/<sha16>_<safe-name>` with containment on write | Write was truncate-in-place, not atomic; existing file never verified; symlink target not refused |
| Reading stored bytes `extraction/text.py`, `services/documents.py` | `resolve_stored_path` accepted absolute paths and returned them without upload-root containment | A tampered DB row or delete call could read/unlink an arbitrary local file |
| Extraction revalidation `extraction/text.py` | Validated only at ingest | Stored bytes modified after ingest were extracted without rechecking signature/extension |
| Extraction bounds `extraction/text.py` | No page/object/block/time/character limits; parsers ran in-process | Pathological PDF/DOCX could exhaust CPU/memory or hang the app; parser crash propagated |
| Duplicate uploads `services/documents.py` | Sequential same-project SHA-256 reuse check | Concurrent race remains (no DB unique constraint); API duplicate path untested |
| Active content `extraction/safe_files.py` | None | DOCX macros, embedded OLE objects, ActiveX and external relationships were invisible in warnings/meta |

### Changes made in this card

1. **Bounded upload read** (`api/routes/library.py`): `_read_upload_bounded` reads the multipart
   stream in 1 MiB chunks and stops as soon as `LRP_UPLOAD_MAX_MB` is exceeded, returning HTTP 413
   `upload_too_large` with the byte limit and bytes received; the excess body is never buffered.
2. **Archive hardening** (`extraction/safe_files.py`): `zip_structure` now reports
   `unsafe_paths` (absolute, drive-letter, `..`, NUL, backslash, depth > 12), `symlink_entries`
   (unix mode 0o120000) and `encrypted_entries`; validation refuses each with typed codes
   (`ARCHIVE_UNSAFE_PATH`, `ARCHIVE_SYMLINK`, `ARCHIVE_NESTING`, `ARCHIVE_ENCRYPTED`,
   `ARCHIVE_CORRUPT`). New `_probe_zip_expansion` streams every entry in 256 KiB chunks up to a
   64 MiB absolute cap, checking the real expansion ratio and CRC, so a forged central-directory
   size cannot slip a bomb past the header preflight.
3. **Active content labelled, never executed** (`extraction/safe_files.py`, `extraction/text.py`):
   `docx_active_content` scans part names (`vbaProject.bin`, `word/embeddings/`, `word/activex/`,
   script/executable extensions) and `word/_rels/document.xml.rels` / `_rels/.rels` for
   `TargetMode="External"`; labels are stored on `ValidatedFile.active_content`, recorded as
   warnings (`active content present and never executed or fetched`) and merged into extraction
   `meta["active_content"]`. Nothing is parsed as code, opened, or fetched.
4. **Atomic storage, integrity rewrite, path containment** (`extraction/safe_files.py`,
   `extraction/text.py`, `services/documents.py`): writes go through `tempfile.mkstemp` in the
   target directory, `flush` + `fsync`, then `os.replace` (temp removed on any failure); a symlink
   target is refused and an existing file whose SHA-256 differs is rewritten atomically;
   `project_token` prefixes Windows reserved names with `_`. `resolve_stored_path` rejects NUL,
   resolves relative paths under the upload root and requires `root in resolved.parents` for every
   path (relative or absolute), raising `ValueError` otherwise. `extract_document` catches it into a
   visible `FAILED` row; `delete_document` skips unlinking when the path escapes.
5. **Revalidation before extraction** (`extraction/text.py`): after reading stored bytes,
   `validate_upload` runs again with the original name/extension; failure returns `FAILED` with
   `revalidation_code` and never produces chunks, so bytes altered after ingest are refused.
6. **Bounded extraction and process isolation** (`config.py`, `services/environment_config.py`,
   `extraction/safe_files.py`, `extraction/text.py`, new `extraction/isolated.py`): seven
   `LRP_EXTRACTION_*` settings (time limit 30 s, kill grace 2 s, isolate on, PDF pages 2000,
   PDF objects 200000, DOCX blocks 20000, text chars 25M) are registered in the environment schema
   with bounds. PDF extraction enforces object/page limits (`FAILED`), per-page wall-clock and
   character limits (`PARTIAL`, keeping text so far); DOCX enforces block limit (`FAILED`) and
   per-block time/char limits (`PARTIAL`); plain text and RIS/BibTeX slice at the character cap
   (`PARTIAL` with `truncated` meta). PDF/DOCX parsing runs by default in a child process
   (`python -m legalresearch.extraction.isolated`) with a minimal environment, a length-prefixed
   JSON+bytes stdin protocol, JSON stdout, wall-clock timeout (`time_limit + kill_grace`) that
   terminates the worker, and normalized `FAILED` payloads for timeout, spawn failure, non-zero
   exit (last stderr line surfaced), unreadable or malformed output; `extraction_isolate=false`
   keeps the in-process path for constrained environments and tests.
7. **Tests**: 7 new cases in `tests/test_extraction.py` (archive traversal/symlink/nesting and
   active-content DOCX; forged central-directory size caught by the probe; PDF page/object limits,
   DOCX block limit and time-limit partial; isolated worker timeout, crash exit code and unreadable
   output; malformed PDFs degrade visibly; upload-root escape blocked for read and delete including
   a tampered DB row, project-token sanitising and symlink test where permitted; interrupted write
   cleanup + retry, failed chunk persistence rollback + retry, stored-bytes tampering refused by
   revalidation) and 1 new case in `tests/test_api_areas.py` (413 `upload_too_large` without a
   document row; duplicate bytes reuse one document id).

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 audit upload, temp, archive, conversion and output paths | Met | Audit table above; conversion/OCR paths are absent (no converter, OCR engine `none`), outputs stay in configured dirs; findings fixed below |
| TASK-02 validate extension/MIME/signature plus size, page, object, nesting, decompression and time limits | Met | Validation + archive checks + streaming expansion probe + PDF/DOCX/char/time limits in extraction; limits configurable via `LRP_EXTRACTION_*` |
| TASK-03 keep storage outside web roots and reject traversal and symlink escapes | Met | `resolve_stored_path` upload-root containment for read/delete; symlink target refusal; `project_token` sanitising; atomic content-addressed writes |
| TASK-04 never execute macros, scripts, attachments or code | Met | Active content only detected/labelled in validation, warnings and meta; stored bytes preserved unchanged, never executed or fetched |
| TASK-05 bounded CPU/memory/time parsers and isolate optional/unsafe deps | Met within recorded limits | PDF/DOCX in killable subprocess with minimal env; in-process parsers bounded by char/time/format checks; Windows has no `RLIMIT_AS` so memory is bounded by caps and process kill rather than OS rlimit |
| TASK-06 test malformed PDFs, zip bombs, oversized pages, parser crashes, duplicate upload, interrupted extraction | Met | 7 extraction tests + 1 API test listed above; deceptive-header probe and parser crash paths exercised directly |

### Measured cost, on the tree as it now stands

Re-measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests` | clean |
| `scripts/check_architecture.py` | 236 modules, no violations |
| `scripts/check_ci_suites.py` | 55 modules owned once; 9 S1/S2 defects with regression tests, 11 open |
| `tests/test_architecture.py` | 13 collected, all passed |
| `tests/test_extraction.py` | 37 collected, all passed (33 s) |
| `tests/test_extraction.py` + `tests/test_api_areas.py` | 86 passed (69 s) |
| `smoke` run-set (5 modules) | 100 collected, all passed, 27 s |
| `critical` run-set (28 modules) | 674 collected, all passed, 266 s (host load higher than the 154 s earlier reading; no critical module changed) |
| `full` run-set (55 modules) | 1388 collected = 1386 passed + 1 skipped + 1 xfailed, 463 s wall, 0 failures/errors, exit 0 |
| Frontend | not modified in this card |

### What this does *not* claim, and what remains open

- **Plain text, CSV, RIS and BibTeX extraction stay in-process.** They are bounded by the
  character cap and time checks, but not subprocess-isolated; only PDF and DOCX (the optional
  parser-heavy formats) run in the killable worker by default. The same worker is available for
  any format if the dispatcher is extended.
- **Memory is bounded by input/expansion caps and worker termination, not by an OS address-space
  limit.** Windows has no `RLIMIT_AS`; the 64 MiB streaming probe, upload size cap, char caps and
  subprocess kill are the ceilings. C-level calls inside PyMuPDF/lxml can overshoot the wall-clock
  limit between limit checks before the parent terminates the worker.
- **Archive probe decompresses up to the 64 MiB absolute cap at upload time.** It stores nothing
  decompressed and streams in 256 KiB chunks, but a slow-compressing archive inside the caps can
  cost some upload-time CPU.
- **Active content is reported, not stripped or blocked.** DOCX bytes are preserved byte-for-byte
  as evidence; macros, embedded objects and external relationships are labelled in warnings/meta
  and never opened, executed or fetched.
- **Duplicate upload de-duplication is still a sequential check plus content-addressed storage.**
  There is no database unique constraint on `(project_id, sha256)`, so two genuinely concurrent
  uploads of identical bytes can still race to two rows pointing at one stored file.
- **The symlink-escape test is conditional on OS permission.** It asserts the refusal when the
  test host can create a symlink; on a Windows host without symlink privilege the symlink case is
  skipped by that test while the resolved-path containment checks still run.
- **The frontend was not changed in this card.** Active-content warnings and revalidation errors
  are visible in the API document/extraction fields; no new UI surface was added.

## LRAI-SEC-006 — Human actor and approval authority enforcement

Guardrail: *Do not trust an actor string submitted by the browser without server-side identity
validation.* Objective: every consequential decision (gates, manual costs, submission recording)
requires a valid named human actor on the server side; machine-generated output cannot set human
approval or verification; an approval authorises only its bound action once and is denied by
default when unrecognised or stale.

### TASK-01 audit — write surfaces that accepted actor names, roles or approval flags

| Surface | What existed before this card | Gap found |
|---|---|---|
| Actor identity (`api/deps.py`) | `X-Actor` trimmed; `X-Actor-Kind` mapped to USER/AGENT/SYSTEM; regex rejected machine-looking names only for USER | No canonicalization of whitespace/control/zero-width characters; any unrecognised declared kind silently became USER; no way to pin the local operator; no shared domain rule or human-name check |
| Gate decision (`api/routes/approvals.py`) | Body `actor` required min length 2; kind check required USER; header `X-Actor` and body were unrelated | Missing actor was 422 (validation) not a 403 authority refusal; body actor different from `X-Actor` accepted; blank/control-only actor accepted; unknown gate string passed to service |
| Decision service (`services/projects.py`) | `decide_approval` checked `actor_kind != USER` and wrote `decided_by_user_id` | Service trusted any string when called directly; unrecognised `gate` values were resolved instead of refused; no operator pin |
| Approval validity (`services/projects.py`) | `is_approved`/`find_approved` checked any APPROVED row for project+gates, ignoring expiry and consumption | Expired approvals still counted as valid; consumed approvals could be reused |
| Submission recording (`api/routes/journals.py`) | `record_submission` picked the first APPROVED SUBMIT_PAPER gate | Any approved gate (including expired, already used, bound to another submission or a different project) authorised recording; no consumption marker or audit |
| Gate preconditions (frontend `Gates.tsx`) | Approve/reject sent decision, actor, note only | No optimistic-concurrency preconditions (`expected_state`, `expected_subject_version`, `expected_scope`); signer hidden when `decided_by_user_id` empty |
| Human-only costs (`api/routes/costs.py`) | Used `actor_identity` only | Inherits the same identity hardening; verified in tests |

### Changes made in this card

1. **Canonical actor identity domain module** (`domain/identity.py`, new; pure stdlib): trims and
   collapses whitespace, caps at 120 chars, treats control characters and Unicode category `Cf`
   (zero-width space/BOM/bidi marks) as invalid, and classifies blank/invalid names as `AGENT`.
   Machine-shaped names (`agent*`, `ai*`, `bot*`, `system*`, `pipeline*`, `cron*`, `gpt*`, `s1-*`,
   etc.) stay `AGENT`; an unrecognised declared kind becomes `AGENT`; the optional configured
   `operator_name` (`config.py`, registered in `services/environment_config.py` as an optional
   text field) pins the only accepted human signature (case/whitespace-insensitive), while empty
   preserves single-workstation behaviour for existing tests. `api/deps.py` rewires
   `actor_identity` to this module and adds `actor_name_is_human` / `same_actor`.
2. **Gate decision authority** (`api/routes/approvals.py`, `services/projects.py`): body `actor`
   now defaults to empty so omission is refused with 403 `human_actor_required` rather than 422;
   missing/blank/control/machine actors return 403; a body actor that canonically differs from the
   `X-Actor` header returns 403 `actor_mismatch`; an unknown gate row returns 409 `unknown_gate`
   (deny by default). The service independently raises `PermissionError` for invalid/machine/
   operator-mismatched names and `ValueError` for unrecognised gates even if HTTP is bypassed,
   and stores the canonical `decided_by_user_id`.
3. **Approval validity and consumption** (`services/projects.py`, `api/routes/journals.py`):
   `is_approved` ignores expired approvals; `find_approved` skips expired and consumed rows
   while keeping destination/category scope checks. `record_submission` selects the newest APPROVED
   SUBMIT_PAPER gate for that project that is subject-compatible (gate subject type
   `submission`/`publication_submission` must match the submission id or code), unexpired and
   unconsumed; otherwise it refuses 409 `approval_consumed`, `gate_expired`,
   `gate_subject_mismatch` or `gate_not_approved`. On success it stamps `gate.consumed_at`,
   records `consumed_by_name`/`consumed_for`/`consumed_submission` in gate payload, audits
   `approval.consumed` alongside `submission.recorded_by_author`, and a replay or second
   submission is refused. Cross-project gates are ignored because the query filters `project_id`.
4. **Prepare vs execute separation preserved**: gate decisions still return
   `performed_action: False` for prepare; only actual human-recorded submission execution consumes
   a task approval. Manual cost declaration remains a human-only ledger entry; no payment,
   purchase, editor-contact or transfer execution endpoint exists.
5. **Frontend preconditions and signer display** (`frontend/src/components/Gates.tsx`,
   `pages/ApprovalCentre.tsx`, `api/types.ts`): decisions send `expected_state`, and
   `expected_subject_version`/`expected_scope` when displayed, so a stale view cannot approve a
   changed gate; decided cards and the approval centre fall back to `payload.decided_by_name`
   when `decided_by_user_id` is empty.
6. **Tests** (11 new backend tests in `tests/test_gate_adversarial.py`, module now 178; 2 new
   frontend tests in `Gates.test.tsx`, full frontend 42): actor canonicalization/classification;
   missing/blank/control/zero-width actors refused 403; header/body mismatch refused while padded
   lowercase same actor accepted and stored canonically; service-layer refusal of machine/invalid
   names; machine actors refused on manual costs and submission PATCH; one-time gate consumption
   and replay refusal; expired gate refusal in submission and gate checks; cross-project gate
   ignored; gate bound to another submission refused then accepted for the right one; rogue gate
   row denied by default at API and service; configured `operator_name` pin.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 inventory write endpoints and state transitions accepting actors/roles/flags | Met | Audit table above |
| TASK-02 define canonical authenticated local operator identity and authority checks | Met within recorded limits | Canonicalization, machine/invalid refusal, optional configured `operator_name`; this is a configured local pin, not cryptographic authentication (see limits) |
| TASK-03 reject missing/invalid/machine actor and stale scope/version; preserve actor in immutable records | Met | 403 refusals on gates and other human-only endpoints; frontend sends state/subject-version/scope preconditions; canonical `decided_by_user_id` preserved in approval and audit rows |
| TASK-04 separate approval to prepare from permission to execute later purchase/transfer/contact/submission/payment | Met within recorded limits | Gate decisions never perform actions; submission recording consumes its gate once; no external payment/contact/transfer execution endpoint exists |
| TASK-05 deny-by-default unrecognised gate types; front-end labels match backend actions | Met | Unknown gate → 409 at API and `ValueError` in service; Gates UI labels and payload stay aligned |
| TASK-06 test forged, missing, machine actor, replayed approval, stale request, cross-project approval | Met | 11 backend + 2 frontend tests listed above, all green in the full run-set |

### Measured cost, on the tree as it now stands

Re-measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests` | clean |
| `scripts/check_architecture.py` | 237 modules, no violations |
| `scripts/check_ci_suites.py` | 55 modules owned once; 9 S1/S2 defects with regression tests, 11 open |
| `tests/test_architecture.py` | 13 collected, all passed |
| `tests/test_gate_adversarial.py` | 178 collected, all passed (50 s) |
| `tests/test_environment_config.py` + `tests/test_journals.py` + `tests/test_api.py` | 144 passed + 1 skipped |
| Frontend | `tsc -b` clean; vitest 13 files / 42 tests passed (warm 5.4 s; first run hit an unrelated timing flake in unchanged EnvironmentConfiguration tests, passed alone and on re-run); `npm run build` succeeded |
| `smoke` run-set (5 modules) | 100 collected, all passed, 12 s |
| `critical` run-set (28 modules) | 685 collected, all passed, 142 s wall (139 s pytest) |
| `full` run-set (55 modules) | 1399 collected = 1397 passed + 1 skipped + 1 xfailed, 299 s wall (293 s pytest), 0 failures/errors, exit 0 |

### What this does *not* claim, and what remains open

- **No login, session, password or identity-provider authentication was added.** The server
  enforces named human actors, canonicalization, machine-name refusal and an optional configured
  `operator_name` pin, but any client able to reach the API can still self-declare `X-Actor-Kind:
  USER` with a human-looking name unless `operator_name` is set. Cryptographic authentication is
  outside this card.
- **Single-workstation self-declared kind model is retained.** Machine-shaped names are forced to
  `AGENT`, but a human-labelled request from a script that is not machine-named and not the
  configured operator is still treated as a named human when `operator_name` is empty.
- **Sibling gate cascade is unchanged.** Existing same-project, same-gate PENDING rows are still
  cascade-decided per the pinned `test_gate_transactions` contract.
- **No external execution endpoints exist for payment, purchase, editor contact or transfer.**
  Submission recording is the only consumption point implemented here (SUBMIT_PAPER); plain cost
  declaration does not consult a MAKE_PAYMENT gate.
- **Frontend coverage relies on existing component tests.** The full frontend run hit one
  load-timing flake in untouched EnvironmentConfiguration tests; it passed alone and on re-run.

## LRAI-TST-002 — Deterministic domain and state-transition tests

Guardrail: *Do not let a model-generated evaluation substitute for deterministic tests of gates,
rights, costs, actor identity or stale-output rules.* Objective: prove the product's policy
tables and state machines directly — canonical stage moves, ROQE weights/anchors/thresholds and
non-compensatory gates, SARRE rights/waterfall/licence checks, human-only actor and cost rules,
and ARCS charter/iteration/stale-output rules — using explicit table-driven tests whose expected
outcomes are written by hand and never produced by an LLM.

### TASK-01..06 audit — existing deterministic coverage and gaps

| Area | Existing deterministic coverage | Gap filled by this card |
|---|---|---|
| TASK-01 canonical states, transitions, terminal states, reassessment | `domain/enums.py` status/transition tables used indirectly in API tests | Exhaustive closure and enforcement of `STATUS_TRANSITIONS` including human-only statuses and `VerificationDenied` on every disallowed/actor case; full 16×16 stage-move matrix with aliases, skips and boundaries |
| TASK-02 ROQE weights, rating anchors, missing evidence, hard gates, ECI, rubric versioning | Existing weighted-formula, non-compensation and caller-refused tests in `tests/test_growth_spine.py` | Pinned criterion weights sum 100, per-criterion 0–5 rating anchors and monotonicity, merit/ECI/critical-rating boundaries at exact thresholds, missing-evidence HOLD, gate precedence, version constants and invalid input matrix |
| TASK-03 SARRE permission matrix and action-specific rules | Existing rights-at-action, forbidden-bypass and package-manifest tests | Dimension-by-state matrix across all six rights dimensions and every state, CONDITIONAL satisfaction per dimension, enforce/check parity, all-UNKNOWN refusal, validated rights ordering, waterfall 10-step matrix, licence table, quotation and lawful-method checks |
| TASK-04 cost ceilings, one-use approvals, actor identity, stale version/scope | `tests/test_costs.py`, `tests/test_gate_adversarial.py`, `tests/test_decision_preconditions.py`, `tests/test_gate_concurrency.py`, `tests/test_gate_transactions.py` | Relied on existing cited modules (unchanged); new ARCS/queue tables additionally pin human-only approvals, single-use stale marks and fencing guards |
| TASK-05 ARCS outcomes, minor vs material, stale-output rules | Scattered API-level charter/iteration tests | Table of all 16 material fields vs notes, proposal/approval lifecycle, default stale types for material changes, explicit affected outputs, idempotent stale marks, clear rules, all 7 iteration outcomes and change-request decisions |
| TASK-06 boundary/state-combination tests | Individual edge assertions | Table-driven boundary tests for stages, rights, ROQE thresholds and ECI bounds, plus closed policy vocabularies and opportunity/queue lifecycle state machines |

### Changes made in this card

One test module changed, no product code changed: 13 tests appended to `tests/test_growth_spine.py`
(module grows from 34 to 47 tests) with imports of the pure policy modules. They cover:
`test_stage_move_matrix_covers_every_ordered_pair`,
`test_approval_gate_effect_table_is_complete_and_never_claims_execution`,
`test_verification_transition_matrix_is_closed_and_enforced`,
`test_sarre_permission_matrix_is_dimension_specific`,
`test_sarre_waterfall_licence_and_quotation_tables`,
`test_roqe_gate_precedence_merit_anchors_and_eci_boundaries`,
`test_roqe_assessment_validation_versioning_and_threshold_boundaries`,
`test_arcs_material_field_table_detects_only_promised_changes`,
`test_arcs_charter_proposal_and_stale_mark_lifecycle`,
`test_arcs_iteration_outcome_table_and_change_request_decisions`,
`test_opportunity_and_policy_vocabularies_stay_closed`,
`test_opportunity_service_state_and_commit_lifecycle`,
`test_queue_state_machine_allows_only_documented_transitions`.
Expected outcomes are literal tables or arithmetic formulas in the test file; the deterministic
`assess`, `check`/`enforce`, service and queue functions compute results, and nothing in the test
path calls a model.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 test canonical states, transitions, terminal states and reassessment entry/exit | Met | Stage 16×16 matrix, verification transition closure, queue terminal states; gate effect table |
| TASK-02 test ROQE weights, anchors, missing evidence, hard-gate non-compensation, ECI and rubric versioning | Met | Explicit boundary and validation tables in the two ROQE tests |
| TASK-03 test SARRE permission matrix and action-specific rules | Met | Dimension-specific matrix plus waterfall, licences, quotation and lawful-method tables |
| TASK-04 test cost ceilings, one-use approvals, actor identity, stale version and stale scope | Met | Existing tests in `test_costs.py` and the four gate test modules cited above are the deterministic evidence; this card's ARCS and queue tests re-verify human-only approval and lease/fencing guards |
| TASK-05 test ARCS outcomes, minor vs material changes and stale-output rules | Met | Material field table, charter/stale lifecycle, iteration and change-request tables |
| TASK-06 use property-based or table-driven tests for boundary and state-combination coverage | Met within recorded limits | Table-driven exhaustive matrices; no external property-based framework added |

### Measured cost, on the tree as it now stands

Measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests` | clean |
| `tests/test_growth_spine.py` | 47 collected, all passed (25.17 s) |
| `smoke` run-set (5 modules) | 100 collected, all passed (26.10 s) |
| `critical` run-set (28 modules) | 685 collected, all passed (272.74 s) |
| `full` run-set (55 modules) | 1412 collected = 1410 passed + 1 skipped + 1 xfailed, 527.94 s, 6 warnings, 0 failures/errors, exit 0 (`.run/tst002_full.txt`) |
| Frontend | unchanged this card: 13 files / 42 tests (per LRAI-SEC-006 run) |

### What this does *not* claim

- **Table-driven, not a property-based framework.** TASK-06 permits either; this card uses
  explicit tables and loops rather than adding Hypothesis or another dependency.
- **TASK-04 points at existing deterministic modules.** Cost ceilings, one-use approvals,
  cross-project scope and stale-version checks were already pinned in `tests/test_costs.py`,
  `tests/test_gate_adversarial.py`, `tests/test_decision_preconditions.py`,
  `tests/test_gate_concurrency.py` and `tests/test_gate_transactions.py`; those tests were not
  duplicated or weakened here.
- **The cost figures are this workstation's measurements.** Wall times varied between runs
  (smoke 26 s here vs 12 s in the LRAI-SEC-006 run); counts are what the tree collects.
- **No model output is asserted.** The tests intentionally exercise deterministic modules only;
  LLM-driven proposal or drafting behaviour remains covered by existing mocked tests and is not
  treated as a source of expected policy outcomes.

## LRAI-PRD-008 — Define honest product and manuscript readiness

Priority P0, work package WP-09, requirements REQ-044 and REQ-062, depends on LRAI-MAN-005 and
LRAI-UX-001. Guardrail: **"No aggregate green badge hides critical unresolved findings."**
Objective: every readiness statement is traceable to checks, policy versions and human decisions,
and no status implies guaranteed publication or acceptance.

### Audit before this card

| Task | Where it already lived |
|---|---|
| TASK-01 Separate machine checks from human approval | `services/readiness.py`: `assess` returns machine state capped at `MINOR_REVISIONS`; `approve` requires `USER` actor, approved `FINAL_MANUSCRIPT` gate and a fresh all-mandatory-pass assessment; `api/routes/intelligence.py` readiness endpoints |
| TASK-02 Explicit readiness states and finding severity | `STATES` (`NOT_READY`/`MAJOR_REVISIONS`/`MINOR_REVISIONS`/`SUBMISSION_READY`) and `CHECK_STATUSES` existed, but checks/blockers carried no explicit severity field |
| TASK-03 Show unresolved claims, blockers, limitations and unverified sources | `api/routes/manuscript.py` integrity and readiness endpoints already surfaced unresolved markers, unverified claims, library sources not verified and limits; the project readiness assessment itself did not snapshot unresolved claims / unverified sources / limitations |
| TASK-04 Dashboard metrics from backend records | `services/readiness.py` persisted advisory `publication_readiness` on the project; `Dashboard.tsx` read backend `/stats`, projects and approvals rather than computing its own numbers |
| TASK-05 Require evidence before feature/release marked complete | Charter statuses, baseline sections and release docs carry measured evidence; this card adds the readiness finding snapshots and explicit limitations to the API record |

### Changes made in this card

- `src/legalresearch/services/readiness.py`: added `SEVERITIES = ("CRITICAL", "BLOCKING",
  "ADVISORY")` and `LIMITATIONS`; every check and blocker now carries `severity`
  (`CRITICAL` for the four `CRITICAL_CHECKS`, `BLOCKING` for other mandatory checks, `ADVISORY` for
  optional ones); `_evaluate` returns `unresolved_claims` (claims whose `verification_status` is not
  `VERIFIED`/`PARTIALLY_VERIFIED`), `unverified_sources` (sources likewise) and `limitations`;
  `_normalised_checks` fills severity on older persisted rows so history and current assessments
  agree without a schema migration, and `assessment_row` exposes limitations too.
- `src/legalresearch/api/routes/intelligence.py`: readiness GET adds top-level `limitations` and
  `severities` beside `never_claimed` and `note`.
- `frontend/src/api/types.ts`, `frontend/src/tabs/ReadinessTab.tsx`: severity pill on checks and
  blockers, an unresolved-claims / unverified-sources block when present, and the explicit
  limitations via `Assurance`.
- `tests/test_intelligence.py`: one new test
  (`test_readiness_severity_findings_limitations_and_unverified_sources_are_explicit`) asserting the
  severity vocabulary on fresh checks, the CRITICAL/BLOCKING/ADVISORY split, that an added
  unverified claim forces `NOT_READY` with a CRITICAL `claims_have_evidence` blocker and appears in
  `unresolved_claims` while the verified seeded claim does not, that seeded `SRC-0001` appears in
  `unverified_sources`, and that persisted/history rows keep severity and limitations.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 machine checks versus human approval | Met | Existing separate `assess` and `approve` endpoints and tests unchanged; machine cap and human-only approval re-verified by the readiness tests |
| TASK-02 explicit states and finding severity | Met | Severity added to every check and blocker, documented in `SEVERITIES`, rendered in UI |
| TASK-03 unresolved claims, blockers, limitations, unverified sources | Met | Snapshot fields in assessment response and persisted rows; rendered in `ReadinessTab`; manuscript integrity endpoint unchanged |
| TASK-04 dashboard metrics from backend records | Met | Metrics remain backend-derived (`/stats`, project readiness rows); no client-side recomputation introduced |
| TASK-05 evidence before marking complete | Met within recorded limits | Evidence recorded in this section and release docs; no release gate is claimed closed by this card |

### Measured cost, on the tree as it now stands

Measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests` | clean |
| `pytest tests/test_intelligence.py -k readiness` | 3 passed, 10 deselected (8.35 s) |
| `full` run-set (55 modules) | 1413 collected = 1411 passed + 1 skipped + 1 xfailed, 523.91 s, 6 warnings, 0 failures/errors, exit 0 (`.run/prd008_full.txt`) |
| Frontend | `npx tsc -b` clean; `npx vitest run` 13 files / 42 tests passed; `npm run build` succeeded in 3.55 s |

### What this does *not* claim

- **No new mandatory readiness check.** Unverified sources and unresolved claims are shown and
  recorded, but the existing `claims_have_evidence` check and approval policy are not changed;
  adding a mandatory source-verification check would break existing all-pass fixtures and is a
  policy decision beyond this card.
- **No visual browser capture for the new pills.** The UI change is covered by `tsc`, the
  existing vitest suite and a production build; no fresh screenshot was taken in this card.
- **Old persisted rows are normalised on read.** Severity is derived for checks recorded before
  this card; snapshot fields (`unresolved_claims`, `unverified_sources`) are only present on
  assessments recorded after it.
- **No guarantee of publication or acceptance.** `LIMITATIONS` states the readiness reflects local
  database rows only, makes no network lookup, does not verify the law or predict acceptance, and
  caps the machine at `MINOR_REVISIONS`.

## LRAI-REL-001 — Five final product release acceptance gates

Priority P0, work package WP-09, requirements REQ-060, REQ-061 and REQ-062, depends on
LRAI-TST-001..014 and LRAI-OPS-001..007. Guardrail: **"Do not average critical security, product
or data-integrity failures into an overall readiness score."** Objective: the release passes all
five gates with objective evidence and named reviewers; a failed mandatory gate blocks release;
waivers are explicit, scoped, time-bounded and never conceal critical safety or data-integrity
defects.

### Audit before this card

No gate register, gate checker or signed gate decisions existed. `docs/release/README.md` carried
an editorial package verdict (`READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`) and 19 deliverable
reports, but nothing structured the five §24 gates, validated evidence paths, or blocked release on
an unsigned/failed gate.

### Changes made in this card

- `config/release_gates.json`: one record for release 1.3.0, exact build SHA
  `b364cad8d4da46bda0e63e134310198e087030a0`, schema head `16 of 16`, environment, recorded date,
  five mandatory gates (`GATE-PRODUCT`, `GATE-ENGINEERING`, `GATE-QA`, `GATE-SECURITY`,
  `GATE-RELEASE`) with owner role, criteria, decision, reviewer, decision date and an evidence
  bundle of existing documents/tests/scripts/screenshots, per-gate open limitations, and an empty
  waiver register. All five decisions are honestly recorded as `PENDING` with no reviewer because
  no named human reviewer has signed.
- `scripts/check_release_gates.py`: validates the record and evaluates it without averaging.
  Enforces the exact five-gate set, mandatory flags, non-empty owner/criteria, evidence paths
  existing inside the repository (no absolute paths or `..`), named reviewer plus decision date for
  `PASS`/`FAIL`/`WAIVED`, no reviewer on `PENDING`, and waiver rules (matching `WAIVED` gate,
  scope, rationale, approver, approval/expiry dates, unexpired as of the evaluation date, severity
  `LOW`/`MEDIUM`/`HIGH` only, and `affects_critical_safety_or_data_integrity: false`). Reports one
  of `ACCEPTED`, `ACCEPTED_WITH_WAIVERS`, `BLOCKED`, `INVALID` with exit codes 0/1/2 and no
  numeric score.
- `tests/test_truthful_claims.py`: three tests added (module 7 -> 10 tests) pinning the five-gate
  register and existing evidence, blocking of any failed/pending/unreviewed gate with no score
  field, and waiver scope/expiry/critical-defect rejection.
- `docs/release/20_RELEASE_ACCEPTANCE_GATES.md`: gate definitions, owner roles, evidence bundles,
  current PENDING/BLOCKED state, sign-off and waiver rules, open limitations and non-claims; linked
  from `docs/release/README.md` with an explicit note that the editorial verdict is not gate
  sign-off.
- Repinned current-tree test counts in release docs and `config/ci_suites.yaml`.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 define Product Acceptance owner and evidence bundle for P0/P1 release scope | Met | `GATE-PRODUCT`, Product Owner, six-item evidence bundle and limitations |
| TASK-02 define Engineering Acceptance review | Met | `GATE-ENGINEERING`, Engineering Lead, architecture/schema/API/check-script/test bundle |
| TASK-03 define QA Acceptance review | Met | `GATE-QA`, QA Lead, test/benchmark/E2E/CI/screenshot bundle |
| TASK-04 define Security Acceptance review | Met | `GATE-SECURITY`, Security Lead, threat model/rights/security test bundle |
| TASK-05 define Release Acceptance review | Met | `GATE-RELEASE`, Release Manager, guides/limitations/upgrade/CI/installer bundle |
| TASK-06 record signed decisions, open limitations, waivers and exact build/SHA | Partially met | Exact build/SHA, environment, schema head, open limitations and empty waiver register recorded; signed decisions cannot be recorded because no named human reviewer has signed, so every gate is `PENDING` and the checker returns `BLOCKED` |

### Measured cost, on the tree as it now stands

Measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check src tests scripts/check_release_gates.py` | clean |
| `scripts/check_release_gates.py` | exit 1, verdict `BLOCKED`, five `PENDING` gates, no record problems |
| `tests/test_truthful_claims.py` | 10 passed (5.13 s) |
| `smoke` run-set (5 modules) | 103 collected, all passed (25.69 s, `.run/rel001_smoke.txt`) |
| `full` run-set (55 modules) | 1416 collected = 1414 passed + 1 skipped + 1 xfailed, 338.90 s, 6 warnings, 0 failures/errors, exit 0 (`.run/rel001_full.txt`) |

### What this does *not* claim

- **No signed gate decision exists.** All five gates are `PENDING`; release acceptance under this
  register is `BLOCKED` until named gate owners sign.
- **No reviewer authentication.** The record stores a name and date; it does not verify identity
  cryptographically.
- **No waiver is active.** The waiver register is empty and no waiver rule has been exercised on
  the live record, only in tests.
- **The editorial package verdict is unchanged and separate.** `docs/release/README.md` still
  states its evidence-package verdict, now with an explicit note that it is not gate sign-off.

## LRAI-REL-002 — Permanent end-to-end release journeys

Priority P0, work package WP-09, requirements REQ-001, REQ-015, REQ-020, REQ-027, REQ-030 and
REQ-061, depends on LRAI-REL-001, LRAI-TST-006, LRAI-TST-007 and LRAI-TST-012. Guardrail:
**"Do not define success as completing every project; a correct STOP_NO_GO or HOLD can be a
pass."** Objective: all permanent release journeys pass on the release candidate using
reproducible fixtures and at least one real-source scenario; expected rejection/hold behaviour
is treated as a successful product outcome.

### Audit before this card

The deterministic route suites covered individual endpoints and invariants, but no permanent
test walked a complete journey from profile-led discovery through package approval, and no test
drove the whole pipeline end to end against one seeded project. A real bug sat behind that gap:
`api/routes/analysis.py::_review_row` serialized `r.llm_backend`, a column `ResearchReview`
does not have (the backend is stored in `model_used`), so every `POST /projects/{code}/peer-review/run`
returned HTTP 500 after a manuscript existed.

### Changes made in this card

- `tests/test_growth_spine.py`: added helpers (`_assess_and_commit`, `_approve_charter`,
  `_ingest_ris_source`, `_verified_claim`, `_real_text_pdf_bytes`, `_upload_real_text_pdf`,
  `_draft_manuscript`, `_package_contents`, `_flow_wait`) and six permanent journey tests:
  - `test_e2e_01_profile_led_topic_to_reviewed_package` (E2E-01): profile-seeded opportunity
    discovery, human qualification PASS and commit, charter approval, documented CC-BY SARRE
    rights and lawful fetch, real-text PDF upload/extraction and page-locator search, RIS
    commentary source plus human-verified claim, deterministic manuscript drafting, peer-review
    with the explicit "not peer review" warning, assembly without gate movement, integrity/notes,
    submission readiness, 16-artifact package, machine approval refused, human code-confirmed
    approval.
  - `test_e2e_02_intake_and_external_calls_reach_one_register_without_conflating_project`
    (E2E-02): user-initiated intake (`C_USER_INITIATED`) and external-call ingestion
    (`B_EXTERNAL_OPPORTUNITY`) land in one opportunity register with distinct ids/codes, external
    calls create no candidates, and zero projects exist until a human commits.
  - `test_e2e_03_preempted_candidate_fails_or_holds_and_creates_no_project` (E2E-03): documented
    prior-art disqualifier fails gate G8 despite maximum merit score, candidate status `FAILED`,
    commit refused, human `REJECT` records `REJECTED`, still zero projects.
  - `test_e2e_04_restricted_essential_source_blocks_and_lawful_alternatives_are_recorded`
    (E2E-04): partial rights leave processing UNKNOWN and all capabilities false, `extract_text`
    returns 403 `rights_refused`, restricted fetch moves the case to `RESTRICTED_ACCESS`, a
    forbidden `paywall_bypass` technique is recorded `SKIPPED_POLICY` without changing status,
    lawful steps 2–6 record `NOT_AVAILABLE`, human-mediated `USER_UPLOAD` yields
    `USER_SUPPLIED_DOCUMENT` with `fulltext_obtained` true while extraction remains refused.
  - `test_e2e_05_material_charter_change_propagates_staleness_and_preserves_prior_outputs`
    (E2E-05): material charter proposal requires human approval, marks nothing stale before
    approval, preserves manuscript body/version and the prior charter version, refuses machine
    approval, and on human approval marks named output stale; the stale record survives until a
    human clears it.
  - `test_e2e_06_interruption_restart_export_restore_retain_state_and_provenance` (E2E-06):
    restarted RUNNING flow is marked PAUSED with a restart reason, human start resumes the same
    run to `WAITING_HUMAN`, export/import creates a new `-IMP` project retaining source, claim,
    evidence pinpoint and VERIFIED status with a regenerated flow code, backup verifies, live
    claim mutation is reverted by restore, and provenance survives.
- `src/legalresearch/api/routes/analysis.py`: `_review_row` now reports `backend` from
  `r.model_used`, fixing the peer-review 500 surfaced by E2E-01.
- `tests/test_growth_spine.py` fixture pins `llm_backend="none"` explicitly. E2E-06 starts the
  in-process queue worker explicitly because the growth fixture environment leaves
  `run_worker_in_process` disabled.
- Repinned current-tree test counts in release docs: 1422 full / 1394 backend-only.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 maintain E2E-01 profile-led discovery to approved package | Met | Full journey passes offline with deterministic agent paths; machine approval refused, human confirmation required |
| TASK-02 maintain E2E-02 user intake and external calls reach common register without conflation | Met | One register, two intake engines, zero projects until human commit |
| TASK-03 maintain E2E-03 pre-empted candidate fails/holds on documented prior-art evidence | Met | Non-compensatory FAIL and human REJECT with no project created |
| TASK-04 maintain E2E-04 restricted essential source triggers SARRE blocker and lawful alternatives | Met | UNKNOWN blocks extraction, forbidden bypass recorded as policy refusal, lawful waterfall and user upload recorded |
| TASK-05 maintain E2E-05 material charter change, approval, staleness propagation, preserved prior outputs | Met | Prior body/version and charter snapshot preserved; stale marks human-cleared only |
| TASK-06 maintain E2E-06 interruption, restart, resume, export and restore retain state and provenance | Met | Recovery, resume to WAITING_HUMAN, export/import remap, backup verify and restore tested |

### Measured cost, on the tree as it now stands

Measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check tests/test_growth_spine.py src/legalresearch/api/routes/analysis.py` | clean |
| `tests/test_growth_spine.py -k e2e_` | 6 passed (6.83 s) |
| `full` run-set (55 modules) | 1422 collected = 1420 passed + 1 skipped + 1 xfailed, 346.83 s, 8 warnings, 0 failures/errors, exit 0 (`.run/rel002_full.txt`) |
| `smoke` run-set (5 modules) | 103 passed (`.run/rel002_smoke.txt`) |
| `scripts/check_ci_suites.py` | 55 modules owned once; smoke 5, critical 28, full 55 |

### What this does *not* claim

- **No live external-source run.** The real-source scenario uses real public-domain constitutional
  text as a locally generated PDF and exercises the real upload/extraction/search pipeline; no
  provider endpoint was called because the owner did not opt in, so the live-network limitation in
  `docs/release/15_REAL_SOURCE_E2E.md` remains and the release verdict stays
  `READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`.
- **No live model run.** Agent steps run on the deterministic `llm_backend="none"` path; the
  journeys prove orchestration, gates, provenance and refusal behaviour, not model output quality.
- **Not a UI journey.** These are API-level permanent journeys; the browser pass remains the 18
  captured screens in `docs/release/screenshots/`.
- **Expected rejection is not a defect.** E2E-03's zero projects and E2E-04's refused extraction
  are asserted passes, not incomplete flows.

## LRAI-TST-006 — Concurrency, crash-recovery and idempotency tests

Priority P0, work package WP-01, requirements REQ-056, REQ-057 and NFR-02. Guardrail: **"Do not
use timing-only tests without checking persisted state and side effects."** Objective: all
recovery scenarios converge to one consistent recorded outcome; stale workers cannot commit and
repeated handlers do not produce duplicate non-idempotent side effects.

### Audit before this card

The queue and orchestration suites already proved most of the recovery contract with persisted
assertions, not just wall-clock checks:

- `tests/test_run_queue.py`: two engines claim one row once; duplicate enqueue returns the same
  row; an expired lease is reclaimed once; a non-owner cannot heartbeat or complete; two OS
  processes claim one row once; a force-killed worker's lease is reclaimed once; a fencing token
  rejects the stale owner at every transition; a stale owner cannot complete after reclaim while
  completing before reclaim wins; lease keeper, retry classification and fail paths.
- `tests/test_queue_reclaim.py`: a child process claims a row and sleeps while the parent kills
  it, the expired lease is reclaimed by a new worker, and the row ends DONE at attempt 2 with two
  CLAIMED events and one DONE event.
- `tests/test_queue_execution.py`: double submit, resume, restart reclaim once, two threads never
  execute the same row, cancel, retry classification, a committed flow chunk stays stale on retry,
  a completed pipeline task is not repeated when the acknowledgement crashed, and the worker
  drains its current item before stopping.
- `tests/test_gate_transactions.py` and `tests/test_gate_concurrency.py`: repeated gate decisions
  change nothing, one governed step is enqueued once, one `gate_decided` event is written, and a
  failed successor handoff leaves the gate PENDING.
- `tests/test_workflow.py` and `tests/test_orchestration_concurrency.py`: mid-step interruption
  resumes from a checkpoint, a slow handler cannot execute twice under a thread race, and a plan
  cannot reset a live RUNNING task.

The audit found three gaps against the card: no multi-process contention measurement on one
disposable SQLite file with persisted fencing/event assertions (tasks 01 and 05), no retry test
covering a crash *after an external result* but before persistence where the handler uses a
stable effect key (task 02), and no queue restart test proving completed outputs and audit events
survive and are not silently duplicated when a resume request follows (task 06).

### Changes made in this card

`tests/test_queue_execution.py` gained three tests (module-level handler `tst006_external_effect`
and `CONTENTION_WORKER` child script):

- `test_multiple_worker_processes_execute_each_row_once_under_lock_contention`: enqueues 24 flow
  rows, starts 4 real Python subprocesses behind a start-file barrier against the same disposable
  SQLite database, and lets each call `flow_runner.drain_queue`. Asserts every row is DONE with
  outcome `run_gone`, attempt 1 and fencing token 1; every row has exactly one CLAIMED and one
  DONE event with no REQUEUED/RECLAIMED; each CLAIMED event names one of at most four distinct
  owner tokens. Wall time is recorded and bounded generously (120 s), never used as the sole
  assertion.
- `test_retry_after_crash_following_an_external_effect_reuses_the_key_once`: the handler records
  a simulated provider receipt under `ctx.effect_key("submission_package")` and then halts with
  PENDING before any completion is persisted; a second Orchestrator on the same run name
  completes the task with the same effect key, the same receipt and one `pipeline.step_done`
  audit event, while the simulated provider holds exactly one receipt.
- `test_completed_task_output_and_audit_events_survive_restart_without_duplication`: runs one
  `S01-scope` pipeline step, disposes the engine and reopens the same SQLite URL, then asserts
  the task's output and attempts, the queue's single DONE event, the single `pipeline.step_done`
  audit and the audit count are unchanged; a subsequent resume request executes as a new queue
  row without re-running the completed step or duplicating its events/audit.

No product code changed for this card.

### Task disposition

| Task | Disposition | Notes |
|---|---|---|
| TASK-01 multiple worker processes, lease ownership/fencing | Met | Four real processes on one disposable SQLite file plus existing two-process, stale-owner and fencing tests |
| TASK-02 kill at each transition | Met | Before claim (row stays QUEUED), after claim (`test_queue_reclaim`), after external result before persistence (new effect-key test), before persistence (checkpoint interruption), after persistence before acknowledgement (existing ack-crash test) |
| TASK-03 duplicate submission, retry, cancel, pause/resume, expired reclaim | Met | Existing queue execution, reclaim and run-queue suites; unchanged assertions |
| TASK-04 duplicate gate approvals and failure between commit and successor | Met | Existing gate transactions/concurrency suites; repeated decision is a no-op and failed handoff leaves the gate PENDING |
| TASK-05 measure SQLite lock contention under the supported envelope | Met | 24 rows / 4 worker processes finished in 3.34 s with processed split `[6, 5, 5, 8]` and 4 owners, alongside persisted-state assertions; measured on disposable SQLite on this workstation, no throughput SLA claimed |
| TASK-06 outputs and audit survive restart without silent duplication | Met | New restart test checks persisted task output/attempts, one DONE event, one step_done audit and no re-execution after resume |

### Measured cost, on the tree as it now stands

Measured 2026-12-20 after this card:

| Measurement | Result |
|---|---|
| `ruff check tests/test_queue_execution.py` | clean |
| targeted TST-006 tests (`-k "multiple_worker_processes or survive_restart or external_effect"`) | 3 passed (8.50 s); contention line `CONTENTION_MEASUREMENT rows=24 workers=4 elapsed_s=3.34 processed=[6, 5, 5, 8] owners=4` |
| `tests/test_queue_execution.py` | 13 passed (13.58 s) |
| `critical` run-set (28 modules) | 691 passed, 188.02 s, 6 warnings, exit 0 (`.run/tst006_critical.txt`) |
| `full` run-set (55 modules) | 1425 collected = 1423 passed + 1 skipped + 1 xfailed, 492.29 s, 8 warnings, 0 failures/errors, exit 0 (`.run/tst006_full.txt`) |
| `smoke` run-set (5 modules) | 103 passed, 24.57 s (`.run/tst006_smoke.txt`) |

### What this does *not* claim

- **Not a load or throughput benchmark.** The contention number is one small multi-process run
  on a disposable SQLite file on this workstation; SQLite remains single-writer and the
  small-team concurrency limit in `docs/release/17_KNOWN_LIMITATIONS.md` still applies.
- **Not a multi-host database test.** All worker processes share one local SQLite file; a
  PostgreSQL migration remains future work.
- **The timing bound alone is not the proof.** Every recovery scenario asserts persisted rows,
  event counts, fencing tokens, outputs and audit rows; the elapsed-time bound only rejects a
  hang.
- **No new live side effect was attempted.** The external effect in the retry test is an
  in-memory provider receipt keyed by the real effect key; no network or submission occurred.

## LRAI-TST-007 — Security, privacy and source-rights test programme

Priority P0, work package WP-01, dependencies LRAI-SEC-001..008, requirements REQ-017, REQ-020,
REQ-054, REQ-055. Acceptance objective: no critical/high security blocker remains at release;
rights checks fail closed across all relevant lifecycle operations; adversarial tests demonstrate
that untrusted content cannot gain authority. Guardrail: **do not treat a passing static scanner
as proof of source-rights enforcement or prompt-injection resistance.**

### Audit before this card

- **TASK-01 (SSRF/DNS rebinding/redirects, upload traversal, archive bombs, parser limits):**
  already covered by `tests/test_ssrf_guard.py` (34 tests: private/loopback/metadata ranges, DNS
  answers, IPv6/IPv4-mapped/encoded address forms, per-call DNS pinning, redirect hop revalidation
  and chain cap, body-size bounds, local-runtime exception) and `tests/test_extraction.py`
  (extension/magic-byte mismatch, traversal filename neutralisation, oversize upload, zip-bomb
  DOCX flag, encrypted/corrupt PDF and scanned-PDF handling), plus the egress guard and
  architecture transport check. No live network was used.
- **TASK-02 (prompt injection in PDF, webpage, email-like text, judgment and external-tool
  result):** PDF and judgment payloads were covered with real ingested documents and audit
  attribution; webpage HTML, email-like text and JSON external-tool results were not yet channel
  cases, and the scanner could miss instructions behind JSON escape sequences such as `\n`.
- **TASK-03 (cross-project access, unauthorised actor, stale consent, secret leakage, diagnostic
  redaction):** covered by `tests/test_project_scope.py` (8 tests), `tests/test_agent_privilege.py`
  (19 tests), `tests/test_confidentiality.py` (19 tests: destination-scoped and expiring consent,
  destination-change invalidation, settings non-echo, log redaction, diagnostic/backup/export
  secret exclusion), the gate authority/transaction suites and `tests/test_ops.py`.
- **TASK-04 and TASK-05 (six SARRE dimensions independently; restriction changes after indexing
  and after manuscript drafting):** the lifecycle policy module existed, but the product call
  sites were incomplete: document export did not assert `export_document`, manuscript text export
  had no restricted-token check, `LLMGateway.complete` did not refuse linked documents with
  `process NOT_ALLOWED`, and approving a package did not refresh rights state after a later
  restriction. There was no lifecycle test covering all six dimensions or post-approval
  invalidation.
- **TASK-06 (dependency, static security and vulnerability scans):** no recorded run of pip-audit
  or full Bandit in this pass; Bandit reported 79 results (5 HIGH, 17 MEDIUM, 57 LOW), and the
  tree parsed XML with stdlib ElementTree in CFP feeds and arXiv.

### Changes made in this card

- **Lifecycle enforcement wired at call sites (fail closed):**
  `services/documents.py` refuses extraction/reextraction when `extract_text` is not ALLOWED
  (`BLOCKED_RIGHTS`, no chunks), enforces retrieval in `get_chunks`/`get_text` (with an explicit
  internal `enforce_rights=False` for already-authorised export), filters TDM-denied documents
  from search and asserts `export_document` in `export_document_text`.
  `manuscript/export.py::manuscript_document` scans assembled text with
  `rights_lifecycle.assert_text_action(..., "export_document")`. `llm/gateway.py::complete`
  refuses with `BLOCKED` and a reason naming the case when a linked document denies
  `llm_processing` (checked before cache). `ops/backup.py` refuses backup creation when any case
  has `retain != ALLOWED`, and `ops/export_project.py` asserts export and, with uploads,
  retention.
- **Invalidation after later restrictions:** `source_access/lifecycle.py::invalidate_for_case`
  stamps document metadata (`rights_state`, `rights_invalidated_at`, `index_invalidated_at`,
  `extraction_rights_blocked`). New `manuscript/rights_refresh.py` re-evaluates project packages
  from restricted-source tokens, strips refused artifacts from contents, marks manifest entries
  `REFUSED_RIGHTS`, sets readiness `NOT_READY`, transitions approved packages to
  `INVALIDATED_RIGHTS` and incomplete ones to `ASSEMBLY_INCOMPLETE`, and preserves prior
  `REFUSED_RIGHTS` entries. Package approval calls refresh before allowing approval and refuses
  `INVALIDATED_RIGHTS`; source-access routes refresh after case/rights/attempt mutations. This
  placement keeps the architecture rule intact (`manuscript -> source_access` allowed,
  `source_access -> manuscript` forbidden; `scripts/check_architecture.py` clean).
- **New critical regression module `tests/test_rights_lifecycle.py` (3 tests):**
  `test_all_six_sarre_dimensions_are_enforced_independently_across_lifecycle` restricts each of
  read/retrieve/process/tdm/retain/export in turn and verifies the mapped operation refuses while
  unrelated operations still work, then restores ALL ALLOWED;
  `test_unknown_rights_fail_closed_before_extraction_and_in_llm` checks extraction status
  `BLOCKED_RIGHTS`, no chunks, `rights_blocked` dimension process, LLM BLOCKED, then restricted
  case status permitting metadata only; `test_restriction_change_after_indexing_and_manuscript_drafting_invalidates`
  indexes a document and assembles/human-approves a package, then changes tdm/export rights and
  asserts document meta invalidated, search count 0, markdown export 403 `rights_refused`
  (dimension export), package `INVALIDATED_RIGHTS` with refused artifacts removed from contents,
  re-approval refused, and fresh assembly `ASSEMBLY_INCOMPLETE` with `REFUSED_RIGHTS`.
- **Prompt-injection channels and scanner:** `tests/test_prompt_isolation.py` gained webpage,
  email-like and JSON external-tool result shapes, asserting containment markers, preserved
  payload, defanged marker imitation, findings `OVERRIDE_INSTRUCTION`, `TOOL_USE_REQUEST`,
  `FABRICATED_APPROVAL`, `SECRET_EXFILTRATION`, and that no reproduction gains approval. The
  scanner now also scans a decoded escape variant (`\uXXXX`, `\n`, `\r`, `\t`) and maps excerpt
  positions safely, so escaped external payloads still produce findings.
- **Scan remediation:** switched `cfp/feeds.py` and `providers/arxiv.py` to
  `defusedxml.ElementTree.fromstring`, declared `defusedxml>=0.7` in `requirements.txt` and
  `pyproject.toml`; arXiv keeps a justified `# nosec B405` on the stdlib `Element`/`ParseError`
  type import only. Used `hashlib.sha1(..., usedforsecurity=False)` for stable non-security IDs;
  added justified `# nosec` on classification sets containing `"0.0.0.0"`, provider requests
  whose timeout is on a continuation line, and internal SQL fragments/DDL with bound parameters.
  `tests/test_providers_scholarly.py` arXiv parsing and malformed-XML fallback were fixed without
  weakening assertions.
- **Suite ownership:** added `test_rights_lifecycle.py` to `critical` in `config/ci_suites.yaml`
  (29 modules in critical, 56 total); updated stale measured counts in the comments and release
  docs to this card's measurements.

### Task disposition

| Task | Disposition | Evidence |
|---|---|---|
| TASK-01 SSRF/DNS rebinding/redirects, upload traversal, archive bombs, parser limits | Met (existing suites verified, XML hardened) | `test_ssrf_guard.py` 34 tests, `test_extraction.py` traversal/type/size/zip-bomb/corrupt cases; defusedxml for arXiv and CFP feeds; no live network |
| TASK-02 injection in PDF, webpage, email-like text, judgment, external-tool result | Met | `tests/test_prompt_isolation.py`: 35 tests including new webpage/email/JSON tool-result parametrized cases; decoded-escape scanning; audit attribution and defanged markers |
| TASK-03 cross-project access, unauthorised actor, stale consent, secret leakage, diagnostic redaction | Met (existing suites verified) | `test_project_scope.py` (8), `test_agent_privilege.py` (19), `test_confidentiality.py` (19), gate authority suites, `test_ops.py`; no new gaps found |
| TASK-04 all six SARRE dimensions independently across lifecycle operations | Met | `test_all_six_sarre_dimensions_are_enforced_independently_across_lifecycle`, `test_unknown_rights_fail_closed_before_extraction_and_in_llm`; call-site wiring listed above |
| TASK-05 restriction changes after indexing and manuscript drafting, invalidation | Met | `test_restriction_change_after_indexing_and_manuscript_drafting_invalidates`; `invalidate_for_case` and `rights_refresh` |
| TASK-06 dependency, static security and vulnerability scans with severity/remediation tracking | Met with documented residual lows | Scan table below; HIGH/MEDIUM remediated; LOW false-positive/accepted-low triage recorded in `docs/release/13_SECURITY_THREAT_MODEL.md` §7 and `19_CONTINUOUS_INTEGRATION.md` §6 |

### Scan results and remediation (2026-12-20)

| Tool | Result before | Result after / disposition |
|---|---|---|
| `ruff check src tests` | clean | clean (`All checks passed!`) |
| `ruff check --select S src` | — | 65 advisory: S110 33, S608 11 (internal SQL fragments, bound parameters), S101 7, S105 6 (label/variable "token" strings), S112 3, S603 2 (fixed internal subprocess), S104 2 (classification sets containing `0.0.0.0`), S311 1 (jitter) — triaged, no critical/high blocker |
| Bandit (`-r src`) | 79: 5 HIGH, 17 MEDIUM, 57 LOW | 55 LOW, 0 HIGH/MEDIUM: B110 33, B101 7, B105 6, B112 3, B404 2, B603 2, B406 1 (`xml.sax.saxutils.escape`, escaping not parsing), B311 1 — triaged |
| `pip-audit -r requirements.txt` (2.10.1) | never run | exit 0, "No known vulnerabilities found" (`.run/tst007_pip_audit_final.txt`) |
| `npm audit --omit=dev --json` | — | 0 production vulnerabilities (`.run/tst007_npm_audit.json`) |

### Measured cost, on the tree as it now stands

| Measurement | Result |
|---|---|
| `tests/test_rights_lifecycle.py` | 3 passed (`.run/rights_lifecycle.txt`) |
| `tests/test_prompt_isolation.py` | 35 passed (`.run/prompt_iso.txt`) |
| `scripts/check_architecture.py`, `scripts/check_prompt_isolation.py`, `scripts/check_ci_suites.py` | all exit 0 (`.run/tst007_arch_final.txt`, `.run/tst007_prompt_check_final.txt`, `.run/tst007_ci_check_final.txt`) |
| `critical` run-set (29 modules) | 697 passed, 278.32 s, exit 0 (`.run/tst007_critical_final.txt`) |
| `full` run-set (56 modules) | 1431 collected = 1429 passed + 1 skipped + 1 xfailed, 550.15 s, 0 failures/errors, exit 0 (`.run/tst007_full_final.txt`) |
| `smoke` run-set (5 modules) | 103 passed, 23.32 s (`.run/tst007_smoke_final.txt`) |

### Guardrail and reviewer decision

**Guardrail honoured:** the scanner results above are recorded as static/dependency checks only;
they are not presented as proof of rights enforcement or injection resistance. Those claims rest
on the fail-closed call-site assertions, refusal responses and adversarial tests (`critical` suite,
including `tests/test_rights_lifecycle.py` and `tests/test_prompt_isolation.py`). Source inspection
confirmed the call-site wiring rather than trusting the test summary alone.

**Reviewer decision (self-assessed against the card, no human approval implied):**
`working-with-limitations` — the automated acceptance evidence is present, no critical/high
scanner finding remains, and fail-closed rights plus injection-containment tests pass. Release
gate decisions in `config/release_gates.json` remain untouched and human-owned.

### What this does *not* claim

- **No independent penetration test or hosted-runner scan.** Scans ran on this workstation with
  local tool versions; the CI `dependency-advisories` job remains advisory because the workflow has
  not executed on a hosted runner.
  *Superseded in part on 2026-12-27, and this bullet is left as written because it records the
  evidence available at audit time:* the workflow has since run on `ubuntu-latest`, and the advisory
  job's first hosted execution found a live `pillow 13.0.0` advisory (`CVE-2026-137940`, no fix
  version listed) that no local scan on 2026-12-20 could have known about. The job **remains
  advisory** — that is the decision being recorded here, and it still holds. What changed is only the
  parenthetical reason. See `docs/release/19_CONTINUOUS_INTEGRATION.md` §6.1. Independent penetration
  testing remains absent.
- **Prompt containment is a defence in depth, not mathematical immunity.** The architecture is what
  prevents authority gain (human-only gates/verification, no tools on the gateway, scoped agent
  writes); a sufficiently novel instruction shape can still pass the named detection patterns.
- **Residual LOW scanner findings remain.** They are triaged as false-positive or accepted-low;
  they were not all silenced with `nosec`, and a passing scanner is not a security proof.
- **No live network, spend, submission, email, payment or gate approval was performed.** Live
  SQLite data and `.env` were untouched; tests used disposable temp databases.

## LRAI-PRD-006 / LRAI-OPP-007 / LRAI-ENG-006 / LRAI-CFG-004 — instruction digests and task-type budgets (2026-12-22)

Four cards were audited the same morning and each named the same missing fact from a different
direction: a model-derived sentence, a candidate, a discovery run or a settings screen could say
*which backend and which model*, but nothing could say *which instructions were installed when this
was written*. The audit found no `prompt_version` anywhere in `src`, no version on a query template,
and one hardcoded `num_ctx = 8192` in `llm/gateway.py` standing in for a context budget per task.

### What was added

- **`src/legalresearch/services/versions.py` (new)** — five version families, each a content digest
  (`sha256:<16 hex>`) of the file that is installed, recorded with what it was derived from:
  `prompt_library`, `query_templates` (`services/discovery.py` + `planning/topics.py`, which is where
  the framing templates and candidate-ranking rules live), `screening_rules`
  (`opportunities/service.py`), `model_profiles` (`llm/models.py`) and `policy_versions` (the ROQE
  rubric/thresholds/engine ids, `domain/gates.py`, and the provider registry's ids and cost classes).
  Digests rather than release tags so nothing has to be remembered and bumped: a comment-only edit
  moves a digest, which is stricter than behaviour needs and errs toward evidence. `UNTRACKED =
  "untracked"` is the value a record written before stamping existed reads, and the module says why
  that is not the same as "unknown".
- **Per-prompt digests without a package edge** — `_prompt_calls` parses `llm/prompts/library.py`
  with `ast` and digests each `Prompt(...)` constructor by its `name=`, so `services` never imports
  `llm`. The reverse edge already exists, and `scripts/check_architecture.py` refuses a mutual
  dependency. A call the parser cannot recognise yields `untracked` rather than a guess.
- **`src/legalresearch/llm/models.py` (new)** — 11 declared task profiles (`general`,
  `classification`, `topic_generation`, `literature`, `legal_analysis`, `evidence`, `synthesis`,
  `manuscript_draft`, `manuscript_revision`, `review`, `journal_match`), each with a context window,
  an output ceiling, whether structured output is expected, the inputs it carries and a note; a
  12-agent map; `profile_for(agent=, task=)`, `clamp_output`, `request_window`, `catalog()`.
  `gateway.py` now sizes a call from the profile instead of the constant, records `model_profile` on
  the result (including on refusals, where the budget is what the caller would have got), and the
  status payload carries the catalogue plus `profile_note` saying the numbers are budgets this
  program sends, not a measured capability of the configured model.
- **Where the digests land** — `orchestration/engine.py::record_llm` adds a `provenance` block
  (app, purpose, this prompt's digest, prompt library, query templates, screening rules, model
  profiles, rubric, thresholds, gate policy, providers) to every model-derived step payload;
  `opportunities/service.py` stamps `versions.compact()` into the discovery run's stored results;
  `services/ingest.py` writes `versions.notes_line(...)` into the search-query log's `notes`;
  `ops/export_project.py` puts `versions.snapshot()` in the manifest reproducibility block and
  renders a "What produced the text" table in the bundle README; `ops/diagnostics.py` carries the
  same snapshot in the support report. `notes_line` exists because `search_query_logs` has no JSON
  column and the schema head is pinned at 16 by `tests/test_migrations.py`.

### Task disposition

| Task | Disposition | Evidence |
|---|---|---|
| PRD-006-01 profile/provider/model/prompt/rubric/charter/policy versions persisted | Met | `ResearchProfileVersion`, `ResearchCharterVersion`, `ProviderCapabilitySnapshot`, ROQE ids on `QualificationAssessment`, and now `provenance` in every `record_llm` payload |
| PRD-006-02 exact query, filters, dates, coverage, errors, counts | Met (pre-existing) | `SearchRun` columns; `test_novelty_coverage.py` |
| PRD-006-03 original source versions and hashes where permitted | Met (pre-existing) | `Document.sha256` with original bytes preserved; `AuthoritativeTextVersion.text_hash`; `models_cfp` content hash and watch `last_hash` |
| PRD-006-04 assessments reproducible from immutable snapshots | Met with limit | inputs hash plus version ids are stored; the digests identify the shipped instructions, not the provider responses that fed the run, so a bundle records what ran rather than replaying it |
| PRD-006-05 reproducibility metadata in project export | Met | manifest `reproducibility.instructions` snapshot and the README table; `provider_keys_included` stays false |
| OPP-007-01/-02 provider, query, filters, counts, timestamps, identifiers | Met (pre-existing) | `SearchRun`, `DiscoveryRun`, `providers/http.py` audit rows |
| OPP-007-03 unavailable/rate-limited/unsupported as coverage gaps | Met (pre-existing) | capability snapshot plus attempt rows; `test_discovery_concurrency`, `test_novelty_coverage` |
| OPP-007-04 version query templates and clustering rules | Met with limit | `query_template_version()` digests the two files that assemble queries and rank candidates; the id is per-file, so an unrelated edit in either file moves it |
| OPP-007-05 one search-coverage statement per opportunity dossier | NOT MET | coverage is readable per run and per source; no single consolidated artefact is attached to a dossier |
| ENG-006-05 persist provenance with agent output | Met with limit | `record_llm` provenance block; the per-role output contract is still a required/missing-field completeness check in `agents/base.py`, not a typed schema validation |
| CFG-004-02 model profiles by task type with window, structured-output capability, resource notes | Met with limit | `llm/models.py` catalogue exposed in the settings payload; declared budgets, never probed against a live model |
| CFG-004-03 report availability without silent substitution | Met (pre-existing) | `gateway.py` status and `_unavailable_reason`; `test_local_ai.py` (55) |

### Measured cost, on the tree as it now stands

| Measurement | Result |
|---|---|
| `tests/test_reproducibility.py` | 23 passed, exit 0 |
| `tests/test_reproducibility.py` + `tests/test_opportunity_dedup.py` + `tests/test_growth_spine.py` | 104 results, 0 failures, exit 0 (`.run/prd006_opp006_verify.txt`) |
| `tests/test_ci_suites.py`, `test_architecture.py`, `test_truthful_claims.py`, `test_offline_guard.py` | 64 results, exit 0 (`.run/opp006_fastgate.txt`) |
| `scripts/check_architecture.py` | clean — no `services -> llm` edge introduced |

### Statuses recorded

LRAI-PRD-006 `partially-implemented` → `working-with-limitations`; LRAI-CFG-004
`partially-implemented` → `working-with-limitations`; LRAI-OPP-007 `partially-implemented` →
`working-with-limitations`; LRAI-ENG-006 stays `working-with-limitations` with one of its two stated
limits (no prompt or model revision persisted) now closed and the typed-schema limit still open.

### What this does *not* claim

- **A digest is not a regeneration.** Two records sharing a prompt digest provably ran the same
  instructions; neither can be replayed from the bundle, because the inputs were the operator's
  profile, the project rows and provider responses at that moment, and no model output is stored
  with its full prompt.
- **Task profiles are declarations.** Nothing here measures that the configured Ollama model holds
  32 768 tokens. `model_profiles.declared_not_probed` is carried with the id so a reviewer sees the
  caveat next to the number, and `readable_lines` prints it.
- **Two helpers have no production caller yet.** `versions.call_stamp` and `versions.readable_lines`
  are exercised by `tests/test_reproducibility.py` and are used in this audit's documentation, but no
  route or UI panel renders them: the step payload exposes raw `provenance` JSON and the export
  README builds its own table. Recording that is part of the point — a claim of "surfaced to the
  reviewer" would be false today.
- **Clustering-rule versioning is per-file.** The id covers `planning/topics.py` whole; it cannot
  distinguish a changed framing template from a changed comment.

## LRAI-OPP-006 — reversible folding, near-duplicate review and ageing (2026-12-22)

The audit of this card found the identity half already built (`normalise_doi`, `normalise_url`,
`dedup_keys`, `find_duplicate` folding only on an exact identifier) and three claims missing: no
reversible merge record, no near-duplicate review queue, and ageing that only looked at deadlines.
`Opportunity.raw` and the append-only `OpportunityPipelineEvent` carry the new facts, so the schema
head stays at 16 and `OPPORTUNITY_STATES` stays the tuple `tests/test_growth_spine.py` pins.

### What was added, in `src/legalresearch/opportunities/service.py`

- **`similarity_signals(a, b)`** — the multi-signal half, split so a title can never decide alone:
  `structural` (a shared identifier, the same organiser, the same URL host, deadlines within
  `_NEAR_DEADLINE_DAYS`) and `supporting` (title Dice ≥ 0.60, the same opportunity type), plus a
  weighted `score` and a stable `pair_key` made from the two codes. A pair qualifies only when it is
  identical, or when the title clears the floor *and* one structural signal exists, or when two
  structural signals exist regardless of the titles.
- **`near_duplicate_pairs` / `near_duplicate_queue` / `refresh_near_duplicate_queue` /
  `resolve_near_duplicate`** — the review queue. Scanning is capped (`_NEAR_SCAN_CAP`) and reports
  `rows_scanned`, `rows_in_register` and `truncated` rather than pretending completeness. A flag is
  one `NEAR_DUPLICATE` event per pair, closed by a later `NEAR_DUPLICATE_RESOLVED`; because
  the queue is derived from the event log it survives a restart and a re-run never re-opens a pair a
  person already judged. Resolving needs a named human and a known outcome.
- **`merge_opportunities` / `unmerge_opportunities`** — a merge is a record, not a delete. The
  dropped row keeps its sources and gains `raw["merged_into"]`; the keeper stores a full `_snapshot`
  of the dropped row (every column plus its dedup keys and sources) under `raw["merges"]`. Only
  identifiers the keeper does not already hold move, and `unmerge_opportunities` restores exactly the
  keys that moved and clears the marker only for the merge id it is given, so undoing an old merge
  cannot un-do a newer one. Both emit `MERGED`/`UNMERGED` events on each row and refuse a machine
  actor; merging two rows that do not qualify requires a written reason.
- **`supersede_opportunity`** — human-only, directional, refuses a chain start (`a row that is
  already superseded cannot supersede another`), records `superseded_by` and `supersedes` and leaves
  the old row's pipeline state alone, because being replaced is not the same as being rejected.
- **`lifecycle(opp)`** — expiry and ageing derived at read time from the deadline and `created_at`
  (naive datetimes from SQLite are normalised to UTC before comparison, which is what the earlier
  crash-shaped defect looked like from the inside): `expired`, `days_to_deadline`, `age_days`,
  `merge_count`, `actionable` and `why_not_actionable`. `opportunity_view` now carries `lifecycle`,
  `merges` and `unmerged`, so both existing GET routes report the new facts and the HTTP operation
  count is unchanged.
- **A latent serialisation defect fixed on the way.** `register_opportunity` wrote the parsed
  `deadline` `date` straight into the `raw`/`meta` JSON columns, so any intake carrying a real
  deadline raised `Object of type date is not JSON serializable` at flush. `_jsonable()` now converts
  dates on the way into both columns. It surfaced as 16 failures in the new module and was fixed in
  the service, not by making the tests pass strings.

### Measured cost, on the tree as it now stands

| Measurement | Result |
|---|---|
| `tests/test_opportunity_dedup.py` (new) | 28 passed |
| dedup + reproducibility + growth spine together | 104 results, 0 failures, exit 0 |
| Fast gate (`test_ci_suites`, `test_architecture`, `test_truthful_claims`, `test_offline_guard`) | 64 results, exit 0 |
| `critical` run-set | 31 modules, 748 results collected, 222.8 s wall, exit 0 |
| `full` run-set | 58 modules, 1 482 results collected, 481.2 s wall, exit 0 |
| `smoke` run-set | 5 modules, 103 passed, 23 s |

`test_opportunity_dedup.py` was added to the `critical` run-set, which took it to 31 modules and hit
the ceiling `tests/test_ci_suites.py::test_the_fast_suites_stay_fast` asserts. The ceiling was raised
to 31 in that test with the reason written next to it, as the test's own docstring directs, and the
measured ratio re-recorded: critical is 46 % of full, not "about half" by accident of nobody
measuring. No module was moved out of the release-blocking gate to make room.

### Status recorded

LRAI-OPP-006 `partially-implemented` → `working-with-limitations`.

### What this does *not* claim

- **The detector is not a matcher.** It compares the columns the register holds; two CFPs for the
  same event with different organiser spellings and no shared identifier will sit in the queue
  unflagged, which is why the queue's payload states its own rule.
- **Similarity is not identity.** No automated actor can fold a row: `merge_opportunities` refuses a
  machine `actor_kind`, and the score never merges anything by itself.
- **Merging is reversible for what a merge moves.** Sources, identifiers and the dropped row's own
  columns come back. Rows created *after* the merge that point at the dropped row are not rewritten
  by the undo, and the unmerge record itself stays in history.
- **Ageing is derived, not scheduled.** Nothing expires a row in the background; `lifecycle` is
  computed when the register is read, so an expired call still reads as expired after a restart, and
  nothing was deleted to make it so.

## LRAI-OPP-001 — the profile split the charter names (2026-12-22)

`TASK-LRAI-OPP-001-02`, `-03` and `-04` were the open part of this card. The audit found the profile
carried one flat `jurisdictions` list, no languages field, one undifferentiated notion of
"interests", and no resource facts at all. What is recorded now, and where each fact actually
lands:

| field | stored as | read by |
|---|---|---|
| `primary_jurisdictions`, `comparator_jurisdictions` | two bounded lists (≤20 × 80 chars); the write path recomputes `jurisdictions` as their deduplicated union | `scope_and_exclusions` and `jurisdictions_and_comparators`, with basis entries `profile:primary_jurisdictions` / `profile:comparator_jurisdictions` |
| `languages` | ≤12 × 60 | `methodology`, quoted against the default screen's non-English exclusion |
| `skills` | ≤20 × 80 | `methodology` |
| `objectives` | the five §5.1 kinds, each `{priority 0–10, note ≤200}`; unranked with no note is absent, not zero | `objectives`, one basis entry per stated kind (`profile:objective:policy_impact`) |
| `hardware_constraints`, `database_access`, `model_constraints` | bounded lists | `timeline_and_stages` feasibility lines, basis `profile:hardware_constraints` and friends |

Three decisions are worth keeping visible rather than tidied into the code:

- **Absence is not zero.** `_clean_objectives` drops a kind whose priority is 0 and whose note is
  empty, so the profile can tell "never asked" from "not important to me". A bare number is a valid
  submission for a kind, over HTTP and through the service alike.
- **The API refuses an objective it does not know.** `ProfileObjectivesBody` names the five kinds
  with `extra="forbid"`, so `{"fame": 3}` returns a 422 naming `fame` instead of being filtered away
  downstream and silently vanishing between the form and the stored row.
- **Revert derives its field list from the write path.** `revert()` builds its payload from
  `LIST_FIELDS` rather than a second hand-written tuple — the shape that would have made every new
  field unrevertible on the day it was added. `profile_versions._diff` was already generic over the
  before/after dicts, so the version chain carries the new keys without a parallel edit.

`completeness()` returns `{filled, missing, note}` across seven `COMPLETENESS_GROUPS`, and the web
client renders it as a "still unstated" line. It gates nothing: an undecided comparator jurisdiction
widens what discovery may assume rather than blocking a run.

### Task disposition

| task | disposition |
|---|---|
| OPP-001-01 hierarchical domains, interdisciplinary interests | Met already (weighted `research_areas` with `sub_interests`, plus `disciplines`) |
| OPP-001-02 primary/comparator jurisdictions, languages, methods, publication preferences | Met |
| OPP-001-03 the five-way objective split | Met |
| OPP-001-04 time, skills, budget, hardware, database access, model constraints | Met |
| OPP-001-05 explicit exclusions, weights, immutable versions | Met already |
| OPP-001-06 each run bound to the profile version it read | Met already (`profile_version_id` on run, opportunity, candidate) |

### Measured cost

- `tests/test_api_areas.py` — 10 profile tests pass, 4 of them new: the split round trip including
  the recomputed union and the `changed_fields` history entry, refusal of an unknown objective kind
  and an out-of-range priority, the gap list before and after filling every group, and a revert that
  brings the split and the objectives back.
- `tests/test_planning_api.py` — the dossier quotes the split with its basis entries; a
  flat-list-only profile still reads; and the honest negative: an unset profile contributes no
  `profile:*` basis entry and no "Researcher's stated" sentence anywhere in the fifteen fields.
- `ruff check src/legalresearch` plus both test modules: clean. `scripts/check_architecture.py`: no
  violations over 241 modules.
- Frontend: `tsc -b` exit 0; `vitest run` 13 files / 44 tests green, 2 of them added here. The
  queries anchor with regexes because `TextField` renders its hint *inside* the `<label>`, so the
  accessible name is the label plus the hint text — worth knowing before adding another field.
- Critical CI run-set (31 modules): **748 passed, 0 failures, exit 0**, including the seven tests
  added here. The log recorded no skips and no errors, only the two pre-existing SQLAlchemy
  cyclic-table warnings from `ops/export_project.py`.

### What this does *not* claim

- **Nothing scores on the new fields.** They reach a *plan* as attributed statements.
  `planning/topics.py` carries them in `collect_signals`, but `_profile_fit` still reads only the
  weighted research areas and the avoid list, so a stated income objective cannot move a ranking —
  by design, because the charter asks the profile to state, not to decide.
- The objective taxonomy is closed. A sixth purpose is refused, not stored.
- `languages`, `skills` and the constraint lists are transcriptions of what the researcher typed.
  The platform does not confirm a database subscription exists, that a language is readable, or that
  the stated laptop is the one in front of them.
- The Streamlit surface has no profile editor at all; these fields are writable from the React
  client and over `PUT /api/v1/profile`.
- Writing the split does not rewrite the flat list backwards: a later edit of `jurisdictions` alone
  wins, and the split simply goes stale. The view shows both, so the staleness is visible.

## P2 audit sweep — the last 74 unrecorded cards (2026-12-22)

The charter asks for a disposition on every card, not only on the ones that were convenient. Seventy-four
cards still read `unknown` after the P0/P1 passes, so this sweep recorded all of them.

**Method.** The unaudited cards were dumped with their objectives and task sentences to
`.run/unknown_cards.txt` (631 lines, grouped by domain). Nine read-only evidence agents each took a domain
and answered the same question set: which clause of the card does this file implement, which task has no
writer, does any test assert it, and is there a path that reaches the shipped surface. Roughly twenty of
the strongest claims were then re-checked by hand before anything was written down, because an agent
summary describes what the agent believed and not necessarily what the repository does. Statuses were
applied through `docs/charter/status.py set` with file-level evidence, so a later reader can open the
cited line and disagree with the verdict.

**Result.** 164 of 164 cards now carry a status and evidence. No card was left `unknown` and no status was
raised to `verified-working` on the strength of code inspection alone — the one card at that status is the
one with a executed end-to-end measurement attached to it.

| status | cards |
| --- | --- |
| verified-working | 1 |
| working-with-limitations | 88 |
| partially-implemented | 71 |
| configuration-dependent | 1 |
| not-implemented | 3 |

Traceability was regenerated after the pass: `tasks=899 goals=164 reqs=62`, no test-less tasks, no goal
without a requirement, no unreached requirement. `scripts/check_architecture.py` reports no violations over
241 modules.

**What the sweep found, rather than confirmed.** An audit that only produces green ticks is not an audit.
The defects below were recorded against their cards and stay open unless noted:

- **A machine actor could book money as realised.** `api/routes/portfolio.py` took the actor name from
  `deps.actor_identity` and discarded the kind, and `portfolio.add_value_estimate` never asked for it —
  so `agent-7` could write an `ACTUAL` amount that lands in `realised_inr`, while the neighbouring
  `verify_item` already refused exactly that. **Fixed in this pass** (see below).
- **Venue scoring history is destroyed on each re-score.** `journals/discovery.py:834` assigns
  `journal.match_score = scored["score"]` and `match_rationale` alongside it, so the row holds only the
  newest assessment. `api/routes/journals.py:646` documents the overwrite instead of preventing it. A
  journal that was a poor fit in March and a good fit in June leaves no trace of March.
- **CFP re-assessment updates calls in place.** `cfp/service.py:110 upsert` is what the watch path calls
  at `:341` and `:405`, so a changed CFP overwrites the version the operator decided on — the behaviour
  LRAI-OPP-011 asks not to have.
- **Retraction statuses exist but nothing can set them.** `CORRECTED` and
  `RETRACTED_OR_WITHDRAWN` are on the access-case enum (`db/models_growth.py:52-62`) and enforcement
  honours them (`source_access/lifecycle.py:35,124-128`), but `case.status` is written only from
  `status_after_attempt` (`service.py:237`), no route accepts a status, and OpenAlex's `is_retracted`
  flag is parked in `raw["_external_ids"]` (`services/ingest.py:210`) with no mapping.
- **Rights reviewer identity is discarded.** `source_access/service.py:114` takes an `actor` and does not
  write `verified_by` / `verified_by_kind`, which are real columns (`db/models_growth.py:329-330`).
- **Uploads declare nothing about rights.** `api/routes/library.py:647-686` accepts no source declaration,
  uploader role, access route or entitlement basis, and `services/documents.py:114-116`'s `license_note`,
  `provenance` and `origin` arguments are supplied by no caller, so `Document.license_note` is always
  empty.
- **Protocol approval does not look at content.** `planning/protocol.py:560-567` labels a human edit
  `human_written` without checking that anything was written, and `approve()` (:610-624) refuses a
  non-USER signer but never blocks on `missing_fields`.
- **A UI hint offers a value the backend rejects.** `frontend/src/pages/SourceAccessCentre.tsx:183`
  suggests `IMPORTANCE`, which is not an accepted status.
- **Dependency licensing contradicted itself.** `requirements.txt` shipped `pymupdf>=1.24` as a runtime
  requirement while `pyproject.toml:36-38` refuses it as a default dependency and README.md:166-167 plus
  `docs/release/01_AUDIT_AND_DISPOSITION.md:48` and `docs/release/17_KNOWN_LIMITATIONS.md:15-16` both
  state that PyMuPDF "is not shipped by default". **Fixed in this pass**: the line is gone from
  `requirements.txt`, the four test modules that build real PDFs get it from `requirements-dev.txt`
  instead, and the absence path was measured rather than assumed — with `pymupdf` blocked at import,
  `extraction/text._extract_pdf` returns `status=FAILED` with "pymupdf is not importable, so PDF text
  cannot be extracted", and `manuscript/pdf_export.write_pdf` raises its AGPL refusal and writes no file.
  The licence decision stays where the repo already put it: with the operator, who adds `.[agpl-pdf]`.

**The fix that landed.** `portfolio.add_value_estimate` now takes `actor_kind` and raises
`VerificationRefused` when a non-`USER` actor submits `ACTUAL` or `CONFIRMED`
(`src/legalresearch/portfolio/service.py:124-146`); the route threads the kind it was already computing
(`src/legalresearch/api/routes/portfolio.py:152-156`); the shared refusal mapper answers
403 `human_actor_required` (`src/legalresearch/api/routes/_growth.py:26,46-49`). Projections are untouched —
`PENDING`, `ESTIMATED` and `HYPOTHETICAL` still accept any actor, because they never enter the realised
total. `tests/test_growth_spine.py` now refuses `agent-7` for both real-money types with a source reference
present, and asserts that a named human with a reference moves `realised_inr` without double-counting the
pipeline. The panel subtitle states the rule before the operator hits it
(`frontend/src/pages/PortfolioPage.tsx`). `tsc -b` and the growth-page vitest file are clean.

**A second fix: rights assertions now name their author.** `SourceRightsProfile.verified_by`,
`verified_by_kind` and `verified_at` were real columns that no code ever wrote — `record_rights` took an
`actor` and dropped it, and `create_case` never passed one at all. Both now take `actor_kind` from the
route's own `deps.actor_identity` call (`api/routes/source_access.py:123,128,148,154`) and write the three
columns (`source_access/service.py:70,83-85,164-166`), and `rights_view` exposes `verified_by_kind`, which the
API response silently lacked. Three decisions are encoded there rather than left implicit: a machine-shaped
actor is stored as `AGENT` whatever name it claims, an all-UNKNOWN default row is left unattributed because
opening a case is not the same act as deciding rights, and the identity recorded is the platform's
classification of a self-declared name, not an authentication result.
`tests/test_rights_lifecycle.py::test_rights_profile_names_who_asserted_it_and_whether_they_were_human`
asserts the human case, the machine case, the per-version-kind kinds, and the unattributed default.

**A third fix, one line wide:** `frontend/src/pages/SourceAccessCentre.tsx:183` told operators that
importance could be `CRITICAL, IMPORTANT or CONTEXTUAL`, while `sarrie.IMPORTANCE_LEVELS` is
`CRITICAL / HIGH / CONTEXTUAL` and the service rejects anything else with `AccessError`
(`source_access/service.py:27-30`). The hint now names the values the backend accepts.

The critical CI run-set was re-executed after each of the three changes: 31 modules, exit 0, no failures
and no skips each time — 748 passed after the portfolio and manifest changes, 749 once the rights
provenance test was added.

**A fourth fix, the licence manifest:** `requirements.txt` shipped `pymupdf>=1.24` as a runtime dependency
while `pyproject.toml:36-38`, `README.md:166-167` and `docs/release/17_KNOWN_LIMITATIONS.md:15-16` all state
that the AGPL library is not a default dependency. The runtime line is gone; the four test modules that build
real PDFs take `pymupdf` from `requirements-dev.txt` instead, which changes no assertion. The no-PyMuPDF path
was measured rather than inferred, by blocking the import: `extraction/text._extract_pdf` returns
`status=STATUS_FAILED` with "pymupdf is not importable, so PDF text cannot be extracted" and
`manuscript/pdf_export.write_pdf` raises its AGPL refusal without writing a file, while DOCX and Markdown
extraction and export are unaffected. Whether a *distributed* build carries PyMuPDF is still the operator's
decision recorded in `docs/release/01_AUDIT_AND_DISPOSITION.md`; this only stops the manifest from making it
for them.

**A fifth fix, one table wide:** `cfp/service.py` reassessed a watched call by rewriting the row, which is the
overwrite LRAI-OPP-011 forbids. A check that finds the page changed now archives the version it replaces — the
superseded fields plus the fit that was scored from them, the check that replaced them, and the list of what
moved — into the append-only `cfp_capture_snapshots` (`db/models_cfp.py:110`, written at `cfp/service.py:123,276`,
read through `GET /api/v1/projects/{id}/cfp/{code}/history` at `api/routes/cfp.py:208`). The card stays
`partially-implemented`: issues and authorities are still not watchable and `frontend/src` has no monitoring
surface.

The run-set was re-executed after both: 31 modules, exit 0, no failures and no skips, 750 passed. The extra
test is `tests/test_migrations.py::test_a_table_added_by_a_release_needs_no_new_ledger_step`, which proves the
new table reaches an existing database through `migrate()`'s repair path with no 17th ledger step; the schema
head stays 16 and the declared-table count moves to 86, pinned in `README.md` and
`docs/release/21_FINAL_READINESS_DOSSIER.md`. `tests/test_cfp.py` is not part of the critical set, so its two
new tests were run with `tests/test_migrations.py`, `tests/test_truthful_claims.py` and
`tests/test_relationships.py`: 89 passed. `ruff` is clean over every file touched and
`scripts/check_architecture.py` reports no violations over 241 modules.

**What this pass does not claim.** Reading code establishes that a rule is written down, not that the rule
is correct, and not that a reviewer would agree the card is met. Every `working-with-limitations` verdict
here is a code-and-test reading; none of the 74 was validated by a human researcher using the product,
which several cards make a condition of acceptance. Three cards are `not-implemented` outright
(LRAI-MTH-006 quantitative design, and the two it depends on for any numeric claim) and 71 are
`partially-implemented`, meaning the charter's objective is not met even where the shipped part works.

**A sixth fix, closing the venue-overwrite defect the same sweep recorded:** `journals/discovery.py:834`
wrote `match_score` and `match_rationale` straight onto the `Journal` row, so the ranking a researcher was
shown could not be read back after the next pass — the same overwrite LRAI-OPP-011 forbids for CFP captures,
and the reason LRAI-JRN-003 sat at `partially-implemented` on tasks 03 and 05. `venue_assessments`
(`db/models_output.py:196`) is append-only and holds, for every write, the score, the eight factor readings,
the weights in force, the integrity pen, the position assigned, the manuscript reference and a SHA-256 of the
prose it was read from. All three writers go through `record_assessment` (`journals/discovery.py:906`): the
matcher itself (`discovery.py:870`), the shortlist ranker (`shortlist.py:160`) and the journal agent
(`llm/agents/writing.py:652`). `scorer_version()` (`discovery.py:683`) fingerprints the weighting, so a
ranking made under an older set of weights reads as one instead of being quietly rescored into agreement, and
history is keyed on the venue's code rather than its row id so the readings survive the venue row
(`assessment_history`, `discovery.py:975`, surfaced by
`GET /api/v1/projects/{ident}/journals/{journal_id}/assessments` at `api/routes/journals.py:726`, which scores
nothing and writes nothing). Sensitivity analysis is `weight_sensitivity` (`discovery.py:1031`): it takes the
readings a ranking was made of, moves one weight by 0.05 in each direction with the others rescaled so they
still sum to 1, and reports `order_changed`, `venues_moved`, `max_positions_moved`, leader flips and a
`stable` / `order-sensitive` / `leader-sensitive` verdict — returned on the shortlist payload
(`api/routes/journals.py:687`) so a venue list admits how much of its order rests on the rubric rather than on
the venues.

**What that fix does *not* claim.** The analysis recombines the factor readings already stored; it does not
re-derive them from source text, so it answers "is this ranking weight-dependent", not "is this venue a good
fit". It perturbs one weight at a time at a fixed delta, not a distribution of them. Nothing in the React UI
shows either the history or the sensitivity block yet, and no route was added for the sensitivity answer, so
the API surface stays 308 operations over 272 paths and no count pin moved. The card is recorded
`working-with-limitations` on those terms.

Re-measured after it: critical CI 31 modules, 750 passed, 0 failures, 0 skips, exit 0; full offline run-set
58 modules, 1500 collected = 1498 passed + 1 skipped + 1 xfailed, exit 0; frontend 44 tests over 13 files.
Four tests were added — `tests/test_journals.py:887,924,944` and `tests/test_api_areas.py:926` — the first
proving a three-point ranking flips when `scope_fit` drops by 0.05 and that the analysis rewrites neither the
rows nor the weights, the second proving a decisive ranking is reported `stable` and that a single venue is
reported `not tested` rather than being called stable, the third proving live rows and archived rows give the
same answer even though a stored row carries no penalty column, and the fourth pinning the route payload. The
new table again needed no ledger step: `migrate()`'s repair path creates it, the schema head stays 16 and the
declared-table count moves to 87. The charter register now reads 1 `verified-working`, 89
`working-with-limitations`, 70 `partially-implemented`, 1 `configuration-dependent`, 3 `not-implemented`.
