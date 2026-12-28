"""The backend loop behind one-click autonomous research, driven by the durable queue.

``directed.advance`` executes one bounded chunk and stops at the next human decision. This
module turns that into a *run*: a durable ``flow_runs`` row owns the project, one queue item per
chunk carries the work to the single worker loop, and the run parks as ``WAITING_HUMAN`` the
moment the flow needs a named person.

The queue in ``services/queue.py`` is the only execution path. ``start``, ``resume`` and the
pipeline routes enqueue work and return; ``run_worker_loop`` is the one loop that claims and
executes it, whether it runs inside the API process or from ``legalresearch worker``.

Guarantees enforced here, not in the browser:

* duplicate starts are refused by the unique ``(project_id, active_slot)`` constraint; a chunk
  key embeds the run id and chunk index, so a re-delivered item cannot advance the flow twice;
* every chunk is retried through the queue's attempt budget and then fails the run;
* cancellation is checked before every chunk and takes effect between steps;
* a process restart leaves rows intact. ``recover_stale`` marks interrupted runs ``PAUSED``;
  a queued chunk that finds its run paused completes without advancing.

Nothing here approves a gate, verifies a claim, submits a manuscript, contacts an editor or
spends money. The human routes do the approving; this loop only continues *machine* work.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from legalresearch import cancellation, config
from legalresearch.db import models
from legalresearch.db.base import get_engine, get_session_factory
from legalresearch.domain.timeutils import utc_now
from legalresearch.failures import classify_failure
from legalresearch.orchestration import directed
from legalresearch.services import projects as project_service
from legalresearch.services import queue as queue_service

log = logging.getLogger(__name__)

RUNNING = "RUNNING"
QUEUED = "QUEUED"
WAITING_HUMAN = "WAITING_HUMAN"
PAUSED = "PAUSED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"
COMPLETED = "COMPLETED"

ACTIVE_STATUSES = (QUEUED, RUNNING)
HUMAN_ACTIONS = {"choose_topic", "approve_protocol", "choose_target", "approve_gate",
                 "review_evidence"}
STOP_ACTIONS = {"blocked", "inspect_failure"}

MAX_CHUNKS = 300
MAX_RETRIES = 3

#: Queue ``step_code`` for a directed-flow chunk. Pipeline rows carry their own step code and a
#: whole-workflow request uses ``PIPELINE_STEP``.
FLOW_STEP = "__flow__"
PIPELINE_STEP = "__pipeline__"


# ------------------------------------------------------------------ row helpers


def active_run(session: Session, project_id: int) -> models.FlowRun | None:
    return session.scalar(select(models.FlowRun).where(
        models.FlowRun.project_id == project_id,
        models.FlowRun.active_slot == 1,
    ))


def latest_run(session: Session, project_id: int) -> models.FlowRun | None:
    return session.scalar(select(models.FlowRun).where(
        models.FlowRun.project_id == project_id).order_by(models.FlowRun.id.desc()))


def history(session: Session, project_id: int, limit: int = 10) -> list[dict]:
    rows = session.scalars(select(models.FlowRun).where(
        models.FlowRun.project_id == project_id)
        .order_by(models.FlowRun.id.desc()).limit(max(1, min(limit, 50)))).all()
    return [run_view(row) for row in rows]


def run_view(run: models.FlowRun) -> dict:
    def iso(value: datetime | None) -> str:
        return value.isoformat() if value else ""

    status = str(run.status or "")
    return {
        "id": run.id,
        "code": run.code,
        "status": status,
        "actor": run.actor,
        "actor_kind": run.actor_kind,
        "active": run.active_slot is not None,
        "current_phase": run.current_phase,
        "next_action": run.next_action,
        "steps_done": int(run.steps_done or 0),
        "chunks": int(run.chunks or 0),
        "max_steps": int(run.max_steps or 0),
        "cancel_requested": bool(run.cancel_requested),
        "stop_reason": run.stop_reason or "",
        "last_error": run.last_error or "",
        "started_at": iso(run.started_at),
        "heartbeat_at": iso(run.heartbeat_at),
        "finished_at": iso(run.finished_at),
        "can_cancel": status in (QUEUED, RUNNING, WAITING_HUMAN),
        "can_resume": status == PAUSED and not bool(run.cancel_requested),
        "detail": dict(run.detail or {}),
    }


def _enqueue_chunk(session: Session, run: models.FlowRun) -> int:
    """Queue the run's next chunk. Keyed by chunk index, so a redelivery is a no-op."""
    chunk = int(run.chunks or 0)
    return queue_service.enqueue(
        session, project_id=run.project_id, step_code=FLOW_STEP,
        idempotency_key=f"flow:{run.id}:{chunk}",
        payload={"kind": "flow", "run_id": run.id, "chunk": chunk},
        priority=150, flow_run_id=run.id, max_attempts=MAX_RETRIES,
    )


