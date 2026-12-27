"""Pipeline: the declarative 47-step workflow, its runs, tasks and checkpoints.

Reading the pipeline never mutates it: ``GET /projects/{ident}/pipeline`` merges the static
workflow shape with the persisted ``ResearchTask`` rows so a caller sees *status* and a
*headline* per step without planning a run.

Running is honest about what it does not do:

* the write routes only **enqueue**; the single queue worker executes. A response therefore
  says ``queued`` and names the row, never a summary of work that has not happened yet;
* ``halt_on_block=False`` — an unapproved gate parks **its own branch** while independent
  work continues, which is why a run can finish with steps still ``WAITING_APPROVAL``;
* a run never resolves a gate. ``run_pipeline`` is called with the caller's actor name and
  the engine's approval steps raise ``ApprovalRequired`` instead of self-approving;
* money stops the run: ``CostController`` returns the branch to ``BUDGET_HALTED`` when the
  INR ceiling is reached or a paid call is attempted without approval.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.domain.enums import TaskStatus
from legalresearch.domain.task_states import is_manifest_state
from legalresearch.domain.task_states import project as project_state
from legalresearch.orchestration import workflow as wf
from legalresearch.orchestration.engine import _headline
from legalresearch.services import pipeline_requests
from legalresearch.services import projects as project_service

router = APIRouter(tags=["pipeline"])

#: Upper bound for one HTTP call: a caller may chunk a run, but one request cannot loop forever.
MAX_STEPS_PER_CALL = 200


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    only: str = Field(default="", description="step code to run on its own; empty = whole workflow")
    max_steps: int = Field(default=40, ge=1, le=MAX_STEPS_PER_CALL)
    run_name: str = wf.WORKFLOW_NAME
    halt_on_block: bool = Field(
        default=False,
        description="False (the product default) keeps independent work moving past a gate; "
                    "True stops the whole run at the first blocked step")
    actor: str = "api-client"


class ResumeBody(RunBody):
    pass


def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def task_row(task: models.ResearchTask) -> dict:
    out = task.output_payload or {}
    stored = str(getattr(task, "manifest_state", "") or "")
    status = str(getattr(task.status, "value", task.status) or "")
    return {
        "id": task.id,
        "code": task.code,
        "name": task.name,
        "stage": str(task.stage or ""),
        "kind": str(task.kind or ""),
        "agent": task.agent_name,
        "provider": task.provider,
        "cost_class": str(task.cost_class or ""),
        "status": str(task.status or ""),
        # The manifest's name for the same row, projected when a step predates the column. Both are
        # reported because ``status`` is what the existing monitor and every existing assertion read,
        # and the 12-state name is what the declared workflow thinks the row is doing.
        "manifest_state": stored if is_manifest_state(stored) else project_state("", status, ""),
        "attempts": int(task.attempts or 0),
        "max_attempts": int(task.max_attempts or 0),
        "depends_on": list(task.depends_on or []),
        "requires_approval": bool(task.requires_approval),
        "gate": str(task.approval_gate or ""),
        "approval_id": task.approval_id,
        "resumable": bool(task.resumable),
        "estimated_cost_inr": float(task.estimated_cost_inr or 0),
        "actual_cost_inr": float(task.actual_cost_inr or 0),
        # Counted by the run, never by the plan: a manifest declares ceilings, these are the calls
        # that were made against them.
        "actual_model_calls": int(getattr(task, "actual_model_calls", 0) or 0),
        "actual_input_tokens": int(getattr(task, "actual_input_tokens", 0) or 0),
        "actual_output_tokens": int(getattr(task, "actual_output_tokens", 0) or 0),
        "actual_external_requests": int(getattr(task, "actual_external_requests", 0) or 0),
        "headline": _headline(out) if isinstance(out, dict) else "",
        "error": task.last_error or "",
        "started_at": _iso(task.started_at),
        "finished_at": _iso(task.finished_at),
        "notes": (task.notes or "")[:500],
    }


def run_row(run: models.WorkflowRun, *, with_summary: bool = False) -> dict:
    row = {
        "id": run.id,
        "project_id": run.project_id,
        "name": run.name,
        "status": str(run.status or ""),
        "current_stage": str(run.current_stage or ""),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "completed_stages": [str(s) for s in (run.completed_stages or [])],
        "error": (run.error or "")[:800],
    }
    if with_summary:
        row["summary"] = deps.redact(run.summary or {})
    return row


@router.get("/projects/{ident}/pipeline", summary="Workflow shape joined with persisted step state")
def pipeline_overview(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    stage: str | None = Query(default=None, description="filter by StageId"),
) -> dict:
    """One row per declared step: definition **plus** its stored status and headline.

    Steps show as ``UNPLANNED`` when no run has created the task yet — the API does not
    plan a run as a side effect of a read.
    """
    steps = wf.workflow_overview()
    tasks = {t.code: t for t in session.scalars(
        select(models.ResearchTask).where(models.ResearchTask.project_id == project.id)
    ).all()}

    rows: list[dict] = []
    for step in steps:
        task = tasks.get(step["code"])
        merged = dict(step)
        if task is None:
            merged.update({"status": "UNPLANNED", "headline": "", "attempts": 0,
                           "error": "", "approval_id": None, "actual_cost_inr": 0.0,
                           "started_at": "", "finished_at": ""})
        else:
            out = task.output_payload or {}
            merged.update({
                "task_id": task.id,
                "status": str(task.status or ""),
                "attempts": int(task.attempts or 0),
                "error": task.last_error or "",
                "approval_id": task.approval_id,
                "actual_cost_inr": float(task.actual_cost_inr or 0),
                "headline": _headline(out) if isinstance(out, dict) else "",
                "started_at": _iso(task.started_at),
                "finished_at": _iso(task.finished_at),
            })
        rows.append(merged)

    if stage:
        from legalresearch.domain.enums import StageId as _Stage

        wanted = str(deps.coerce_or_400(stage, _Stage, "stage") or "")
        rows = [r for r in rows if str(r.get("stage")) == wanted]

    tally: dict[str, int] = {}
    for row in rows:
        tally[row["status"]] = tally.get(row["status"], 0) + 1
    run = session.scalars(
        select(models.WorkflowRun).where(models.WorkflowRun.project_id == project.id)
        .order_by(models.WorkflowRun.id.desc())
    ).first()

    return {
        "status": "ok",
        "project": project.code,
        "workflow": wf.WORKFLOW_NAME,
        "steps_total": len(rows),
        "status_tally": tally,
        "waiting_approval": [r["code"] for r in rows if r["status"] == TaskStatus.WAITING_APPROVAL.value],
        "blocked": [r["code"] for r in rows if r["status"] in (
            TaskStatus.BLOCKED.value, TaskStatus.BUDGET_HALTED.value, TaskStatus.FAILED.value)],
        "gates": wf.gates_in_workflow(),
        "last_run": None if run is None else run_row(run),
        "steps": rows,
        "note": "a gate is a leaf: approving it is a human act recorded by /approvals, "
                "and no step in this list can be marked approved by a read or a run",
    }


@router.post("/projects/{ident}/pipeline/run", summary="Queue the workflow (never auto-approving)")
def pipeline_run(
    body: RunBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Enqueue a run. The queue worker executes it with ``halt_on_block=False`` by default."""
    actor, actor_kind = deps.actor_identity(body.actor, request)
    queue_id, run, attempt = pipeline_requests.enqueue_request(
        session, project, kind="pipeline", run_name=body.run_name, only=body.only,
        max_steps=body.max_steps, halt_on_block=body.halt_on_block, actor=actor)
    project_service.audit(session, project.id, "api.pipeline_queued", "workflow_runs", run.id,
                          after={"queue_id": queue_id, "attempt": attempt,
                                 "actor_kind": actor_kind, "only": (body.only or "").strip()},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "queued", "queue_id": queue_id, "run_id": run.id,
            "run_name": body.run_name or wf.WORKFLOW_NAME,
            "guarantee": "no approval will be resolved by this request; steps parked on a gate "
                         "wait for a human decision",
            "offline_mode": bool(settings.offline_mode)}


