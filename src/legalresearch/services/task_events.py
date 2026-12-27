"""Writing the manifest's event stream into the queue's own ``run_events`` table.

The platform already had an event log: every lease transition appends a row. A declared task needs the
same log to answer the manifest's observability questions -- who acted, under which agent version,
with what policy verdict, on which artifacts -- so this module writes those rows through the table
that exists rather than a second one beside it. ``domain/task_events.py`` holds the vocabulary and the
field-to-column mapping; this is the only writer.

Two things are deliberate:

* **An event belongs to an execution attempt.** ``run_events.run_queue_id`` is a non-null foreign key,
  so every row names the ``run_queue`` row that carried it. A task that never reached the queue (it was
  blocked, then cancelled) has no attempt to name, and its state change is recorded in the access
  ledger alone. ``emit`` returns ``None`` for that case instead of inventing a parent row.
* **Progress is not a decision.** Only ``advance``'s hops are state changes, and each already writes an
  ``AuditLog`` row. The events here that are not hops -- an artifact recorded, a contract judged, a
  human answering a gate -- add no audit row of their own. One audit record per decision, not per tick.

Reads are scoped by ``project_id`` in every query here, so a project cannot see another's stream; that
is what ``tests/test_task_events.py`` checks by asking for a second project's rows.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain import identity
from legalresearch.domain.task_events import (
    ACTOR_TYPES, HOP_EVENT, HOP_VERDICT, UNWRITTEN_EVENTS, is_actor_type, is_task_event,
    policy_decision,
)

def actor_kind(*, human: bool = False) -> str:
    """Who acted, in the vocabulary the access ledger uses: a person, or the platform.

    Deliberately the same answer ``services/tasks.py:advance`` writes onto its ``AuditLog`` row for the
    same hop. An actor *string* never upgrades a record to ``USER`` — ``domain/identity.py`` exists to
    classify an untrusted claim at an API boundary, and this field is such a claim. ``AGENT`` is not
    derived here at all: a caller that knows an agent itself took the action states it with ``who``.
    """
    return identity.USER if human else identity.SYSTEM


def queue_row_id(session: Session, project_id: int, task_code: str,
                 run_id: int = 0) -> int:
    """The attempt this event belongs to: the newest queue row for that task in that run.

    Newest rather than oldest, because a task that has already failed and been re-offered has one
    settled row and one live one, and the event describes the attempt happening now.
    """
    stmt = select(models.RunQueue.id).where(
        models.RunQueue.project_id == int(project_id),
        models.RunQueue.step_code == str(task_code or ""),
    )
    if run_id:
        stmt = stmt.where(models.RunQueue.flow_run_id == int(run_id))
    row = session.scalar(stmt.order_by(models.RunQueue.id.desc()).limit(1))
    return int(row or 0)


def _agent_identity(task: models.ResearchTask) -> tuple[str, str]:
    """The registered agent that ran, and its content digest.

    The digest comes from ``orchestration/manifest_authority`` -- imported here rather than at module
    scope because the orchestration layer imports services, and a top-level import would make that a
    cycle. An agent the roster does not know yields an empty version, which reads as "we cannot say
    which build of it ran" rather than as a version.
    """
    name = str(getattr(task, "agent_name", "") or "")
    if not name:
        return "", ""
    try:
        from legalresearch.orchestration import manifest_authority

        info = manifest_authority.agent_version(name)
    except Exception:  # noqa: BLE001 - the event still matters if the digest lookup fails
        return name, ""
    return name, str(info.get("agent_version") or "")


def _declared_role(task: models.ResearchTask | None) -> str:
    """The role the document named, read back off the row the step compiled onto.

    ``agent_role`` on the event is the agent that actually ran; this is the intent beside it, and it
    travels in ``detail_json`` because the column that would hold it is already taken by the fact.
    """
    payload = getattr(task, "input_payload", None)
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("agent_role") or "")


def emit(session: Session, *, event: str, project_id: int, queue_id: int,
         task: models.ResearchTask | None = None, task_code: str = "",
         actor: str = "system", human: bool = False, who: str = "",
         decision: str = "allowed",
         reason: str = "", input_artifact_ids: Any = (), output_artifact_ids: Any = (),
         detail: dict | None = None, manifest_role: str = "") -> models.RunEvent | None:
    """Append one manifest event, or return ``None`` when there is no attempt to hang it on.

    ``event`` has to be a name the platform knows and a name it writes: an unwritten event reaching
    this function means a caller is about to record something that has no emission point, which is the
    fabrication the vocabulary exists to prevent. So it is refused loudly.

    ``who`` overrides the derived ``actor_type`` for the rare caller that knows an agent acted rather
    than the platform on its behalf; it is checked against the vocabulary instead of being stored raw.
    """
    if not is_task_event(event):
        raise ValueError(f"{event!r} is not one of the sixteen declared task events")
    if event in UNWRITTEN_EVENTS:
        raise ValueError(f"{event!r} has no emission point in this build: "
                         "its row would describe work nothing performed")
    kind = str(who or "") or actor_kind(human=human)
    if not is_actor_type(kind):
        raise ValueError(f"actor type {kind!r} is not one of {', '.join(ACTOR_TYPES)}")
    queue_id = int(queue_id or 0)
    if not queue_id:
        return None
    code = str(task_code or getattr(task, "code", "") or "")
    agent_role, agent_version = (_agent_identity(task) if task is not None else ("", ""))
    declared = str(manifest_role or _declared_role(task))[:64]
    row = models.RunEvent(
        run_queue_id=queue_id,
        project_id=int(project_id),
        kind=event,
        event_id=str(uuid.uuid4()),
        task_id=code[:24],
        agent_role=agent_role[:64],
        agent_version=agent_version[:32],
        actor_type=kind,
        policy_decision=policy_decision(decision, reason),
        input_artifact_ids=[int(i) for i in (input_artifact_ids or [])][:60],
        output_artifact_ids=[int(i) for i in (output_artifact_ids or [])][:60],
        detail_json={**(detail or {}), "task_row_id": int(getattr(task, "id", 0) or 0),
                     # ``actor_type`` says what kind of actor; the name says which, so the stream can be
                     # read without a join against the access ledger -- and disagrees with it nowhere.
                     "actor": str(actor or "")[:64]}
        | ({"manifest_role": declared} if declared else {}),
    )
    session.add(row)
    session.flush()
    return row


def for_hop(session: Session, task: models.ResearchTask, state: str, *, run_id: int = 0,
            actor: str = "system", human: bool = False, reason: str = "",
            decision: str = "") -> models.RunEvent | None:
    """The event that names a hop into ``state``; ``None`` when the state has no declared event.

    ``pending`` and ``blocked`` are the two states the manifest's own list does not name, which is
    reported as a gap by the compiler rather than papered over with a synthesized event here.
    """
    event = HOP_EVENT.get(str(state or ""))
    if not event:
        return None
    return emit(session, event=event, project_id=int(task.project_id),
                queue_id=queue_row_id(session, int(task.project_id), str(task.code or ""), run_id),
                task=task, actor=actor, human=human,
                decision=decision or HOP_VERDICT.get(str(state), "allowed"), reason=reason,
                detail={"state": state})


def replay(session: Session, project_id: int, *, task_code: str = "", after: int = 0,
           limit: int = 200) -> list[models.RunEvent]:
    """Manifest events for one project, oldest first, from a cursor.

    The cursor is ``run_events.id``, which is what makes a restart resume rather than re-read: a worker
    that died at row 412 asks for ``after=412`` and gets what it missed. Queue-internal rows (``QUEUED``
    with no task code) are excluded, because this is the task stream rather than the lease log.
    """
    stmt = select(models.RunEvent).where(
        models.RunEvent.project_id == int(project_id),
        models.RunEvent.task_id != "",
        models.RunEvent.id > int(after or 0),
    )
    if task_code:
        stmt = stmt.where(models.RunEvent.task_id == str(task_code)[:24])
    return list(session.scalars(stmt.order_by(models.RunEvent.id.asc()).limit(
        max(1, min(int(limit or 200), 1000)))))


def event_view(row: models.RunEvent) -> dict[str, Any]:
    """One event as the workbench reads it: all eleven audit fields, by the manifest's names."""
    created = getattr(row, "created_at", None)
    return {
        "event_id": str(row.event_id or ""),
        "task_instance_id": str(row.task_id or ""),
        "project_id": int(row.project_id),
        "agent_role": str(row.agent_role or ""),
        "agent_version": str(row.agent_version or ""),
        "timestamp": created.isoformat() if created is not None else "",
        "actor_type": str(row.actor_type or ""),
        "action": str(row.kind or ""),
        "input_artifact_ids": list(row.input_artifact_ids or []),
        "output_artifact_ids": list(row.output_artifact_ids or []),
        "policy_decision": str(row.policy_decision or ""),
        "cursor": int(row.id),
        "queue_id": int(row.run_queue_id),
        "detail": dict(row.detail_json or {}),
    }