# ------------------------------------------------------------------ public actions


def start(session: Session, project: models.ResearchProject, *, actor: str,
          actor_kind: str = "USER", max_steps: int = 24) -> tuple[models.FlowRun, bool, bool]:
    """Create the project's active run, or queue another chunk for it.

    Returns ``(run, created, resumed)``. A live active run is returned with
    ``created=False, resumed=False``; enqueueing its next chunk is idempotent, so a second click
    cannot start competing work.
    """
    existing = active_run(session, project.id)
    if existing is not None:
        # A run parked on a human gate is woken by the decision, not by a start click.
        if str(existing.status) not in (QUEUED, RUNNING, PAUSED):
            return existing, False, False
        resumed = str(existing.status) == PAUSED
        if resumed:
            existing.status = RUNNING
            existing.cancel_requested = False
            existing.stop_reason = "resumed by a start request"
            existing.heartbeat_at = utc_now()
        _enqueue_chunk(session, existing)
        session.commit()
        return existing, False, resumed

    run = models.FlowRun(
        project_id=project.id,
        code=f"FLOW-{uuid.uuid4().hex[:10]}",
        status=QUEUED,
        active_slot=1,
        actor=actor or "",
        actor_kind=actor_kind,
        max_steps=max(1, min(int(max_steps), directed.MAX_STEPS_PER_ADVANCE)),
        detail={"policy": "machine steps only; a named human decides every gate"},
    )
    session.add(run)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        concurrent = active_run(session, project.id)
        if concurrent is None:  # pragma: no cover - the constraint fired for another reason
            raise
        return concurrent, False, False
    project_service.audit(session, project.id, "flow.run.started", "flow_runs", run.id,
                          after={"code": run.code, "actor": actor},
                          actor=actor or "directed-flow", actor_kind=actor_kind)
    _enqueue_chunk(session, run)
    session.commit()
    return run, True, False


def resume(session: Session, project: models.ResearchProject, *, actor: str = "",
           actor_kind: str = "USER") -> tuple[models.FlowRun | None, bool]:
    """Resume a paused run. Does nothing when no paused row exists."""
    run = active_run(session, project.id)
    if run is None:
        run = latest_run(session, project.id)
        if run is None or str(run.status) != PAUSED or run.cancel_requested:
            return None, False
        run.active_slot = 1
    if run.cancel_requested or str(run.status) != PAUSED:
        return run, False
    run.status = RUNNING
    run.stop_reason = "resumed by request"
    run.heartbeat_at = utc_now()
    if actor:
        run.actor = actor
        run.actor_kind = actor_kind
    _enqueue_chunk(session, run)
    session.commit()
    project_service.audit(session, project.id, "flow.run.resumed", "flow_runs", run.id,
                          after={"code": run.code}, actor=actor or run.actor or "directed-flow",
                          actor_kind=actor_kind)
    session.commit()
    return run, True


def cancel(session: Session, project: models.ResearchProject, *, actor: str,
           actor_kind: str = "USER", note: str = "") -> models.FlowRun | None:
    """Ask the active run to stop and cancel any chunk still waiting in the queue."""
    run = active_run(session, project.id)
    if run is None:
        return None
    run.cancel_requested = True
    run.stop_reason = (note or "cancelled by the researcher")[:2000]
    if str(run.status) in (QUEUED, WAITING_HUMAN):
        run.status = CANCELLED
        run.active_slot = None
        run.finished_at = utc_now()
    session.commit()
    project_service.audit(session, project.id, "flow.run.cancel_requested", "flow_runs", run.id,
                          after={"code": run.code, "note": note[:400]},
                          actor=actor or "directed-flow", actor_kind=actor_kind)
    session.commit()
    bind = session.get_bind()
    rows = session.scalars(select(models.RunQueue).where(
        models.RunQueue.flow_run_id == run.id,
        models.RunQueue.state.in_(("QUEUED", "CLAIMED", "RUNNING", "WAITING_APPROVAL")),
    )).all()
    for row in rows:
        try:
            queue_service.cancel(bind, row.id, reason="flow cancelled by the researcher")
        except Exception:  # pragma: no cover - a lost race must not fail the cancel response
            log.warning("could not cancel queued chunk %s", row.id, exc_info=True)
    return run


