# Release acceptance gates — LRAI-REL-001

Date recorded: 2026-12-20. Release: 1.3.0. Exact build: git commit
`b364cad8d4da46bda0e63e134310198e087030a0` (working tree includes the LRAI-PRD-008 changes described
in the baseline; schema head 16 of 16). Environment: Windows 10.0.26300 x64, Python 3.11 `.venv`,
Node 24.22.1, SQLite WAL mode, offline by default.

The machine-readable gate record is [`config/release_gates.json`](../../config/release_gates.json);
[`scripts/check_release_gates.py`](../../scripts/check_release_gates.py) validates it and reports a
per-gate result. There is no overall readiness score: a failed or pending mandatory gate blocks
release regardless of how many other gates pass.

## Current recorded state

All five mandatory gates have complete evidence bundles whose paths exist and are validated. **No
named human reviewer has signed a gate decision yet**, so every gate is recorded as `PENDING` and
the checker reports `BLOCKED` (exit 1):

| Gate | Owner role | Decision | Reviewer | Evidence items |
|---|---|---|---|---|
| `GATE-PRODUCT` | Product Owner | `PENDING` | not yet signed | 6 |
| `GATE-ENGINEERING` | Engineering Lead | `PENDING` | not yet signed | 6 |
| `GATE-QA` | QA Lead | `PENDING` | not yet signed | 6 |
| `GATE-SECURITY` | Security Lead | `PENDING` | not yet signed | 7 |
| `GATE-RELEASE` | Release Manager | `PENDING` | not yet signed | 6 |

Waiver register: **empty** (no waiver claimed).

The editorial release-package verdict in [`README.md`](README.md)
(`READY_WITH_DOCUMENTED_EXTERNAL_LIMITATIONS`) summarizes the assembled evidence package; it is
not a substitute for signed gate decisions. Under this register the release is blocked until each
gate owner records their own decision and reviewer name in the record.

## What each gate requires

### `GATE-PRODUCT` — Product Acceptance (owner: Product Owner)

Charter §24 criterion: all approved release-scope product requirements have real user workflows
and correct state transitions; the three intake routes, ROQE, SARRE, ARCS, legal evidence,
manuscript and portfolio are demonstrated. Covers TASK-LRAI-REL-001-01.

Evidence bundle:

- `docs/release/03_PAGE_AND_UX_INVENTORY.md` — 16 primary destinations plus supporting pages.
- `docs/release/08_WORKFLOW_STATE_APPROVAL_STOP_RULES.md` — stages, gates, stop rules.
- `docs/release/12_MANUSCRIPT_PACKAGE_MANIFEST.md` — manuscript, package, approvals, portfolio.
- `docs/release/15_REAL_SOURCE_E2E.md` — end-to-end evidence classes and boundaries.
- `tests/test_growth_spine.py` — deterministic tables over stages, gates, rights, rubric, charter
  and queue.
- `tests/test_intelligence.py` — readiness machine versus human approval, severity, findings and
  limitations.

### `GATE-ENGINEERING` — Engineering Acceptance (owner: Engineering Lead)

Charter §24 criterion: architecture, API, database, migrations, queue, idempotency, audit, typed
contracts and maintainability reviewed; no duplicate critical business rules without justification.
Covers TASK-LRAI-REL-001-02.

Evidence bundle:

- `docs/release/02_ARCHITECTURE_MAP.md` — module boundaries and dependency direction.
- `docs/release/04_SCHEMA_AND_MIGRATIONS.md` — 16 schema steps and migration safety.
- `docs/release/05_API_OPENAPI_REPORT.md` — typed API surface.
- `scripts/check_architecture.py` — executable architecture consistency check.
- `tests/test_architecture.py` — architecture rules pinned as tests.
- `tests/test_migrations.py` — fresh creation, additive migration and ledger checks.

### `GATE-QA` — QA Acceptance (owner: QA Lead)

Charter §24 criterion: critical unit, integration, API, migration, recovery, browser, security and
benchmark tests pass; required real-source journeys pass; test counts and evidence classes are
explicit. Covers TASK-LRAI-REL-001-03.

Evidence bundle:

- `docs/release/14_TEST_REPORT.md` — full-suite counts, regression notes and limits.
- `docs/release/09_ROQE_BENCHMARK.md` — rubric and benchmark evidence.
- `docs/release/15_REAL_SOURCE_E2E.md` — real-source and browser status.
- `docs/release/19_CONTINUOUS_INTEGRATION.md` — smoke/critical/full run-sets and costs.
- `config/ci_suites.yaml` — test ownership and latency contract.
- `docs/release/screenshots/` — 18 headless-Edge captures of the running workbench.

### `GATE-SECURITY` — Security Acceptance (owner: Security Lead)

