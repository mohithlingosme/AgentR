# Final test report

Date: 2026-12-13. Machine: Windows 11 (10.0.26300), Python 3.11.9 in `.venv`, Node 22.20.0,
pytest 9.2.0, SQLAlchemy 2.0.59, FastAPI 0.168.0.

Command:

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python -m pytest -q --junitxml=.run/pytest-web.xml
```

No test reaches the network unless the `network` marker is opted into; nothing in this run did.

## 1. Result (after the final edits)

| Measure | Value |
|---|---|
| Collected | 679 |
| Passed | 677 |
| Failed | 0 |
| Errors | 0 |
| xfailed | 2 |
| Skipped for network/fixtures | 0 |
| Exit code | 0 |
| Duration | 135.65 s |
| JUnit artifact | `.run/pytest-final.xml` (`tests="679" failures="0" errors="0" skipped="2"`) |

The two `skipped` entries are the `xfail` tests
(`test_agent_roster::test_the_roster_is_the_director_plus_eleven_specialised_agents`,
`test_costs::test_the_audit_row_records_how_many_records_a_call_yielded`), not unfinished work.

A run on the same tree with background local inference also active completed all tests with no
failures but lost its final count line when the harness time limit ended the process; the
authoritative numbers above come from the JUnit XML written at session end.

## 2. New or changed tests in this phase

| Test | Asserts |
| --- | --- |
| `test_workflow.py::test_a_running_step_does_not_hold_the_database_write_lock` | A second SQLite writer can commit while a step handler is executing — the write-lock defect is fixed |
| `test_api_areas.py::test_manuscript_readiness_levels_are_derived_from_machine_findings` | CLEAR / BLOCKING (unresolved marker) / WARNING set / INFORMATION and the "named human" note |
| `test_directed_flow.py` (target gate) | `JOURNAL_SELECTION` payload carries recommendation, limitations, per-candidate rationale and sources |
| `test_journals.py` | Eight-factor weights, blocked venues excluded from picks, twelve dimensions in allowed states, `never_claimed`, human gate |
| `test_cfp.py` | Extraction, matching, monitoring, deadline and ranking behaviour |
| `test_local_ai.py::test_a_declared_free_hosted_tier_runs_without_paid_approval` | A `FREE_TIER` hosted key clears the cost gate, books INR 0, sends `Bearer` and reports `free_tier` |
| `test_local_ai.py::test_a_hosted_endpoint_not_declared_free_stays_paid_gated` | Without the declaration the call is `OPTIONAL_PAID` and refused while paid APIs are off; nothing is posted |
| `test_local_ai.py::test_a_free_tier_does_not_unlock_manuscript_text` | Price does not bypass the upload permission gate |

## 3. Frontend

| Check | Result |
| --- | --- |
| `npm run typecheck` | passes |
| `npm run build` | passes (production bundle written to `frontend/dist`) |

Manual verification against the isolated instance (`127.0.0.1:8031` backend,
`localhost:5173` Vite, database `.run/ui-check/ui.db`):

- **Publication tab** (sample project): the new recommendation panel renders
  *"Best venue, with its evidence"*, one scored venue at 60.9/100 with integrity state,
  the rationale with the weight breakdown, the budget line, expandable eight-factor and
  twelve-dimension sections, active-CFP section (0 stored) and the never-claimed footer.
  Browser console: 0 errors, 0 warnings.
- **Manuscript Studio** (sample project): readiness panel rendered `BLOCKING`,
  `1 blocking · 1 warning · 32 information` with the finding list; the previous white-screen
  crash is gone; console clean.
- **Profile page**: every §5.1 field rendered (verified earlier in this phase).
- **Approval inbox**: recommendation/sources/limitations appear on target gates (verified via
  API payload and DB row; UI rendering is straightforward paragraphs from the payload).

Limitation of this verification: the in-app browser was used through its accessibility tree and
DOM text; no screenshot-based or pointer-driven interaction audit was performed.

## 4. Live workflow evidence

- Run `FLOW-19b7dfb161` (project `PRJ-52B8A4`): started from the UI; topics, protocol and
  publication target approved by a named human; run entered research.
- Restart recovery observed three times. The third: backend killed mid-step → run `PAUSED`,
  reason *"interrupted by a process restart; resume to continue"* → `POST /flow/resume`
  returned `RUNNING`; `S03-problem` was re-run from `PENDING` with `attempts=2`.
- While that step was `RUNNING`, `GET /publication-recommendation` answered `200` on five
  consecutive probes (before the read-only fix the same call returned `500 database is locked`).
- `topic_discovery` hit the 600 s model timeout and fell back deterministically; the LLM log
  records `status=TIMEOUT, fallback_used=1, latency_ms=0` and the fallback reason. This is the
  expected CPU-only behaviour, recorded rather than hidden.

The complete gate-to-package journey was **not** driven to the end in one session on this
machine. That is recorded in `KNOWN_LIMITATIONS.md`; the remaining phases are covered by tests,
the labelled sample project and the code paths exercised above.

## 5. Lint and static checks

| Check | Result |
| --- | --- |
| `ruff check src tests` | All checks passed |
| `npm run typecheck` | pass |
| `npm run build` | pass |

## 6. What this does not prove

- Live provider quality; network calls are opt-in and none ran here.
- Live model answer quality; CPU inference times out at 600 s on this workstation.
- A live hosted-model call. The hosted path is tested against an HTTP reply double and a real
  request shape; no provider key exists on this machine, so `scripts/check_web_ai.py` is the
  operator's one-command proof once a key is supplied.
- A finished manuscript from the live pilot; the draft pipeline is covered by tests and the
  sample project.
- Screenshot-level UI fidelity; verification was accessibility-tree/DOM text plus typecheck and
  build.