def resume_after_decision(project_id: int) -> dict:
    """Wake a run parked on a human gate after that gate was approved.

    Called by the human decision routes *after* their transaction commits. It only resumes a
    ``WAITING_HUMAN`` row: a paused, failed, cancelled or completed run is not restarted by a
    decision, and a project with no run is left alone.
    """
    session = get_session_factory()()
    try:
        run = active_run(session, project_id)
        if run is None:
            return {"resumed": False, "reason": "no active flow run"}
        if str(run.status) != WAITING_HUMAN:
            return {"resumed": False, "reason": f"run is {run.status}"}
        if run.cancel_requested:
            return {"resumed": False, "reason": "cancellation was requested"}
        from legalresearch.services import tasks as task_service

        if (run.detail or {}).get("kind") == task_service.RUN_KIND:
            # A manifest run waits on a *queue row* parked at a gate, not on a chunk boundary, so the
            # scheduler wakes those rows. Nothing here decides the gate: it only reads the decision a
            # person already made on the approval route.
            result = task_service.resume_after_decision(session, project_id, run)
            return result if result.get("resumed") else {
                "resumed": False, "reason": "no parked task was approved"}
        run.status = RUNNING
        run.stop_reason = "resumed automatically after a human decision"
        run.heartbeat_at = utc_now()
        _enqueue_chunk(session, run)
        session.commit()
        project_service.audit(session, project_id, "flow.run.auto_resumed", "flow_runs", run.id,
                              after={"code": run.code}, actor="system", actor_kind="SYSTEM")
        session.commit()
        return {"resumed": True, "run": run_view(run)}
    finally:
        session.close()


def recover_stale() -> dict:
    """Mark rows left ``RUNNING`` by a dead process as paused and resumable.

    Called once at application startup, before the worker starts. It does not start work by
    itself: a restart is not a human decision, so the researcher chooses to resume. A chunk
    already in the queue for a paused run completes without advancing it.

    A manifest run is the exception, and the exception is small: its steps are already in the queue
    with leases that expired, so recovery reclaims those leases and rebuilds the ready set from the
    persisted task rows, then reports the state the rows imply. No run is started that a person did
    not start, and no gate is passed that a person did not approve.
    """
    session = get_session_factory()()
    try:
        from legalresearch.services import tasks as task_service

        rows = session.scalars(select(models.FlowRun).where(
            models.FlowRun.status.in_((QUEUED, RUNNING)),
            models.FlowRun.active_slot == 1,
        )).all()
        touched = 0
        for run in rows:
            if (run.detail or {}).get("kind") == task_service.RUN_KIND:
                continue
            run.status = PAUSED
            run.stop_reason = "interrupted by a process restart; resume to continue"
            run.heartbeat_at = utc_now()
            touched += 1
        if touched:
            session.commit()
            log.info("flow runner: marked %s interrupted run(s) as PAUSED", touched)
        try:
            recovered = task_service.recover()
        except Exception as exc:  # noqa: BLE001 - a manifest problem must not hide flow recovery
            log.warning("manifest recovery failed: %s: %s", type(exc).__name__, exc)
            recovered = {"error": f"{type(exc).__name__}: {exc}"[:200]}
        return {"paused": touched, "manifest": recovered}
    except Exception as exc:  # pragma: no cover - startup must not be blocked by this sweep
        session.rollback()
        log.warning("flow runner recovery failed: %s", exc)
        return {"paused": 0, "error": f"{type(exc).__name__}: {exc}"}
    finally:
        session.close()


# ------------------------------------------------------------------ handlers


