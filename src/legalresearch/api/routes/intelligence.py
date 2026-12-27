"""Research Intelligence, readiness and gate-packet routes.

Everything here is local-first and offline: feedback, analytics, evaluation and readiness read
or write rows on this workstation only. The human-only endpoints (applying a preference
proposal, approving SUBMISSION_READY, deciding a governance proposal, recording an evidence
review) refuse a machine-shaped signer with 403.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.services import analytics as analytics_service
from legalresearch.services import approval_packet
from legalresearch.services import evaluation as evaluation_service
from legalresearch.services import feedback as feedback_service
from legalresearch.services import governance as governance_service
from legalresearch.services import readiness as readiness_service

router = APIRouter(tags=["intelligence"])


# ------------------------------------------------------------------ bodies

class FeedbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    signal: str = Field(min_length=1, max_length=16)
    target_type: str = Field(min_length=1, max_length=32)
    target_id: str = Field(default="", max_length=64)
    target_label: str = Field(default="", max_length=256)
    reason_code: str = Field(default="", max_length=48)
    note: str = Field(default="", max_length=2000)
    area_key: str = Field(default="", max_length=64)
    actor: Any = Field(default=None)


class SuggestDeriveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(default=None, max_length=64)
    persist: bool = True


class SuggestionDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


class EvaluationRunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suite: str = Field(default="core", max_length=64)
    actor: Any = Field(default=None)


class ChangeProposalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=48)
    title: str = Field(min_length=1, max_length=256)
    rationale: str = Field(default="", max_length=4000)
    current_version: str = Field(default="", max_length=64)
    proposed_version: str = Field(min_length=1, max_length=64)
    diff: dict[str, Any] = Field(default_factory=dict)
    evaluation_run_id: int | None = None
    proposed_by: Any = Field(default=None)


class ChangeDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


class ReadinessAssessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persist: bool = True
    actor: Any = Field(default=None)


class ReadinessApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


class EvidenceReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


def _err(exc: Exception, code: str, status: int = 400):
    if isinstance(exc, PermissionError):
        return deps.refuse(403, "human_actor_required", str(exc))
    if isinstance(exc, LookupError):
        return deps.refuse(404, f"{code}_not_found", str(exc))
    return deps.refuse(status, f"{code}_rejected", str(exc))


# ------------------------------------------------------------------ feedback

@router.post("/projects/{ident}/feedback", status_code=201,
             summary="Record explicit researcher feedback on a candidate, venue or claim")
def record_feedback(
    ident: str,
    body: FeedbackBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        row = feedback_service.record(
            session, signal=body.signal, target_type=body.target_type,
            target_id=body.target_id, target_label=body.target_label,
            reason_code=body.reason_code, note=body.note, area_key=body.area_key,
            project_id=project.id, actor=actor or "api", actor_kind=actor_kind)
    except ValueError as exc:
        return deps.refuse(400, "feedback_rejected", str(exc))
    deps.stamp_project(request, project.id)
    return {"status": "recorded", "project": project.code,
            "feedback": feedback_service.event_row(row),
            "signer": {"actor": actor, "kind": actor_kind},
            "note": ("feedback is recorded as an explicit statement; it never changes a score "
                     "or the profile by itself")}


@router.get("/projects/{ident}/feedback", summary="Explicit feedback recorded for one project")
def list_feedback(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    rows = [feedback_service.event_row(r)
            for r in feedback_service.list_events(session, project_id=project.id, limit=limit)]
    return {"status": "ok", "project": project.code, "count": len(rows),
            "signals_allowed": list(feedback_service.SIGNALS),
            "target_types_allowed": list(feedback_service.TARGET_TYPES),
            "feedback": rows,
            "note": "explicit statements only; nothing here edits a score or the profile"}


@router.post("/profile/suggestions/derive", summary="Derive preference suggestions from recorded feedback")
def derive_suggestions(
    body: SuggestDeriveBody,
    session: Session = Depends(deps.db_session),
) -> dict:
    project_id = None
    if body.project:
        project = deps.project_by_ident(session, body.project)
        project_id = project.id
    rows = feedback_service.derive_suggestions(session, project_id=project_id,
                                               persist=body.persist)
    return {"status": "derived", "count": len(rows),
            "min_samples": feedback_service.MIN_SAMPLES,
            "max_step": feedback_service.MAX_STEP,
            "suggestions": [feedback_service.change_row(r) for r in rows],
            "note": ("suggestions are proposals only; nothing is applied until a named human "
                     "approves each one")}


@router.get("/profile/suggestions", summary="Preference change proposals and their decisions")
def list_suggestions(
    session: Session = Depends(deps.db_session),
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=100, ge=1, le=300),
) -> dict:
    rows = feedback_service.list_changes(
        session, status=(status or "").upper() or None, limit=limit)
    return {"status": "ok", "count": len(rows), "summary": feedback_service.summary(session),
            "suggestions": rows,
            "note": "only a named human can apply or dismiss a proposal"}


@router.post("/profile/suggestions/{fingerprint}/decision",
             summary="Apply or dismiss a preference proposal (human only)")
def decide_suggestion(
    fingerprint: str,
    body: SuggestionDecisionBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER" or not actor:
        return deps.refuse(403, "human_actor_required",
                           "applying or dismissing a preference proposal requires a named human")
    try:
        row = feedback_service.decide_suggestion(
            session, fingerprint, approve=body.approve, actor=actor, actor_kind=actor_kind,
            note=body.note)
    except Exception as exc:
        return _err(exc, "suggestion")
    return {"status": "applied" if body.approve else "dismissed",
            "suggestion": feedback_service.change_row(row),
            "signer": {"actor": actor, "kind": actor_kind},
            "note": ("the profile change was applied through the versioned profile write path"
                     if body.approve else "the proposal was dismissed; the profile is unchanged")}


# ------------------------------------------------------------------ analytics

@router.get("/analytics/overview", summary="Local agent-performance analytics")
def analytics_overview(
    project: str | None = Query(default=None, max_length=64),
    session: Session = Depends(deps.db_session),
) -> dict:
    project_id = None
    if project:
        project_id = deps.project_by_ident(session, project).id
    return analytics_service.overview(session, project_id=project_id)


@router.get("/analytics/otel", summary="Sanitised, local-only OpenTelemetry-shaped export")
def analytics_otel(
    project: str | None = Query(default=None, max_length=64),
    session: Session = Depends(deps.db_session),
) -> dict:
    project_id = None
    if project:
        project_id = deps.project_by_ident(session, project).id
    return analytics_service.otel_export(session, project_id=project_id)


# ------------------------------------------------------------------ evaluation

@router.post("/evaluation/runs", status_code=201, summary="Run the frozen offline evaluation suite")
def evaluation_run(
    body: EvaluationRunBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if body.suite != evaluation_service.SUITE:
        return deps.refuse(400, "unknown_suite",
                           f"suite must be {evaluation_service.SUITE!r}")
    out = evaluation_service.run_suite(session, suite=body.suite, persist=True,
                                       created_by=actor or actor_kind or "api")
    return out


@router.get("/evaluation/runs", summary="Stored offline evaluation runs")
def evaluation_runs(
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    rows = evaluation_service.list_runs(session, limit=limit)
    return {"status": "ok", "count": len(rows), "suite": evaluation_service.SUITE,
            "suite_version": evaluation_service.SUITE_VERSION,
            "runs": rows,
            "note": "every run is offline: no network, no model call, no spend"}


@router.get("/evaluation/runs/{ident}", summary="One evaluation run with per-task results")
def evaluation_run_detail(
    ident: str,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = None
    if str(ident).isdigit():
        row = session.get(models.EvaluationRun, int(ident))
    if row is None:
        row = session.query(models.EvaluationRun).filter(
            models.EvaluationRun.code == ident).one_or_none()
    deps.row_or_404(row, "evaluation run", ident)
    return {"status": "ok", "run": evaluation_service.run_row(row, include_results=True)}


# ------------------------------------------------------------------ governance

@router.get("/governance/policy", summary="Frozen policy snapshot and its content hash")
def governance_policy() -> dict:
    snap = governance_service.policy_snapshot()
    return {"status": "ok", "policy_version": governance_service.policy_version(),
            "snapshot": snap,
            "change_kinds": list(governance_service.CHANGE_KINDS),
            "evaluation_required_kinds": sorted(governance_service.EVALUATION_REQUIRED),
            "note": ("the deterministic rubrics are frozen; a change is proposed against an "
                     "evaluation run and only a named human can approve it, and approval does "
                     "not rewrite the code at runtime")}


@router.post("/governance/proposals", status_code=201,
             summary="Propose a governed change against a completed evaluation run")
def propose_change(
    body: ChangeProposalBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.proposed_by, request)
    try:
        row = governance_service.propose_change(
            session, kind=body.kind, title=body.title, rationale=body.rationale,
            current_version=body.current_version, proposed_version=body.proposed_version,
            diff=body.diff, evaluation_run_id=body.evaluation_run_id,
            proposed_by=actor or "simplification_agent")
    except Exception as exc:
        return _err(exc, "change_proposal")
    return {"status": "proposed", "proposal": governance_service.change_row(row),
            "signer": {"actor": actor, "kind": actor_kind},
            "applied_at_runtime": False}


@router.get("/governance/proposals", summary="Governed change proposals")
def list_proposals(
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    rows = session.query(models.ChangeProposal).order_by(
        models.ChangeProposal.id.desc()).limit(limit).all()
    return {"status": "ok", "count": len(rows),
            "proposals": [governance_service.change_row(r) for r in rows]}


@router.post("/governance/proposals/{ident}/decision",
             summary="Approve or reject a governance proposal (human only)")
def decide_proposal(
    ident: str,
    body: ChangeDecisionBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER" or not actor:
        return deps.refuse(403, "human_actor_required",
                           "deciding a governance proposal requires a named human")
    try:
        row = governance_service.decide_change(
            session, ident, approve=body.approve, actor=actor, actor_kind=actor_kind,
            note=body.note)
    except Exception as exc:
        return _err(exc, "change_proposal")
    return {"status": "approved" if body.approve else "rejected",
            "proposal": governance_service.change_row(row),
            "signer": {"actor": actor, "kind": actor_kind},
            "applied_at_runtime": False,
            "note": ("approval records the human decision; it does not rewrite frozen scoring "
                     "code at runtime")}


# ------------------------------------------------------------------ readiness

@router.get("/projects/{ident}/readiness", summary="Publication readiness, four states, evidence-backed")
def read_readiness(
    ident: str,
    fresh: bool = Query(default=False, description="also evaluate current rows without persisting"),
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    cur = readiness_service.current(session, project.id)
    out = {
        "status": "ok", "project": project.code,
        "states": list(readiness_service.STATES),
        "rubric_version": readiness_service.RUBRIC_VERSION,
        "current": readiness_service.assessment_row(cur) if cur is not None else None,
        "is_acceptance_prediction": False,
        "never_claimed": list(readiness_service.NEVER_CLAIMED),
        "limitations": list(readiness_service.LIMITATIONS),
        "severities": list(readiness_service.SEVERITIES),
        "note": ("publication readiness is not an acceptance prediction and never claims "
                 "acceptance rates, impact factors, review times or guaranteed indexing"),
    }
    if fresh or cur is None:
        out["evaluation"] = readiness_service.assess(session, project, persist=False)
    return out


@router.post("/projects/{ident}/readiness/assess",
             summary="Evaluate the four-state readiness machine (machine may not set SUBMISSION_READY)")
def assess_readiness(
    ident: str,
    body: ReadinessAssessBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    out = readiness_service.assess(session, project, persist=body.persist)
    deps.stamp_project(request, project.id)
    return {"status": out["state"], "project": project.code, "readiness": out,
            "signer": {"actor": actor, "kind": actor_kind},
            "machine_max_state": "MINOR_REVISIONS"}


@router.get("/projects/{ident}/readiness/history", summary="Immutable readiness assessment history")
def readiness_history(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    rows = readiness_service.history(session, project.id, limit=limit)
    return {"status": "ok", "project": project.code, "count": len(rows),
            "assessments": rows}


@router.post("/projects/{ident}/readiness/approve",
             summary="Record human approval of SUBMISSION_READY (human only)")
def approve_readiness(
    ident: str,
    body: ReadinessApproveBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER" or not actor:
        return deps.refuse(403, "human_actor_required",
                           "SUBMISSION_READY approval requires a named human")
    try:
        out = readiness_service.approve(session, project, actor=actor, actor_kind=actor_kind,
                                        note=body.note)
    except PermissionError as exc:
        return deps.refuse(403, "human_actor_required", str(exc))
    except ValueError as exc:
        return deps.refuse(409, "readiness_not_approvable", str(exc))
    deps.stamp_project(request, project.id)
    return {"status": "approved", "project": project.code, "readiness": out,
            "assessment": out,
            "signer": {"actor": actor, "kind": actor_kind}}


# ------------------------------------------------------------------ gate packets / evidence review

@router.get("/projects/{ident}/approvals/packet",
            summary="Unified evidence packet for one gate (or the project)")
def gate_packet(
    ident: str,
    gate: str | None = Query(default=None, max_length=64),
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    return {"status": "ok", "project": project.code,
            "packet": approval_packet.build_packet(session, project, gate=gate)}


@router.get("/approvals/{approval_id}/packet", summary="Unified evidence packet for one approval record")
def approval_packet_by_id(
    approval_id: int,
    session: Session = Depends(deps.db_session),
) -> dict:
    approval = session.get(models.ApprovalRecord, approval_id)
    deps.row_or_404(approval, "approval record", approval_id)
    project = session.get(models.ResearchProject, approval.project_id)
    if project is None:
        return deps.refuse(404, "approval_project_missing",
                           "the approval record has no project row")
    return {"status": "ok", "project": project.code,
            "packet": approval_packet.build_packet(session, project, approval=approval)}


@router.post("/projects/{ident}/evidence-review",
             summary="Record that a named human read the evidence ledger (verifies nothing)")
def record_evidence_review(
    ident: str,
    body: EvidenceReviewBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER" or not actor:
        return deps.refuse(403, "human_actor_required",
                           "recording an evidence review requires a named human")
    try:
        row = approval_packet.record_evidence_review(
            session, project, actor=actor, actor_kind=actor_kind, note=body.note)
    except PermissionError as exc:
        return deps.refuse(403, "human_actor_required", str(exc))
    deps.stamp_project(request, project.id)
    return {"status": "recorded", "project": project.code,
            "review": approval_packet.review_row(row, row.ledger_hash),
            "signer": {"actor": actor, "kind": actor_kind},
            "note": ("the review records that a person read the ledger at this hash; it verifies "
                     "no claim and approves no gate")}


@router.get("/projects/{ident}/evidence-review", summary="Latest evidence review and staleness")
def evidence_review_status(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    return {"status": "ok", "project": project.code,
            "review": approval_packet.evidence_review_status(session, project)}


__all__ = ["router"]
