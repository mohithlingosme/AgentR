"""Manifest scheduling: turning the declared task graph into rows the existing queue can run.

This module is the only writer of ``research_tasks.manifest_state``, and the only place that
decides *when* a declared task may be picked up. Everything else is reused rather than
re-implemented, because the platform already has a queue, an engine, gates and a run record:

* the rows are the existing ``research_tasks`` (created by ``orchestration.engine.Orchestrator``
  from the compiled ``Step`` list) and the existing ``run_queue`` (one lease per claim);
* the execution is the existing ``Orchestrator.run(only=code)``, so the gate check, the cost
  precheck, the RUNNING-committed-before-handler rule, the step deadline and the retry backoff all
  apply to a manifest step exactly as they do to the 47 pipeline steps;
* the run identity is an existing ``flow_runs`` row, which is what gives a manifest run
  ``cancel_requested``, the single-active-run guard, and the decision-route resume hook;
* state *names* come from ``domain/task_states``, and every write walks that module's transition
  graph. A state is never assigned directly, so ``completed`` cannot be reached from ``running`` by
  a route that merely wanted to close a task out.

Nothing here approves, submits, spends or contacts anyone, and nothing here invents a capability
the manifest asked for: an unavailable tool or an undeclared gate stays a stated gap, and a task
that cannot be honoured stays visibly unfinished.
"""
from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from legalresearch.cost import task_budget
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, TaskStatus
from legalresearch.domain.task_states import (
    automatic_successors, can_transition, is_manifest_state, is_terminal, project, successors,
)
from legalresearch.domain.timeutils import iso, utc_now
from legalresearch.services import queue as queue_service
from legalresearch.services import task_artifacts, task_events
from legalresearch.services.projects import audit, is_approved

log = logging.getLogger(__name__)

#: ``flow_runs.detail["kind"]`` for a run that executes a compiled manifest rather than the
#: directed researcher flow. The queue worker and the decision routes dispatch on this value.
RUN_KIND = "manifest"

#: How far ``advance`` will search for a legal route to a requested state. Real manifests need one
#: or two hops; a longer walk would mean the caller asked for something the graph does not connect.
_MAX_HOPS = 4

#: States a re-offered row can be found in: an expired lease froze it where its dead owner left it,
#: and a spent attempt parked it in ``retry_wait``. None of them is claimable, so ``execute_step``
#: returns the row to ``ready`` before the new lease is recorded.
_STALE_AT_RECLAIM = ("claimed", "running", "validating", "retry_wait")

#: The queue settles a manifest row with one of these five actions, mapped by the worker loop.
#: ``done`` and ``error`` end the row, ``park`` leaves it on a human gate, ``release`` re-queues it
#: without consuming an attempt, and ``fail`` re-queues it under the queue's own backoff.
ACTION_DONE = "done"
ACTION_PARK = "park"
ACTION_RELEASE = "release"
ACTION_FAIL = "fail"
ACTION_ERROR = "error"

#: Queue outcomes a manifest row can settle with. Kept short (``run_queue.outcome`` is 32 chars)
#: and named for what happened rather than for the queue's own state, so the row reads as an event.
OUTCOME_DONE = "task_completed"
OUTCOME_PARK = "waiting_human_review"
OUTCOME_BLOCKED = "blocked_by_upstream"
OUTCOME_CANCELLED = "cancelled_by_human"
OUTCOME_NOT_READY = "dependency_not_ready"

#: The manifest spells priority as one of four words (``orchestration.manifest.PRIORITIES``, enforced
#: at validation); the queue orders by an integer, higher first. ``normal`` is the queue's own default,
#: so a manifest task queued beside a pipeline step keeps the order the queue already implies.
_QUEUE_PRIORITY: dict[str, int] = {"low": 50, "normal": 100, "high": 200, "critical": 300}


class ManifestRefused(RuntimeError):
    """A manifest run the platform will not start, with the code that says why."""

    def __init__(self, code: str, message: str, **detail: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def view(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.detail}


# --------------------------------------------------------------------- the graph


def load_graph(settings: Any = None, *, document: dict | None = None,
               path: str | None = None):
    """The compiled graph for ``config/tasks.json``, or ``ManifestRejected``.

    The document is re-read per call on purpose. A worker that cached a compiled graph would keep
    running the plan that was current when it started, which is exactly the behaviour an operator
    needs to be able to change underneath it.
    """
    from legalresearch.orchestration import manifest as manifest_service

    validated = manifest_service.validate_manifest(
        document if document is not None else manifest_service.load_manifest(path))
    return manifest_service.compile_graph(validated, settings)


def graph_for_run(run: models.FlowRun, settings: Any = None):
    """Recompile the graph a run was planned from.

    A run created from a caller-supplied document carries that document; a run created from the file
    carries its path. Either way the run is executed by the plan it was started with, which is what
    makes a restart, a resume, and a mid-flight edit of the file each behave sensibly.
    """
    detail = dict(run.detail or {})
    document = detail.get("manifest_document")
    if isinstance(document, dict) and document:
        return load_graph(settings, document=document)
    source = str(detail.get("manifest_source") or "")
    return load_graph(settings, path=source or None)


def workflow_id(graph: Any) -> str:
    return str(graph.manifest.workflows[0].workflow_id if graph.manifest.workflows else "")


def pool_caps(graph: Any, *, threads: int) -> dict[str, int]:
    """How many concurrent leases each declared pool may hold.

    Two ceilings, both derived rather than invented: a pool cannot usefully exceed the parallelism
    its own members declare, and it cannot exceed the threads this process actually has to serve
    them. ``claim`` applies these inside its ``BEGIN IMMEDIATE`` transaction, so the count and the
    lease are one decision.
    """
    declared: dict[str, int] = {}
    for node in graph.nodes.values():
        pool = str(node.task.execution.worker_pool or "")
        if not pool:
            continue
        declared[pool] = declared.get(pool, 0) + max(1, int(node.task.execution.max_parallel_instances))
    rooms = max(1, int(threads))
    return {pool: max(1, min(rooms, total)) for pool, total in declared.items()}


# ------------------------------------------------------------------ state writing


def current_state(task: models.ResearchTask, *, queue_state: str = "") -> str:
    """The manifest state a row is in right now, projected from what each layer recorded."""
    stored = str(getattr(task, "manifest_state", "") or "")
    if is_manifest_state(stored):
        return stored
    status = getattr(task.status, "value", task.status)
    return project("", str(status or ""), queue_state)


def _path(source: str, target: str, *, human: bool = False) -> list[str]:
    """The shortest chain of legal edges from ``source`` to ``target``; empty when none exists.

    Breadth-first over ``domain/task_states``, using the automatic edges unless a named human is the
    one asking. This is what stops a caller from writing ``completed`` onto a ``pending`` row: the
    edge has to exist, and if it does not, the state does not move.
    """
    if source == target:
        return []
    if not is_manifest_state(source) or not is_manifest_state(target):
        return []
    frontier = [[source]]
    seen = {source}
    while frontier:
        chain = frontier.pop(0)
        step = chain[-1]
        reachable = successors(step) if human else automatic_successors(step)
        for child in sorted(reachable):
            if child in seen:
                continue
            candidate = chain + [child]
            if child == target:
                return candidate[1:]
            if len(candidate) <= _MAX_HOPS:
                seen.add(child)
                frontier.append(candidate)
    return []


def advance(session: Session, task: models.ResearchTask, target: str, *,
            reason: str = "", actor: str = "system", human: bool = False,
            run_id: int = 0) -> str:
    """Move one task's manifest state along legal edges and return where it ended up.

    Written as a conditional ``UPDATE`` on the state it is leaving, not a blind assignment: two
    workers finishing the same task (a reclaimed lease and its original owner) would otherwise both
    record their own ending, and the second would overwrite the first.

    ``human=True`` also walks the edges reserved for a person, such as ``failed -> ready``. A worker
    passing it is a bug, not a retry, so every caller that is not answering a human action leaves it
    false.

    Each hop the row actually takes appends one event to ``run_events`` (``domain/task_events`` is the
    vocabulary) beside the ``AuditLog`` row this writes. The event names the attempt it belongs to, so
    a task with no queue row -- blocked before it was ever offered, then cancelled -- is recorded in
    the access ledger alone rather than against a lease that never existed.
    """
    source = current_state(task)
    if source == target:
        return source
    hops = _path(source, target, human=human)
    if not hops:
        audit(session, task.project_id, "task.state.refused", "research_tasks", task.id,
              before={"manifest_state": source}, after={"requested": target},
              note=(f"{source} cannot reach {target} through the declared transitions"
                    + (f": {reason}" if reason else "")),
              actor=actor, actor_kind=task_events.actor_kind(human=human))
        return source
    walked = source
    for hop in hops:
        result = session.execute(
            update(models.ResearchTask)
            .where(models.ResearchTask.id == task.id,
                   models.ResearchTask.manifest_state == walked)
            .values(manifest_state=hop)
        )
        if int(result.rowcount or 0) != 1:
            # Another writer moved it. Re-read once and stop: the row's own state is the truth now,
            # and re-deriving a path from it is the caller's next decision, not this one's.
            session.expire(task, ["manifest_state"])
            return current_state(task)
        audit(session, task.project_id, f"task.state.{hop}", "research_tasks", task.id,
              before={"manifest_state": walked}, after={"manifest_state": hop},
              note=(reason or "")[:900], actor=actor,
              actor_kind=task_events.actor_kind(human=human))
        task_events.for_hop(session, task, hop, run_id=run_id, actor=actor, human=human,
                            reason=reason)
        walked = hop
    session.expire(task, ["manifest_state"])
    return walked


# ------------------------------------------------------------- dependency readiness


def dependency_ready(session: Session, project_id: int, node: Any) -> tuple[bool, list[str]]:
    """Whether a declared task may start, and every reason it may not.

    The rules, all read from persisted rows rather than from memory:

    ``validated``  the dependency reached ``COMPLETED`` *and* its declared ``required_output`` is
    present, which ``_produced`` reads either from the task's ``output_payload`` or from the
    ``export_artifacts`` row its completion settlement wrote. A completed row that produced nothing is
    a task that did the work it names, and this is the difference between "ran" and "produced".
    Where the dependency's completion also recorded a contract verdict, ``pass_to_dependents: false``
    blocks here too: an output that is present but does not hold what its artifact declared must not
    propagate. ``human_approved`` additionally requires a settled APPROVED record for the
    dependency's own gate.
    Where that gate is not an ``ApprovalGate`` member yet, the task is *not* ready and says so:
    inventing a pass for an unenforced gate is how a review step becomes decorative.

    A task's own spent ``resource_budget`` blocks it as firmly as a failed dependency does, and is
    answered here rather than only at the step boundary. Whichever code asks "may this task start" has
    to hear the same answer, or the pass that lifts a dependency block also lifts a budget halt --
    writing ``ready`` over ``blocked`` in the same settlement that recorded the halt, and re-offering a
    row whose first call will be refused again. The blocker carries the ``blocks `` prefix because no
    upstream completion changes it: only a person raising the manifest's numbers does.
    """
    blockers: list[str] = []
    code = str(node.task.task_id or "")
    own = session.scalars(
        select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == code)
    ).first()
    if own is not None:
        own_status = str(getattr(own.status, "value", own.status) or "")
        if own_status == TaskStatus.BUDGET_HALTED.value:
            block = (own.checkpoint or {}).get("budget") or {}
            spent = ", ".join(str(c) for c in (block.get("exhausted") or [])) or "its declared ceiling"
            return False, [f"blocks {code} (resource_budget spent: {spent})"]
    for dep in node.task.dependencies:
        dep_code = str(dep.task_id)
        dep_task = session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == project_id,
                models.ResearchTask.code == dep_code)
        ).first()
        if dep_task is None:
            blockers.append(f"{dep_code} has not been planned yet")
            continue
        status = str(getattr(dep_task.status, "value", dep_task.status) or "")
        if status != TaskStatus.COMPLETED.value:
            if current_state(dep_task) == "cancelled":
                # ``TaskStatus`` has no cancelled member, so the engine's column still reads PENDING
                # for a task a person called off. Its dependent is stopped, not waiting: the
                # prerequisite it declares is never going to complete now.
                blockers.append(f"blocks {dep_code} (cancelled)")
                continue
            kind = "blocks" if status in (TaskStatus.FAILED.value, TaskStatus.BLOCKED.value,
                                          TaskStatus.BUDGET_HALTED.value,
                                          TaskStatus.SKIPPED.value) else "awaits"
            blockers.append(f"{kind} {dep_code} (currently {status})")
            continue
        wanted = str(dep.required_output or "")
        output = dep_task.output_payload or {}
        if wanted and not _produced(session, dep_task, wanted, output):
            blockers.append(f"{dep_code} completed without producing {wanted!r}")
        else:
            # The output exists, so the question is whether it holds what its contract declared. The
            # verdict was written when the dependency completed, onto the row -- not kept in memory --
            # because a dependent can start in a later process than the one that ran its dependency.
            verdict = (dep_task.checkpoint or {}).get("contract")
            if isinstance(verdict, dict) and verdict.get("pass_to_dependents") is False:
                why = "; ".join(str(r) for r in (verdict.get("blocking_reasons") or []))[:280]
                blockers.append(
                    f"{dep_code} produced {wanted!r} but its artifact failed its output contract: "
                    f"{why or 'no reason recorded'}")
        if str(dep.condition or "").lower() == "human_approved":
            gate = _gate_of(session, project_id, dep_code)
            if gate is None:
                blockers.append(
                    f"{dep_code} needs a human approval this build cannot record yet "
                    "(its gate arrives with its enforcement)")
            elif not is_approved(session, project_id, gate, "task", dep_code):
                blockers.append(f"{dep_code} awaits its {gate.value} decision")
    return not blockers, blockers