def _finish(session: Session, run: models.FlowRun, status: str, reason: str) -> None:
    run.status = status
    run.stop_reason = (reason or "")[:4000]
    run.heartbeat_at = utc_now()
    if status in (FAILED, CANCELLED, COMPLETED):
        run.finished_at = utc_now()
        run.active_slot = None
        run.cancel_requested = status == CANCELLED
    session.commit()
    project_service.audit(session, run.project_id, f"flow.run.{status.lower()}", "flow_runs",
                          run.id, after={"code": run.code, "reason": (reason or "")[:300]},
                          actor=run.actor or "directed-flow", actor_kind=run.actor_kind or "USER")
    session.commit()


def _cancellation_watch(run_id: int, *, lease_alive=None):
    """A cheap predicate the gateways ask between calls; reads the flag at most twice a second.

    It probes with its own short-lived session: the running handler's session may hold
    unflushed work, and an autoflush triggered from inside a network call would write a
    half-finished step.
    """
    state = {"checked": 0.0, "reason": ""}

    def watch() -> str | None:
        now = time.monotonic()
        if now - state["checked"] < 0.5:
            return state["reason"]
        state["checked"] = now
        if lease_alive is not None and not lease_alive():
            state["reason"] = "this worker lost its queue lease"
            return state["reason"]
        try:
            with get_session_factory()() as probe:
                flagged = probe.scalar(select(models.FlowRun.cancel_requested).where(
                    models.FlowRun.id == run_id))
        except Exception:  # a probe must never break the run it observes
            return state["reason"]
        if flagged:
            state["reason"] = "the run was cancelled by the researcher"
        return state["reason"]

    return watch


def _execute_flow_chunk(session: Session, payload: dict, *, lease_alive=None) -> tuple[str, str]:
    """Advance one chunk. Returns ``("done"|"park", outcome)`` for the queue transition."""
    if lease_alive is not None and not lease_alive():
        return "done", "lease_lost"
    run = session.get(models.FlowRun, int(payload.get("run_id") or 0))
    if run is None:
        return "done", "run_gone"
    if int(payload.get("chunk", -1)) < int(run.chunks or 0):
        return "done", "stale_chunk"
    if run.cancel_requested:
        _finish(session, run, CANCELLED, run.stop_reason or "cancelled by the researcher")
        return "done", "cancelled"
    if str(run.status) not in (QUEUED, RUNNING):
        # A chunk delivered after a restart found the run paused; it must not advance it.
        return "done", f"run_{str(run.status or 'unknown').lower()}"
    project = session.get(models.ResearchProject, run.project_id)
    if project is None:
        _finish(session, run, FAILED, "project no longer exists")
        return "done", "project_gone"
    if int(run.chunks or 0) >= MAX_CHUNKS:
        _finish(session, run, PAUSED, f"chunk limit reached ({MAX_CHUNKS}); resume to continue")
        return "done", "chunk_limit"

    settings = config.get_settings()
    run.status = RUNNING
    run.started_at = run.started_at or utc_now()
    run.heartbeat_at = utc_now()
    session.commit()

    token = cancellation.install(_cancellation_watch(run.id, lease_alive=lease_alive))
    try:
        outcome = directed.advance(
            session, project, settings,
            actor=run.actor or "directed-flow",
            max_steps=min(int(run.max_steps or 24), directed.MAX_STEPS_PER_ADVANCE),
        )
    finally:
        cancellation.remove(token)
    if lease_alive is not None and not lease_alive():
        session.rollback()
        return "done", "lease_lost"
    flow = outcome.get("flow") or {}
    progress = flow.get("progress") or {}
    next_action = flow.get("next_action") or {}
    action = next_action.get("type") or ""
    phase = str(flow.get("current_phase") or "")

    detail = dict(run.detail or {})
    idle = int(detail.get("idle_chunks") or 0)
    last_steps = int(detail.get("idle_steps") or run.steps_done or 0)
    last_phase = str(detail.get("idle_phase") or "")

    run.chunks = int(run.chunks or 0) + 1
    run.steps_done = int(progress.get("steps_done") or run.steps_done or 0)
    run.current_phase = phase
    run.next_action = action
    run.heartbeat_at = utc_now()
    run.status = RUNNING

    if action in HUMAN_ACTIONS:
        _finish(session, run, WAITING_HUMAN, next_action.get("label") or f"waiting on {action}")
        return "done", "waiting_human"
    if action == "complete":
        _finish(session, run, COMPLETED, "the flow is complete")
        return "done", "completed"
    if action in STOP_ACTIONS or action != "run":
        reason = (next_action.get("label") or next_action.get("reason")
                  or outcome.get("note") or f"flow parked at {action or 'an unknown action'}")
        _finish(session, run, PAUSED, reason)
        return "done", "paused"

    idle = idle + 1 if (run.steps_done == last_steps and phase == last_phase) else 0
    detail.update({"idle_chunks": idle, "idle_steps": run.steps_done, "idle_phase": phase})
    run.detail = detail
    if idle >= 3:
        _finish(session, run, PAUSED,
                "three consecutive chunks made no progress; examine the workflow before resuming")
        return "done", "no_progress"

    # Queued in the same transaction as the chunk counter, so a crash cannot lose the successor.
    _enqueue_chunk(session, run)
    session.commit()
    return "done", "advanced"


