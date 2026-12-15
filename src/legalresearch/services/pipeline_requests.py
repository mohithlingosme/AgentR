"""Queue one pipeline or resume request — the single place both the API and the CLI enqueue it.

The HTTP route and ``legalresearch run`` must produce the same row shape, otherwise the one
worker loop would need a second dispatch path. This module owns the idempotency key:
``(project, run name, only, attempt)``, so a second request inside one attempt returns the row
already waiting instead of stacking a parallel run.
"""
from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.db.models_queue import ACTIVE_STATES
from legalresearch.domain.enums import TaskStatus
from legalresearch.orchestration import flow_runner
from legalresearch.orchestration import workflow as wf
from legalresearch.services import queue as queue_service

MAX_STEPS_PER_REQUEST = 200


def enqueue_request(session: Session, project: models.ResearchProject, *, kind: str,
                    run_name: str = "", only: str = "", max_steps: int = 40,
                    halt_on_block: bool = False,
                    actor: str = "api-client") -> tuple[int, models.WorkflowRun, int]:
    """Return ``(queue_id, workflow_run, attempt)``; attempt is 0 for a deduplicated request."""
    run_name = (run_name or "").strip() or wf.WORKFLOW_NAME
    only = (only or "").strip()
    base = f"pipeline:{project.id}:{run_name}:{only}"
    active = session.scalar(select(models.RunQueue.id).where(
        models.RunQueue.project_id == project.id,
        models.RunQueue.idempotency_key.like(f"{base}:%"),
        models.RunQueue.state.in_(ACTIVE_STATES),
    ))
    run = session.scalars(select(models.WorkflowRun).where(
        models.WorkflowRun.project_id == project.id,
        models.WorkflowRun.name == run_name,
    ).order_by(models.WorkflowRun.id.desc())).first()
    if run is None:
        run = models.WorkflowRun(project_id=project.id, name=run_name,
                                 status=TaskStatus.PENDING, completed_stages=[],
                                 state={}, summary={})
        session.add(run)
        session.flush()
    if active is not None:
        return int(active), run, 0
    attempt = 1 + int(session.scalar(select(func.count()).select_from(models.RunQueue).where(
        models.RunQueue.idempotency_key.like(f"{base}:%"))) or 0)
    queue_id = queue_service.enqueue(
        session, project_id=project.id, step_code=only or flow_runner.PIPELINE_STEP,
        idempotency_key=f"{base}:{attempt}",
        payload={"kind": kind, "run_name": run_name, "only": only,
                 "max_steps": max(1, min(int(max_steps), MAX_STEPS_PER_REQUEST)),
                 "halt_on_block": bool(halt_on_block), "actor": actor},
        workflow_run_id=run.id)
    return queue_id, run, attempt


__all__ = ["MAX_STEPS_PER_REQUEST", "enqueue_request"]