def _produced(session: Session, dep_task: models.ResearchTask, wanted: str,
              output: dict) -> bool:
    """Whether a completed dependency actually holds the output its dependent names.

    Two ways to hold it, because the platform records an artifact in both places. A handler may key its
    ``output_payload`` by the artifact type, which is what a step that returns one document does. Or the
    settlement on completion may have written the ``export_artifacts`` row that ``services/task_artifacts.record``
    owns -- which is what happens for every shipped step, since the eight handlers in
    ``orchestration/handlers.py`` return their own summary keys and ``orchestration.contract.artifact_body``
    then treats the whole payload as the artifact body. Requiring the first shape alone would mean a
    real task could complete its contract and still never release a dependent. The type is compared as
    stored, which is the manifest's name truncated to the column's width, and the row has to carry
    bytes: ``byte_count`` is the size of the canonical JSON that was hashed, so a zero-byte artifact is
    a placeholder rather than a document.

    A row is not a verdict about its contents, which the caller reads from the recorded contract; it is
    only the evidence that the step handed something over to be recorded. A step that returned an
    empty payload has no such evidence and is refused before the lookup, since there is nothing for the
    settlement to have stored as a body. That is the difference between a handler that produced nothing
    and one that produced a document whose fields do not hold up: the first never made the output, the
    second made it and is judged by ``validate_contract``.
    """
    if wanted in output and output.get(wanted) not in (None, "", [], {}):
        return True
    if not output:
        return False
    row = session.scalars(
        select(models.ExportArtifact).where(
            models.ExportArtifact.task_id == int(dep_task.id),
            models.ExportArtifact.artifact_type == wanted[:48])
    ).first()
    return row is not None and int(row.byte_count or 0) > 0


def _gate_of(session: Session, project_id: int, code: str) -> Any:
    """The approval gate recorded on a planned step, read from the row itself.

    Read from the task rather than the graph because the row is what a resume sees after a manifest
    edit: if the declared gate changed, the recorded one is the gate that must be settled.
    """
    stored = session.scalars(
        select(models.ResearchTask.approval_gate).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == code)
    ).first()
    return ApprovalGate.coerce(stored, None)


# ------------------------------------------------------------------------ planning


def active_manifest_run(session: Session, project_id: int) -> models.FlowRun | None:
    return session.scalars(
        select(models.FlowRun).where(
            models.FlowRun.project_id == project_id,
            models.FlowRun.active_slot == 1,
        ).order_by(models.FlowRun.id.desc())
    ).first()


def _seed_rows(session: Session, project_id: int, graph: Any, *, actor: str,
               settings: Any = None) -> None:
    """Hand the task rows to the engine, then give a never-scheduled row its projected state.

    ``plan(reset_failed=False, release_approved=True)`` is the platform's existing answer to two
    questions a manifest run has to ask the same way the directed flow asks them: do not resurrect a
    task whose budget is spent, and do let a step whose gate a named human approved return to
    ``PENDING``. Re-calling it after a decision is what makes a resume real work rather than a queue
    row pointing at a task that still says it is waiting.
    """
    from legalresearch.orchestration.engine import Orchestrator

    engine = Orchestrator(session, project_id, graph.steps(), run_name=workflow_id(graph),
                          settings=settings, max_steps=max(1, len(graph.order)),
                          halt_on_block=False, actor=actor, commit_steps=False)
    engine.plan(reset_failed=False, release_approved=True)
    for code in graph.order:
        task = engine.task(code)
        if task is None:  # pragma: no cover - plan() creates one row per step
            continue
        if not str(task.manifest_state or ""):
            # Seeding, not a transition: a row that has never been scheduled has no state to leave,
            # and the projection is what the platform already knows about it.
            task.manifest_state = current_state(task)
    session.flush()


def plan_run(session: Session, project: models.ResearchProject, *, actor: str,
             settings: Any = None, document: dict | None = None, path: str | None = None,
             resume_existing: bool = True) -> dict:
    """Plan a manifest run: the rows, the run record, and the tasks that may start now.

    Idempotent by construction. ``uq_task_project_code`` means a second call refreshes the same
    ``research_tasks`` rows instead of duplicating them, and ``ux_run_queue_active_idem`` means a
    second enqueue of the same task returns the row that is already waiting.

    ``document`` plans from a document the caller supplied rather than the file. Such a run records the
    document on itself, so a later worker, a restart, or a resume executes the plan it was started
    from instead of whatever the file happens to say on that day.
    """
    from legalresearch.orchestration import handlers  # noqa: F401 - registers handlers

    existing = _manifest_run(session, project.id) if resume_existing else None
    # A re-plan follows the run's own provenance -- the same file, or the document it started with --
    # rather than whatever the caller or the file says now.
    graph = (graph_for_run(existing, settings) if existing is not None
             else load_graph(settings, document=document, path=path))
    name = workflow_id(graph) or "manifest"
    if existing is not None:
        run = existing
        created = False
    else:
        other = active_manifest_run(session, project.id)
        if other is not None:
            raise ManifestRefused(
                "flow_run_active",
                "this project already has an active run, and one project has one run at a time",
                run_code=str(other.code), run_kind=str((other.detail or {}).get("kind") or "flow"))
        detail: dict[str, Any] = {
            "kind": RUN_KIND, "workflow_id": name,
            "manifest_version": str(graph.manifest.manifest_version),
            "manifest_source": str(path or "config/tasks.json"),
            "tasks": list(graph.order),
        }
        if document is not None:
            detail["manifest_document"] = document
        run = models.FlowRun(
            project_id=project.id, code=_run_code(project), status="QUEUED", actor=actor,
            actor_kind="USER", active_slot=1, max_steps=max(1, len(graph.order)),
            current_phase=name, next_action="plan", detail=detail,
            started_at=utc_now(), heartbeat_at=utc_now(),
        )
        try:
            with session.begin_nested():
                session.add(run)
                session.flush()
        except IntegrityError as exc:
            raise ManifestRefused(
                "flow_run_active",
                "another run claimed this project's single active slot first",
                detail=f"{type(exc).__name__}") from exc
        created = True

    _seed_rows(session, project.id, graph, actor=actor or "task-scheduler", settings=settings)
    session.flush()

    unlocked = unlock_ready(session, project.id, graph, run.id, actor=actor)
    audit(session, project.id, "task.run.planned", "flow_runs", run.id,
          after={"workflow": name, "tasks": len(graph.order), "ready": unlocked,
                 "gaps": len(graph.gaps), "created": created},
          actor=actor or "task-scheduler", actor_kind="USER")
    # Derived before returning, so the run already reads as the work it holds: a planned run with a
    # queued row is ``RUNNING``/``worker`` for the overview, and a plan whose every task is waiting
    # on a person says so on the first read rather than after a worker has tried and failed to move.
    refresh_run_state(session, run, graph, project.id, actor=actor or "task-scheduler")
    session.commit()
    return {
        "status": "ok", "created": created, "run": _run_row(run),
        "workflow": name, "planned": len(graph.order), "ready": unlocked,
        "gaps": len(graph.gaps),
        "note": (f"{len(unlocked)} of {len(graph.order)} declared tasks can start now; the rest "
                 "name the dependency or decision they are waiting on"),
    }


def _run_code(project: models.ResearchProject) -> str:
    return f"task-{(project.code or 'p')[:18]}-{uuid.uuid4().hex[:6]}"[:32]


def _manifest_run(session: Session, project_id: int,
                  run_id: int = 0) -> models.FlowRun | None:
    stmt = select(models.FlowRun).where(models.FlowRun.project_id == project_id,
                                        models.FlowRun.detail["kind"].as_string() == RUN_KIND)
    if run_id:
        stmt = stmt.where(models.FlowRun.id == int(run_id))
    else:
        stmt = stmt.where(models.FlowRun.active_slot == 1)
    return session.scalars(stmt.order_by(models.FlowRun.id.desc())).first()


