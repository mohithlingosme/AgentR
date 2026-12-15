"""The directed research flow: one start button, human decisions at every gate.

``GET  /projects/{ident}/flow``               the seven phases and the one action waiting next
``POST /projects/{ident}/flow/advance``       run the next machine-runnable chunk, never approve
``POST /projects/{ident}/flow/target``        a named human chooses a venue and signs its gate
``POST /projects/{ident}/flow/evidence-review`` a named human acknowledges the ledger

The flow is a sequencer over the existing pipeline steps and approval records. Its write routes
are explicit about what they do **not** do: no submission, editor contact, payment or claim
verification exists in this module, and a machine-shaped signer is refused with
``human_actor_required`` on both human routes.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.orchestration import directed, flow_runner

router = APIRouter(tags=["directed flow"])


class StartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="directed-flow", max_length=120)
    max_steps: int = Field(default=24, ge=1, le=directed.MAX_STEPS_PER_ADVANCE)


class CancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=2000)


class AdvanceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="directed-flow", max_length=120)
    max_steps: int = Field(default=24, ge=1, le=directed.MAX_STEPS_PER_ADVANCE)


class TargetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    journal_id: int = Field(description="the stored candidate venue this human chooses")
    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


class EvidenceReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


@router.get("/projects/{ident}/flow", summary="The guided research flow and its next human action")
def flow_status(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Read-only: derived from stored rows, with no generation, network call or write."""
    view = directed.status(session, project)
    active = flow_runner.active_run(session, project.id)
    latest = active or flow_runner.latest_run(session, project.id)
    view["run"] = flow_runner.run_view(latest) if latest is not None else None
    view["run_active"] = active is not None
    return view


def _run_bundle(session, project, run: models.FlowRun, *, created: bool, resumed: bool) -> dict:
    if created:
        state = "started"
    elif resumed:
        state = "resumed"
    else:
        state = "already_started"
    return {
        "status": state,
        "project": project.code,
        "created": created,
        "resumed": resumed,
        "run": flow_runner.run_view(run),
        "flow": directed.status(session, project),
        "note": ("the backend is now executing machine steps. It will pause at the next human "
                 "decision; polling /flow shows the run and that decision."),
    }


@router.post("/projects/{ident}/flow/start",
             summary="Start or resume the persistent autonomous flow")
