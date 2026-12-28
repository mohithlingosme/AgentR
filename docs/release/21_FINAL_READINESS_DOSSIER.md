# Final readiness verdict and release evidence dossier (LRAI-REL-006)

Date: 2026-12-20. Product version: 1.3.0. This dossier compiles the evidence a reviewer needs to
decide what shipped, what was verified, what remains limited and why the verdict follows. It does
not approve any gate; gate decisions stay human-owned.

## 1. Final verdict

**`READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`** (editorial release-package verdict).

This means the complete research-to-portfolio spine is implemented, exercised by the automated
suites (including permanent end-to-end journeys and critical security/rights rules) and
cross-checked by a real-browser screenshot pass, while the external limitations in §6 remain
documented and no live network, spend, submission, email or payment was performed.

Formal gate status is separate and remains **`BLOCKED`**: `config/release_gates.json` records all
five mandatory gates (GATE-PRODUCT, GATE-ENGINEERING, GATE-QA, GATE-SECURITY, GATE-RELEASE) as
`PENDING` with no named human reviewer. `scripts/check_release_gates.py` therefore cannot return
`ACCEPTED`. In addition, **123 charter cards are still `unknown`/unaudited** at the time of this
dossier (41 recorded: 28 working-with-limitations, 12 partially-implemented, 1
configuration-dependent). The verdict is therefore a product-evidence verdict, not a substitute
for release-gate sign-off or for closing the remaining audit cards.

## 2. Build, environment and inventory

| Item | Measured value | Source |
|---|---|---|
| Git HEAD (build SHA) | The manifest-orchestration rows of this table were measured on `feat/task-manifest-orchestration`, which was pushed and merged into `main` through pull request #1 as `73a24f5` on 2026-12-28 (`main` was at `600b2ff` before it; both contain `.github/workflows/ci.yml`, and `git diff main b135cd1` is empty). The original audit pass ran at `b364cad8d4da46bda0e63e134310198e087030a0` with an uncommitted working tree | `git rev-parse HEAD`, `git log --oneline`, `gh pr view 1` |
| Product version | 1.3.0 | `pyproject.toml`, README pins |
| Platform | Windows 10.0.26300 x64, Python 3.11 (`.venv`), Node.js v24.22.1, SQLite WAL, FastAPI `/api/v1`, React 19 + Vite | environment, `pyproject.toml`, `frontend/package.json` |
| Schema head | 16 of 16 additive migrations; 87 declared ORM tables (`Base.metadata.tables`). Two tables are metadata-declared with no ledger step of their own — `cfp_capture_snapshots` (LRAI-OPP-011) and `venue_assessments` (LRAI-JRN-003) — and reach an existing database through `migrate()`'s repair step, so no 17th ledger entry was cut for either. The task-manifest work added two columns the same way (`research_tasks.manifest_state`, `run_queue.worker_pool` plus `ix_run_queue_pool_state`): a database built without them was re-migrated locally and came back with `missing_columns: 0`, `applied_steps: 16` and the additive-only policy note, no table created and nothing dropped | `legalresearch.db.migrations.plan()["head_version"]==16`, `steps==16`, `tests/test_truthful_claims.py`, `tests/test_migrations.py` |
| API surface | 322 operations over 286 paths (`/api/v1`; the fourteen task-manifest routes this branch adds to `main`, none removed — measured as the set difference between the two generated pins, not counted from prose) | live `create_app().openapi()`, `docs/charter/api-operations.json` |
| UI surface | 8 navigation groups, 16 primary destinations, 18 project tabs | `frontend/src/navigation.ts`, `frontend/src/tabs/index.ts`, `03_PAGE_AND_UX_INVENTORY.md` |
| Agent roster | 12 roles (`llm.agents.roster()`), no tools/human-only writes | `06_AGENT_REGISTRY.md` |
| Providers | 21 adapters registered, 19 enabled under default offline settings (no keys/spend) | `provider_status(Settings())`, README pins |
| Tests | full run-set 69 modules: **1,842 collected = 1,840 passed + 1 skipped + 1 xfailed**, 0 failures, exit 0 in 416s (re-measured 2026-12-28 on an idle workstation after the workbench page-size guard landed; 1,841 in 402s on 2026-12-27 after the end-to-end manifest walkthrough module landed; 1,829/68 after Phase 4 the same day, 1,817/68 after Phase 3 the same day, 1,694/63 after Phase 2, 1,676/62 after Phase 1, 1,500/58 on 2026-12-24, 1,431/56 on 2026-12-20); critical run-set 38 modules **1,003 passed**, exit 0 in 223s; smoke run-set 6 modules **216 passed** in 17s; frontend **59 passed over 15 files**. The same three run-sets timed 23s/312s/410s while a frontend test run shared the machine, These figures are a workstation ratio, not a CI budget; the hosted runner of the tree at `beced7e` collected the same 1,841 and reported **1,840 passed + 1 xfailed**, the difference being the one Windows-only skip, and the runner's own figures for the commit carrying the guard are tabulated in `19_CONTINUOUS_INTEGRATION.md` §6.1 | `.run/p5_full.log`, `.run/p5_critical.log`, `.run/p5_smoke.log`, `../MANIFEST_ORCHESTRATION.md` Phase 5 close |
| E2E results | Six permanent journeys `test_e2e_01..06` in `tests/test_growth_spine.py`; reproducible real-PDF upload/extraction/search scenario; the shipped task manifest drained through its own handlers in `tests/test_task_workflow_e2e.py` (real graph, stub providers only, zero outbound calls and ₹0 spent, stopping honestly at an empty authority register); 18 offline browser screenshots | `15_REAL_SOURCE_E2E.md`, `docs/release/screenshots/`, `../MANIFEST_ORCHESTRATION.md` |
| Clean-install run | On 2026-12-28 the app was installed forward from nothing: `migrate` took a brand-new file 0→16, `serve web` booted on it, all fourteen task routes were exercised over HTTP, and the board, graph, blocked list, artifact table, declared gaps and per-task drill-down were read in a browser — which is how the one defect the suites could not see was found and fixed (`../MANIFEST_ORCHESTRATION.md` §"The readiness check"). One **real local-model call** then ran against `ollama` / `qwen2.5:7b-instruct`: 1,100 tokens in, 373 out, 241.7 s, ₹0, its first reply stored as `BAD_JSON` and the retry as `OK`; `api_usage` and `cost_ledger` stayed at zero rows, and the operator's own database was never opened | `../MANIFEST_ORCHESTRATION.md` (the readiness check), `llm_calls` on the scratch file |