def _run_row(run: models.FlowRun) -> dict[str, Any]:
    return {
        "id": run.id, "code": run.code, "status": str(run.status),
        "workflow_id": str((run.detail or {}).get("workflow_id") or ""),
        "cancel_requested": bool(run.cancel_requested),
        "stop_reason": (run.stop_reason or "")[:400], "last_error": (run.last_error or "")[:400],
        "tasks": list((run.detail or {}).get("tasks") or []),
        "started_at": run.started_at.isoformat() if run.started_at else "",
        "finished_at": run.finished_at.isoformat() if run.finished_at else "",
    }


# ---------------------------------------------------------------------- scheduling


def _queue_priority(value: str) -> int:
    """The integer the queue orders by, for a word the manifest declared.

    Validation already restricts the words, so anything else means the caller compiled a document it
    did not check. Refusing beats defaulting: a task nobody ranked would be ranked by accident.
    """
    try:
        return _QUEUE_PRIORITY[str(value)]
    except KeyError as exc:
        raise ManifestRefused(
            "manifest_unknown_priority",
            f"priority {value!r} is not one of {', '.join(_QUEUE_PRIORITY)}, so the queue has no "
            "order to place this task in", priority=str(value)) from exc


def enqueue_task(session: Session, project_id: int, graph: Any, run_id: int, task_id: str,
                 *, actor: str = "task-scheduler", instance_key: str = "") -> dict[str, Any]:
    """Queue one ready task, returning the row that already covers it when there is one."""
    node = graph.nodes.get(task_id)
    if node is None:
        raise ManifestRefused("task_not_in_manifest",
                              f"{task_id} is not a task in the declared workflow", task_id=task_id)
    payload = dict(node.step.payload)
    payload.update({
        "kind": "task", "run_id": int(run_id), "task_id": task_id,
        "workflow_id": workflow_id(graph), "actor": actor,
        "run_name": workflow_id(graph),
    })
    key = f"task:{run_id}:{task_id}" + (f":{instance_key}" if instance_key else "")
    queue_id = queue_service.enqueue(
        session, project_id=project_id, step_code=task_id, idempotency_key=key[:200],
        payload=payload, priority=_queue_priority(node.task.priority),
        flow_run_id=int(run_id), max_attempts=int(node.step.max_attempts),
        worker_pool=str(node.task.execution.worker_pool or ""))
    # ``task.created`` names the moment the declared task became executable work, which is the queue
    # row rather than the plan: a row the scheduler never offers has no attempt to report on, and the
    # plan run already says so in the access ledger.
    task_events.emit(session, event="task.created", project_id=project_id, queue_id=queue_id,
                     task=_task_row(session, project_id, task_id), task_code=task_id, actor=actor,
                     reason=f"queued on pool "
                            f"{node.task.execution.worker_pool or 'unpooled'} for run {run_id}",
                     detail={"state": "ready", "workflow": workflow_id(graph)})
    return {"task_id": task_id, "queue_id": queue_id, "worker_pool": payload["worker_pool"],
            "max_parallel_instances": int(node.task.execution.max_parallel_instances)}


def _task_row(session: Session, project_id: int, code: str) -> models.ResearchTask | None:
    return session.scalars(
        select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == code)
    ).first()


def unlock_ready(session: Session, project_id: int, graph: Any, run_id: int, *,
                 actor: str = "task-scheduler") -> list[dict[str, Any]]:
    """Queue every task whose dependencies are met and that has nothing in flight.

    The ready set is *materialised* as ``available_at <= now`` on a live queue row rather than
    recomputed by the worker: that is what lets ``claim`` honour priority without reading the
    manifest, and why a task cannot start out of order even when a lease is reclaimed.
    """
    started: list[dict[str, Any]] = []
    for task_id in graph.order:
        node = graph.nodes[task_id]
        task = session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == project_id,
                models.ResearchTask.code == task_id)
        ).first()
        if task is None:
            continue
        state = current_state(task)
        waiting = float((task.checkpoint or {}).get("retry_at") or 0.0) > time.time()
        if state == "retry_wait" and waiting:
            # A deferred retry belongs to the backoff, not to this loop. Reviving it here would write
            # ``ready`` over ``retry_wait`` in the same settlement that recorded the wait, so the state
            # a person reads would claim the task was runnable while the engine said it was not.
            continue
        if state in ("completed", "cancelled", "skipped", "needs_human_review", "claimed",
                     "running", "validating"):
            continue
        ready, blockers = dependency_ready(session, project_id, node)
        if not ready:
            if state != "blocked":
                advance(session, task, "blocked", reason="; ".join(blockers)[:900], actor=actor,
                        run_id=run_id)
            continue
        queued = session.scalar(
            select(models.RunQueue.id).where(
                models.RunQueue.project_id == project_id,
                models.RunQueue.step_code == task_id,
                models.RunQueue.flow_run_id == int(run_id),
                models.RunQueue.state.in_(("QUEUED", "CLAIMED", "RUNNING", "WAITING_APPROVAL")),
            )
        )
        admission = {"task_id": task_id, "worker_pool": str(node.task.execution.worker_pool or ""),
                     "max_parallel_instances": int(node.task.execution.max_parallel_instances),
                     "queue_id": int(queued or 0), "enqueued": False}
        if queued is None:
            admission.update(enqueue_task(session, project_id, graph, run_id, task_id,
                                          actor=actor))
            admission["enqueued"] = True
        if current_state(task) != "ready":
            advance(session, task, "ready",
                    reason="every declared dependency is satisfied", actor=actor, run_id=run_id)
        started.append(admission)
    session.flush()
    return started


# ----------------------------------------------------------------------- execution


def execute_step(session: Session, project_id: int, task_code: str, payload: dict,
                 *, settings: Any = None, actor: str = "queue-worker") -> tuple[str, str]:
    """Run exactly one declared task and record what happened.

    Returns an ``(action, outcome)`` pair for the queue worker: ``done`` settles the row, ``park``
    leaves it on a human gate, ``release`` returns it without consuming an attempt, ``fail`` re-queues
    it under the queue's own backoff, and ``error`` ends the row as failed. The worker owns the lease;
    this function owns the task row, and neither writes the other's column.
    """
    from legalresearch.orchestration import handlers  # noqa: F401 - registers handlers
    from legalresearch.orchestration.engine import Orchestrator

    run = session.get(models.FlowRun, int(payload.get("run_id") or 0))
    if run is None:
        raise ManifestRefused("task_run_missing",
                              f"the run this task belonged to ({payload.get('run_id')}) is gone",
                              task_id=task_code)
    graph = graph_for_run(run, settings)
    name = workflow_id(graph)
    node = graph.nodes.get(task_code)
    if node is None:
        raise ManifestRefused("task_not_in_manifest",
                              f"{task_code} is not a task in the declared workflow",
                              task_id=task_code)

    ready, blockers = dependency_ready(session, project_id, node)
    if not ready:
        return _refuse_not_ready(session, project_id, graph, run, node, task_code, blockers,
                                 actor=actor)

    task = session.scalars(
        select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == task_code)
    ).first()
    if task is None:  # pragma: no cover - plan_run creates every row
        raise ManifestRefused("task_row_missing", f"{task_code} was never planned",
                              task_id=task_code)

    state = current_state(task)
    if state in _STALE_AT_RECLAIM:
        # The queue offered this row again, so whoever held it before is gone or spent its attempt.
        # An interrupted attempt is what ``retry_wait`` names; recording that hop, rather than
        # letting the walk through ``ready`` pass it silently, keeps the takeover in the audit trail.
        if state in ("running", "validating"):
            state = advance(session, task, "retry_wait",
                            reason="the previous worker stopped before settling this task",
                            actor=actor, run_id=int(run.id))
        if state in _STALE_AT_RECLAIM:
            state = advance(session, task, "ready",
                            reason="the queue re-offered this task for another attempt",
                            actor=actor, run_id=int(run.id))
    elif state == "blocked":
        # ``dependency_ready`` above just proved the block is gone; only ``ready`` says so on the row.
        state = advance(session, task, "ready",
                        reason="every declared dependency is satisfied", actor=actor,
                        run_id=int(run.id))
    if state not in ("pending", "ready", "claimed"):
        # ``failed`` and ``needs_human_review`` are here on purpose: the edge out of either one
        # belongs to a person, so a worker that found its row in one settles the queue row instead
        # of reviving the task. What it settles it *as* is the part that has to be true: a task that
        # already ended in failure ends the row failed too, because a redelivered lease must not turn
        # a failed task into a queue row that reads as successful, and a task awaiting a person stays
        # parked rather than closing. Only states with no work left (``completed``, ``cancelled``,
        # ``skipped``) -- and no edge out of them at all -- settle as done.
        session.commit()
        if state in ("failed", "blocked"):
            return ACTION_ERROR, f"not_run_{state}"[:32]
        if state == "needs_human_review":
            return ACTION_PARK, OUTCOME_PARK
        return ACTION_DONE, f"not_run_{state}"[:32]

    state = advance(session, task, "claimed", reason="a worker holds the lease", actor=actor,
                    run_id=int(run.id))
    if state == "claimed":
        advance(session, task, "running", reason="the step handler started", actor=actor,
                run_id=int(run.id))
    session.commit()

    engine = Orchestrator(session, project_id, graph.steps(), run_name=name, settings=settings,
                          max_steps=1, halt_on_block=False, actor=actor, commit_steps=True,
                          dependency_check=lambda step, row: _check_dependencies(
                              session, project_id, graph, step))
    # The task's identity travels with the step rather than with the call chain: installing it here is
    # what lets the two doors that spend a budget -- the model gateway and the outbound gateway -- see
    # which declared task is asking, without every agent, adapter and research tool in between
    # needing a task argument. The settle below reads what those doors refused, so it stays inside.
    token = task_budget.install(task)
    try:
        try:
            engine.run(only=task_code, commit=False)
        except Exception as exc:  # noqa: BLE001 - the queue must still settle the row it claimed
            _settle(session, project_id, graph, run, task_code, actor=actor, settings=settings,
                    error=f"{type(exc).__name__}: {exc}")
            session.commit()
            raise
        return _settle(session, project_id, graph, run, task_code, actor=actor, settings=settings)
    finally:
        task_budget.clear(token)


def _check_dependencies(session: Session, project_id: int, graph: Any, step: Any) -> bool:
    """The engine-side half of the dependency rule: the same predicate, asked again."""
    node = graph.nodes.get(step.code)
    if node is None:
        return False
    ready, _ = dependency_ready(session, project_id, node)
    return ready


