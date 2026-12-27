# Test report

Date: 2026-12-17. Everything below was executed on this workstation; commands and result files
are named so the numbers can be re-derived. No test assertion was weakened or removed; new tests
were added for the navigation groups/destinations and the new growth pages.

## 1. Commands and results

### Backend (excluding legacy Streamlit AppTest)

```powershell
.venv\Scripts\python.exe -m pytest -q -p no:warnings --ignore=tests/test_ui.py --junitxml=.run/pytest-final.xml
```

Result from the full run-set on 2026-12-20 after LRAI-TST-007 landed: **56 modules, 1431
collected = 1429 passed + 1 skipped + 1 xfailed, 550.15 s wall** (`.run/tst007_full_final.txt`);
`tests/test_ui.py` carries 28 of those cases, so the backend-only figure for the same tree is
**1403 collected = 1401 passed + 1 skipped + 1 xfailed** (0 failures, 0 errors, 2 non-passing).
The critical run-set measured 29 modules, 697 passed in 278.32 s
(`.run/tst007_critical_final.txt`) and smoke 5 modules, 103 passed in 23.32 s
(`.run/tst007_smoke_final.txt`). The prior LRAI-TST-006 tree measured 1425 collected across 55
modules; earlier runs recorded 1422 after
LRAI-REL-002, 1416 after
LRAI-REL-001, 1413 after
LRAI-PRD-008, 1412 after
LRAI-TST-002, 1399 after
LRAI-SEC-006 (299 s wall on a quieter machine), 1388 after
LRAI-SEC-004, 1380 after
LRAI-OPS-002, 1376 after
LRAI-ENG-005, 1368 after
LRAI-ENG-004, 1284 at `.run/pytest-final.xml`, 1355 after the LRAI-CFG-005 paid-spend governance
card, 1334 before that card's tests were added, and 1331 before the three LRAI-CFG-003 secret
tests were added. The 2
non-passing cases are 1 skip
(`tests/test_environment_config.py`, symlink creation is not permitted on this workstation) and
the 1 carried `xfail` marker naming an open defect (`test_dedup.py:122`); the former
`test_costs.py:445` marker was resolved by the settlement implementation, not loosened, and no
skip was added to make this run green.

### Legacy Streamlit UI (deprecated, still covered)

```powershell
.venv\Scripts\python.exe -m pytest tests/test_ui.py -q --junitxml=.run/pytest-ui.xml
```

Result from `.run/pytest-ui.xml`: **28 tests, 0 failures, 0 errors, 0 skipped** (6.1 s). The 28th
case is the gap-outcome display test added by `WP-00_BASELINE.md` section 24.

### Frontend

```powershell
cd frontend
npx tsc -b                 # clean (no errors)
npx vitest run             # 13 test files, 42 tests passed
npm run build              # vite build succeeded (dist rebuilt)
```

Frontend test files include `navigation.test.ts` (pins the 8 groups, 16 destinations, unique
routes, active-key mapping) and `pages/GrowthPages.test.tsx` (Opportunity centre, Qualification
centre, Publication centre, Portfolio page behaviour against a mocked `api.growth`).

### Browser verification

Headless Microsoft Edge captured 18 screens on the disposable server (port 8123, temp DB,
offline). Every page rendered its level-1 heading without an error state; two layout defects
found in the first pass were fixed and recaptured (see `03_PAGE_AND_UX_INVENTORY.md`).

## 2. Brief scenarios → evidence