The two non-passing full-suite cases are unchanged and documented: 1 skip in
`tests/test_environment_config.py` (symlink creation not permitted on this workstation) and 1
carried `xfail` in `tests/test_dedup.py:122` naming an open defect. No assertion was weakened.

## 3. Goal and requirement traceability

- **Charter cards:** 164 total; 41 recorded in `docs/charter/goal-status.json` (28
  `working-with-limitations`, 12 `partially-implemented`, 1 `configuration-dependent`); 123 remain
  `unknown`/unaudited. This is an explicit open item, not hidden.
- **Tasks/requirements:** the parsed register holds 899 tasks, 164 goals and 62 requirements;
  `docs/charter/build_traceability.py` reports `no-test tasks=0 (P0 0)`, `goals w/o req=0`,
  `reqs unreached=0`. `docs/charter/TRACEABILITY.md` and `docs/charter/feature-disposition.csv`
  (91 feature rows: 48 EXTEND, 33 PRESERVE, 5 DEFER, 4 REFACTOR, 1 DEPRECATE) are the working
  traceability artefacts.
- **Acceptance gates:** five gates mandatory in `config/release_gates.json`, all `PENDING`,
  verdict `BLOCKED`, waivers empty; rules in `20_RELEASE_ACCEPTANCE_GATES.md` and
  `scripts/check_release_gates.py` (failed/pending mandatory gate blocks; waivers explicit,
  scoped, time-bounded and never cover critical defects).

## 4. Capability classification