def _refuse_not_ready(session: Session, project_id: int, graph: Any, run: models.FlowRun,
                      node: Any, task_code: str, blockers: list[str], *,
                      actor: str) -> tuple[str, str]:
    """A task whose declared preconditions are not met is stopped, never quietly run."""
    task = session.scalars(
        select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == task_code)
    ).first()
    reason = "; ".join(blockers)[:900] or "a declared dependency is not satisfied"
    if task is not None:
        advance(session, task, "blocked", reason=reason, actor=actor)
    retryable = not any(b.startswith("blocks ") for b in blockers)
    session.commit()
    if not retryable:
        # Nothing upstream is coming: re-queueing would spin. The row ends failed, and the task row
        # carries the blocker text a person needs in order to release it.
        return ACTION_ERROR, reason
    return ACTION_RELEASE, reason


def _retry_information(task: models.ResearchTask) -> dict[str, Any]:
    """What the engine recorded about the last attempt, for the queue's own retry decision."""
    history = list(task.error_log or [])
    last = dict(history[-1]) if history and isinstance(history[-1], dict) else {}
    return {
        "error": str(last.get("error") or task.last_error or "")[:4000],
        "retryable": bool(last.get("retryable", True)),
        "failure_class": str(last.get("failure_class") or ""),
        "attempts": int(task.attempts or 0),
    }


def _budget_block(session: Session, task: models.ResearchTask) -> dict[str, Any]:
    """Fold this step's budget verdict onto the task row; ``{}`` when no ceiling refused anything.

    The refusals are what the two doors recorded while the handler ran -- a model call, a token count or
    an outbound request the task's own ``resource_budget`` would not permit. They go on the row beside
    the totals rather than only into the queue's outcome string, which is 32 characters long, because the
    person deciding whether to raise a ceiling needs to know which ceiling was hit and what it held.

    The status is overwritten only where the task would otherwise be read as having finished its work:
    a step that failed for some other reason keeps that failure as its own story, and the block stays on
    the row as evidence. A task whose budget ran out never reports success, which is the difference
    between a ceiling doing its job and a ceiling being noticed afterwards.
    """
    task_budget.flush_pending(session)
    denied = task_budget.refusals(consume=True)
    if not denied:
        return {}
    seen: dict[str, dict[str, Any]] = {str(d.get("ceiling")): d for d in denied}
    exhausted = sorted(seen)
    usage = task_budget.view(session)
    block = {
        "code": "task_budget_exhausted",
        "exhausted": exhausted,
        "calls_refused": len(denied),
        "detail": "; ".join(str(seen[c]["detail"]) for c in exhausted)[:900],
        "ceilings": usage.get("ceilings", {}),
        "cost_limit": usage.get("cost_limit"),
        "used": usage.get("used", {}),
        "actual_cost_inr": usage.get("actual_cost_inr", 0.0),
    }
    task.checkpoint = {**(task.checkpoint or {}), "budget": block}
    if task.status in (TaskStatus.COMPLETED, TaskStatus.RUNNING, TaskStatus.PENDING):
        task.status = TaskStatus.BUDGET_HALTED
        task.last_error = block["detail"]
    session.flush()
    return block


def _settle(session: Session, project_id: int, graph: Any, run: models.FlowRun, task_code: str,
            *, actor: str, error: str = "", settings: Any = None) -> tuple[str, str]:
    """Project the step's real ending into the manifest state, then move the graph forward."""
    task = session.scalars(
        select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code == task_code)
    ).first()
    if task is None:  # pragma: no cover - execute_step guarantees the row
        return ACTION_DONE, "task_row_missing"

    budget = _budget_block(session, task)
    status = str(getattr(task.status, "value", task.status) or "")
    node = graph.nodes.get(task_code)
    policy = dict((node.task.failure_policy.model_dump() if node else {}) or {})
    terminal_errors = {str(e) for e in (policy.get("terminal_errors") or [])}
    info = _retry_information(task)
    stopped = bool((task.checkpoint or {}).get("cancellation"))
    requested = bool(run.cancel_requested)
    completed = status == TaskStatus.COMPLETED.value
    failure_class = info["failure_class"]
    # A document can name a failure two ways: the platform's own class ("transient") or the exception
    # the handler raised, which is what the recorded error text begins with. Accepting either makes
    # the declared list usable without inventing a new error taxonomy. Either way it can only narrow
    # what this build is willing to retry, never widen it: a class named terminal ends the row where
    # the engine alone would have waited.
    signature = {failure_class, str(info["error"]).split(":", 1)[0].strip()}
    retryable = bool(info["retryable"]) and not (terminal_errors & signature)

    if error and not completed and status != TaskStatus.FAILED.value:
        target, action = "failed", ACTION_ERROR
        outcome = f"executor_error: {error}"[:200]
    elif completed:
        # A step that finished before the stop landed produced what its contract names. Recording it
        # as cancelled would delete the only evidence that it ran, which is the opposite mistake from
        # a failure recorded as a success.
        target, action, outcome = "completed", ACTION_DONE, OUTCOME_DONE
    elif stopped:
        target, action, outcome = "cancelled", ACTION_DONE, OUTCOME_CANCELLED
    elif status == TaskStatus.WAITING_APPROVAL.value:
        target, action, outcome = "needs_human_review", ACTION_PARK, OUTCOME_PARK
    elif status == TaskStatus.FAILED.value:
        target, action, outcome = "failed", ACTION_FAIL, "task_failed"
    elif status in (TaskStatus.BLOCKED.value, TaskStatus.BUDGET_HALTED.value):
        target, action = "blocked", ACTION_FAIL
        outcome = "task_budget_exhausted" if budget else "task_blocked"
    elif status == TaskStatus.SKIPPED.value:
        target, action, outcome = "skipped", ACTION_DONE, "task_skipped"
    elif requested:
        # Stopped between the claim and the handler, so there is no output to weigh: the row is
        # cancelled rather than left ``claimed`` under a worker that is about to disappear.
        target, action, outcome = "cancelled", ACTION_DONE, OUTCOME_CANCELLED
    elif not retryable:
        # Still PENDING, and the manifest named this failure class terminal. ``retry_wait`` would be a
        # lie -- nothing is coming -- so the row fails here and its dependents block in the same write.
        target, action, outcome = "failed", ACTION_FAIL, "terminal_error_declared"
    else:  # still PENDING: a deferred retry, or the step proved ineligible after all
        deferred = float((task.checkpoint or {}).get("retry_at") or 0.0) > time.time()
        target = "retry_wait" if deferred else "ready"
        # A deferred retry spends an attempt: the engine already counted its own budget and left
        # ``retryable`` true on the error entry, so the queue's backoff is what actually waits out
        # ``checkpoint["retry_at"]``. Releasing instead would re-claim the row before the backoff
        # elapsed and run the handler straight through the delay the step just recorded.
        action = ACTION_FAIL if deferred else ACTION_RELEASE
        outcome = "retry_deferred" if deferred else OUTCOME_NOT_READY

    if action in (ACTION_FAIL, ACTION_ERROR) and error:
        retryable = retryable and str(policy.get("on_failure", "")).startswith("retry")
    if budget:
        # The ceiling lives on the row, so it does not loosen between attempts. Re-queueing would spend
        # the retry budget on a refusal that stays true until a person raises the manifest's numbers.
        retryable = False

    reason = outcome or info["error"]
    if budget:
        # The hop reason names the ceiling and its numbers, because the queue's outcome string has
        # thirty-two characters and a researcher reading the trail needs to know what to raise.
        reason = f"task_budget_exhausted: {budget['detail']}"
    if target == "completed" and node is not None:
        reason = _record_output(session, project_id, node, task, settings=settings,
                                run_id=int(run.id), reason=reason)

    final = advance(session, task, target, reason=reason[:900], actor=actor, run_id=int(run.id))
    unlock_ready(session, project_id, graph, int(run.id), actor=actor)
    if final in ("failed", "blocked", "cancelled", "skipped"):
        _block_dependents(session, project_id, graph, task_code, final, actor=actor)
    if final in ("failed", "blocked"):
        # The run's own error column is what the overview surfaces first, so the reason a graph
        # stopped has to be readable there and not only on the task row underneath it.
        run.last_error = f"{task_code}: {info['error'] or outcome}"[:4000]
    refresh_run_state(session, run, graph, project_id, actor=actor)
    session.commit()
    if action in (ACTION_FAIL, ACTION_ERROR):
        detail = (info["error"] or outcome or "the step failed") if retryable \
            else (f"{outcome}: {info['error'][:120]}" if info["error"] else outcome)
        if retryable:
            return ACTION_FAIL, detail[:400]
        # Attempts are spent, or the failure class is one the manifest called terminal. The queue row
        # ends FAILED rather than DONE: a failed task must not look successful where it is recorded.
        return ACTION_ERROR, detail
    return action, outcome


def _record_output(session: Session, project_id: int, node: Any, task: models.ResearchTask, *,
                   settings: Any, run_id: int, reason: str) -> str:
    """Write a completed task's artifact body, provenance rows and contract verdict, and say what came of it.

    Called before the state change so the ``blocked`` reasons the following ``unlock_ready`` writes
    quote a verdict that is already on the dependency's row: a dependent resuming in a later process
    reads the same truth from the persisted task. The task itself stays ``completed`` when its
    contract fails -- the step did run -- and it is the propagation that stops, which is what the
    plan asks for rather than a failure dressed as a success.
    """
    try:
        report = task_artifacts.record(session, project_id, node, task, settings=settings,
                                       run_id=run_id)
    except Exception as exc:  # noqa: BLE001 - losing the task's state change would be the worse lie
        log.warning("task artifact recording failed for %s: %s", task.code, exc)
        checkpoint = dict(task.checkpoint or {})
        checkpoint["contract"] = {
            "artifact_type": str(getattr(node.task.output_contract, "artifact_type", "") or ""),
            "ok": False, "pass_to_dependents": False, "state": "recording_failed",
            "task_id": str(task.code or ""),
            "blocking_reasons": [f"the artifact could not be recorded: "
                                 f"{type(exc).__name__}: {str(exc)[:200]}"],
        }
        task.checkpoint = checkpoint
        _record_events(session, project_id, task, checkpoint["contract"], (), run_id=run_id,
                       recorded=False, error=f"{type(exc).__name__}")
        return f"{reason}; its artifact could not be recorded, so its dependents stay blocked"
    _record_events(session, project_id, task, report, report.get("artifact_ids") or (),
                   run_id=run_id, recorded=True)
    if report.get("pass_to_dependents") is not False:
        return reason
    why = "; ".join(str(r) for r in (report.get("blocking_reasons") or []))[:300]
    return (f"{reason}; its artifact failed the output contract ({why or 'no reason recorded'}), "
            f"so its dependents stay blocked")


