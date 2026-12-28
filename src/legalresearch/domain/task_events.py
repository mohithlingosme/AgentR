"""The manifest's event vocabulary, kept in the pure domain so every layer agrees on it.

``observability.emit_events`` names sixteen things that can happen to a declared task and
``observability.required_audit_fields`` names the eleven fields each record has to carry. This module
holds both as data, plus the mapping from each audit field to the column that stores it, so "the audit
record is real" is a statement a test can check rather than one a docstring makes.

Three rules shape it:

* **A name is not a writer.** ``WRITTEN_EVENTS`` separates the events this build actually records from
  the ones it can only promise. Two names have no emission point because no manifest handler invokes
  an external tool; they stay in the vocabulary and are reported as a gap. Inventing a row to make a
  count line up would be the same fabrication as a sample output passed off as a run.
* **Only a state change belongs in the access ledger.** ``HOP_EVENT`` lists the events written while
  ``services/tasks.py:advance`` walks the transition graph, and each of those already carries its own
  ``AuditLog`` row. An artifact body or a validation verdict is progress about a state the task is
  already in, so it lives in ``run_events`` alone: one audit row per decision, not one per tick.
* **The log has to outlive the row it describes.** ``task_id`` stores the manifest task code rather
  than a ``research_tasks`` foreign key, so a purge of a project's task rows cannot erase who did
  what, and reading the stream needs no join. ``detail_json`` carries the numeric row id for anyone
  who wants the task itself.
"""
from __future__ import annotations

from legalresearch.domain import identity

#: Verbatim from ``observability.emit_events``, in the manifest's own order.
TASK_EVENTS: tuple[str, ...] = (
    "task.created", "task.ready", "task.claimed", "task.started", "task.tool_requested",
    "task.tool_completed", "task.artifact_created", "task.validation_passed",
    "task.validation_failed", "task.human_approval_requested", "task.human_approved",
    "task.human_rejected", "task.retry_scheduled", "task.completed", "task.failed",
    "task.cancelled",
)

#: Verbatim from ``observability.required_audit_fields``.
AUDIT_FIELDS: tuple[str, ...] = (
    "event_id", "task_instance_id", "project_id", "agent_role", "agent_version", "timestamp",
    "actor_type", "action", "input_artifact_ids", "output_artifact_ids", "policy_decision",
)

#: Where each declared audit field is stored. Eight are columns ``run_events`` gained for this record;
#: three are columns it already had, renamed by the document rather than by the schema. The values are
#: written as ``table.column`` so a reader can find the field without knowing the model, and
#: ``tests/test_task_events.py`` holds every one against ``RunEvent``.
AUDIT_FIELD_COLUMNS: dict[str, str] = {
    "event_id": "run_events.event_id",
    "task_instance_id": "run_events.task_id",
    "project_id": "run_events.project_id",
    "agent_role": "run_events.agent_role",
    "agent_version": "run_events.agent_version",
    "timestamp": "run_events.created_at",
    "actor_type": "run_events.actor_type",
    "action": "run_events.kind",
    "input_artifact_ids": "run_events.input_artifact_ids",
    "output_artifact_ids": "run_events.output_artifact_ids",
    "policy_decision": "run_events.policy_decision",
}

#: Which event names which state change. ``advance`` emits exactly one row per hop it takes, and this
#: is the whole mapping. ``validating`` is absent on purpose: arriving there says nothing about the
#: verdict, so ``task.validation_passed``/``task.validation_failed`` are written by the contract check
#: that decides it. ``pending``, ``blocked`` and ``skipped`` have no incoming edge to name.
HOP_EVENT: dict[str, str] = {
    "ready": "task.ready",
    "claimed": "task.claimed",
    "running": "task.started",
    "retry_wait": "task.retry_scheduled",
    "needs_human_review": "task.human_approval_requested",
    "completed": "task.completed",
    "failed": "task.failed",
    "cancelled": "task.cancelled",
}

#: The verdict a hop carries, before its reason. A retry is the platform deferring, a failure is it
#: escalating, a park is it asking a person, a cancellation is it stopping: naming those in the field
#: rather than only in prose is what makes ``policy_decision`` queryable.
HOP_VERDICT: dict[str, str] = {
    "ready": "allowed", "claimed": "allowed", "running": "allowed", "completed": "allowed",
    "retry_wait": "deferred", "needs_human_review": "escalated", "failed": "escalated",
    "cancelled": "halted",
}

#: The events that coincide with a manifest-state hop, and so with the ``AuditLog`` row that hop writes.
HOP_EVENTS: frozenset[str] = frozenset(HOP_EVENT.values())

