"""The manifest's twelve runtime states, and the projection that produces them.

``domain/task_states.py`` is the only place the manifest's vocabulary and the platform's two existing
state vocabularies (``TaskStatus`` and the queue's lease states) are made to agree. These tests are the
reason that file may repeat the queue strings instead of importing them: ``domain`` cannot import the
database layer, so the agreement has to be asserted from the outside instead.

Nothing here adds a state. The plan is that ``TaskStatus`` keeps its eight members and the UI keeps
reading them; the twelve manifest states are a projection over what is already stored, plus the one
column the scheduler will write in Phase 2.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from legalresearch.domain.enums import TaskStatus
from legalresearch.domain.task_states import (
    LEGAL_TRANSITIONS,
    MANIFEST_STATES,
    TERMINAL_MANIFEST_STATES,
    UNMAPPED_PLATFORM_STATES,
)
from legalresearch.domain.task_states import (
    ManifestTransition, assert_transition, automatic_successors, can_transition,
    is_manifest_state, is_terminal, project, requires_human, successors,
)

DOCUMENT = Path(__file__).resolve().parents[1] / "config" / "tasks.json"


@pytest.fixture(scope="module")
def document() -> dict:
    return json.loads(DOCUMENT.read_text(encoding="utf-8"))


# --------------------------------------------------------------------- the vocabulary


def test_the_twelve_states_are_the_documents_verbatim_in_its_order(document):
    allowed = document["runtime_state_contract"]["allowed_runtime_states"]
    assert MANIFEST_STATES == tuple(allowed)
    assert len(MANIFEST_STATES) == 12
    assert len(set(MANIFEST_STATES)) == 12


def test_every_state_has_a_transition_row_and_unknown_states_have_none():
    assert set(LEGAL_TRANSITIONS) == set(MANIFEST_STATES)
    assert successors("not_a_state") == frozenset()
    assert can_transition("not_a_state", "running") is False
    assert can_transition("running", "not_a_state") is False


def test_terminal_states_are_exactly_the_four_a_worker_cannot_leave():
    """``failed`` is terminal for the scheduler even though a human may still reopen it."""
    settled = {s for s in MANIFEST_STATES if not automatic_successors(s)}
    assert settled == set(TERMINAL_MANIFEST_STATES)
    for state in sorted(settled):
        assert is_terminal(state) is True, state
        assert automatic_successors(state) == frozenset(), state
        for other in MANIFEST_STATES:
            assert can_transition(state, other) == requires_human(state, other), (state, other)


def test_only_a_human_reopens_a_failed_task():
    """The retry endpoint may; the worker that failed the task may not decide that for itself."""
    assert successors("failed") == {"ready", "blocked", "skipped"}
    assert automatic_successors("failed") == frozenset()
    for target in ("ready", "blocked", "skipped"):
        assert requires_human("failed", target) is True
        assert_transition("failed", target)
    assert requires_human("running", "retry_wait") is False
    assert automatic_successors("running") == {"validating", "retry_wait", "needs_human_review",
                                              "blocked", "completed", "failed", "cancelled"}


@pytest.mark.parametrize("state", ["cancelled", "skipped"])
def test_every_run_can_be_stopped_or_waived_from_any_live_state(state):
    """Cancellation and skipping are reachable, not decorations on the diagram."""
    live = [s for s in MANIFEST_STATES if not is_terminal(s)]
    for start in live:
        assert _reaches(start, state), f"{start} has no path to {state}"


def _reaches(start: str, target: str) -> bool:
    seen, queue = {start}, [start]
    while queue:
        for nxt in successors(queue.pop()):
            if nxt == target:
                return True
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return False


def test_a_machine_can_never_reach_needs_human_review_without_running():
    """The parking state has one incoming edge set and it does not include a completed run."""
    assert "needs_human_review" in successors("running")
    assert "needs_human_review" in successors("validating")
    assert "completed" not in successors("needs_human_review")
    assert "needs_human_review" not in successors("completed")


def test_assert_transition_names_the_allowed_targets():
    with pytest.raises(ManifestTransition) as raised:
        assert_transition("pending", "completed")
    assert raised.value.current == "pending"
    assert raised.value.requested == "completed"
    assert "blocked" in str(raised.value)


# --------------------------------------------------------------------- agreement with the platform


def test_the_queue_mirror_still_equals_the_stored_queue_states():
    from legalresearch.db.models_queue import QUEUE_STATES as stored

    from legalresearch.domain import task_states

    assert task_states.QUEUE_STATES == tuple(stored), (
        "db/models_queue.py changed its lease states without updating the domain projection")


def test_task_status_keeps_eight_members_and_the_manifest_added_none_of_its_own():
    assert len(TaskStatus) == 8
    projected = {project(task_status=s.value) for s in TaskStatus}
    assert projected <= set(MANIFEST_STATES)
    # `claimed`/`cancelled` are the queue's to witness; `ready`, `validating` and `retry_wait` are
    # decisions the runner persists as the manifest state itself. No state was invented for this.
    assert set(MANIFEST_STATES) - projected == {"ready", "claimed", "validating", "retry_wait",
                                                "cancelled"}


def test_the_unmapped_platform_states_are_real_and_deliberately_not_manifest_states():
    from legalresearch.db.models_queue import QUEUE_STATES as stored

    for name in UNMAPPED_PLATFORM_STATES:
        assert name in stored or hasattr(TaskStatus, name)
        assert name.lower() not in MANIFEST_STATES
        assert project(queue_state=name) == "blocked"
        assert project(task_status=name) == "blocked"


# --------------------------------------------------------------------- the projection


def test_projection_is_total_over_every_input_combination():
    junk = ["", "QUEUED", "MEANINGLESS", None, "running"]
    statuses = [s.value for s in TaskStatus] + ["", "GIBBERISH", None]
    for manifest_state, task_status, queue_state in itertools.product(
            list(MANIFEST_STATES) + junk, statuses, [s.value for s in TaskStatus] + junk):
        out = project(manifest_state or "", task_status or "", queue_state or "")
        assert is_manifest_state(out), (manifest_state, task_status, queue_state, out)


def test_the_persisted_manifest_state_wins_over_everything():
    assert project("validating", TaskStatus.FAILED.value, "DONE") == "validating"
    assert project("retry_wait", TaskStatus.RUNNING.value, "RUNNING") == "retry_wait"


def test_a_worker_holding_a_lease_beats_the_engine_status():
    """``TaskStatus`` has no CANCELLED member, so the queue is the only witness for those two."""
    assert project("", TaskStatus.PENDING.value, "CLAIMED") == "claimed"
    assert project("", TaskStatus.PENDING.value, "RUNNING") == "running"
    assert project("", TaskStatus.PENDING.value, "CANCELLED") == "cancelled"


def test_a_row_waiting_its_turn_is_pending_not_ready():
    """``ready`` is a scheduling decision; a queue position is not one."""
    assert project("", TaskStatus.PENDING.value, "QUEUED") == "pending"
    assert project("", "", "QUEUED") == "pending"
    assert project("ready", "", "QUEUED") == "ready"


def test_approval_parking_projects_to_the_review_state_from_either_layer():
    assert project("", TaskStatus.WAITING_APPROVAL.value, "WAITING_APPROVAL") == "needs_human_review"
    assert project("", "", "WAITING_APPROVAL") == "needs_human_review"


def test_budget_halt_is_blocked_with_the_reason_carried_elsewhere():
    assert project("", TaskStatus.BUDGET_HALTED.value, "") == "blocked"
    assert project("", "", "BUDGET_HALTED") == "blocked"


def test_an_unrecognised_row_is_pending_rather_than_a_crash_or_an_invented_state():
    assert project("", "GIBBERISH", "GIBBERISH") == "pending"
    assert project() == "pending"
