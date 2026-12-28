"""The task-manifest runtime states, kept in the pure domain so every layer can agree on them.

The manifest declares twelve runtime states (`runtime_state_contract.allowed_runtime_states`).
The platform already has two smaller state vocabularies: ``TaskStatus`` (eight members, the engine's
own record) and the queue's lease states (eight strings, in ``db/models_queue.py``). Adding the
manifest's six extra states to ``TaskStatus`` would rewrite existing assertions, the UI's colour
mapping and every stored row that reads them, for a distinction the engine does not make. So the
manifest states live here instead, as a **projection** of the two existing vocabularies plus one new
persisted column. ``TaskStatus`` stays eight members; existing code keeps reading it unchanged.

Three things are deliberate:

* the twelve names and their order are verbatim from the manifest, because the document is the
  requirement and a renamed state is a different requirement;
* ``queued -> ready`` is *not* implied by ``project``: ``ready`` means the dependency check passed,
  which is a scheduling decision rather than something derivable from a status column. A row that is
  only "waiting its turn" projects to ``pending``;
* the queue strings are repeated here rather than imported. ``domain`` may not import the database
  layer (``scripts/check_architecture.py`` rule 1), and ``tests/test_task_states.py`` asserts the two
  tuples still agree so a future queue state cannot drift out of this file unnoticed.
"""
from __future__ import annotations

from legalresearch.domain.enums import TaskStatus

#: Verbatim from the manifest, in its declared order.
MANIFEST_STATES: tuple[str, ...] = (
    "pending", "blocked", "ready", "claimed", "running", "validating",
    "needs_human_review", "completed", "retry_wait", "failed", "cancelled", "skipped",
)

#: States that stop the task's participation in scheduling: no worker picks one up again on its own.
#: A run is only finished when every node is in one of these or parked for a human.
TERMINAL_MANIFEST_STATES: frozenset[str] = frozenset(
    {"completed", "failed", "cancelled", "skipped"})

#: Moves a named human has to make. ``failed`` keeps outgoing transitions because a retry endpoint is
#: allowed to reopen it, but the worker that failed the task may not do it itself -- otherwise a
#: failure would silently become a second attempt nobody authorised.
HUMAN_ONLY_TRANSITIONS: frozenset[tuple[str, str]] = frozenset({
    ("failed", "ready"), ("failed", "blocked"), ("failed", "skipped")})

#: The manifest names these; the platform has no matching member and never invents one.
#: ``BUDGET_HALTED`` projects to ``blocked`` and the reason is carried by the event's
#: ``policy_decision``, not by a new state.
UNMAPPED_PLATFORM_STATES: tuple[str, ...] = ("BUDGET_HALTED",)

#: What each transition means is part of the rule, so the reason travels with the edge.
LEGAL_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"ready", "blocked", "cancelled", "skipped"}),
    "blocked": frozenset({"ready", "cancelled", "skipped"}),
    "ready": frozenset({"claimed", "blocked", "cancelled", "skipped"}),
    "claimed": frozenset({"running", "ready", "blocked", "cancelled", "failed"}),
    "running": frozenset({"validating", "retry_wait", "needs_human_review", "blocked",
                          "completed", "failed", "cancelled"}),
    "validating": frozenset({"completed", "needs_human_review", "retry_wait", "blocked", "failed"}),
    "needs_human_review": frozenset({"ready", "blocked", "failed", "cancelled", "skipped"}),
    "retry_wait": frozenset({"ready", "blocked", "failed", "cancelled"}),
    "completed": frozenset(),
    "failed": frozenset({"ready", "blocked", "skipped"}),
    "cancelled": frozenset(),
    "skipped": frozenset(),
}

#: The queue's lease states, mirrored from ``db/models_queue.py:QUEUE_STATES`` for the reason in the
#: module docstring. ``project`` is total over these; the test compares the two tuples.
QUEUE_STATES: tuple[str, ...] = (
    "QUEUED", "CLAIMED", "RUNNING", "WAITING_APPROVAL", "DONE", "FAILED", "CANCELLED",
    "BUDGET_HALTED",
)