@router.post("/projects/{ident}/pipeline/resume", summary="Queue a re-plan and continue")
def pipeline_resume(
    body: ResumeBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Resume = ``plan()`` (failed steps are reset within their attempt budget) then ``run()``.

    A step parked on ``WAITING_APPROVAL`` stays parked until a human decides its gate.
    """
    actor, actor_kind = deps.actor_identity(body.actor, request)
    queue_id, run, attempt = pipeline_requests.enqueue_request(
        session, project, kind="resume", run_name=body.run_name, only=body.only,
        max_steps=body.max_steps, halt_on_block=body.halt_on_block, actor=actor)
    project_service.audit(session, project.id, "api.pipeline_resume_queued", "workflow_runs",
                          run.id, after={"queue_id": queue_id, "attempt": attempt,
                                         "actor_kind": actor_kind},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "queued", "queue_id": queue_id, "run_id": run.id,
            "run_name": body.run_name or wf.WORKFLOW_NAME,
            "note": "resuming does not satisfy approval gates; a step waiting on one is "
                    "still waiting after this request"}


@router.get("/projects/{ident}/pipeline/checkpoints", summary="Stored resumable progress")
def checkpoints(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    scope: str | None = Query(default=None, max_length=64),
    current_only: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    stmt = (select(models.CheckpointRecord)
            .where(models.CheckpointRecord.project_id == project.id)
            .order_by(models.CheckpointRecord.updated_at.desc()))
    if scope:
        stmt = stmt.where(models.CheckpointRecord.scope == scope)
    if current_only:
        stmt = stmt.where(models.CheckpointRecord.is_current.is_(True))
    rows = list(session.scalars(stmt.limit(limit)).all())
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "note": "payloads are the engine's compacted form: large lists are stored as a count "
                "plus a bounded preview, so a checkpoint is resumable evidence, not a dump",
        "checkpoints": [{
            "id": c.id, "scope": c.scope, "key": c.key, "version": int(c.version or 0),
            "is_current": bool(c.is_current), "updated_at": _iso(c.updated_at),
            "payload": deps.redact(dict(c.payload or {})),
        } for c in rows],
    }


@router.get("/runs/{run_id}/tasks", summary="Task rows belonging to one run's project")
def run_tasks(
    run_id: int,
    session: Session = Depends(deps.db_session),
    status: str | None = Query(default=None, max_length=32),
) -> dict:
    run = session.get(models.WorkflowRun, run_id)
    deps.row_or_404(run, "workflow run", run_id)
    codes = [s["code"] for s in wf.workflow_overview()]
    stmt = (select(models.ResearchTask)
            .where(models.ResearchTask.project_id == run.project_id)
            .order_by(models.ResearchTask.id))
    rows = list(session.scalars(stmt).all())
    # Only steps that belong to a workflow definition are exposed as run tasks.
    rows = [t for t in rows if not codes or t.code in codes]
    if status:
        member = deps.coerce_or_400(status, TaskStatus, "status")
        rows = [t for t in rows if str(t.status) == str(member)]
    return {
        "status": "ok",
        "run": run_row(run, with_summary=True),
        "count": len(rows),
        "tasks": [task_row(t) for t in rows],
    }


@router.get("/projects/{ident}/runs", summary="Run history for a project")
def list_runs(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=25, ge=1, le=200),
) -> dict:
    rows = list(session.scalars(
        select(models.WorkflowRun).where(models.WorkflowRun.project_id == project.id)
        .order_by(models.WorkflowRun.id.desc()).limit(limit)
    ).all())
    return {"status": "ok", "project": project.code, "count": len(rows),
            "runs": [run_row(r) for r in rows]}


@router.get("/projects/{ident}/tasks", summary="All tasks for a project")
def list_tasks(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    kind: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict:
    from legalresearch.domain.enums import TaskKind

    stmt = (select(models.ResearchTask)
            .where(models.ResearchTask.project_id == project.id)
            .order_by(models.ResearchTask.id).limit(limit))
    rows = list(session.scalars(stmt).all())
    if kind:
        member = deps.coerce_or_400(kind, TaskKind, "kind")
        rows = [t for t in rows if str(t.kind) == str(member)]
    return {"status": "ok", "project": project.code, "count": len(rows),
            "kinds": TaskKind.values(), "tasks": [task_row(t) for t in rows]}