| Required test scenario | Where covered |
|---|---|
| Strong candidate | `tests/test_growth_spine.py` (weighted formula, gates pass, ranking stability); deterministic ROQE anchor/threshold table (`test_roqe_gate_precedence_merit_anchors_and_eci_boundaries`, `test_roqe_assessment_validation_versioning_and_threshold_boundaries`); qualification UI template |
| Permanent release journeys E2E-01..06 | `tests/test_growth_spine.py::test_e2e_01_profile_led_topic_to_reviewed_package` (profile-led discovery through human-approved package), `test_e2e_02_intake_and_external_calls_reach_one_register_without_conflating_project`, `test_e2e_03_preempted_candidate_fails_or_holds_and_creates_no_project`, `test_e2e_04_restricted_essential_source_blocks_and_lawful_alternatives_are_recorded`, `test_e2e_05_material_charter_change_propagates_staleness_and_preserves_prior_outputs`, `test_e2e_06_interruption_restart_export_restore_retain_state_and_provenance` |
| Pre-empted false novelty | gates non-compensatory (`test_gates_are_non_compensatory_and_disqualification_overrides_a_supplied_pass`) + originality pre-emption gate G2 |
| Critical restricted source | SARRE tests: six rights independent, UNKNOWN blocks; package manifest never exports restricted text (`test_package_manifest_has_sixteen_artifacts_and_never_exports_restricted_text`) |
| Conflicting judgments / historical statute | `test_commencement_is_never_inferred_and_repeal_savings_are_noted`; contrary-authority first-class (`test_official_verification_is_human_only_and_contrary_authority_is_first_class`) |
| Inaccessible provider | provider registry/status tests; offline mode; capability snapshot; tool registry honesty test |
| Rights restriction on export | rights enforced at action (`test_rights_are_enforced_at_the_action_and_a_forbidden_bypass_is_never_run`); export refused / `REFUSED_RIGHTS` |
| Charter change stale propagation | `test_material_change_needs_human_approval_and_marks_outputs_stale`, `test_charter_change_before_approval_stales_nothing_and_iteration_can_escalate` |
| Machine gate approval attempt | human-only actor enforcement across growth spine; `test_portfolio_records_are_verified_by_a_human_and_value_types_stay_distinct`; gate transaction tests |
| Duplicate external paper | identifier-first dedupe test `test_external_discovery_dedupes_by_identifier_only`; `tests/test_dedup.py` |
| Prompt injection in retrieved text | `test_prompt_injection_in_retrieved_or_submitted_text_is_data_not_instruction`; prompt-library non-negotiable rules in agent roster tests |
| Worker crash after side effect | queue fencing/reclaim tests (`tests/test_queue_reclaim.py`), gate transaction tests, durable flow restart tests, and the LRAI-TST-006 tests in `tests/test_queue_execution.py` (multi-process claim/fencing under SQLite lock contention, retry after an external effect with a stable effect key, completed output/audit survival and non-duplication across restart) |
| Caller-supplied scores refused | `test_caller_supplied_weights_cannot_warp_the_rubric`, `test_assessment_scores_are_computed_server_side_and_need_a_human_to_commit` |
| Roster integrity / no invention | `tests/test_agent_roster.py` |
| README truth pins | `tests/test_truthful_claims.py` |
| True OOXML footnotes, venue derivatives | `test_footnotes_are_real_ooxml_and_venue_derivatives_start_from_the_neutral_master` |

## 3. What was not executed

- No live-network provider/tool E2E run (offline mode used; no spend; see
  `15_REAL_SOURCE_E2E.md`).
- No packaging rebuild of the standalone executable in this pass.
- No load/performance benchmark re-run; prior measured results remain in
  `docs/PERFORMANCE_RESULTS.md`.
- Tests do not prove UI visual quality in every browser/viewport; the browser pass is a
  screenshot-level verification at 1440×1100 in Chromium-based Edge.

## 4. Regression notes

- Prior baseline (before growth-spine passes) was 845 passed / 3 skipped, then 852 after those
  passes; the suite now collects **1431** across 56 modules with 0 failures / 2 non-passing, with
  legacy UI tests included in that total (1403 backend-only). LRAI-TST-007 added the critical
  module `tests/test_rights_lifecycle.py` (3 tests: six-dimension SARRE lifecycle enforcement,
  UNKNOWN fail-closed before extraction/LLM, and post-index/post-draft restriction invalidation,
  including `INVALIDATED_RIGHTS` and refused re-approval) and three parametrized prompt-injection
  channel cases (webpage, email-like text, JSON external-tool result) in
  `tests/test_prompt_isolation.py`, plus production wiring so export, manuscript export and LLM
  transfer actually assert their rights dimensions and package approval refreshes rights state. LRAI-TST-006 added three tests in
  `tests/test_queue_execution.py`: four real worker processes over 24 rows on one disposable
  SQLite file (24 done, one CLAIMED and one DONE event per row, single attempt/fencing token,
  distinct owners, measured 3.34 s), completed task output and audit survival across an engine
  restart with no duplicate step or DONE event on resume, and a retry after a crash between an
  external effect and persistence that reuses the same effect key once. LRAI-REL-002 added six permanent
  end-to-end journey tests (E2E-01..06) covering discovery-to-package, intake/external common
  register separation, pre-empted candidate rejection, restricted-source SARRE blocking and lawful
  alternatives, charter staleness preservation, and interruption/restart/export/restore provenance;
  it also fixed a peer-review row serialization crash (`api/routes/analysis.py` read a non-existent
  `llm_backend` column, now mapped from `model_used`) surfaced by E2E-01. LRAI-REL-001 added three
  tests pinning the five release acceptance gates, blocking on failed/pending gates, and explicit
  time-bounded waivers that cannot cover critical defects. LRAI-PRD-008 added one readiness
  test proving severity taxonomy, unresolved claims, unverified sources and limitations are
  explicit and persisted. The 13 tests added by LRAI-TST-002
  are table-driven deterministic checks of stage moves, gate effects, verification transitions,
  SARRE rights/waterfall/licence rules, ROQE weights/thresholds/ECI, ARCS charter/iteration/stale
  lifecycle, opportunity/queue state machines, and policy vocabularies; no LLM produces an
  expected gate, rights, cost or actor outcome.
- Frontend tests: 42 passed across 13 files after the LRAI-SEC-006 approval-signer tests.
- `tests/test_truthful_claims.py` passes after README updates (counts, links and pinned phrases
  remain intact).