def _execute_pipeline_item(session: Session, project_id: int, step_code: str,
                           payload: dict, *, lease_alive=None) -> tuple[str, str]:
    from legalresearch.domain.enums import TaskStatus
    from legalresearch.orchestration import handlers  # noqa: F401 - registers handlers
    from legalresearch.orchestration import workflow as wf

    kind = str(payload.get("kind") or "pipeline")
    run_name = str(payload.get("run_name") or wf.WORKFLOW_NAME)
    only = str(payload.get("only") or "")
    if not only and step_code not in ("", FLOW_STEP, PIPELINE_STEP):
        only = step_code
    max_steps = max(1, min(int(payload.get("max_steps") or 40), 200))
    halt_on_block = bool(payload.get("halt_on_block"))
    actor = str(payload.get("actor") or "queue-worker")
    settings = config.get_settings()

    if kind == "task":
        # A manifest step: the scheduler owns its state row, this loop only owns the lease. The
        # cancellation watch is installed here rather than inside the service so that the flag is
        # read through the same contextvar the gateways and the engine's deadline check already use.
        from legalresearch.services import tasks as task_service

        token = cancellation.install(
            _cancellation_watch(int(payload.get("run_id") or 0), lease_alive=lease_alive))
        try:
            return task_service.execute_step(session, project_id, only or step_code, payload,
                                            settings=settings, actor=actor)
        finally:
            cancellation.remove(token)

    if kind == "resume":
        from legalresearch.orchestration.engine import Orchestrator

        engine = Orchestrator(
            session, project_id, wf.build_workflow(), run_name=run_name, settings=settings,
            max_steps=max_steps, halt_on_block=halt_on_block, actor=actor)
        engine.resume(only=only, max_steps=max_steps)
    else:
        wf.run_pipeline(
            session, project_id, run_name=run_name, max_steps=max_steps,
            halt_on_block=halt_on_block, only=only, settings=settings, actor=actor)
    session.commit()

    if only:
        task = session.scalar(select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == only))
        if task is not None and str(task.status) == TaskStatus.WAITING_APPROVAL.value:
            return "park", "waiting_approval"
    return "done", "ok"


# ------------------------------------------------------------------ worker


def _record_flow_error(engine, payload: dict, error: str, *, exhausted: bool,
                       failure_class: str = "", retryable: bool = True) -> None:
    session = get_session_factory()()
    try:
        run = session.get(models.FlowRun, int(payload.get("run_id") or 0))
        if run is None or str(run.status) in (COMPLETED, CANCELLED):
            return
        run.last_error = error[:4000]
        detail = dict(run.detail or {})
        detail["last_error_class"] = failure_class
        detail["last_error_retryable"] = bool(retryable)
        detail["last_error_at"] = utc_now().isoformat()
        run.detail = detail
        if exhausted:
            _finish(session, run, FAILED, "stopped after repeated step failures")
        else:
            session.commit()
    finally:
        session.close()


#: A released manifest row is waiting on a sibling in the same run, not on anything the queue can
#: see. Without a short hold-back it is claimable the instant it is released, so an idle worker
#: thread spends its whole poll interval re-claiming a task that still cannot start.
NOT_READY_DELAY_SECONDS = 5


