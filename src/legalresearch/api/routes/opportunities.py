"""Opportunity Register, the three intake engines, candidates and ROQE qualification.

The API never lets a caller supply a score, a gate outcome or a project. Assessment inputs are
stored beside the deterministic engine's result, and only a named human commits a candidate to a
project.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes._growth import not_found, refusal
from legalresearch.db import models
from legalresearch.opportunities import service as opp_service
from legalresearch.qualification import roqe
from legalresearch.qualification import service as qual_service
from legalresearch.services import profile as profile_service
from legalresearch.services import profile_versions

router = APIRouter(tags=["opportunities"])


# ------------------------------------------------------------------------------ bodies


class DiscoverBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    extra_signals: list[dict[str, Any]] | None = None


class ExternalDiscoverBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    items: list[dict[str, Any]] = Field(default_factory=list)
    profile_version: int | None = None


class IntakeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    title: str = Field(min_length=1, max_length=500)
    description: str = ""
    opportunity_type: str = "RESEARCH_TOPIC"
    jurisdiction: str = ""
    discipline: str = ""
    organiser: str = ""
    deadline: str | None = None
    canonical_url: str | None = None
    doi: str | None = None
    call_number: str | None = None
    source_kind: str = "user_initiated"
    external_id: str | None = None
    identifier: str | None = None
    url: str | None = None
    problem_statement: str = ""
    research_question: str = ""
    methodology: str = ""
    notes: str = ""


class StateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    state: str


class AttachCandidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    title: str = ""
    profile_version: int | None = None


class CommitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    confirm_title: str = ""
    code: str = ""
    note: str = ""


class AssessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    gates: list[dict[str, Any]]
    criteria: dict[str, dict[str, Any]]
    eci_components: dict[str, Any] = Field(default_factory=dict)
    disqualifying: list[str] = Field(default_factory=list)
    threshold_profile: str = "PILOT"


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    state: str
    note: str = ""


class DecideBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    decision: str
    reason: str = ""
    assessment_id: int | None = None


# ---------------------------------------------------------------------------- helpers


def _current_profile_version(session: Session, actor: str) -> models.ResearchProfileVersion:
    view = profile_service.view(session)
    version = int(view.get("version") or 0)
    row = profile_versions.get_version(session, version) if version > 0 else None
    if row is not None:
        return row
    if version <= 0:
        view = profile_service.save(session, {}, actor=actor,
                                    change_note="initial snapshot at first discovery run")
        version = int(view.get("version") or 0)
    row = profile_versions.get_version(session, version)
    if row is None:
        snap = dict(view["profile"])
        for key in ("username", "version", "updated_by", "updated_at"):
            snap.pop(key, None)
        row = profile_versions.record(session, version=version, snapshot=snap,
                                      source="discovery_snapshot", actor=actor)
    return row


def _profile_version_by_version(session: Session, version: int | None
                                ) -> models.ResearchProfileVersion | None:
    if version is None:
        return None
    row = profile_versions.get_version(session, int(version))
    if row is None:
        not_found("profile version", version)
    return row


# ------------------------------------------------------------------- discovery engines


@router.post("/opportunities/discover",
             summary="Engine A: discover research opportunities from the saved profile")
def discover_from_profile(
    body: DiscoverBody, request: Request, session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        pv = _current_profile_version(session, actor)
        out = opp_service.run_profile_discovery(
            session, profile_version=pv, extra_signals=body.extra_signals,
            actor=actor, actor_kind=actor_kind,
        )
    except Exception as exc:  # noqa: BLE001 - mapped to the refusal envelope
        return refusal(exc, request, session)
    out["profile_version"] = pv.version
    out["note"] = ("opportunities are candidate topics for human review; no project was created")
    return out


@router.post("/opportunities/external",
             summary="Engine B: register external CFPs, conferences, grants and consultancies")
def discover_external(
    body: ExternalDiscoverBody, request: Request, session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        pv = _profile_version_by_version(session, body.profile_version)
        out = opp_service.run_external_discovery(
            session, items=body.items, profile_version=pv, actor=actor, actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    out["note"] = ("opportunities are registered with their provenance; no project was created")
    return out


@router.post("/opportunities/intake",
             summary="Engine C: register a user-initiated topic or call as intake")
def user_initiated_intake(
    body: IntakeBody, request: Request, session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    payload = body.model_dump(exclude={"actor"}, exclude_none=True)
    try:
        out = opp_service.user_intake(session, payload, actor=actor, actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    out["note"] = ("intake was recorded as an opportunity and a candidate; the candidate needs "
                   "human topic approval before any research project exists")
    return out


# --------------------------------------------------------------------- discovery runs


@router.get("/opportunities/discovery-runs", summary="Durable discovery runs")
def list_discovery_runs(
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(
        select(models.DiscoveryRun).order_by(models.DiscoveryRun.id.desc()).limit(limit)).all()
    return {"runs": [opp_service.discovery_run_view(r) for r in rows], "count": len(rows)}


@router.get("/opportunities/discovery-runs/{run_id}", summary="One discovery run")
def get_discovery_run(run_id: int, session: Session = Depends(deps.db_session)) -> dict:
    run = session.get(models.DiscoveryRun, run_id)
    if run is None:
        not_found("discovery run", run_id)
    return opp_service.discovery_run_view(run)


# ------------------------------------------------------------------------ candidates


@router.get("/opportunities/candidates", summary="Research candidates")
def list_candidates(
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(deps.db_session),
) -> dict:
    q = select(models.ResearchCandidate).order_by(models.ResearchCandidate.id.desc()).limit(limit)
    if status:
        q = q.where(models.ResearchCandidate.status == status.upper())
    rows = session.scalars(q).all()
    return {"candidates": [opp_service.candidate_view(c) for c in rows], "count": len(rows)}


@router.get("/opportunities/candidates/{candidate_id}", summary="One research candidate")
def get_candidate(candidate_id: int, session: Session = Depends(deps.db_session)) -> dict:
    cand = session.get(models.ResearchCandidate, candidate_id)
    if cand is None:
        not_found("candidate", candidate_id)
    out = opp_service.candidate_view(cand)
    out["latest_assessment"] = qual_service.latest_assessment(session, cand.id)
    return out


@router.post("/opportunities/candidates/{candidate_id}/commit",
             summary="Human topic approval: commit a qualified candidate to a new project")
def commit_candidate(
    candidate_id: int, body: CommitBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        out = opp_service.commit_candidate_to_project(
            session, candidate_id, actor=actor, actor_kind=actor_kind,
            note=body.note, confirm_title=body.confirm_title, code=body.code,
        )
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    out["note"] = ("a project was created with a draft Research Charter pinned to the approved "
                   "candidate; the charter needs human approval before research iterations start")
    return out


@router.post("/opportunities/candidates/{candidate_id}/decision",
             summary="Human qualification decision (QUALIFY, HOLD or REJECT)")
def decide_candidate(
    candidate_id: int, body: DecideBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        out = qual_service.decide(
            session, candidate_id, decision=body.decision, actor=actor, actor_kind=actor_kind,
            reason=body.reason, assessment_id=body.assessment_id,
        )
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return out


# ---------------------------------------------------------------------- opportunities


@router.get("/opportunities", summary="The Opportunity Register")
def list_opportunities(
    status: str | None = Query(default=None),
    engine: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(deps.db_session),
) -> dict:
    q = select(models.Opportunity).order_by(models.Opportunity.id.desc()).limit(limit)
    if status:
        q = q.where(models.Opportunity.status == status.upper())
    if engine:
        q = q.where(models.Opportunity.intake_engine == engine.upper())
    rows = session.scalars(q).all()
    return {"opportunities": [opp_service.opportunity_view(o) for o in rows], "count": len(rows),
            "intake_engines": list(opp_service.INTAKE_ENGINES)}


@router.get("/opportunities/{opportunity_id}", summary="One opportunity with sources and candidates")
def get_opportunity(opportunity_id: int, session: Session = Depends(deps.db_session)) -> dict:
    opp = session.get(models.Opportunity, opportunity_id)
    if opp is None:
        not_found("opportunity", opportunity_id)
    sources = session.scalars(select(models.OpportunitySource).where(
        models.OpportunitySource.opportunity_id == opp.id)).all()
    cands = session.scalars(select(models.ResearchCandidate).where(
        models.ResearchCandidate.opportunity_id == opp.id)).all()
    out = opp_service.opportunity_view(opp, sources=list(sources))
    out["candidates"] = [opp_service.candidate_view(c) for c in cands]
    events = session.scalars(select(models.OpportunityPipelineEvent).where(
        models.OpportunityPipelineEvent.opportunity_id == opp.id).order_by(
        models.OpportunityPipelineEvent.id)).all()
    out["events"] = [opp_service.pipeline_event_view(e) for e in events]
    return out


@router.post("/opportunities/{opportunity_id}/candidates",
             summary="Attach a research candidate to an opportunity")
def attach_candidate(
    opportunity_id: int, body: AttachCandidateBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        opp = session.get(models.Opportunity, opportunity_id)
        if opp is None:
            not_found("opportunity", opportunity_id)
        pv = _profile_version_by_version(session, body.profile_version)
        cand = opp_service.attach_candidate_from_opportunity(
            session, opportunity_id, profile_version=pv, actor=actor,
            actor_kind=actor_kind, title=body.title)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"candidate": opp_service.candidate_view(cand)}


@router.post("/opportunities/{opportunity_id}/state", summary="Change an opportunity's pipeline state")
def change_opportunity_state(
    opportunity_id: int, body: StateBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        opp = opp_service.set_opportunity_state(
            session, opportunity_id, body.state, actor=actor, actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"opportunity": opp_service.opportunity_view(opp)}


# ----------------------------------------------------------------------- qualification


@router.get("/qualification/rubric", summary="ROQE rubric, gates, ECI components and thresholds")
def qualification_rubric() -> dict:
    return {
        "rubric_version": roqe.RUBRIC_VERSION,
        "thresholds_version": roqe.THRESHOLDS_VERSION,
        "engine_version": roqe.ENGINE_VERSION,
        "criteria": [
            {"key": k, "label": label, "weight": w, "critical": crit}
            for k, label, w, crit in roqe.CRITERIA
        ],
        "gates": [{"code": c, "name": n} for c, n in roqe.GATES],
        "gate_outcomes": list(roqe.GATE_OUTCOMES),
        "eci_components": [{"key": k, "label": label, "weight": w}
                           for k, label, w in roqe.ECI_COMPONENTS],
        "threshold_profiles": roqe.THRESHOLD_PROFILES,
        "sensitivity_scenarios": [s["name"] for s in roqe.SENSITIVITY_SCENARIOS],
        "note": ("scores and gate outcomes are computed by the deterministic engine; a caller "
                 "cannot set them. Thresholds are pilot values and are not final defaults until "
                 "calibrated."),
    }


@router.get("/qualification/rank", summary="Rank assessed candidates and test leader stability")
def rank_candidates(
    candidate_ids: str | None = Query(default=None,
                                       description="comma-separated candidate ids; omit for all"),
    session: Session = Depends(deps.db_session),
) -> dict:
    ids: list[int] | None = None
    if candidate_ids:
        try:
            ids = [int(x) for x in candidate_ids.split(",") if x.strip()]
        except ValueError:
            return deps.refuse(400, "invalid_request", "candidate_ids must be comma-separated integers")
    try:
        return qual_service.rank(session, ids)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, None, session)  # type: ignore[arg-type]


@router.get("/qualification/assessments/{assessment_id}", summary="One qualification assessment")
def get_assessment(assessment_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.QualificationAssessment, assessment_id)
    if row is None:
        not_found("qualification assessment", assessment_id)
    return qual_service.assessment_view(session, row)


@router.post("/qualification/assessments/{assessment_id}/review",
             summary="Human review of an assessment (never alters the computed score)")
def review_assessment(
    assessment_id: int, body: ReviewBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        return qual_service.review_assessment(
            session, assessment_id, state=body.state, actor=actor, actor_kind=actor_kind,
            note=body.note)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)


@router.get("/qualification/candidates/{candidate_id}", summary="Latest assessment for a candidate")
def candidate_assessment(candidate_id: int, session: Session = Depends(deps.db_session)) -> dict:
    if session.get(models.ResearchCandidate, candidate_id) is None:
        not_found("candidate", candidate_id)
    latest = qual_service.latest_assessment(session, candidate_id)
    return {"candidate_id": candidate_id, "assessment": latest}


@router.post("/qualification/candidates/{candidate_id}/assess",
             summary="Compute and store a deterministic ROQE assessment for a candidate")
def assess_candidate(
    candidate_id: int, body: AssessBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if session.get(models.ResearchCandidate, candidate_id) is None:
        not_found("candidate", candidate_id)
    payload = {
        "gates": body.gates, "criteria": body.criteria,
        "eci_components": body.eci_components, "disqualifying": body.disqualifying,
    }
    try:
        return qual_service.assess_candidate(
            session, candidate_id, payload, actor=actor, actor_kind=actor_kind,
            threshold_profile=body.threshold_profile)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