Charter §24 criterion: no unresolved critical or high security blocker; SSRF, prompt injection,
secret protection, actor authority, source rights, privacy and export controls pass. Covers
TASK-LRAI-REL-001-04.

Evidence bundle:

- `docs/release/13_SECURITY_THREAT_MODEL.md` — threat model and control status.
- `docs/release/10_RIGHTS_SARRE_REPORT.md` — source rights and SARRE enforcement.
- `tests/test_ssrf_guard.py` — SSRF, redirect and bind-policy tests.
- `tests/test_prompt_isolation.py` — untrusted content cannot gain authority.
- `tests/test_confidentiality.py` — secret redaction and export controls.
- `tests/test_project_scope.py` — cross-project isolation.
- `tests/test_agent_privilege.py` — actor authority and privilege boundaries.

### `GATE-RELEASE` — Release Acceptance (owner: Release Manager)

Charter §24 criterion: installer, configuration, backups, restore, rollback, monitoring,
diagnostics, documentation, licence inventory and support runbooks are ready. Covers
TASK-LRAI-REL-001-05.

Evidence bundle:

- `docs/release/16_GUIDES.md` — user, developer and operator guides.
- `docs/release/17_KNOWN_LIMITATIONS.md` — known limitations and external dependencies.
- `docs/release/18_RELEASE_NOTES_WINDOWS_UPGRADE.md` — Windows upgrade, backup and rollback.
- `docs/release/19_CONTINUOUS_INTEGRATION.md` — CI run-sets and regression protection.
- `docs/release/README.md` — release evidence package index and boundaries.
- `scripts/install_desktop_shortcut.ps1` — Windows shortcut installer.

## Sign-off and waiver rules (TASK-LRAI-REL-001-06)

The record is checked by:

```powershell
.venv\Scripts\python.exe scripts\check_release_gates.py
.venv\Scripts\python.exe scripts\check_release_gates.py --json
.venv\Scripts\python.exe scripts\check_release_gates.py --as-of 2026-12-20
```

Exit codes: 0 accepted (with or without explicit waivers), 1 a mandatory gate is `FAIL` or
`PENDING` so release is blocked, 2 the record is invalid (missing evidence, unnamed sign-off,
malformed waiver, expired waiver, critical defect waiver, etc.).

- **Signed decisions.** A gate set to `PASS`, `FAIL` or `WAIVED` must carry a non-empty named
  reviewer and a `decided_at` date. A `PENDING` gate must name no reviewer and carry no decision
  date. A reviewer name is a recorded sign-off; the checker does not authenticate identity.
- **Evidence must exist.** Every evidence item has a `kind` (`document`, `test`, `config`,
  `script`, `screenshot`, `log`, `benchmark`) and a relative path that must exist inside the
  repository. Absolute paths and `..` traversal are rejected.
- **No averaging.** The report lists each gate and one verdict: `ACCEPTED`,
  `ACCEPTED_WITH_WAIVERS`, `BLOCKED` or `INVALID`. There is no numeric score and no way for four
  passes to offset one failure.
- **Waivers are explicit and temporary.** A `WAIVED` gate requires a waiver entry with unique id,
  matching `gate_id`, non-empty `scope`, `rationale` and `approved_by`, `approved_at` and
  `expires_on` dates with `expires_on` after `approved_at`, and the waiver must not be expired as
  of the evaluation date.
- **Critical defects cannot be waived.** A waiver severity must be `LOW`, `MEDIUM` or `HIGH`
  (`CRITICAL` is rejected) and must state
  `affects_critical_safety_or_data_integrity: false`. A waiver attached to a gate that is not
  `WAIVED` is rejected.

## Open limitations at this build

- No live-network end-to-end run against third-party providers was executed; provider tests use
  fakes and contract checks.
- The standalone executable is unsigned; installer signing is not complete.
- PyMuPDF is AGPL-licensed and optional; PDF export requires the `agpl-pdf` extra after a human
  accepts the licence.
- The legacy Streamlit dashboard remains in the tree behind the `legacy-ui` extra pending parity
  sign-off.
- External commercial tools are not integrated by API; import/export fallback is the only path.
- No gate decision in this register has a named human reviewer yet.

## What this does not claim

- **Not a signed release acceptance.** All gates are `PENDING`; the checker returns `BLOCKED`.
- **No reviewer identity verification.** The record captures a name and date supplied by the
  gate owner; it is not cryptographic signing.
- **No waiver has been granted.** The waiver register is empty.
- **Evidence bundles are indexes, not re-reviews.** The checker proves each listed path exists
  and that the decision schema is complete; a gate owner still has to read the evidence and own
  the decision.
- **No release verdict change.** The five-gate register is a separate, stricter acceptance record;
  it does not upgrade or replace the editorial verdict in `README.md`.