def _record_events(session: Session, project_id: int, task: models.ResearchTask, verdict: dict,
                   artifact_ids: Any, *, run_id: int, recorded: bool,
                   error: str = "") -> None:
    """Say, on the event stream, what the finished step's artifact turned out to be.

    Two rows rather than one: the artifact itself (what was stored, under which ids) and the contract's
    verdict on it (whether that is what the document asked for). They separate because a body can be
    recorded faithfully and still not satisfy its contract, and a reader has to be able to tell the
    platform failed from the agent failed. The ids follow the act, not the task: the artifact a step
    produced is an ``output_artifact_id`` on its creation event, and the same row is an
    ``input_artifact_id`` on the event that checked it.

    Three verdicts, not two, because the contract report itself keeps ``ok`` apart from
    ``pass_to_dependents``: ``allowed`` for a body that holds everything declared, ``deferred`` for one
    whose gap was declared in advance and is carried on, ``refused`` for one that stops the graph.
    """
    queue_id = task_events.queue_row_id(session, project_id, str(task.code or ""), run_id)
    ids = [int(a) for a in (artifact_ids or [])]
    name = str(verdict.get("artifact_type") or "artifact")
    if recorded:
        task_events.emit(session, event="task.artifact_created", project_id=project_id,
                         queue_id=queue_id, task=task, decision="allowed",
                         reason=f"{name} recorded with {len(ids)} provenance row(s)",
                         output_artifact_ids=ids,
                         detail={"reused": bool(verdict.get("artifact_reused"))})
    passed = recorded and verdict.get("ok") is True
    carried = recorded and not passed and verdict.get("pass_to_dependents") is True
    blockers = [str(r) for r in (verdict.get("blocking_reasons") or [])]
    if carried and not blockers:
        # A shortfall the manifest declared in advance leaves ``blocking_reasons`` empty while ``ok`` is
        # still false, so the line would read "refused: no reason recorded" about an output the platform
        # in fact carried on. The report's own note says what happened, in the same words the artifact
        # carries.
        blockers = [str(verdict.get("note") or "carried forward with the recorded shortfall(s)")]
    task_events.emit(
        session, event="task.validation_passed" if passed else "task.validation_failed",
        project_id=project_id, queue_id=queue_id, task=task,
        decision="allowed" if passed else ("deferred" if carried else "refused"),
        reason=(error or ("contract satisfied" if passed else "; ".join(blockers)) or
                "no reason recorded")[:600],
        input_artifact_ids=ids,
        detail={"missing_fields": list(verdict.get("missing_fields") or []),
                "failed_checks": list(verdict.get("failed_checks") or []),
                "pass_to_dependents": verdict.get("pass_to_dependents") is True})


def _block_dependents(session: Session, project_id: int, graph: Any, task_code: str,
                      state: str, actor: str) -> None:
    """Failure isolation: only the tasks that name this one as a prerequisite stop."""
    for task_id, node in graph.nodes.items():
        if not any(str(d.task_id) == task_code for d in node.task.dependencies):
            continue
        row = session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == project_id,
                models.ResearchTask.code == task_id)
        ).first()
        if row is None:
            continue
        if current_state(row) in ("completed", "cancelled", "skipped", "needs_human_review"):
            continue
        advance(session, row, "blocked",
                reason=f"{task_code} ended in {state}, and this task declares it as a prerequisite",
                actor=actor)


# ------------------------------------------------------------------- run bookkeeping


def refresh_run_state(session: Session, run: models.FlowRun, graph: Any, project_id: int, *,
                      actor: str = "queue-worker") -> dict[str, Any]:
    """Recompute a manifest run's own status from the graph, not from the first error.

    A run is finished when nothing is left for a worker to do. ``WAITING_HUMAN`` is the parked case
    the existing decision routes already understand, so a gate that stops TASK-006 resumes through
    the code that already wakes the directed flow.
    """
    rows = {r.code: r for r in session.scalars(
        select(models.ResearchTask).where(models.ResearchTask.project_id == project_id)).all()}
    states = {code: current_state(rows[code]) for code in graph.order if code in rows}
    live = session.execute(
        select(models.RunQueue.id, models.RunQueue.state).where(
            models.RunQueue.flow_run_id == int(run.id),
            models.RunQueue.state.in_(("QUEUED", "CLAIMED", "RUNNING", "WAITING_APPROVAL")),
        )
    ).all()
    # A parked row is open but not claimable: counting it as work in flight is what would keep a run
    # whose only remaining task awaits a person reading ``RUNNING`` forever.
    claimable = [row for row in live if str(row[1]) != "WAITING_APPROVAL"]
    parked_rows = [row for row in live if str(row[1]) == "WAITING_APPROVAL"]
    settled = [s for s in states.values() if is_terminal(s)]
    parked = [c for c, s in states.items() if s == "needs_human_review"]
    blocked = [c for c, s in states.items() if s in ("blocked", "failed", "cancelled")]
    summary = {
        "states": states, "queued": len(claimable), "settled": len(settled),
        "total": len(graph.order), "parked": parked, "waiting_rows": len(parked_rows),
        "unfinished": blocked,
    }
    if str(run.status) in ("COMPLETED", "CANCELLED") and not run.cancel_requested:
        return summary
    detail = dict(run.detail or {})
    detail["states"] = states
    detail["counts"] = {k: v for k, v in summary.items() if k != "states"}
    run.detail = detail
    run.heartbeat_at = utc_now()
    run.steps_done = len(settled)
    run.current_phase = str(run.current_phase or workflow_id(graph))
    if run.cancel_requested:
        # A person asked this run to stop, so the run is stopped even while the row it was executing
        # finishes. Freeing the active slot is what lets a new plan start once the leases are gone.
        run.next_action = "cancelled"
        run.status = "CANCELLED"
        run.active_slot = None
        run.finished_at = run.finished_at or utc_now()
    elif claimable:
        run.next_action = "worker"
        run.status = "RUNNING"
        run.started_at = run.started_at or utc_now()
    elif parked or parked_rows:
        run.status = "WAITING_HUMAN"
        run.next_action = "approve_gate"
        run.stop_reason = ("waiting for a named human on "
                           + (", ".join(parked[:4]) if parked
                              else f"{len(parked_rows)} queued task(s)"))[:2000]
    elif len(settled) == len(graph.order) and all(
            states.get(c) == "completed" for c in graph.terminal):
        run.status = "COMPLETED"
        run.next_action = "done"
        run.active_slot = None
        run.finished_at = utc_now()
        run.stop_reason = "every declared task reached a completed or skipped state"
    elif blocked:
        run.status = "FAILED"
        run.next_action = "inspect_failure"
        run.active_slot = None
        run.finished_at = utc_now()
        run.stop_reason = (f"{len(blocked)} task(s) ended unfinished: "
                           f"{', '.join(sorted(blocked)[:6])}")[:2000]
    else:
        run.status = "PAUSED"
        run.next_action = "resume"
        run.stop_reason = "nothing is queued and no task can start without a human decision"
    return summary


def refresh_run(session: Session, project_id: int, run_id: int, *,
                actor: str = "queue-worker") -> dict[str, Any] | None:
    """Re-derive a manifest run's status now that a queue row has settled.

    The worker calls this *after* it closes the row it was running. When ``_settle`` last looked, that
    row still held its lease, so the run could not yet see itself as finished — and a run that thinks
    it is still working is a run whose single active slot never comes free.
    """
    if not run_id:
        return None
    run = session.get(models.FlowRun, int(run_id))
    if run is None or str((run.detail or {}).get("kind") or "") != RUN_KIND:
        return None
    summary = refresh_run_state(session, run, graph_for_run(run), int(project_id), actor=actor)
    session.commit()
    return summary


def resume_after_decision(session: Session, project_id: int,
                          run: models.FlowRun) -> dict[str, Any]:
    """Wake the rows a gate parked, once the human decision exists.

    The decision itself stays where it already lives (``routes/approvals.py`` -> ``decide_approval``);
    this only moves work that was stopped *by that decision* back into the queue, so a manifest run
    resumes through the same hook the directed flow already uses.
    """
    woken: list[int] = []
    already: list[int] = []
    refused: list[int] = []
    released: list[str] = []
    graph = graph_for_run(run)
    parked_rows = session.scalars(
        select(models.RunQueue).where(
            models.RunQueue.flow_run_id == int(run.id),
            models.RunQueue.state.in_(("WAITING_APPROVAL", "QUEUED")),
        )
    ).all()
    by_code: dict[str, models.RunQueue] = {}
    for row in parked_rows:
        by_code.setdefault(str(row.step_code), row)
    bind = session.get_bind()
    for code in graph.order:
        task = session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == project_id,
                models.ResearchTask.code == code)
        ).first()
        if task is None or current_state(task) != "needs_human_review":
            continue
        gate = _gate_of(session, project_id, code)
        row = by_code.get(code)
        if gate is None:
            continue
        if is_approved(session, project_id, gate, "task", code):
            advance(session, task, "ready",
                    reason=f"{gate.value} approved by a named human", actor="system", human=True,
                    run_id=int(run.id))
            # The gate's own answer is an event in its own right, beside the ``task.ready`` hop above:
            # the hop says where the row moved, this says a person settled ``gate`` to get it there.
            task_events.emit(session, event="task.human_approved", project_id=project_id,
                             queue_id=int(row.id) if row is not None else 0, task=task,
                             actor="system", human=True, decision="allowed",
                             reason=f"{gate.value} approved by a named human",
                             detail={"gate": gate.value})
            released.append(code)
            if row is None:
                continue
            # The approval service wakes the row it governs in the same transaction as the decision
            # (``handoff_approved_step``), so by the time a caller resumes the run the row is usually
            # already queued. Waking it again would be a second owner for one piece of work; saying
            # which path released it is what keeps the two resumable-looking entries honest.
            if str(row.state) == "WAITING_APPROVAL" and queue_service.wake(bind, int(row.id)):
                woken.append(int(row.id))
            elif str(row.state) == "QUEUED":
                already.append(int(row.id))
        elif _rejected(session, project_id, gate, code):
            advance(session, task, "blocked",
                    reason=f"{gate.value} was refused by a named human", actor="system",
                    human=True, run_id=int(run.id))
            # ``blocked`` has no event of its own in the declared list, so the refusal is the record
            # that a person said no -- the state it produced is reported through this row's verdict.
            task_events.emit(session, event="task.human_rejected", project_id=project_id,
                             queue_id=int(row.id) if row is not None else 0, task=task,
                             actor="system", human=True, decision="refused",
                             reason=f"{gate.value} was refused by a named human",
                             detail={"gate": gate.value})
            refused.append(int(row.id))
    if released:
        # The manifest row says "ready"; the engine's row is what a worker actually runs, and it is
        # still parked on the gate until the existing release rule sees the APPROVED record.
        _seed_rows(session, project_id, graph, actor="system")
        run.status = "RUNNING"
        run.stop_reason = "resumed after a human decision"
    session.commit()
    refresh_run_state(session, run, graph, project_id, actor="system")
    session.commit()
    return {"resumed": bool(released), "tasks": released, "woken": woken,
            "already_queued": already, "refused": refused}


