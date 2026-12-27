"""ROQE persistence and human decisions around it.

Scores and gates are only ever computed by :mod:`legalresearch.qualification.roqe`. This module
stores the inputs (ratings, rationale, counterargument, uncertainty, sources, locators) beside the
computed result, and records human review and decisions in separate rows that never rewrite the
computed number.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now
from legalresearch.opportunities.service import _event
from legalresearch.qualification import roqe

_HUMAN_STATES = ("REVIEWED_CONFIRMED", "REVIEWED_OVERRIDDEN")
_DECISIONS = ("QUALIFY", "HOLD", "REJECT")


class DecisionRefused(PermissionError):
    """A machine-shaped actor attempted a human-only qualification decision."""


def _require_human(actor: str, actor_kind: str) -> None:
    if not str(actor or "").strip() or str(actor_kind).upper() != "USER":
        raise DecisionRefused("qualification decisions need a named human actor")


def assess_candidate(
    session: Session,
    candidate_id: int,
    payload: dict[str, Any],
    *,
    actor: str = "",
    actor_kind: str = "SYSTEM",
    threshold_profile: str = "PILOT",
) -> dict[str, Any]:
    """Compute and persist an assessment. Any score or gate in ``payload`` is ignored."""
    cand = session.get(models.ResearchCandidate, candidate_id)
    if cand is None:
        raise ValueError(f"candidate {candidate_id} does not exist")
    clean = {
        "gates": payload.get("gates") or [],
        "criteria": payload.get("criteria") or {},
        "eci_components": payload.get("eci_components") or {},
        "disqualifying": payload.get("disqualifying") or [],
    }
    result = roqe.assess(threshold_profile=threshold_profile, **clean)
    digest = hashlib.sha256(json.dumps(clean, sort_keys=True, default=str).encode()).hexdigest()
    assessment = models.QualificationAssessment(
        candidate_id=cand.id,
        rubric_version=result["rubric_version"],
        thresholds_version=result["thresholds_version"],
        threshold_profile=result["threshold_profile"],
        gates=result["gates"],
        gate_outcome=result["gate_outcome"],
        merit_score=result["merit_score"],
        eci_score=result["eci_score"],
        eci_components=result["eci_components"],
        critical_criteria_ok=result["critical_criteria_ok"],
        sensitivity={"scenarios": result["scenarios"], "calibrated": result["calibrated"]},
        disqualifying=result["disqualifying"],
        outcome=result["outcome"],
        outcome_reason=result["outcome_reason"],
        inputs_hash=digest,
        computed_by="DETERMINISTIC",
        assessor_role="QUALIFICATION_ENGINE",
        model_version=roqe.ENGINE_VERSION,
        tool_version=roqe.ENGINE_VERSION,
    )
    session.add(assessment)
    session.flush()
    for row in result["gates"]:
        for src in row.get("sources") or []:
            if isinstance(src, dict):
                session.add(models.QualificationEvidence(
                    assessment_id=assessment.id, gate_code=row["code"],
                    source_ref=str(src.get("source_ref") or src.get("url") or "")[:512],
                    locator=str(src.get("locator") or "")[:512],
                    excerpt=str(src.get("excerpt") or ""),
                    supports=bool(src.get("supports", row["outcome"] == "PASS")),
                    note=str(src.get("note") or ""),
                ))
    scored = []
    for entry in result.get("criteria_list") or _scored_from_result(result, clean["criteria"]):
        scored.append(entry)
    for entry in scored:
        session.add(models.QualificationCriterionScore(
            assessment_id=assessment.id,
            criterion=entry["criterion"], rating=entry["rating"], weight=entry["weight"],
            weighted_contribution=entry["weighted_contribution"],
            rationale=entry["rationale"], counterargument=entry["counterargument"],
            uncertainty=entry["uncertainty"], sources=entry["sources"],
            assessor_role=entry["assessor_role"], model_version=entry["model_version"],
        ))
    previous = cand.status
    cand.status = {"PASS": "QUALIFIED", "FAIL": "FAILED"}.get(result["outcome"], "HELD")
    _event(session, opportunity_id=cand.opportunity_id, candidate_id=cand.id,
           event_type="QUALIFICATION_ASSESSED", from_state=previous, to_state=cand.status,
           actor=actor, actor_kind=actor_kind,
           detail={"assessment_id": assessment.id, "outcome": result["outcome"],
                   "merit_score": result["merit_score"], "eci_score": result["eci_score"]})
    session.flush()
    return assessment_view(session, assessment)


def _scored_from_result(result: dict[str, Any], criteria: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for key, _label, weight, _critical in roqe.CRITERIA:
        entry = criteria.get(key) or {}
        rating = int(entry["rating"])
        out.append({
            "criterion": key, "rating": rating, "weight": weight,
            "weighted_contribution": round(weight * rating / 5.0, 2),
            "rationale": str(entry.get("rationale") or ""),
            "counterargument": str(entry.get("counterargument") or ""),
            "uncertainty": str(entry.get("uncertainty") or ""),
            "sources": list(entry.get("sources") or []),
            "assessor_role": str(entry.get("assessor_role") or "QUALIFICATION_ENGINE"),
            "model_version": str(entry.get("model_version") or roqe.ENGINE_VERSION),
        })
    return out


def assessment_view(session: Session, row: models.QualificationAssessment) -> dict[str, Any]:
    scores = session.scalars(select(models.QualificationCriterionScore).where(
        models.QualificationCriterionScore.assessment_id == row.id)).all()
    evidence = session.scalars(select(models.QualificationEvidence).where(
        models.QualificationEvidence.assessment_id == row.id)).all()
    return {
        "id": row.id, "candidate_id": row.candidate_id,
        "rubric_version": row.rubric_version, "thresholds_version": row.thresholds_version,
        "threshold_profile": row.threshold_profile,
        "calibrated": bool((row.sensitivity or {}).get("calibrated", False)),
        "gates": row.gates, "gate_outcome": row.gate_outcome,
        "merit_score": row.merit_score, "eci_score": row.eci_score,
        "eci_components": row.eci_components, "critical_criteria_ok": row.critical_criteria_ok,
        "scenarios": (row.sensitivity or {}).get("scenarios", {}),
        "disqualifying": row.disqualifying, "outcome": row.outcome,
        "outcome_reason": row.outcome_reason, "inputs_hash": row.inputs_hash,
        "computed_by": row.computed_by, "assessor_role": row.assessor_role,
        "model_version": row.model_version, "tool_version": row.tool_version,
        "human_review_state": row.human_review_state, "reviewed_by": row.reviewed_by,
        "reviewed_by_kind": row.reviewed_by_kind, "reviewed_at": row.reviewed_at,
        "review_note": row.review_note, "created_at": row.created_at,
        "criteria": [
            {"criterion": s.criterion, "rating": s.rating, "weight": s.weight,
             "weighted_contribution": s.weighted_contribution, "rationale": s.rationale,
             "counterargument": s.counterargument, "uncertainty": s.uncertainty,
             "sources": s.sources, "assessor_role": s.assessor_role,
             "model_version": s.model_version, "human_review_state": s.human_review_state}
            for s in scores
        ],
        "evidence": [
            {"gate_code": e.gate_code, "source_ref": e.source_ref, "locator": e.locator,
             "excerpt": e.excerpt, "supports": e.supports, "note": e.note}
            for e in evidence
        ],
    }


def latest_assessment(session: Session, candidate_id: int) -> dict[str, Any] | None:
    row = session.scalar(
        select(models.QualificationAssessment)
        .where(models.QualificationAssessment.candidate_id == candidate_id)
        .order_by(models.QualificationAssessment.id.desc())
    )
    return assessment_view(session, row) if row is not None else None


def review_assessment(
    session: Session, assessment_id: int, *, state: str, actor: str, actor_kind: str,
    note: str = "",
) -> dict[str, Any]:
    """A human marks an assessment reviewed. The computed score is never altered here."""
    _require_human(actor, actor_kind)
    state = str(state).upper()
    if state not in _HUMAN_STATES:
        raise ValueError(f"review state must be one of {', '.join(_HUMAN_STATES)}")
    row = session.get(models.QualificationAssessment, assessment_id)
    if row is None:
        raise ValueError(f"assessment {assessment_id} does not exist")
    row.human_review_state = state
    row.reviewed_by = actor[:120]
    row.reviewed_by_kind = "USER"
    row.reviewed_at = utc_now()
    row.review_note = note[:2000]
    session.flush()
    return assessment_view(session, row)


def decide(
    session: Session, candidate_id: int, *, decision: str, actor: str, actor_kind: str,
    reason: str = "", assessment_id: int | None = None,
) -> dict[str, Any]:
    """Record a human decision on a candidate. Does not create a project (see commit)."""
    _require_human(actor, actor_kind)
    decision = str(decision).upper()
    if decision not in _DECISIONS:
        raise ValueError(f"decision must be one of {', '.join(_DECISIONS)}")
    cand = session.get(models.ResearchCandidate, candidate_id)
    if cand is None:
        raise ValueError(f"candidate {candidate_id} does not exist")
    if assessment_id is None:
        latest = session.scalar(
            select(models.QualificationAssessment)
            .where(models.QualificationAssessment.candidate_id == cand.id)
            .order_by(models.QualificationAssessment.id.desc()))
        assessment_id = latest.id if latest is not None else None
    row = models.QualificationDecision(
        candidate_id=cand.id, assessment_id=assessment_id, decision=decision,
        reason=reason[:2000], decided_by=actor[:120], decided_by_kind="USER",
    )
    session.add(row)
    previous = cand.status
    cand.status = {"QUALIFY": "QUALIFIED", "HOLD": "HELD", "REJECT": "REJECTED"}[decision]
    _event(session, opportunity_id=cand.opportunity_id, candidate_id=cand.id,
           event_type="QUALIFICATION_DECIDED", from_state=previous, to_state=cand.status,
           actor=actor, actor_kind="USER", detail={"decision": decision, "reason": reason[:500]})
    session.flush()
    return {"id": row.id, "candidate_id": cand.id, "assessment_id": assessment_id,
            "decision": decision, "reason": row.reason, "decided_by": row.decided_by,
            "decided_by_kind": row.decided_by_kind, "decided_at": row.decided_at,
            "candidate_status": cand.status}


def rank(session: Session, candidate_ids: list[int] | None = None) -> dict[str, Any]:
    """Rank candidates by their latest PASS assessment and test leader stability."""
    q = select(models.ResearchCandidate)
    if candidate_ids:
        q = q.where(models.ResearchCandidate.id.in_(candidate_ids))
    candidates = session.scalars(q).all()
    entries: list[dict[str, Any]] = []
    for cand in candidates:
        row = session.scalar(
            select(models.QualificationAssessment)
            .where(models.QualificationAssessment.candidate_id == cand.id)
            .order_by(models.QualificationAssessment.id.desc()))
        if row is None:
            continue
        entries.append({
            "candidate_id": cand.candidate_code, "candidate_pk": cand.id,
            "outcome": row.outcome, "merit_score": row.merit_score,
            "scenarios": (row.sensitivity or {}).get("scenarios", {}),
            "title": cand.title,
        })
    outcome = roqe.rank_candidates(entries)
    titles = {e["candidate_id"]: e["title"] for e in entries}
    return {
        **outcome,
        "leading_candidate_title": titles.get(outcome["leading_candidate_id"] or ""),
        "considered": len(entries),
        "eligible": len(outcome["ranking"]),
    }
