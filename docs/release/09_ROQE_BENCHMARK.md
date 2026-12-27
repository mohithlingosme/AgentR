# ROQE rubric and benchmark report

Source of truth: `src/legalresearch/qualification/roqe.py` (versions `roqe-rubric-1.0`,
`roqe-thresholds-1.0-pilot`, `roqe-engine-1.0`). The rubric is also served live at
`GET /api/v1/qualification/rubric` and rendered by `QualificationCentre.tsx`.

## 1. Non-compensatory gates (must all PASS)

| Code | Gate |
|---|---|
| G1 | Profile fit |
| G2 | Originality not pre-empted |
| G3 | Identifiable research gap |
| G4 | Critical evidence lawfully accessible |
| G5 | Method feasible without fabrication |
| G6 | Legal grounding locatable and verifiable |
| G7 | Scope feasible within time and budget |
| G8 | No disqualifying integrity, ethics or funding issue |

Outcomes per gate: `PASS`, `FAIL`, `HOLD`, `INDETERMINATE`. A `FAIL` anywhere fails the
candidate; `HOLD`/`INDETERMINATE` can never be outweighed by merit.

## 2. Weighted criteria (sum 100)

| Key | Criterion | Weight | Critical (rating ≥ 4) |
|---|---|---|---|
| `originality` | Originality | 12 | yes |
| `research_gap` | Clarity and weight of the research gap | 18 | yes |
| `evidence_accessibility` | Evidence accessibility | 18 | yes |
| `method_feasibility` | Methodological feasibility | 14 | yes |
| `legal_significance` | Legal significance | 8 | no |
| `scholarly_contribution` | Scholarly contribution | 10 | no |
| `timeliness` | Timeliness and relevance | 8 | no |
| `researcher_fit` | Researcher fit | 7 | no |
| `venue_fit` | Publication venue fit | 5 | no |

## 3. Evidence and Contribution Index (ECI)

Six components, weights 25/25/15/15/10/10 against a floor of 80. A missing component leaves the
ECI incomplete (no imputation).

| Component | Weight |
|---|---|
| Quality and hierarchy of legal authority | 25 |
| Strength and directness of evidence | 25 |
| Fit with the governing jurisdiction | 15 |
| Rigour of the chosen method | 15 |
| Lawful accessibility of critical sources | 10 |
| Support for the claimed originality | 10 |

## 4. Pilot threshold profile (`roqe-thresholds-1.0-pilot`)

`calibrated: false` — pilot thresholds, not calibrated against outcomes and not claimed as final
defaults:

| Requirement | Value |
|---|---|
| Merit score | ≥ 85 |
| ECI | ≥ 80 |
| Gates | all `PASS` |
| Critical criteria | rating ≥ 4 |
| Sensitivity stability | ≥ 80% of scenarios keep the same leader |

## 5. Sensitivity scenarios

Five deterministic scenarios re-weight the same ratings: `baseline`,
`gap_and_originality_emphasised` (originality, research_gap ×1.5),
`evidence_and_method_emphasised`, `fit_and_venue_emphasised`,
`legal_significance_emphasised`. Stability is the share of scenarios whose leader equals the
baseline leader; the rank endpoint reports per-scenario leaders and whether the leader is stable.

## 6. Integrity rules

- The deterministic engine computes `merit_score`, ECI, gate outcomes and the recommendation.
  The LLM or the caller never sets scores or gates; a caller-supplied `merit_score` or `outcome`
  is refused with `422` (asserted in the qualification spine tests and mirrored in the frontend
  test which checks the posted template omits both keys).
- Only a named human records the qualification decision (`REVIEWED_CONFIRMED` /
  `REVIEWED_OVERRIDDEN`); a machine actor is refused with 403.
- The UI presents the weights, gates and thresholds from the live rubric rather than hardcoding
  them; the page screenshot (`screenshots/03-qualification-centre.png`) shows merit floor 85 and
  ECI floor 80.

## 7. Benchmark evidence

The deterministic scenario set (strong candidate, pre-empted false novelty, critical restricted
source, conflicting/historical authority, etc.) is exercised in `tests/test_growth_spine.py` and
the existing backend suite. Observed results in this pass:

- `pytest` full run-set: **1431 collected = 1429 passed + 1 skipped + 1 xfailed across 56
  modules**, 0 failures, 0 errors, 2 non-passing (backend-only excluding the 28 legacy UI cases:
  1403 collected / 1401 passed + 2 non-passing) (re-measured
  2026-12-20 after LRAI-TST-007 added the rights-lifecycle critical module and three prompt-channel
  cases; the prior LRAI-TST-006 tree measured 1425; earlier 1422
  after LRAI-REL-002, which added six permanent end-to-end journeys including the
  restricted-source and pre-empted-candidate rejection scenarios; earlier 1416 after
  LRAI-REL-001, LRAI-PRD-008 and LRAI-TST-002; see `14_TEST_REPORT.md`).
- A caller attempt to post scores/outcome is rejected (422) — covered by backend tests; the
  frontend template test asserts no score/outcome keys are sent.
- No production calibration dataset exists; thresholds remain explicitly `PILOT` and
  `calibrated: false`.