def _rejected(session: Session, project_id: int, gate: Any, code: str) -> bool:
    from legalresearch.domain.enums import ApprovalState

    row = session.scalars(
        select(models.ApprovalRecord).where(
            models.ApprovalRecord.project_id == project_id,
            models.ApprovalRecord.gate == gate,
            models.ApprovalRecord.subject_type == "task",
            models.ApprovalRecord.subject_id == str(code),
            models.ApprovalRecord.state == ApprovalState.REJECTED,
        ).order_by(models.ApprovalRecord.id.desc())
    ).first()
    return row is not None


# ---------------------------------------------------------------- cancellation


def cancel_run(session: Session, project: models.ResearchProject, run: models.FlowRun, *,
               actor: str, note: str = "") -> dict[str, Any]:
    """Ask a manifest run to stop, and stop everything that has not started.

    The row being executed is left to its own lease: a handler in the middle of a model call is
    allowed to finish, and the *next* boundary refuses to start. Cancelling a thread mid-write would
    leave a task that is neither done nor recorded, which is worse than a step that finishes.
    """
    run.cancel_requested = True
    run.stop_reason = (note or "cancelled by the researcher")[:2000]
    session.commit()
    bind = session.get_bind()
    cancelled: list[int] = []
    rows = session.scalars(
        select(models.RunQueue).where(
            models.RunQueue.flow_run_id == int(run.id),
            models.RunQueue.state.in_(("QUEUED", "CLAIMED", "RUNNING", "WAITING_APPROVAL")),
        )
    ).all()
    for row in rows:
        if str(row.state) == "QUEUED":
            try:
                if queue_service.cancel(bind, int(row.id), reason="manifest run cancelled"):
                    cancelled.append(int(row.id))
            except Exception:  # noqa: BLE001 - a lost race is settled by the next poll
                log.warning("could not cancel queued task row %s", row.id, exc_info=True)
        task = session.scalars(
            select(models.ResearchTask).where(
                models.ResearchTask.project_id == project.id,
                models.ResearchTask.code == row.step_code)
        ).first()
        if task is not None and current_state(task) not in ("completed", "failed", "skipped"):
            advance(session, task, "cancelled", reason="the run was cancelled", actor=actor,
                    human=True, run_id=int(run.id))
    audit(session, project.id, "task.run.cancel_requested", "flow_runs", run.id,
          after={"code": run.code, "note": note[:400], "queued_rows": cancelled},
          actor=actor, actor_kind="USER")
    session.commit()
    refresh_run_state(session, run, graph_for_run(run), project.id, actor=actor)
    session.commit()
    return {"cancelled": True, "run": _run_row(run), "queued_rows": cancelled}


# ------------------------------------------------------------------- recovery


def _lease_held(session: Session, run_id: int, code: str) -> bool:
    """Whether a queue row for this task is still in a worker's hands."""
    return session.scalar(
        select(models.RunQueue.id).where(
            models.RunQueue.flow_run_id == int(run_id),
            models.RunQueue.step_code == str(code),
            models.RunQueue.state.in_(("CLAIMED", "RUNNING")),
        ).limit(1)
    ) is not None


def abandon_attempt(session: Session, task: models.ResearchTask, *, run_id: int) -> str:
    """Record that an attempt was interrupted, so no board keeps showing a worker that is gone.

    ``reclaim_expired`` already decided the *row*: back to the queue, or failed once its delivery
    budget is spent. The task row is the part that would otherwise read ``running`` forever after a
    crash, and a phantom worker is how an interrupted attempt becomes an invisible one. Nothing here
    marks work as finished, and the attempt the engine counted before its handler started stays
    counted, which is what keeps the declared budget meaningful across a restart.
    """
    note = "WorkerStopped: the lease expired before this attempt finished"
    history = list(task.error_log or [])
    history.append({"attempt": int(task.attempts or 0), "at": utc_now().isoformat(),
                    "error": note, "retryable": True, "failure_class": "worker_stopped",
                    "trace": ""})
    task.error_log = history
    task.last_error = note[:2000]
    moved = advance(session, task, "retry_wait",
                    reason="the worker holding this attempt disappeared; the queue re-delivers it",
                    actor="system", run_id=int(run_id or 0))
    log.info("manifest recovery: interrupted attempt on task %s (run %s)", task.code, run_id)
    return moved


def recover(engine: Any = None, *, settings: Any = None) -> dict[str, Any]:
    """Bring every manifest run back to a schedulable state after a restart.

    Three sweeps, all idempotent: expired leases go back to the queue (``reclaim_expired``), a run
    whose rows all vanished gets its ready set rebuilt from the persisted task rows, and a task that
    was still marked ``claimed`` or ``running`` when the process died is projected from the row the
    engine actually wrote — and, when no lease covers it any more, recorded as an interrupted attempt
    instead of a worker that is still out there. A restart is not a human decision, so nothing here
    retries a task that used up its attempts or releases a gate.
    """
    from legalresearch.db.base import get_engine, get_session_factory

    engine = engine or get_engine()
    reclaimed = 0
    try:
        reclaimed = queue_service.reclaim_expired(engine)
    except Exception:  # noqa: BLE001 - recovery must not block startup
        log.warning("manifest recovery: lease reclaim failed", exc_info=True)
    session = get_session_factory()()
    rebuilt: list[dict[str, Any]] = []
    runs = 0
    try:
        rows = session.scalars(
            select(models.FlowRun).where(
                models.FlowRun.active_slot == 1,
                models.FlowRun.detail["kind"].as_string() == RUN_KIND,
                models.FlowRun.cancel_requested.is_(False),
            )
        ).all()
        for run in rows:
            runs += 1
            graph = graph_for_run(run, settings)
            for task in session.scalars(
                    select(models.ResearchTask).where(
                        models.ResearchTask.project_id == run.project_id,
                        models.ResearchTask.code.in_(tuple(graph.order)))) .all():
                state = current_state(task)
                if state in ("claimed", "running", "validating"):
                    status = str(getattr(task.status, "value", task.status) or "")
                    # The engine's own column is what survived the restart, so it decides whether
                    # this step really finished while the manifest row still said "running".
                    projected = project("", status, "")
                    if projected != state:
                        advance(session, task, projected,
                                reason="rebuilt from the persisted task row after a restart",
                                actor="system")
                        state = projected
                    if state in ("claimed", "running") and not _lease_held(
                            session, int(run.id), str(task.code)):
                        abandon_attempt(session, task, run_id=int(run.id))
            rebuilt.extend(unlock_ready(session, run.project_id, graph, int(run.id),
                                        actor="system"))
            refresh_run_state(session, run, graph, run.project_id, actor="system")
        if rebuilt or runs:
            session.commit()
    except Exception as exc:  # noqa: BLE001 - a broken manifest must not stop the app
        session.rollback()
        log.warning("manifest recovery failed: %s", exc)
        return {"reclaimed": reclaimed, "runs": runs, "queued": [],
                "error": f"{type(exc).__name__}: {exc}"}
    finally:
        session.close()
    return {"reclaimed": reclaimed, "runs": runs, "queued": [r["task_id"] for r in rebuilt]}


# ------------------------------------------------------------------ row reporting


def task_views(session: Session, project_id: int, graph: Any) -> list[dict[str, Any]]:
    """One row per declared task: the plan, the persisted state, and what it is waiting on."""
    rows = {r.code: r for r in session.scalars(
        select(models.ResearchTask).where(
            models.ResearchTask.project_id == project_id,
            models.ResearchTask.code.in_(tuple(graph.order)))).all()}
    queue_rows = {str(r[0]): r for r in session.execute(
        select(models.RunQueue.step_code, models.RunQueue.state, models.RunQueue.owner,
               models.RunQueue.attempt, models.RunQueue.lease_until, models.RunQueue.last_error)
        .where(models.RunQueue.project_id == project_id,
               models.RunQueue.step_code.in_(tuple(graph.order)),
               models.RunQueue.state.in_(("QUEUED", "CLAIMED", "RUNNING", "WAITING_APPROVAL")))
        .order_by(models.RunQueue.id.desc())
    ).all()} if graph.order else {}
    out: list[dict[str, Any]] = []
    for task_id in graph.order:
        node = graph.nodes[task_id]
        task = rows.get(task_id)
        queued = queue_rows.get(task_id)
        ready, blockers = dependency_ready(session, project_id, node)
        out.append({
            "task_id": task_id,
            "name": node.task.name,
            "task_type": node.task.task_type,
            "worker_pool": str(node.task.execution.worker_pool or ""),
            "max_parallel_instances": int(node.task.execution.max_parallel_instances),
            "manifest_state": current_state(task) if task is not None else "pending",
            "task_status": (str(getattr(task.status, "value", task.status) or "")
                            if task is not None else ""),
            "queue_state": str(queued[1]) if queued is not None else "",
            "queue_owner": str(queued[2]) if queued is not None else "",
            "attempt": int(queued[3]) if queued is not None else 0,
            "attempts": int(task.attempts or 0) if task is not None else 0,
            "max_attempts": int(node.step.max_attempts),
            "error": ((task.last_error or "") if task is not None else "")[:400],
            "cost_inr": float(task.actual_cost_inr or 0.0) if task is not None else 0.0,
            "estimated_cost_inr": float(node.step.estimated_cost_inr or 0.0),
            "gate": node.step.approval_gate.value if node.step.approval_gate else "",
            "gate_required": bool(node.task.human_gate.required),
            "ready": bool(ready),
            "blockers": blockers if not ready else [],
            "dependencies": [str(d.task_id) for d in node.task.dependencies],
            "required_outputs": [{"task_id": str(d.task_id),
                                  "required_output": str(d.required_output or ""),
                                  "condition": str(d.condition or "")}
                                 for d in node.task.dependencies],
            "artifact_type": str(node.task.output_contract.artifact_type or ""),
            "gap_count": len(node.gaps),
            "started_at": task.started_at.isoformat() if (task is not None and task.started_at) else "",
            "finished_at": (task.finished_at.isoformat()
                            if (task is not None and task.finished_at) else ""),
        })
    return out


def blocked_views(session: Session, project_id: int, graph: Any) -> list[dict[str, Any]]:
    """The tasks that are not moving, with the reason and the act that would move them."""
    out = []
    for row in task_views(session, project_id, graph):
        if row["manifest_state"] in ("blocked", "needs_human_review", "failed", "retry_wait"):
            out.append({
                **row,
                "needs": ("a named human decision on the approval route"
                          if row["manifest_state"] == "needs_human_review" else
                          "a retry, which only a human may authorise once attempts are spent"
                          if row["manifest_state"] == "failed" else
                          (row["blockers"][:3] or [row["error"] or "an unmet dependency"])),
            })
    return out


# ------------------------------------------------------------------ the API's reads