| Claimed capability | Classification | Basis |
|---|---|---|
| Research profile versioning, topic discovery, human approval | Verified | growth-spine tests, API/UI routes, objective test pins |
| Intake engines, Opportunity Register, qualification (ROQE G1–G8) | Verified (calibration limited) | deterministic tests; thresholds remain `PILOT`, `calibrated: false` |
| SARRE six-dimension rights policy and lifecycle enforcement | Verified | `tests/test_rights_lifecycle.py` critical tests; `10_RIGHTS_SARRE_REPORT.md` §9 |
| Workflow, stage transitions, gates, human-actor authority | Verified | workflow/gate/decision tests in critical suite |
| Evidence ledger, citation verification, manuscript readiness, package assembly/approval | Verified | critical suite; E2E-01/06; `12_MANUSCRIPT_PACKAGE_MANIFEST.md` |
| Legal authority / as-of snapshots / contrary authority | Limited (configuration-dependent for live legal providers) | offline tests and API; no live legal database integration; see `07_INTEGRATION_REGISTER.md` |
| Provider adapters (21) | Verified offline; live use limited | contract/fake-gateway tests; no live-network E2E opted in |
| Local AI (Ollama loopback) | Configuration-dependent | loopback stub tests, SSRF guard; runtime not exercised live |
| External commercial tools and legal databases | Not implemented / configuration-dependent | honest registry statuses (`KEY_REQUIRED`, `PLAN_REQUIRED`, `USER_ACTION_REQUIRED`, `UNAVAILABLE_NOT_VERIFIED`); import/export fallback |
| Security controls (SSRF, upload safety, prompt isolation, least privilege, confidentiality) | Verified by adversarial tests, with documented residual limits | critical suite, `13_SECURITY_THREAT_MODEL.md` §7, scan logs; no independent pentest |
| CI and regression protection | Partial / working-with-limitations | **green end to end on a hosted `ubuntu-latest` runner** — all eight jobs for `feat/task-manifest-orchestration` at `beced7e` (code) and at the readiness-check head `38f412b`, whose `pull_request` run reports smoke 216 / critical 1,003 / full 1,841 passed + 1 xfailed / frontend 59 over 15 files, again at the branch heads `8269214` and `b135cd1` on both events, and now on **`main` itself** at the merge commit `73a24f5` (`52241035658`: smoke 216 in 14 s, critical 1,003 in 116 s, full 1,841 passed + 1 xfailed in 232 s, frontend 59 passed) — the default branch has not been red since (`19_CONTINUOUS_INTEGRATION.md` §6.1). One caveat recorded rather than hidden: `38f412b`'s *push* run failed one pre-existing vitest case that the same commit passed on its other event and that does not reproduce locally (23 green runs), and the five `frontend` jobs after it passed — a timing-dependent dropdown edit, `17_KNOWN_LIMITATIONS.md` item 18. Branch protection is unset, so nothing is required; `dependency-advisories` is advisory and it did find one live `pillow` advisory |
| Legacy Streamlit dashboard | Deprecated / limited | off by default, `legacy-ui` extra only; 28 tests pass separately; deletion deferred |
| Desktop executable | Configuration-dependent | unsigned; not rebuilt in this pass |
| PDF export (PyMuPDF AGPL) | Configuration-dependent | requires `agpl-pdf` extra and human licence acceptance; DOCX/Markdown work without it |
| ROQE expert calibration and legal benchmarks | Not implemented (P2 deferred) | 09 reports pilot thresholds and no calibration dataset |

## 5. Attached evidence index

