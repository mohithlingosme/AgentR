"""ROQE — Research Opportunity Qualification Engine (deterministic core).

Everything that decides a score or a gate lives here as pure functions over plain data:

* eight non-compensatory gates (G1–G8): a FAIL anywhere fails the candidate, and an
  INDETERMINATE or HOLD gate can never be compensated by a high merit score;
* nine criteria rated 0–5 with fixed integer weights summing to 100, so
  ``MeritScore = sum(w_j * rating_j / 5)`` on a 0–100 scale, computed in one place;
* six ECI components with weights 25/25/15/15/10/10 against a threshold of 80;
* a pilot threshold profile (MeritScore ≥ 85, all gates PASS, four critical criteria ≥ 4,
  no disqualifying issue, top candidate stable in ≥ 80 % of sensitivity scenarios);
* deterministic sensitivity scenarios that re-weight the same ratings.

No language model is called here and none may pass a score or gate into this module: the service
layer always calls :func:`assess`, which derives every number from the stored ratings.
"""
from __future__ import annotations

from typing import Any

RUBRIC_VERSION = "roqe-rubric-1.0"
THRESHOLDS_VERSION = "roqe-thresholds-1.0-pilot"
ENGINE_VERSION = "roqe-engine-1.0"

#: (key, label, weight, critical). Weights are integers that sum to 100.
CRITERIA: tuple[tuple[str, str, int, bool], ...] = (
    ("originality", "Originality", 12, True),
    ("research_gap", "Clarity and weight of the research gap", 18, True),
    ("evidence_accessibility", "Evidence accessibility", 18, True),
    ("method_feasibility", "Methodological feasibility", 14, True),
    ("legal_significance", "Legal significance", 8, False),
    ("scholarly_contribution", "Scholarly contribution", 10, False),
    ("timeliness", "Timeliness and relevance", 8, False),
    ("researcher_fit", "Researcher fit", 7, False),
    ("venue_fit", "Publication venue fit", 5, False),
)
CRITERIA_BY_KEY = {key: {"label": label, "weight": weight, "critical": critical}
                   for key, label, weight, critical in CRITERIA}
assert sum(c[2] for c in CRITERIA) == 100

GATES: tuple[tuple[str, str], ...] = (
    ("G1", "Profile fit"),
    ("G2", "Originality not pre-empted"),
    ("G3", "Identifiable research gap"),
    ("G4", "Critical evidence lawfully accessible"),
    ("G5", "Method feasible without fabrication"),
    ("G6", "Legal grounding locatable and verifiable"),
    ("G7", "Scope feasible within time and budget"),
    ("G8", "No disqualifying integrity, ethics or funding issue"),
)
GATE_CODES = tuple(code for code, _ in GATES)
GATE_OUTCOMES = ("PASS", "FAIL", "INDETERMINATE", "HOLD")

#: (key, label, weight). Weights sum to 100.
ECI_COMPONENTS: tuple[tuple[str, str, int], ...] = (
    ("authority_quality", "Quality and hierarchy of legal authority", 25),
    ("evidence_strength", "Strength and directness of evidence", 25),
    ("jurisdictional_fit", "Fit with the governing jurisdiction", 15),
    ("methodological_rigour", "Rigour of the chosen method", 15),
    ("source_accessibility", "Lawful accessibility of critical sources", 10),
    ("originality_support", "Support for the claimed originality", 10),
)
assert sum(c[2] for c in ECI_COMPONENTS) == 100

THRESHOLD_PROFILES: dict[str, dict[str, Any]] = {
    "PILOT": {
        "version": THRESHOLDS_VERSION,
        "calibrated": False,
        "merit_min": 85.0,
        "eci_min": 80.0,
        "require_all_gates_pass": True,
        "critical_criteria_min_rating": 4,
        "min_sensitivity_stability": 0.8,
        "note": "Pilot thresholds; not calibrated against outcomes and not claimed as final defaults.",
    },
}