def graph_for_project(session: Session, project_id: int, settings: Any = None
                      ) -> tuple[Any, Any]:
    """``(run, graph)`` for this project as it stands, which every task route has to agree on.

    A project with an active manifest run is read and commanded against *that run's own* document --
    the file it names, or the document it was started from -- so the board cannot show one plan while a
    worker executes another. A project with no run gets the committed file. This is the rule
    ``plan_run`` and ``resume_after_decision`` already follow, lifted out so a route asks the same
    question the scheduler does rather than re-deriving it.

    Raises ``ManifestRejected`` from ``load_graph`` when the committed document cannot compile; the
    route renders that as a refusal, never as an empty board.
    """
    run = _manifest_run(session, project_id)
    if run is None:
        return None, load_graph(settings)
    return run, graph_for_run(run, settings)


def pool_view(session: Session, project_id: int, graph: Any, *,
              threads: int) -> dict[str, Any]:
    """Who holds a lease, on which pool, and what that pool is permitted to hold.

    The ceilings come from ``pool_caps``, the same function the claim path calls inside its
    ``BEGIN IMMEDIATE`` transaction -- so the number on the screen is the number a worker enforces,
    not a second count assembled from payload JSON. ``threads`` is what this process actually runs:
    a pool cannot exceed the workers that could serve it, which is why the figure moves with the
    setting rather than with the document.
    """
    codes = tuple(graph.order)
    rows = list(session.scalars(
        select(models.RunQueue).where(
            models.RunQueue.project_id == int(project_id),
            models.RunQueue.step_code.in_(codes if codes else ("",)))
        .order_by(models.RunQueue.id.desc())).all())
    newest: dict[str, models.RunQueue] = {}
    for row in rows:
        newest.setdefault(str(row.step_code), row)
    caps = pool_caps(graph, threads=threads)
    live = [row for row in newest.values() if str(row.state) in ("CLAIMED", "RUNNING")]
    # ``queue_service._stamp`` writes ``run_queue`` timestamps UTC with the offset removed, which is
    # what makes its SQL lease comparisons work. Read back through the ORM they are therefore naive,
    # so the expiry test is done in the storage's own convention: this clock minus its offset. The
    # strings handed to the caller go through ``iso``, which puts the offset back, because a board
    # that shows a lease ending at "17:16" does not say whether that was an hour ago.
    now = utc_now().replace(tzinfo=None)

    def entry_for(name: str) -> dict[str, Any]:
        pool = name or "unpooled"
        return pools.setdefault(pool, {
            "pool": pool, "capacity": int(caps.get(pool, 0)), "declared": 0,
            "active": 0, "queued": 0, "waiting_approval": 0, "held_by": [], "rows": 0})

    # Every declared pool is listed, empty or not: a ceiling a person is meant to trust has to be
    # readable before the first task reaches it, and "no row yet" is a fact about the run, not about
    # what the manifest permits. A pool with no declaration gets no capacity of its own.
    pools: dict[str, dict[str, Any]] = {}
    for node in graph.nodes.values():
        entry_for(str(node.task.execution.worker_pool or ""))["declared"] += 1
    for code, row in newest.items():
        node = graph.nodes.get(code)
        entry = entry_for(str(row.worker_pool or (node.task.execution.worker_pool if node else "")
                            or ""))
        entry["rows"] += 1
        state = str(row.state)
        if state in ("CLAIMED", "RUNNING"):
            entry["active"] += 1
            lease = row.lease_until
            entry["held_by"].append({
                "task_id": code, "owner": row.owner, "state": state,
                "attempt": int(row.attempt or 0),
                "lease_until": iso(lease) or "",
                "lease_expired": bool(lease is not None and lease < now),
                "heartbeat_at": iso(row.heartbeat_at) or "",
            })
        elif state == "QUEUED":
            entry["queued"] += 1
        elif state == "WAITING_APPROVAL":
            entry["waiting_approval"] += 1
    per_task = {str(node.task_id): int(node.task.execution.max_parallel_instances)
                for node in graph.nodes.values()}
    return {
        "pools": sorted(pools.values(), key=lambda p: p["pool"]),
        "active": len(live),
        "rows": len(newest),
        "threads": int(threads),
        "per_task_instances": per_task,
        "note": (f"{len(live)} of {len(newest)} queue row(s) hold a lease across {len(pools)} "
                 f"pool(s), served by {threads} worker thread(s); capacity is what the claim path "
                 "refuses to exceed, an expired lease is what a reclaim takes back, and a pool with "
                 "no row yet is empty rather than unavailable"),
    }


def detail_view(session: Session, project_id: int, graph: Any, code: str) -> dict[str, Any]:
    """One task in full: its board row, what it spent, what it produced, what it was recorded doing.

    Every field is read from a persisted row. Nothing here re-judges a dependency, re-checks a gate or
    recomputes a verdict -- a detail view that disagreed with the scheduler would be a second opinion,
    and the researcher would have no way to tell which one the worker followed.
    """
    node = graph.nodes.get(code)
    if node is None:
        raise ManifestRefused("task_not_in_manifest",
                              f"{code} is not a task in the workflow this project is running",
                              task_id=code)
    board = next((r for r in task_views(session, project_id, graph) if r["task_id"] == code), None)
    task = _task_row(session, project_id, code)
    compiled = node.view()
    spent = ({
        "model_calls": int(task.actual_model_calls or 0),
        "input_tokens": int(task.actual_input_tokens or 0),
        "output_tokens": int(task.actual_output_tokens or 0),
        "external_requests": int(task.actual_external_requests or 0),
    } if task is not None else {})
    checkpoint = dict((task.checkpoint or {}) if task is not None else {})
    # Artifacts hang off the task *row*, which is what makes this filter exact: the same code in a
    # second project, or a row recreated after a re-plan, cannot lend this task its evidence.
    artifacts = ([a for a in task_artifacts.artifact_view(session, project_id,
                                                           limit=task_artifacts.ROW_LIMIT)
                  if a["task_id"] == task.id] if task is not None else [])
    events = [task_events.event_view(e) for e in
              task_events.replay(session, project_id, task_code=code, limit=40)]
    return {
        "task": board or {},
        # The declaration is the compiler's own view of this task, the same shape ``/tasks/manifest``
        # reports -- a detail page that re-derived it would be free to disagree with the plan.
        "declared": compiled,
        "budget": {
            "ceilings": compiled["budget"], "used": spent,
            "cost_inr": float(task.actual_cost_inr or 0.0) if task is not None else 0.0,
            "halted_by": checkpoint.get("budget") or {},
            "unset_means": ("a counter the document left alone is 0, and a null cost_limit is absent "
                            "rather than unlimited; money additionally needs the paid-API switch, so a "
                            "null cost_limit with paid APIs off is still a refusal"),
        },
        "row": {
            "task_status": str(getattr(task.status, "value", task.status) or "") if task else "",
            "manifest_state": current_state(task) if task is not None else "pending",
            "attempts": int(task.attempts or 0) if task else 0,
            "max_attempts": int(node.step.max_attempts),
            "idempotency_key": str(task.idempotency_key or "") if task else "",
            "resumable": bool(task.resumable) if task else False,
            "last_error": (task.last_error or "")[:900] if task else "",
            "error_log": list((task.error_log or [])[-6:]) if task else [],
            "checkpoint_keys": sorted(checkpoint),
            "approval_id": task.approval_id if task else None,
        },
        "artifacts": artifacts, "events": events,
        "note": (f"{code} is {board['manifest_state'] if board else 'pending'}: {len(artifacts)} "
                 f"artifact(s), {len(events)} recorded event(s), and the gaps list says what this "
                 "build does not have for it"),
    }


# ---------------------------------------------------------------- the run commands


def start_run(session: Session, project: models.ResearchProject, *, actor: str,
              settings: Any = None, document: dict | None = None,
              path: str = "") -> dict[str, Any]:
    """Queue the declared workflow, refusing to re-plan underneath a task that is running.

    A second press while a lease is held would ``_seed_rows`` over tasks a worker is mid-flight on and
    re-derive the ready set from state that is changing under it. A second press while nothing holds a
    lease -- a paused run, or one parked on a gate -- is instead the re-plan the operator means: the
    same run, re-derived, with the parked work left parked.

    The refusal is a ``ManifestRefused`` for the route to render as 409, because a caller that asked for
    a run and got the existing one needs the code, not a paragraph.
    """
    run = _manifest_run(session, int(project.id))
    if run is not None:
        held = session.scalars(
            select(models.RunQueue.id).where(
                models.RunQueue.flow_run_id == int(run.id),
                models.RunQueue.state.in_(("CLAIMED", "RUNNING"))).limit(1)
        ).first()
        if held is not None:
            raise ManifestRefused(
                "task_already_active",
                f"manifest run {run.code} has a task holding a lease, so it is still executing; the "
                "board shows which one, and a re-plan would move state under the worker running it",
                run_code=str(run.code), run_id=int(run.id))
    return plan_run(session, project, actor=actor, settings=settings, document=document,
                    path=path or None)


def resume_run(session: Session, project: models.ResearchProject, *, actor: str,
               settings: Any = None) -> dict[str, Any]:
    """Re-plan a manifest run and wake only the gates a person has already settled.

    Two acts, in order: ``resume_after_decision`` moves rows whose gate now has an APPROVED record,
    and ``plan_run`` rebuilds the ready set so a dependency that was satisfied while nothing was running
    gets offered. Neither of them decides anything -- a task parked on a pending gate is still parked
    when this returns, and the response says how many.
    """
    run = _manifest_run(session, int(project.id))
    if run is None:
        raise ManifestRefused("no_manifest_run",
                              "this project has no manifest run to resume; start one first",
                              project=str(project.code))
    woken = resume_after_decision(session, int(project.id), run)
    planned = plan_run(session, project, actor=actor, settings=settings)
    admitted = [str(row["task_id"]) for row in planned["ready"]]
    parked = [c for c, s in dict((run.detail or {}).get("states") or {}).items()
              if s == "needs_human_review"]
    return {**planned, "released": woken["tasks"], "resumed": bool(woken["resumed"]),
            "waiting_human": parked, "ready_now": admitted,
            "note": (f"resumed {len(woken['tasks'])} task(s) whose gate a person had approved and "
                     f"re-queued {len(admitted)} ready task(s); {len(parked)} still wait on a decision, "
                     "which this request cannot make")}


# ------------------------------------------------------ the human-authored commands