def _execute_item(engine, item: dict) -> str:
    """Execute one claimed row and settle it in the queue. Never raises to the loop."""
    queue_id = int(item["id"])
    owner = str(item.get("owner") or "")
    fencing_token = int(item.get("fencing_token") or 0)
    payload = dict(item.get("payload_json") or {})
    outcome = "error"
    keeper = queue_service.LeaseKeeper(
        engine, queue_id, owner, fencing_token).start()

    def lease_alive() -> bool:
        return (not keeper.lost.is_set()
                and queue_service.holds_lease(engine, queue_id, owner, fencing_token))

    session = get_session_factory()()
    try:
        if payload.get("kind") == "flow":
            _action, outcome = _execute_flow_chunk(session, payload, lease_alive=lease_alive)
        else:
            _action, outcome = _execute_pipeline_item(
                session, int(item["project_id"]), str(item.get("step_code") or ""), payload,
                lease_alive=lease_alive)
        if not lease_alive():
            log.warning("queue item %s lost its lease before settlement", queue_id)
        elif _action == "park":
            queue_service.park(engine, queue_id, owner, reason=outcome,
                               fencing_token=fencing_token)
        elif _action == "release":
            # A manifest step whose preconditions are not met yet: the attempt budget stays intact,
            # because waiting for an upstream sibling is not this step failing. The delay keeps the
            # row out of the claim window for that wait instead of spinning a worker on it.
            queue_service.release(engine, queue_id, owner,
                                  delay_seconds=NOT_READY_DELAY_SECONDS,
                                  fencing_token=fencing_token)
        elif _action == "fail":
            queue_service.fail(engine, queue_id, owner, error=outcome, retryable=True,
                               failure_class="task_retry", fencing_token=fencing_token)
        elif _action == "error":
            queue_service.fail(engine, queue_id, owner, error=outcome, retryable=False,
                               failure_class="task_terminal", fencing_token=fencing_token)
        else:
            queue_service.complete(engine, queue_id, owner, outcome=outcome,
                                   fencing_token=fencing_token)
        if payload.get("kind") == "task":
            # The scheduler derived the run's status while this row still held its lease, so the run
            # cannot yet see that its last piece of work ended: a lease that this worker has just
            # closed is by definition no longer held, which is exactly when the re-derivation is
            # needed. The queue owns the row; the run's own state is a scheduler question, so it goes
            # back through the service that writes it, recomputed from the rows as they now stand.
            from legalresearch.services import tasks as task_service
            task_service.refresh_run(session, int(item["project_id"]),
                                     int(payload.get("run_id") or 0), actor=owner)
    except Exception as exc:
        session.rollback()
        log.exception("queue item %s failed", queue_id)
        error = f"{type(exc).__name__}: {exc}"
        failure = classify_failure(exc)
        failure_class = str(failure["category"])
        retryable = bool(failure["retryable"])
        attempts = int(item.get("attempt") or 0)
        max_attempts = int(item.get("max_attempts") or 3)
        exhausted = (not retryable) or attempts >= max_attempts
        if lease_alive() and payload.get("kind") == "flow":
            try:
                _record_flow_error(engine, payload, error, exhausted=exhausted,
                                   failure_class=failure_class, retryable=retryable)
            except Exception:  # pragma: no cover - best effort; the queue row is what matters
                log.exception("could not record flow error for item %s", queue_id)
        if lease_alive():
            queue_service.fail(engine, queue_id, owner, error=error, retryable=retryable,
                               failure_class=failure_class, fencing_token=fencing_token)
        outcome = "failed"
    finally:
        keeper.stop()
        session.close()
    return outcome


#: ``queue_service.claim`` reads ``pool_caps=None`` as "no ceilings". This sentinel asks the loop to
#: read them from the manifest once at startup, so a caller can still suppress them deliberately.
AUTO_CAPS = object()

MAX_WORKER_THREADS = 8


def manifest_pool_caps(threads: int | None = None) -> dict[str, int] | None:
    """The declared task pools' ceilings, as ``claim`` wants them.

    ``None`` when there is no loadable manifest: the queue then behaves exactly as it did before pools
    existed, and a broken manifest must not stop the worker from draining pipeline work.
    """
    from legalresearch.services import tasks as task_service

    try:
        graph = task_service.load_graph()
        wanted = threads if threads else int(config.get_settings().task_worker_threads)
        return task_service.pool_caps(graph, threads=wanted)
    except Exception as exc:  # noqa: BLE001 - the queue outlives any single manifest
        log.warning("queue worker: no manifest pool ceilings (%s: %s)",
                    type(exc).__name__, exc)
        return None