#: Sensitivity scenarios: deterministic re-weightings of the same ratings. Each maps criterion
#: key → multiplier; the engine renormalises to 100 so the score stays on the same 0–100 scale.
SENSITIVITY_SCENARIOS: tuple[dict[str, Any], ...] = (
    {"name": "baseline", "weights": {}},
    {"name": "gap_and_originality_emphasised", "weights": {"originality": 1.5, "research_gap": 1.5}},
    {"name": "evidence_and_method_emphasised",
     "weights": {"evidence_accessibility": 1.5, "method_feasibility": 1.5}},
    {"name": "fit_and_venue_emphasised", "weights": {"researcher_fit": 1.5, "venue_fit": 1.5}},
    {"name": "legal_significance_emphasised", "weights": {"legal_significance": 1.5, "timeliness": 1.5}},
)


class QualificationInputError(ValueError):
    """Raised when an assessment payload is incomplete or out of range."""


def _round2(value: float) -> float:
    return round(float(value) + 0.0, 2)


def merit_score(ratings: dict[str, float], weights: dict[str, float] | None = None) -> float:
    """``100 * sum(w_j * rating_j / 5)`` with weights normalised to sum to 100."""
    effective = {}
    for key, meta in CRITERIA_BY_KEY.items():
        mult = float((weights or {}).get(key, 1.0))
        effective[key] = meta["weight"] * mult
    total_weight = sum(effective.values())
    if total_weight <= 0:
        return 0.0
    raw = sum(effective[key] * float(ratings[key]) / 5.0 for key in CRITERIA_BY_KEY)
    return _round2(100.0 * raw / total_weight)


def eci_score(components: dict[str, float]) -> tuple[float, dict[str, Any]]:
    """Weighted ECI over six 0–100 component scores. Any missing component leaves ECI incomplete."""
    detail: dict[str, Any] = {}
    weighted = 0.0
    missing: list[str] = []
    for key, label, weight in ECI_COMPONENTS:
        value = components.get(key)
        if value is None:
            missing.append(key)
            detail[key] = {"label": label, "weight": weight, "score": None}
            continue
        score = float(value)
        if not 0.0 <= score <= 100.0:
            raise QualificationInputError(f"ECI component {key!r} must be within 0..100, got {score}")
        weighted += weight * score / 100.0
        detail[key] = {"label": label, "weight": weight, "score": _round2(score)}
    return _round2(weighted), {"components": detail, "missing": missing, "complete": not missing}