#: Which events describe which state, every state accounted for. This is the view the compiler uses to
#: report a state that has no event; ``tests/test_task_events.py`` asserts it agrees with ``HOP_EVENT``
#: for every state a hop can reach, so the two mappings cannot drift apart.
STATE_EVENTS: dict[str, tuple[str, ...]] = {
    "pending": ("task.created",),
    "ready": ("task.ready",),
    "claimed": ("task.claimed",),
    "running": ("task.started",),
    "validating": ("task.validation_passed", "task.validation_failed"),
    "needs_human_review": ("task.human_approval_requested", "task.human_approved",
                           "task.human_rejected"),
    "retry_wait": ("task.retry_scheduled",),
    "completed": ("task.completed",),
    "failed": ("task.failed",),
    "cancelled": ("task.cancelled",),
    "blocked": (),
    "skipped": (),
}

#: Events that are not a hop but still describe a decision worth a durable line: an artifact recorded,
#: a contract judged, a human answering a gate, a task created on the queue.
DECISION_EVENTS: frozenset[str] = frozenset({
    "task.created", "task.artifact_created", "task.validation_passed", "task.validation_failed",
    "task.human_approved", "task.human_rejected",
})

#: The subset of the vocabulary this build writes a row for. Anything else is reported as a gap by
#: ``orchestration/manifest.py`` rather than quietly dropped from the tuple.
WRITTEN_EVENTS: frozenset[str] = HOP_EVENTS | DECISION_EVENTS

#: Declared, in the vocabulary, and never synthesised. The names stay here because a manifest is
#: allowed to ask for them; the refusal to write a row is the honest half.
UNWRITTEN_EVENTS: frozenset[str] = frozenset(set(TASK_EVENTS) - WRITTEN_EVENTS)

#: Why an event with no writer is not written, for the gap text and for anyone reading the code.
UNWRITTEN_REASON: dict[str, str] = {
    "task.tool_requested": "no manifest handler invokes an external tool in this build, so nothing "
                           "requests one to record",
    "task.tool_completed": "no manifest handler invokes an external tool in this build, so nothing "
                           "completes one to record",
}

#: Who acted. ``domain/identity.py`` already owns this set for the access ledger, so the event stream
#: borrows it instead of defining a fourth kind of its own: two records of the same hop that disagree
#: about whether a person acted are worse than either of them being thin.
ACTOR_TYPES: tuple[str, ...] = identity.ACTOR_KINDS

#: The verdict half of ``policy_decision``. Every event carries one, including the ordinary ones: an
#: empty field would make "the platform permitted this" indistinguishable from "nobody looked".
POLICY_VERDICTS: tuple[str, ...] = ("allowed", "refused", "deferred", "escalated", "halted")


def is_task_event(value: object) -> bool:
    return isinstance(value, str) and value in TASK_EVENTS


def is_actor_type(value: object) -> bool:
    return isinstance(value, str) and value in ACTOR_TYPES


def hop_event(state: str) -> str:
    """The event a hop into ``state`` is named by; empty when the state has no declared name."""
    return HOP_EVENT.get(str(state or ""), "")


def policy_decision(verdict: str, reason: str = "") -> str:
    """``policy_decision`` as the audit field wants it: a verdict, then why.

    An unknown verdict is refused rather than stored, because the field is the part of the record that
    says whether the platform meant to let this happen; a typo there would read as a policy nobody
    recognises.
    """
    word = str(verdict or "").strip().lower()
    if word not in POLICY_VERDICTS:
        raise ValueError(f"policy verdict {verdict!r} is not one of {', '.join(POLICY_VERDICTS)}")
    note = " ".join(str(reason or "").split())
    return f"{word}: {note}"[:300] if note else word


def audit_field(name: str) -> str:
    """The storage for one declared audit field; empty when the document named something unplanned."""
    return AUDIT_FIELD_COLUMNS.get(str(name or ""), "")


__all__ = ["ACTOR_TYPES", "AUDIT_FIELDS", "AUDIT_FIELD_COLUMNS", "DECISION_EVENTS",
           "HOP_EVENTS", "HOP_EVENT", "HOP_VERDICT", "POLICY_VERDICTS", "STATE_EVENTS",
           "TASK_EVENTS", "UNWRITTEN_EVENTS", "UNWRITTEN_REASON", "WRITTEN_EVENTS", "audit_field",
           "hop_event", "is_actor_type", "is_task_event", "policy_decision"]