def run_worker_loop(*, stop_event: threading.Event | None = None, poll_seconds: float = 0.25,
                    once: bool = False, pool_caps: Any = AUTO_CAPS) -> int:
    """The single execution loop: reclaim, claim, execute, settle. Returns items executed."""
    engine = get_engine()
    owner = queue_service.worker_owner()
    caps = manifest_pool_caps() if pool_caps is AUTO_CAPS else pool_caps
    executed = 0
    while True:
        if stop_event is not None and stop_event.is_set():
            return executed
        try:
            queue_service.reclaim_expired(engine)
        except Exception:  # pragma: no cover - a transient lock must not stop the worker
            log.warning("queue reclaim failed", exc_info=True)
        if stop_event is not None and stop_event.is_set():
            return executed
        item = queue_service.claim(engine, owner, pool_caps=caps)
        if item is None:
            if once:
                return executed
            if stop_event is not None:
                stop_event.wait(poll_seconds)
            else:
                time.sleep(poll_seconds)
            continue
        _execute_item(engine, item)
        executed += 1


def drain_queue(*, max_items: int = 200, pool_caps: Any = AUTO_CAPS) -> int:
    """Synchronously execute what is queued now. Used by tests and by one-shot maintenance."""
    engine = get_engine()
    owner = queue_service.worker_owner()
    caps = manifest_pool_caps() if pool_caps is AUTO_CAPS else pool_caps
    executed = 0
    for _ in range(max(1, int(max_items))):
        queue_service.reclaim_expired(engine)
        item = queue_service.claim(engine, owner, pool_caps=caps)
        if item is None:
            break
        _execute_item(engine, item)
        executed += 1
    return executed


_WORKER_LOCK = threading.Lock()
_WORKERS: list[threading.Thread] = []
_WORKER_STOP: threading.Event | None = None


def worker_threads() -> list[threading.Thread]:
    """The worker threads this process started, alive or not. For the ops surface and the tests."""
    with _WORKER_LOCK:
        return list(_WORKERS)


def start_worker(*, poll_seconds: float = 0.25,
                 count: int | None = None) -> list[threading.Thread]:
    """Start this process's queue workers, or return the ones already running.

    ``count`` defaults to ``settings.task_worker_threads``. Each thread takes its own lease, so the
    threads parallelise work *across* projects; inside one project the engine's per-project lock still
    serialises handlers, because a step writes the shared pipeline mirror. The manifest's pool ceilings
    are computed once and shared, so the threads compete for a pool rather than each holding one.
    """
    global _WORKER_STOP
    with _WORKER_LOCK:
        alive = [thread for thread in _WORKERS if thread.is_alive()]
        if alive:
            _WORKERS[:] = alive
            return list(alive)
        wanted = count if count else int(config.get_settings().task_worker_threads)
        wanted = max(1, min(wanted, MAX_WORKER_THREADS))
        caps = manifest_pool_caps(wanted)
        stop = threading.Event()
        _WORKER_STOP = stop
        threads = [
            threading.Thread(
                target=run_worker_loop,
                kwargs={"stop_event": stop, "poll_seconds": poll_seconds, "pool_caps": caps},
                name=f"queue-worker-{index + 1}", daemon=True)
            for index in range(wanted)
        ]
        _WORKERS[:] = threads
        for thread in threads:
            thread.start()
        log.info("queue worker: started %s thread(s) with ceilings %s", wanted, caps or "none")
        return list(threads)


def stop_worker(*, timeout: float = 5.0) -> None:
    global _WORKER_STOP
    with _WORKER_LOCK:
        threads, stop_event = list(_WORKERS), _WORKER_STOP
        _WORKERS[:] = []
        _WORKER_STOP = None
    if stop_event is not None:
        stop_event.set()
    for thread in threads:
        thread.join(timeout)


__all__ = ["ACTIVE_STATUSES", "AUTO_CAPS", "CANCELLED", "COMPLETED", "FAILED", "FLOW_STEP",
           "HUMAN_ACTIONS", "MAX_CHUNKS", "MAX_WORKER_THREADS", "NOT_READY_DELAY_SECONDS",
           "PAUSED", "PIPELINE_STEP",
           "QUEUED", "RUNNING", "WAITING_HUMAN",
           "active_run", "cancel", "drain_queue", "history", "latest_run", "manifest_pool_caps",
           "recover_stale", "resume", "resume_after_decision", "run_view", "run_worker_loop",
           "start", "start_worker", "stop_worker", "worker_threads"]