#: States the queue alone can express. A worker holding a lease is not a ``TaskStatus`` member.
_QUEUE_FIRST: dict[str, str] = {
    "CLAIMED": "claimed",
    "RUNNING": "running",
    "CANCELLED": "cancelled",
}

#: The engine's own vocabulary, mapped onto the manifest's finer one.
_TASK_STATUS_TO_MANIFEST: dict[str, str] = {
    TaskStatus.PENDING.value: "pending",
    TaskStatus.RUNNING.value: "running",
    TaskStatus.WAITING_APPROVAL.value: "needs_human_review",
    TaskStatus.COMPLETED.value: "completed",
    TaskStatus.FAILED.value: "failed",
    TaskStatus.BLOCKED.value: "blocked",
    TaskStatus.SKIPPED.value: "skipped",
    # `TaskStatus` has no `cancelled` member, which is why the queue's CANCELLED is consulted first.
    # BUDGET_HALTED exists but is a policy outcome rather than a manifest state: it projects to
    # `blocked`, and the reason travels on the event's `policy_decision`.
    TaskStatus.BUDGET_HALTED.value: "blocked",
}

#: What the queue says once the engine's status has been considered. ``QUEUED`` is absent on purpose:
#: a row waiting its turn has not been told it may run, and ``ready`` is a scheduling decision the
#: runner persists as the manifest state itself, never one inferred from a queue position.
_QUEUE_TO_MANIFEST: dict[str, str] = {
    "WAITING_APPROVAL": "needs_human_review",
    "DONE": "completed",
    "FAILED": "failed",
    "BUDGET_HALTED": "blocked",
}


class ManifestTransition(ValueError):
    """Raised when a persisted state may not move to the requested one."""

    def __init__(self, current: str, requested: str):
        super().__init__(
            f"manifest state {current!r} cannot move to {requested!r}"
            + (f"; allowed: {', '.join(sorted(LEGAL_TRANSITIONS.get(current, ())))}"
               if current in LEGAL_TRANSITIONS else ""))
        self.current = current
        self.requested = requested


def is_manifest_state(value: object) -> bool:
    return isinstance(value, str) and value in MANIFEST_STATES


def is_terminal(state: str) -> bool:
    return state in TERMINAL_MANIFEST_STATES


def successors(state: str) -> frozenset[str]:
    """The legal targets for ``state``; an unknown state has none rather than all."""
    return LEGAL_TRANSITIONS.get(state, frozenset())


def requires_human(current: str, requested: str) -> bool:
    return (current, requested) in HUMAN_ONLY_TRANSITIONS


def automatic_successors(state: str) -> frozenset[str]:
    """What the scheduler may do to ``state`` by itself, with no human in the loop."""
    return successors(state) - {dst for src, dst in HUMAN_ONLY_TRANSITIONS if src == state}


def can_transition(current: str, requested: str) -> bool:
    if not is_manifest_state(current) or not is_manifest_state(requested):
        return False
    return requested in LEGAL_TRANSITIONS[current]


def assert_transition(current: str, requested: str) -> None:
    if not can_transition(current, requested):
        raise ManifestTransition(current, requested)


def project(manifest_state: str = "", task_status: str = "", queue_state: str = "") -> str:
    """The single manifest state a row is in, from whatever the layers recorded.

    Total by construction: every input combination answers with a member of ``MANIFEST_STATES``.
    Precedence is the persisted manifest state first (the runner writes the precise value), then the
    states only the queue can express, then the engine's status, then the queue's own outcomes.
    """
    if is_manifest_state(manifest_state):
        return str(manifest_state)
    queue = str(queue_state or "").upper()
    task = str(task_status or "").upper()
    if queue in _QUEUE_FIRST:
        return _QUEUE_FIRST[queue]
    if task in _TASK_STATUS_TO_MANIFEST:
        return _TASK_STATUS_TO_MANIFEST[task]
    if queue in _QUEUE_TO_MANIFEST:
        return _QUEUE_TO_MANIFEST[queue]
    return "pending"