def combine_gates(gates: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Non-compensatory gate combination: FAIL > HOLD > INDETERMINATE > PASS."""
    by_code = {}
    for gate in gates:
        code = str(gate.get("code", "")).upper()
        outcome = str(gate.get("outcome", "")).upper()
        if outcome not in GATE_OUTCOMES:
            raise QualificationInputError(f"gate {code!r} has unknown outcome {outcome!r}")
        by_code[code] = outcome
    missing = [code for code in GATE_CODES if code not in by_code]
    if missing:
        raise QualificationInputError(f"gates missing: {', '.join(missing)}")
    blocking = [code for code in GATE_CODES if by_code[code] in ("HOLD", "INDETERMINATE")]
    failed = [code for code in GATE_CODES if by_code[code] == "FAIL"]
    if failed:
        return "FAIL", failed
    if any(by_code[c] == "HOLD" for c in GATE_CODES):
        return "HOLD", blocking
    if any(by_code[c] == "INDETERMINATE" for c in GATE_CODES):
        return "INDETERMINATE", blocking
    return "PASS", []


def scenario_scores(ratings: dict[str, float]) -> dict[str, float]:
    return {scenario["name"]: merit_score(ratings, scenario["weights"])
            for scenario in SENSITIVITY_SCENARIOS}


def assess(
    *,
    gates: list[dict[str, Any]],
    criteria: dict[str, dict[str, Any]],
    eci_components: dict[str, float],
    disqualifying: list[str] | None = None,
    threshold_profile: str = "PILOT",
) -> dict[str, Any]:
    """Compute the full qualification result from ratings and gate findings.

    ``criteria`` maps each rubric key to ``{rating, rationale, counterargument, uncertainty,
    sources}``. The caller (service layer) persists these fields verbatim; scores and gate states
    are only ever the values returned here.
    """
    profile = THRESHOLD_PROFILES.get(threshold_profile)
    if profile is None:
        raise QualificationInputError(f"unknown threshold profile {threshold_profile!r}")
    if set(criteria) != set(CRITERIA_BY_KEY):
        missing = sorted(set(CRITERIA_BY_KEY) - set(criteria))
        extra = sorted(set(criteria) - set(CRITERIA_BY_KEY))
        raise QualificationInputError(f"criteria mismatch: missing={missing} extra={extra}")

    ratings: dict[str, float] = {}
    scored: list[dict[str, Any]] = []
    for key, label, weight, critical in CRITERIA:
        entry = criteria[key] or {}
        rating = entry.get("rating")
        if isinstance(rating, bool) or not isinstance(rating, (int, float)):
            raise QualificationInputError(f"criterion {key!r} needs a numeric rating 0..5")
        if not 0 <= float(rating) <= 5:
            raise QualificationInputError(f"criterion {key!r} rating must be within 0..5")
        if float(rating) != int(rating):
            raise QualificationInputError(f"criterion {key!r} rating must be a whole number 0..5")
        ratings[key] = float(rating)
        scored.append({
            "criterion": key, "label": label, "weight": weight, "critical": critical,
            "rating": int(rating), "weighted_contribution": _round2(weight * float(rating) / 5.0),
            "rationale": str(entry.get("rationale") or ""),
            "counterargument": str(entry.get("counterargument") or ""),
            "uncertainty": str(entry.get("uncertainty") or ""),
            "sources": list(entry.get("sources") or []),
            "assessor_role": str(entry.get("assessor_role") or "QUALIFICATION_ENGINE"),
            "model_version": str(entry.get("model_version") or ENGINE_VERSION),
        })

    issues = [str(x) for x in (disqualifying or []) if str(x).strip()]
    normalised_gates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for gate in gates:
        code = str(gate.get("code", "")).upper()
        if code not in GATE_CODES:
            raise QualificationInputError(f"unknown gate {code!r}")
        if code in seen:
            raise QualificationInputError(f"duplicate gate {code!r}")
        seen.add(code)
        normalised_gates.append({
            "code": code,
            "name": dict(GATES)[code],
            "outcome": str(gate.get("outcome", "")).upper(),
            "rationale": str(gate.get("rationale") or ""),
            "counterargument": str(gate.get("counterargument") or ""),
            "uncertainty": str(gate.get("uncertainty") or ""),
            "sources": list(gate.get("sources") or []),
            "locators": list(gate.get("locators") or []),
            "assessor_role": str(gate.get("assessor_role") or "QUALIFICATION_ENGINE"),
            "model_version": str(gate.get("model_version") or ENGINE_VERSION),
        })
    # A disqualifying issue is itself a G8 FAIL; it cannot be overridden by a supplied PASS.
    if issues:
        for gate in normalised_gates:
            if gate["code"] == "G8":
                gate["outcome"] = "FAIL"
                gate["rationale"] = (gate["rationale"] + "; " if gate["rationale"] else "") + \
                    "disqualifying issue recorded: " + "; ".join(issues)
    gate_outcome, blocking = combine_gates(normalised_gates)

    merit = merit_score(ratings)
    eci, eci_detail = eci_score(eci_components)
    critical_ratings = {key: int(ratings[key]) for key, _l, _w, critical in CRITERIA if critical}
    critical_ok = all(r >= int(profile["critical_criteria_min_rating"])
                      for r in critical_ratings.values())

    scenarios = scenario_scores(ratings)

    reasons: list[str] = []
    if gate_outcome != "PASS":
        reasons.append(f"gate outcome {gate_outcome} (blocking: {', '.join(blocking)})")
    if issues:
        reasons.append("disqualifying issue: " + "; ".join(issues))
    if merit < float(profile["merit_min"]):
        reasons.append(f"merit score {merit} below threshold {profile['merit_min']}")
    if not eci_detail["complete"]:
        reasons.append("ECI incomplete: " + ", ".join(eci_detail["missing"]))
    elif eci < float(profile["eci_min"]):
        reasons.append(f"ECI {eci} below threshold {profile['eci_min']}")
    if not critical_ok:
        low = [k for k, v in critical_ratings.items()
               if v < int(profile["critical_criteria_min_rating"])]
        reasons.append("critical criteria below minimum: " + ", ".join(low))

    # Pass/fail is fully determined at the candidate level; the stability test is applied when a
    # batch of candidates is ranked (see ``rank_candidates``). A single candidate is judged
    # provisionally PASS only if it clears every other threshold.
    outcome = "PASS" if not reasons else ("FAIL" if (gate_outcome == "FAIL" or issues) else "HOLD")
    return {
        "rubric_version": RUBRIC_VERSION,
        "thresholds_version": profile["version"],
        "threshold_profile": threshold_profile,
        "calibrated": bool(profile["calibrated"]),
        "gates": normalised_gates,
        "gate_outcome": gate_outcome,
        "blocking_gates": blocking,
        "merit_score": merit,
        "eci_score": eci,
        "eci_components": eci_detail,
        "critical_criteria": critical_ratings,
        "critical_criteria_ok": critical_ok,
        "disqualifying": issues,
        "scenarios": scenarios,
        "outcome": outcome,
        "outcome_reason": "; ".join(reasons) if reasons else (
            "all gates PASS, merit and ECI above threshold, critical criteria met"),
        "computed_by": "DETERMINISTIC",
        "engine_version": ENGINE_VERSION,
    }


def rank_candidates(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """Rank assessed candidates and measure whether the leader is stable across scenarios.

    ``entries`` are ``{candidate_id, outcome, merit_score, scenarios}`` as returned by
    :func:`assess` (with ``candidate_id`` added). Only entries whose ``outcome`` is PASS are
    eligible to lead; a candidate that fails any threshold is never ranked above one that passes.
    """
    profile = THRESHOLD_PROFILES["PILOT"]
    eligible = [e for e in entries if e.get("outcome") == "PASS"]
    ranked = sorted(
        eligible,
        key=lambda e: (-float(e.get("merit_score", 0.0)), str(e.get("candidate_id"))),
    )
    if not ranked:
        return {
            "leading_candidate_id": None,
            "outcome": "NO_QUALIFIED_CANDIDATE",
            "stability": 0.0,
            "stable": False,
            "scenario_winners": {},
            "ranking": [],
            "thresholds_version": profile["version"],
        }
    leader = str(ranked[0]["candidate_id"])
    scenario_winners: dict[str, str | None] = {}
    stable_count = 0
    for scenario in SENSITIVITY_SCENARIOS:
        name = scenario["name"]
        best = max(eligible, key=lambda e: (float((e.get("scenarios") or {}).get(name, 0.0)),
                                            -float(e.get("merit_score", 0.0))))
        winner = str(best["candidate_id"])
        scenario_winners[name] = winner
        if winner == leader:
            stable_count += 1
    stability = round(stable_count / len(SENSITIVITY_SCENARIOS), 4)
    stable = stability >= float(profile["min_sensitivity_stability"])
    return {
        "leading_candidate_id": leader,
        "outcome": "PASS" if stable else "HOLD",
        "stability": stability,
        "stable": stable,
        "scenario_winners": scenario_winners,
        "ranking": [str(e["candidate_id"]) for e in ranked],
        "thresholds_version": profile["version"],
        "reason": (
            f"leader stable in {stable_count}/{len(SENSITIVITY_SCENARIOS)} sensitivity scenarios"
            + ("" if stable else " — below the 80% stability requirement; held for review")
        ),
    }
