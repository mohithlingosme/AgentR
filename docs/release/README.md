# Release evidence package — LexResearch AI 1.3.0

Date: 2026-12-17, re-measured 2026-12-20 after LRAI-TST-007 and LRAI-REL-006. Build: working
tree on `C:\Users\mohit\Desktop\agent_r` at git HEAD `b364cad8d4da46bda0e63e134310198e087030a0`
(v1.3.0, SQLite WAL, FastAPI `/api/v1`, React 19 workbench, schema 16 of 16). The compiled
dossier in [21_FINAL_READINESS_DOSSIER.md](21_FINAL_READINESS_DOSSIER.md) carries the full
build/environment inventory, capability classification and open-goal disclosure; 123 charter
cards remain unaudited and all five mandatory gates remain `PENDING` (gate checker `BLOCKED`).
Every statement here is backed by a file in this folder,
an existing report in `docs/`, or a command run on this workstation. Nothing in this package
claims production readiness that was not verified.

## Final verdict

**`READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`**

The complete research spine — Research Profile → opportunity discovery → qualification →
human topic approval → Research Charter → lawful source acquisition → research cycles →
legal/evidence verification → adversarial review → manuscript → readiness checks → journal
adaptation → package → human final approval → verified portfolio record — is implemented
behind `/api/v1`, reachable from the React workbench, and covered by automated tests plus the
real-browser screenshot pass in `screenshots/`.

What keeps the verdict short of plain `READY`:

1. External commercial tools listed in the register are **not** integrated by API (Sider Scholar
   `UNAVAILABLE_NOT_VERIFIED`, Consensus/Scite/Litmaps `KEY_REQUIRED`/`PLAN_REQUIRED`, vendor legal
   databases `USER_ACTION_REQUIRED`). Import/export fallback is the only path. See
   `07_INTEGRATION_REGISTER.md`.
2. No live-network end-to-end run against third-party providers was executed in this pass; offline
   mode was on for the UI verification. See `15_REAL_SOURCE_E2E.md`.
3. PyMuPDF is AGPL-licensed and is no longer a default dependency; PDF export needs the optional
   `agpl-pdf` extra after a human accepts the licence. DOCX/Markdown export works without it.
4. The legacy Streamlit dashboard is deprecated, removed from default dependencies and kept only
   behind the `legacy-ui` extra; its code is still in the tree pending deletion after parity
   sign-off.
5. The standalone executable is unsigned (documented in README), and no paid API or spend was
   exercised (by policy).

Formal acceptance note: the five-gate register in
[20_RELEASE_ACCEPTANCE_GATES.md](20_RELEASE_ACCEPTANCE_GATES.md) (`config/release_gates.json`)
records all five mandatory gates as `PENDING` because no named human reviewer has signed a gate
decision yet; `scripts/check_release_gates.py` therefore reports `BLOCKED`. The verdict above is
the editorial release-package verdict, not a substitute for gate sign-off.

## Deliverables in this folder

| # | Deliverable | File |
|---|---|---|
| 1 | Audit and disposition report | [01_AUDIT_AND_DISPOSITION.md](01_AUDIT_AND_DISPOSITION.md) |
| 2 | Architecture map | [02_ARCHITECTURE_MAP.md](02_ARCHITECTURE_MAP.md) |
| 3 | Page / UX inventory with screenshots | [03_PAGE_AND_UX_INVENTORY.md](03_PAGE_AND_UX_INVENTORY.md) |
| 4 | Schema and migration report | [04_SCHEMA_AND_MIGRATIONS.md](04_SCHEMA_AND_MIGRATIONS.md) |
| 5 | API / OpenAPI report | [05_API_OPENAPI_REPORT.md](05_API_OPENAPI_REPORT.md) |
| 6 | Agent registry | [06_AGENT_REGISTRY.md](06_AGENT_REGISTRY.md) |
| 7 | Integration register | [07_INTEGRATION_REGISTER.md](07_INTEGRATION_REGISTER.md) |
| 8 | Workflow, states, approvals and stop rules | [08_WORKFLOW_STATE_APPROVAL_STOP_RULES.md](08_WORKFLOW_STATE_APPROVAL_STOP_RULES.md) |
| 9 | ROQE rubric and benchmark report | [09_ROQE_BENCHMARK.md](09_ROQE_BENCHMARK.md) |
| 10 | SARRE rights report | [10_RIGHTS_SARRE_REPORT.md](10_RIGHTS_SARRE_REPORT.md) |
| 11 | Legal and methodology guide | [11_LEGAL_METHODOLOGY_GUIDE.md](11_LEGAL_METHODOLOGY_GUIDE.md) |
| 12 | Manuscript and package manifest | [12_MANUSCRIPT_PACKAGE_MANIFEST.md](12_MANUSCRIPT_PACKAGE_MANIFEST.md) |
| 13 | Security and threat model | [13_SECURITY_THREAT_MODEL.md](13_SECURITY_THREAT_MODEL.md) |
| 14 | Test report | [14_TEST_REPORT.md](14_TEST_REPORT.md) |
| 15 | Real-source end-to-end status | [15_REAL_SOURCE_E2E.md](15_REAL_SOURCE_E2E.md) |
| 16 | User, developer and operator guides | [16_GUIDES.md](16_GUIDES.md) |
| 17 | Known limitations | [17_KNOWN_LIMITATIONS.md](17_KNOWN_LIMITATIONS.md) |
| 18 | Release notes and Windows upgrade | [18_RELEASE_NOTES_WINDOWS_UPGRADE.md](18_RELEASE_NOTES_WINDOWS_UPGRADE.md) |
| 19 | Continuous integration and regression protection | [19_CONTINUOUS_INTEGRATION.md](19_CONTINUOUS_INTEGRATION.md) |
| 20 | Release acceptance gates (product, engineering, QA, security, release) | [20_RELEASE_ACCEPTANCE_GATES.md](20_RELEASE_ACCEPTANCE_GATES.md) |
| 21 | Final readiness verdict and release evidence dossier (LRAI-REL-006) | [21_FINAL_READINESS_DOSSIER.md](21_FINAL_READINESS_DOSSIER.md) |

Supporting evidence captured with this package:

- `screenshots/` — 18 headless-Edge captures of the running workbench (16 primary destinations,
  Environment configuration, and the sample project workspace), taken against a disposable
  temp database on `http://127.0.0.1:8123`.
- `.run/pytest-final.xml` / `.run/pytest-final.log` — backend suite at the LRAI-SEC-005 measurement
  (1284 tests, 0 failures; the tree after LRAI-TST-007 measures 1431 full / 1403 backend-only, 0
  failures,
  0 errors, 2 non-passing; `tests/test_ui.py` run separately because it needs Streamlit).
- `.run/pytest-ui.xml` — legacy Streamlit `AppTest` suite (28 tests, 0 failures).
- Frontend: `npx tsc -b` clean, `npx vitest run` 13 files / 42 tests passed, `npm run build`
  succeeded in 3.11 s (dist rebuilt during this pass).
- `.run/measure-{smoke,critical,full}.xml` and `.run/verify-full.xml` — the three CI run-sets
  measured for `19_CONTINUOUS_INTEGRATION.md`; `.run/sec005-{smoke,critical,full}.xml` are the
  re-measurement after LRAI-SEC-005.

## Honest boundaries

No manuscript was submitted, no editor emailed, no fee paid, no paid API called. Human-only
decisions in the product remain human-only: the machine cannot approve a gate, verify a claim or
finalise a package. Live database files and `.env` were not reset, migrated or printed; the
screenshot server used a temporary directory (`lrpx-ui-*` under `%TEMP%`).
