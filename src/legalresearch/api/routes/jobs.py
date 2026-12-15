"""Timed jobs and the optional in-process timer.

The schedule is data. A ``scheduled_jobs`` row describes what should happen and when; the process
that eventually notices is interchangeable (APScheduler here, a Windows scheduled task, or a person
pressing Run now). So this router splits cleanly:

* ``GET  /projects/{ident}/jobs`` / ``POST /projects/{ident}/jobs`` — read and define.
* ``POST /jobs/{job_id}/enable`` — **named human only**. A job that is enabled will run without
  anyone at the keyboard, so the switch is never flipped as a side effect of creating it.
* ``POST /jobs/{job_id}/run-now`` — a human asking once. Still recorded as the *timer's* actor,
  because that is what actually did the work and the audit trail should not flatter it.
* ``POST /jobs/{job_id}/disable`` / ``DELETE /jobs/{job_id}`` — stopping and removing.
* ``GET /scheduler`` / ``POST /scheduler/start`` / ``POST /scheduler/stop`` — the process-level
  switch, which is ``LRP_ENABLE_SCHEDULER`` and off by default.

A job cannot approve a gate, verify a claim, contact an editor, or pay. That is not a filter this
router applies; it is what ``actor_kind="SCHEDULER"`` means everywhere downstream. The routes say so
in their payloads so the UI can show it rather than a bare permission list.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.domain.enums import JobKind
from legalresearch.domain.timeutils import utc_now
from legalresearch.scheduler import runner
from legalresearch.services import projects as project_service

router = APIRouter(tags=["jobs"])

#: What a created job guarantees, in the words the UI shows next to the Enabled toggle.
JOB_GUARANTEE = (
    "a timed run acts as a machine: it can execute planned research steps and write reports, and it "
    "cannot approve a gate, verify a claim, contact an editor, or spend money"
)

#: Project jobs are research/report jobs. Backup, cache, integrity and rotation are defined
#: through ``/ops/maintenance/jobs`` because they are workstation concerns, not project ones.
PROJECT_JOB_KINDS = (JobKind.PIPELINE_RUN, JobKind.LIBRARY_REFRESH, JobKind.COST_REPORT,
                     JobKind.CFP_WATCH)


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=3, max_length=160)
    kind: str = Field(default=JobKind.PIPELINE_RUN.value,
                      description="|".join(k.value for k in PROJECT_JOB_KINDS))
    schedule_type: str = Field(default="interval", pattern="^(interval|cron|once)$")
    interval_minutes: int = Field(default=0, ge=0, le=60 * 24 * 30)
    cron: str = Field(default="", max_length=64, description="5-field cron, UTC")
    run_at: str = Field(default="", max_length=40, description="ISO timestamp for schedule_type=once")
    max_runs: int | None = Field(default=None, ge=1, le=10000)
    payload: dict[str, Any] = Field(default_factory=dict)
    actor: str = Field(default="", max_length=120,
                       description="who is defining this; recorded, not a permission")


class JobEnableBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=120,
                       description="the named human turning the timer on or off")
    note: str = Field(default="", max_length=600)


def _job_or_404(session: Session, job_id: int) -> models.ScheduledJob:
    row = session.get(models.ScheduledJob, int(job_id))
    return deps.row_or_404(row, "scheduled job", job_id)


def _schedule_refusal(body: JobCreate, request: Request) -> JSONResponse | None:
    """Reject a job definition that could never fire, instead of storing a silent row."""
    kind = (body.kind or "").strip().upper()
    if kind not in {k.value for k in PROJECT_JOB_KINDS}:
        return deps.refuse(422, "unknown_job_kind",
                           f"kind must be one of {[k.value for k in PROJECT_JOB_KINDS]}; "
                           "workstation maintenance jobs are defined under /ops/maintenance/jobs",
                           kind_used="bad_request", request=request, got=body.kind)
    if body.schedule_type == "interval" and body.interval_minutes <= 0:
        return deps.refuse(422, "schedule_incomplete",
                           "an interval job needs interval_minutes >= 1",
                           kind_used="bad_request", request=request,
                           hint='{"schedule_type": "interval", "interval_minutes": 1440}')
    if body.schedule_type == "once":
        if runner.parse_time(body.run_at) is None:
            return deps.refuse(422, "schedule_unreadable",
                               "a one-shot job needs run_at as an ISO timestamp",
                               kind_used="bad_request", request=request, got=body.run_at)
    if body.schedule_type == "cron":
        if len((body.cron or "").split()) != 5:
            return deps.refuse(422, "schedule_unreadable",
                               "a cron job needs five fields: minute hour day month weekday",
                               kind_used="bad_request", request=request, got=body.cron)
        try:
            runner.parse_cron(body.cron)  # the fields have to be readable before the search starts
        except ValueError as exc:
            return deps.refuse(422, "schedule_unreadable", f"cron field error: {exc}",
                               kind_used="bad_request", request=request, got=body.cron)
        if runner.next_cron_time(body.cron, utc_now()) is None:
            return deps.refuse(422, "schedule_never_fires",
                               "this expression matches no time in the next 13 months",
                               kind_used="bad_request", request=request, got=body.cron)
    only = str((body.payload or {}).get("only") or "").strip()
    if kind in (JobKind.PIPELINE_RUN.value, JobKind.LIBRARY_REFRESH.value) and len(only) > 40:
        return deps.refuse(422, "unknown_step_code",
                           "payload.only must be a single workflow step code like S07-discovery",
                           kind_used="bad_request", request=request, got=only)
    return None


@router.get("/projects/{ident}/jobs", summary="Timed jobs defined for this project")
def list_jobs(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    enabled_only: bool = Query(default=False),
    settings=Depends(deps.settings_dep),
) -> dict:
    stmt = (select(models.ScheduledJob)
            .where(models.ScheduledJob.project_id == project.id)
            .order_by(models.ScheduledJob.id))
    rows = list(session.scalars(stmt).all())
    if enabled_only:
        rows = [r for r in rows if r.enabled]
    state = runner.timer_state(settings)
    return {"status": "ok", "project": project.code, "count": len(rows),
            "jobs": [runner.describe(r) for r in rows],
            "kinds": {k.value: runner.KIND_CONTRACT[k.value] for k in PROJECT_JOB_KINDS},
            "scheduler": state,
            "due_now": [runner.describe(j)["code"] for j in runner.due(session,
                                                                       project_id=project.id)],
            "guarantee": JOB_GUARANTEE,
            "note": ("next_run_at is computed by this platform's own calendar; a running "
                     "APScheduler timer keeps its own copy in the process")}


@router.post("/projects/{ident}/jobs", status_code=201, summary="Define a timed job (it starts disabled)")
def create_job(
    body: JobCreate,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    refusal = _schedule_refusal(body, request)
    if refusal is not None:
        return refusal
    row = models.ScheduledJob(
        project_id=project.id,
        code=project_service.next_code(session, models.ScheduledJob, project.id, "job"),
        name=body.name.strip(),
        kind=(body.kind or "").strip().upper(),
        schedule_type=body.schedule_type,
        interval_minutes=int(body.interval_minutes),
        cron=(body.cron or "").strip(),
        run_at=runner.parse_time(body.run_at),
        payload=dict(body.payload or {}),
        enabled=False,
        max_runs=body.max_runs,
        runs_count=0,
        next_run_at=None,
        history=[],
        created_by=actor or "unnamed",
        created_by_kind=actor_kind,
    )
    session.add(row)
    session.flush()
    project_service.audit(session, project.id, "api.job_created", "scheduled_job", row.code,
                          after={"kind": row.kind, "schedule": row.schedule_type,
                                 "interval_minutes": row.interval_minutes, "cron": row.cron},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "created", "project": project.code, "job": runner.describe(row),
            "enabled": False,
            "next": f"POST /jobs/{row.id}/enable with a named actor to make it run on a timer",
            "guarantee": JOB_GUARANTEE}


@router.get("/jobs/{job_id}", summary="One scheduled job, with its recent outcomes")
def get_job(
    job_id: int,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = _job_or_404(session, job_id)
    return {"status": "ok", "job": runner.describe(row),
            "contract": runner.KIND_CONTRACT.get(str(row.kind), {}),
            "guarantee": JOB_GUARANTEE}


@router.post("/jobs/{job_id}/enable", summary="Put a job on the timer (human only)")
def enable_job(
    job_id: int,
    body: JobEnableBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "enabling a job means it runs with nobody watching; a named human must "
                           f"do it. Signer {actor!r} reads as {actor_kind}")
    row = _job_or_404(session, job_id)
    row.enabled = True
    row.next_run_at = runner.next_run_at(row)
    if row.next_run_at is None:
        row.enabled = False
        return deps.refuse(409, "schedule_never_fires",
                           "this job has no computable next run; fix its schedule before enabling",
                           job=runner.describe(row))
    project_service.audit(session, row.project_id, "api.job_enabled", "scheduled_job", row.code,
                          before={"enabled": False}, after={"enabled": True,
                                                            "next_run_at": row.next_run_at.isoformat()},
                          actor=actor, actor_kind="USER", note=body.note)
    return {"status": "enabled", "job": runner.describe(row),
            "scheduler": runner.timer_state(),
            "warning": ("an enabled job only fires while something calls it: start the in-process "
                        "timer with POST /scheduler/start (LRP_ENABLE_SCHEDULER must be true), or "
                        "put `legalresearch jobs run-due` in a Windows scheduled task"),
            "guarantee": JOB_GUARANTEE}


@router.post("/jobs/{job_id}/disable", summary="Stop a job from firing again")
def disable_job(
    job_id: int,
    body: JobEnableBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    row = _job_or_404(session, job_id)
    row.enabled = False
    row.next_run_at = None
    project_service.audit(session, row.project_id, "api.job_disabled", "scheduled_job", row.code,
                          before={"enabled": True}, after={"enabled": False},
                          actor=actor, actor_kind=actor_kind, note=body.note)
    return {"status": "disabled", "job": runner.describe(row),
            "note": "disabling is reversible; the row and its history stay"}


@router.post("/jobs/{job_id}/run-now", summary="Attempt a job once, now")
def run_job_now(
    job_id: int,
    body: JobEnableBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    """One attempt. The job does not have to be enabled, and running it does not enable it."""
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "running a job now should be a person's decision, not a retry loop's")
    row = _job_or_404(session, job_id)
    # The attempt itself is still attributed to the timer actor: that is the code path executing,
    # whatever a human clicked. Saying "mohit ran it" in the audit trail would hide that.
    # The app's own settings travel with it, so a timed run is bound by the same offline and
    # paid-API switches as a click.
    outcome = runner.run_job(session, row, settings=settings)
    project_service.audit(session, row.project_id, "api.job_run_requested", "scheduled_job", row.code,
                          after={"status": outcome["status"], "detail": outcome["detail"][:400]},
                          actor=actor, actor_kind="USER", note=body.note)
    return {"status": outcome["status"], "requested_by": actor,
            "executed_as": f"{runner.ACTOR_PREFIX}:{row.name}",
            "executed_as_kind": "SCHEDULER", "job": runner.describe(row),
            "outcome": outcome.get("outcome"), "detail": outcome.get("detail"),
            "guarantee": JOB_GUARANTEE}


@router.delete("/jobs/{job_id}", summary="Delete a job definition (human, confirm_code)")
def delete_job(
    job_id: int,
    body: dict | None = None,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = _job_or_404(session, job_id)
    payload = body or {}
    confirm = str(payload.get("confirm_code") or "").strip()
    actor, actor_kind = deps.human_signature(payload.get("actor"))
    if confirm != row.code:
        return deps.refuse(409, "confirm_code_mismatch",
                           f"pass confirm_code={row.code!r} to delete this job",
                           expected=row.code, got=confirm)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "deleting a job definition needs a named human actor")
    snapshot = runner.describe(row)
    project_service.audit(session, row.project_id, "api.job_deleted", "scheduled_job", row.code,
                          before={"code": row.code, "name": row.name, "kind": str(row.kind),
                                  "runs_count": int(row.runs_count or 0)},
                          actor=actor, actor_kind="USER")
    session.delete(row)
    session.flush()
    return {"status": "deleted", "job": snapshot,
            "note": ("the definition is gone; any workflow run it started stays in workflow_runs "
                     "and research_tasks, because a schedule is not the research")}


@router.get("/scheduler", summary="Timer state: library, switch, and what is registered")
def scheduler_state(
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    state = runner.timer_state(settings)
    enabled = list(session.scalars(
        select(models.ScheduledJob).where(models.ScheduledJob.enabled.is_(True))).all())
    return {"status": "ok", **state,
            "enabled_jobs": [runner.describe(j)["code"] for j in enabled],
            "how_to_enable": "LRP_ENABLE_SCHEDULER=true in .env, then POST /scheduler/start",
            "guarantee": JOB_GUARANTEE}


@router.post("/scheduler/start", summary="Hand enabled jobs to the in-process timer (human only)")
def start_scheduler(
    body: JobEnableBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "starting a background timer is a person's decision")
    out = runner.start_timer(session, settings=settings)
    project_service.audit(session, None, "api.scheduler_started", "scheduler", "scheduler",
                          after={"status": out["status"],
                                 "registered": out.get("registered", [])},
                          actor=actor, actor_kind="USER", note=body.note)
    return {"status": out["status"], **out, "requested_by": actor}


@router.post("/scheduler/stop", summary="Shut down the timer this process started")
def stop_scheduler(
    body: JobEnableBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    out = runner.stop_timer()
    project_service.audit(session, None, "api.scheduler_stopped", "scheduler", "scheduler",
                          after=out, actor=actor, actor_kind=actor_kind, note=body.note)
    return {"status": out["status"], **out,
            "note": "job rows keep their next_run_at; the schedule survives the process"}


@router.post("/scheduler/run-due", summary="Run everything that is due, once")
def run_due_now(
    body: JobEnableBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict:
    """The timer-free path: a dashboard button, or a Windows scheduled task hitting this URL."""
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "run-due executes jobs end to end; a named human has to ask for it")
    out = runner.run_due(session, respect_switch=False, limit=limit, settings=settings)
    return {"status": out["status"], "requested_by": actor, "count": out["count"],
            "ran": out["ran"], "guarantee": out["guarantee"]}