| Evidence | File(s) |
|---|---|
| Security scan and triage | `13_SECURITY_THREAT_MODEL.md` §7; `.run/tst007_bandit_final.json` (55 LOW, 0 HIGH/MEDIUM), `.run/tst007_ruff_final.txt`, `.run/tst007_ruff_S_final.json` (65 advisory triaged), `.run/tst007_pip_audit_final.txt` (no known vulnerabilities **as at 2026-12-20**; the hosted runner on 2026-12-27 found one in `pillow 13.0.0`, see `19_CONTINUOUS_INTEGRATION.md` §6.1), `.run/tst007_npm_audit.json` (0 production) |
| Source-rights report | `10_RIGHTS_SARRE_REPORT.md` §9; `tests/test_rights_lifecycle.py`; `.run/rights_lifecycle.txt` |
| Prompt-injection tests | `tests/test_prompt_isolation.py` (35 tests, webpage/email/JSON channels); `.run/prompt_iso.txt` |
| Test reports | `14_TEST_REPORT.md`; `.run/tst007_full_final.txt`, `.run/tst007_critical_final.txt`, `.run/tst007_smoke_final.txt` |
| CI run-sets and protection | `19_CONTINUOUS_INTEGRATION.md` (incl. §6.1 hosted-runner verdict); `config/ci_suites.yaml`; `.run/tst007_ci_check_final.txt`; runner logs `.run/main_backend_full.log`, `.run/hosted_backend.log`, `.run/branch_advisories.log`, `.run/fix_backend_full.log`, `.run/fix_contract-smoke.log`, `.run/fix_critical-guard.log`, `.run/fix_frontend.log` |
| Benchmark / ROQE | `09_ROQE_BENCHMARK.md` (pilot, no production calibration) |
| Screenshots | `docs/release/screenshots/` (18 headless-Edge captures at 1440×1100) |
| Backup / restore proof | `tests/test_ops.py`; `tests/test_growth_spine.py::test_e2e_06_interruption_restart_export_restore_retain_state_and_provenance`; `04_SCHEMA_AND_MIGRATIONS.md`; SARRE backup refusal in `tests/test_rights_lifecycle.py` |
| Licence inventory / dependency disposition | `01_AUDIT_AND_DISPOSITION.md` §3; `pyproject.toml`, `requirements.txt`; `17_KNOWN_LIMITATIONS.md` §External and licensing |
| User/developer/operator guides | `16_GUIDES.md`; `docs/USER_GUIDE.md` and `docs/LexResearch_AI_User_Guide.pdf` (product version 1.3.0) |
| Acceptance gates | `20_RELEASE_ACCEPTANCE_GATES.md`; `config/release_gates.json`; `scripts/check_release_gates.py` |

## 6. Deferred goals, external dependencies, unsupported scope and waivers

- **Deferred / open:** deletion of legacy `src/legalresearch/ui/` and `tests/test_ui.py` pending
  owner parity sign-off; ROQE expert calibration (LRAI-TST-009) and legal/citation benchmark
  (LRAI-TST-010) not run; 123 charter cards still unaudited; live-database migrations remain an
  operator action (live schema lag is a documented DISC-006 item, not migrated here).
- **External dependencies:** commercial tools and legal databases are not API-integrated (manual
  import/export); provider availability depends on operator keys, budget switches and live
  network; PyMuPDF PDF export depends on AGPL acceptance; standalone executable signing depends on
  procurement; branch protection on `main` depends on the owner — the workflow file itself is on the
  default branch and has run there (runs `52090229938`, `52156468416`, `52156516486`).
- **Unsupported / untested jurisdictions and providers:** Windows 11/WebView2 is the tested
  desktop target; other OSes untested; live provider endpoints were not called; paid APIs and
  spend stay off by default; no multi-tenant RBAC; provider coverage is the 21 registered
  adapters, not every legal database or jurisdiction.
- **Temporary waivers:** none (`waivers: []` in `config/release_gates.json`).
- **Unresolved policy decisions:** ROQE rubric calibration (DEC-001/DISC-012), budget ceiling
  default disagreement 200 vs 500 (DEC-006/DISC-011, surfaced not auto-changed), AGPL PDF-export
  opt-in, live-network opt-in, and legacy UI deletion.

## 7. Why this verdict is not plain `READY`

Plain `READY` would require the five human gates signed, the remaining charter cards audited, hosted
CI green end to end **with branch protection enabled** and merged to the default branch (both halves of the
CI claim are now met on code: the workflow is green on a hosted runner for `feat/task-manifest-orchestration`
and, since the merge at `73a24f5`, for `main` itself — but no check is *required*, because `main` is
unprotected), a live-network opt-in run against real
sources, signed installation artefacts and a calibration dataset. None is claimed here. The
product-evidence spine and critical security/rights rules pass locally and in the adversarial
suites, so `READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS` is the highest honest verdict; the
formal acceptance gate remains `BLOCKED` until human sign-off.