def flow_start(
    body: StartBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """THE one-click entry point. Returns immediately; the queue worker does the work.

    A second call while the run is live is not an error: it returns the same run with
    ``created=false``, so a double click cannot start competing loops.
    """
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    run, created, resumed = flow_runner.start(
        session, project, actor=actor or "directed-flow", actor_kind=actor_kind,
        max_steps=body.max_steps)
    return _run_bundle(session, project, run, created=created, resumed=resumed)


@router.post("/projects/{ident}/flow/resume",
             summary="Resume a paused flow run (never a human gate)")
def flow_resume(
    body: StartBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    run, resumed = flow_runner.resume(session, project, actor=actor or "directed-flow",
                                      actor_kind=actor_kind)
    if run is None:
        return deps.refuse(409, "no_paused_run",
                           "there is no paused run to resume; start the flow first")
    return _run_bundle(session, project, run, created=False, resumed=resumed)


@router.get("/projects/{ident}/flow/run",
            summary="The active or most recent flow run")
def flow_run(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    run = flow_runner.active_run(session, project.id) or flow_runner.latest_run(session, project.id)
    return {
        "status": "ok",
        "project": project.code,
        "run": flow_runner.run_view(run) if run is not None else None,
        "runs": flow_runner.history(session, project.id, limit=10),
    }


@router.get("/flow/runs", summary="Active and recent autonomous runs across every project")
def flow_runs(
    limit: int = Query(default=20, ge=1, le=100),
    session: Session = Depends(deps.db_session),
) -> dict:
    """The home page's run console.

    One query over ``flow_runs``, newest first, keeping every active row and then the latest row
    per project. The full flow status is computed only for runs a person can still act on, so this
    read stays cheap as the number of finished projects grows.
    """
    rows = list(session.scalars(
        select(models.FlowRun).order_by(models.FlowRun.id.desc()).limit(400)).all())
    chosen: list[models.FlowRun] = []
    seen: set[int] = set()
    for run in rows:
        if len(chosen) >= limit:
            break
        if run.active_slot == 1 and run.project_id not in seen:
            chosen.append(run)
            seen.add(run.project_id)
    for run in rows:
        if len(chosen) >= limit:
            break
        if run.project_id in seen:
            continue
        chosen.append(run)
        seen.add(run.project_id)

    actionable = {flow_runner.RUNNING, flow_runner.QUEUED, flow_runner.WAITING_HUMAN,
                  flow_runner.PAUSED}
    items: list[dict] = []
    for run in chosen:
        project = session.get(models.ResearchProject, run.project_id)
        if project is None:
            continue
        pending = int(session.scalar(
            select(func.count(models.ApprovalRecord.id)).where(
                models.ApprovalRecord.project_id == project.id,
                models.ApprovalRecord.state == "PENDING",
            )) or 0)
        flow = directed.status(session, project) if run.status in actionable else None
        items.append({
            "project": {
                "code": project.code,
                "title": project.title,
                "jurisdiction": project.jurisdiction,
                "is_sample_data": bool(
                    (project.settings_overrides or {}).get("is_sample_data")
                    if isinstance(project.settings_overrides, dict) else False),
                "budget_max_inr": float(project.budget_max_inr or 0.0),
                "budget_spent_inr": float(project.budget_spent_inr or 0.0),
                "paid_api_approved": bool(project.paid_api_approved),
            },
            "run": flow_runner.run_view(run),
            "pending_approvals": pending,
            "current_phase": (flow or {}).get("current_phase", ""),
            "progress": (flow or {}).get("progress"),
            "next_action": (flow or {}).get("next_action"),
        })

    return {
        "status": "ok",
        "count": len(items),
        "active_count": sum(1 for item in items if item["run"]["active"]),
        "waiting_human_count": sum(
            1 for item in items if item["run"]["status"] == flow_runner.WAITING_HUMAN),
        "runs": items,
        "note": ("a run is a backend row and a queue chunk, not a browser tab. Closing this page "
                 "does not stop it; approving a gate wakes it automatically. Nothing in a run "
                 "submits, contacts or pays."),
    }


@router.post("/projects/{ident}/flow/cancel",
             summary="Cancel the active flow run")
def flow_cancel(
    body: CancelBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    run = flow_runner.cancel(session, project, actor=actor or "directed-flow",
                             actor_kind=actor_kind, note=body.note)
    if run is None:
        return deps.refuse(409, "no_active_run", "there is no active flow run to cancel")
    return {
        "status": "cancel_requested",
        "project": project.code,
        "run": flow_runner.run_view(run),
        "note": ("a waiting run stops immediately; a running run stops at its next step "
                 "boundary. Nothing already written is deleted."),
    }


@router.post("/projects/{ident}/flow/advance",
             summary="Run the next chunk of the guided flow (never approving a gate)")
def flow_advance(
    body: AdvanceBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    deps.stamp_project(request, project.id)
    active = flow_runner.active_run(session, project.id)
    if active is not None and str(active.status) in (flow_runner.QUEUED, flow_runner.RUNNING):
        return deps.refuse(
            409, "flow_run_active",
            f"flow run {active.code} has a chunk executing or queued; poll /flow or cancel it "
            "before advancing manually", run=flow_runner.run_view(active))
    actor, actor_kind = deps.actor_identity(body.actor, request)
    out = directed.advance(session, project, settings, actor=actor or "directed-flow",
                           max_steps=body.max_steps)
    out["guarantee"] = ("this call ran workflow steps and opened gates only. It resolved no "
                        "approval, verified no claim, submitted nothing and spent nothing.")
    out["actor_kind"] = actor_kind
    return out


@router.post("/projects/{ident}/flow/target",
             summary="A named human chooses the publication target")
def flow_target(
    body: TargetBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            f"only a named human may choose a publication target; {actor or 'an unnamed caller'!r} "
            "is treated as an automated signer",
            gate="JOURNAL_SELECTION")
    try:
        flow = directed.choose_target(session, project, journal_id=body.journal_id,
                                      actor=actor, actor_kind=actor_kind, note=body.note)
    except ValueError as exc:
        return deps.refuse(404, "journal_not_found", str(exc))
    session.commit()
    wake = flow_runner.resume_after_decision(project.id)
    return {
        "status": "chosen",
        "project": project.code,
        "flow": flow,
        "run": wake,
        "performed_action": False,
        "note": ("the JOURNAL_SELECTION decision is recorded under your name; no journal was "
                 "contacted, nothing was reserved and no fee was paid"),
    }


@router.post("/projects/{ident}/flow/evidence-review",
             summary="A named human records that they reviewed the evidence ledger")
def flow_evidence_review(
    body: EvidenceReviewBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            f"only a named human may record an evidence review; {actor or 'an unnamed caller'!r} "
            "is treated as an automated signer")
    flow = directed.review_evidence(session, project, actor=actor, actor_kind=actor_kind,
                                    note=body.note)
    session.commit()
    wake = flow_runner.resume_after_decision(project.id)
    return {
        "status": "recorded",
        "project": project.code,
        "flow": flow,
        "run": wake,
        "note": ("the review is an acknowledgement that you read the ledger. It does not verify "
                 "any claim: every claim keeps its own verification_status"),
    }