def retry_task(session: Session, project_id: int, code: str, *, actor: str,
               note: str = "", settings: Any = None) -> dict[str, Any]:
    """A person asking for another attempt at a task that stopped.

    Four cases are refused rather than retried, because each is a different act wearing the word
    "retry": a task parked on a gate needs a *decision* (the approvals route, and nothing here decides),
    a task that completed has nothing left to attempt, a task halted by its own budget needs the
    document's ceiling raised -- rerunning it would refuse the same call and add one more attempt row --
    and a task that is mid-flight already has its attempt.

    The attempt counter is not reset. ``attempts`` is the ledger of what the task has already been
    charged for, and a human authorising one more round adds a round; it does not erase the history
    that explains why the round is being discussed.
    """
    run = _manifest_run(session, project_id)
    if run is None:
        raise ManifestRefused("no_manifest_run",
                              f"{code} has no manifest run to retry: nothing is planned for this "
                              "project, so start one instead", task_id=code)
    graph = graph_for_run(run, settings)
    node = graph.nodes.get(code)
    if node is None:
        raise ManifestRefused("task_not_in_manifest",
                              f"{code} is not a task in the run this project is executing",
                              task_id=code)
    task = _task_row(session, project_id, code)
    if task is None:
        raise ManifestRefused("task_not_planned",
                              f"{code} is declared but has no task row, so there is no state to "
                              "retry from", task_id=code)
    state = current_state(task)
    gate = node.step.approval_gate.value if node.step.approval_gate else "a gate"
    if state == "needs_human_review":
        raise ManifestRefused("gate_undecided",
                              f"{code} is waiting on {gate}, which is a decision rather than a retry; "
                              "resolve it on the approval route and the run resumes on its own",
                              task_id=code, state=state)
    if state == "completed":
        raise ManifestRefused("task_already_completed",
                              f"{code} finished; retrying it would run the work a second time and "
                              "replace an artifact nobody asked to replace",
                              task_id=code, state=state)
    if state in ("claimed", "running", "validating"):
        raise ManifestRefused("task_in_flight",
                              f"{code} is {state}, so an attempt is already underway; a retry would "
                              "add a second worker to the same task", task_id=code, state=state)
    block = dict((task.checkpoint or {}).get("budget") or {})
    if block:
        raise ManifestRefused("task_budget_exhausted",
                              f"{code} stopped because its declared ceiling was reached "
                              f"({str(block.get('detail', ''))[:300]}); a retry refuses the same call, "
                              "so raise the ceiling in the manifest or clear the spend",
                              task_id=code, ceilings=list(block.get("exhausted") or []))
    if not can_transition(state, "ready"):
        raise ManifestRefused("retry_not_allowed",
                              f"{code} is {state}, which the declared transitions do not reopen; no "
                              "attempt was added", task_id=code, state=state)
    moved = advance(session, task, "ready", human=True, actor=actor,
                    reason=(f"retry authorised by {actor}" + (f": {note}" if note else ""))[:900],
                    run_id=int(run.id))
    if moved != "ready":
        raise ManifestRefused("retry_not_allowed",
                              f"{code} stayed in {moved}: another writer settled the row between the "
                              "request and this attempt, so nothing was queued",
                              task_id=code, state=moved)
    # A backoff belongs to the attempt that failed. A person authorising another round replaces that
    # automatic wait with a decision, and leaving the timer in place would have the row say "ready"
    # while ``unlock_ready`` refused to offer it until an interval nobody chose.
    checkpoint = dict(task.checkpoint or {})
    if checkpoint.pop("retry_at", None) is not None:
        task.checkpoint = checkpoint
        session.flush()
    # ``unlock_ready`` rather than a direct enqueue: the retry has to pass the same dependency and
    # budget re-check a scheduler run passes, and it re-opens any dependent this task was holding.
    admitted = unlock_ready(session, project_id, graph, int(run.id), actor=actor)
    row = next((a for a in admitted if a["task_id"] == code), {})
    refresh_run_state(session, run, graph, project_id, actor=actor)
    session.commit()
    return {"status": "ok", "task_id": code, "state": moved,
            "queue_id": int(row.get("queue_id") or 0), "enqueued": bool(row.get("enqueued")),
            "attempts": int(task.attempts or 0), "reopened": [a["task_id"] for a in admitted],
            "note": (f"{code} is {moved} for attempt {int(task.attempts or 0) + 1}"
                     + (f", and {len(admitted) - 1} dependent task(s) were re-checked"
                        if len(admitted) > 1 else "")
                     + "; the earlier attempts stay on the row because they are the reason for this one")}


def cancel_task(session: Session, project_id: int, code: str, *, actor: str,
                reason: str = "", settings: Any = None) -> dict[str, Any]:
    """Stop one task and the work hanging off it, leaving any in-flight handler to finish.

    Same boundary ``cancel_run`` holds: a step in the middle of a model call is allowed to complete,
    because killing it there leaves a task that is neither done nor recorded. What is stopped is the
    *next* thing this task would have started, plus every dependent that needed it.
    """
    run = _manifest_run(session, project_id)
    if run is None:
        raise ManifestRefused("no_manifest_run",
                              f"{code} has no manifest run to cancel", task_id=code)
    graph = graph_for_run(run, settings)
    if code not in graph.nodes:
        raise ManifestRefused("task_not_in_manifest",
                              f"{code} is not a task in the run this project is executing",
                              task_id=code)
    task = _task_row(session, project_id, code)
    if task is None:
        raise ManifestRefused("task_not_planned", f"{code} has no task row to cancel", task_id=code)
    state = current_state(task)
    if state in ("completed", "cancelled", "skipped"):
        return {"status": "ok", "task_id": code, "state": state, "changed": False,
                "note": f"{code} is already {state}; cancelling it again writes nothing"}
    if not can_transition(state, "cancelled"):
        raise ManifestRefused("task_not_cancellable",
                              f"{code} is {state}, which the declared transitions do not lead to "
                              "'cancelled'; a failed task is already stopped, so its record stays a "
                              "failure unless a retry reopens it", task_id=code, state=state)
    dependents = [tid for tid, n in graph.nodes.items()
                  if any(str(d.task_id) == code for d in n.task.dependencies)]
    moved = advance(session, task, "cancelled", human=True, actor=actor,
                    reason=f"cancelled by {actor}: {reason or 'no reason given'}"[:900],
                    run_id=int(run.id))
    # Committed before the queue is touched, for the reason ``cancel_run`` already documents:
    # ``queue_service.cancel`` opens its own ``BEGIN IMMEDIATE`` on a second connection, and a write
    # transaction left open here would have it wait on this session's lock and lose.
    session.commit()
    bind = session.get_bind()
    released, in_flight = [], []
    for row in session.scalars(
            select(models.RunQueue).where(
                models.RunQueue.flow_run_id == int(run.id),
                models.RunQueue.step_code == code,
                models.RunQueue.state.in_(("QUEUED", "CLAIMED", "RUNNING", "WAITING_APPROVAL")))
    ).all():
        # Only work that has not started is taken back. A row a worker is holding keeps its lease and
        # finishes; stealing it mid-handler is the inconsistency ``cancel_run`` refuses to create.
        if str(row.state) in ("CLAIMED", "RUNNING"):
            in_flight.append(int(row.id))
            continue
        try:
            if queue_service.cancel(bind, int(row.id),
                                    reason=f"{code} cancelled by {actor}"[:200]):
                released.append(int(row.id))
        except Exception:  # noqa: BLE001 - a lost race is settled by the next reclaim
            log.warning("could not cancel queued task row %s", row.id, exc_info=True)
    _block_dependents(session, project_id, graph, code, "cancelled", actor)
    blocked = [tid for tid in dependents
               if (row := _task_row(session, project_id, tid)) is not None
               and current_state(row) == "blocked"]
    refresh_run_state(session, run, graph, project_id, actor=actor)
    session.commit()
    return {"status": "ok", "task_id": code, "state": moved, "leases_released": len(released),
            "left_to_finish": in_flight, "dependents_blocked": blocked,
            "note": (f"{code} is {moved}; {len(released)} unstarted queue row(s) gave up their place"
                     + (f", {len(in_flight)} in-flight lease(s) were left to finish" if in_flight else "")
                     + f", and {len(blocked)} dependent task(s) now name this cancellation as their "
                       "blocker")}


def release_task(session: Session, project_id: int, code: str, *, actor: str,
                 settings: Any = None) -> dict[str, Any]:
    """Put parked work back after a human decision -- without deciding anything.

    This route cannot approve. It reads the gate the task is parked on and, only when a named person
    has already settled it, hands the run to ``resume_after_decision`` (the hook the directed flow
    uses). A still-pending gate is a 409 that says where the decision belongs; a second place that
    resolves gates would be a second approval system, which is what this whole surface avoids.
    """
    run = _manifest_run(session, project_id)
    if run is None:
        raise ManifestRefused("no_manifest_run", f"{code} has no manifest run to release",
                              task_id=code)
    graph = graph_for_run(run, settings)
    if code not in graph.nodes:
        raise ManifestRefused("task_not_in_manifest",
                              f"{code} is not a task in the run this project is executing",
                              task_id=code)
    task = _task_row(session, project_id, code)
    if task is None:
        raise ManifestRefused("task_not_planned", f"{code} has no task row to release", task_id=code)
    state = current_state(task)
    if state != "needs_human_review":
        raise ManifestRefused("task_not_parked",
                              f"{code} is {state}, which is not a task waiting on a decision; release "
                              "only wakes work that a gate stopped", task_id=code, state=state)
    gate = _gate_of(session, project_id, code)
    if gate is None:
        raise ManifestRefused("gate_missing",
                              f"{code} says it is waiting for a human but has no gate record to wait "
                              "on, so there is nothing to release it", task_id=code)
    if not is_approved(session, project_id, gate, "task", code):
        raise ManifestRefused("gate_undecided",
                              f"{gate.value} has no approved decision from a named human for {code}; "
                              "decide it on POST /approvals/{id}/decision and the run resumes",
                              task_id=code, gate=gate.value)
    outcome = resume_after_decision(session, project_id, run)
    return {**outcome, "gate": gate.value, "task_id": code,
            "note": (f"{gate.value} was decided by a person, so this released "
                     f"{len(outcome['tasks'])} parked task(s) -- the run resumes every gate a human has "
                     "settled, which is the existing rule rather than a per-task exception")}


__all__ = ["ACTION_DONE", "ACTION_ERROR", "ACTION_FAIL", "ACTION_PARK", "ACTION_RELEASE",
           "ManifestRefused", "OUTCOME_BLOCKED", "OUTCOME_CANCELLED", "OUTCOME_DONE",
           "OUTCOME_NOT_READY", "OUTCOME_PARK", "RUN_KIND", "active_manifest_run", "advance", "blocked_views",
           "cancel_run", "cancel_task", "current_state", "dependency_ready", "detail_view",
           "enqueue_task", "execute_step", "graph_for_project", "graph_for_run", "load_graph",
           "plan_run", "pool_caps", "pool_view", "recover", "refresh_run", "refresh_run_state",
           "release_task", "resume_after_decision", "resume_run", "retry_task", "start_run",
           "task_views", "unlock_ready",
           "workflow_id"]
