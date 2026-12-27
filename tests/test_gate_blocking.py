"""A gate must stop the work it governs, not merely record that it is undecided (WP-01 / DISC-007).

The decision-side of the gates is covered by ``tests/test_gate_adversarial.py``. This module covers the
half that audit found uneven: enforcement depth per gate. Each of the 14 declared gates is placed in
front of a pipeline step whose handler counts its own invocations, so the assertion is not "a row
exists" but "the governed work never ran while a human had not said yes" -- through both park routes
(the step declaring ``requires_approval`` and the handler raising ``ApprovalRequired``), and including
that a machine cannot unblock it and a rejection does not quietly proceed.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, StageId, TaskKind, TaskStatus,
)
from legalresearch.orchestration.engine import (
    ApprovalRequired, Orchestrator, Step, register_handler,
)
from legalresearch.services import projects as project_service

RUNS: dict[str, int] = {}
GATES = list(ApprovalGate.values())


def _work(ctx):
    RUNS["work"] = RUNS.get("work", 0) + 1
    return {"headline": "governed work executed"}


@register_handler("gb_work")
def _h_work(ctx):
    return _work(ctx)


@register_handler("gb_declares_gate")
def _h_declares_gate(ctx):
    """The other half of the contract: a handler that halts naming the gate it needs."""
    gate = (ctx.step.payload or {}).get("gate") or ApprovalGate.FINAL_THESIS.value
    raise ApprovalRequired(ApprovalGate(gate), "this step needs a named human first")


def step(code: str, gate: str, *, handler: str, kind: TaskKind) -> Step:
    return Step(code=code, name=f"Gate {gate} step", stage=StageId.MANUSCRIPT_DRAFTING, kind=kind,
                handler=handler, requires_approval=True, approval_gate=ApprovalGate(gate),
                payload={"gate": gate}, description="holds a gate open")


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'blocking.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            project = project_service.create_project(db, title="Gate blocking fixture", budget_inr=50.0)
            db._project = project
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture(autouse=True)
def reset_counters():
    RUNS.clear()
    yield


def _pending(session, pid: int, gate: str) -> models.ApprovalRecord | None:
    return session.scalar(select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == pid,
        models.ApprovalRecord.gate == gate,
        models.ApprovalRecord.state == ApprovalState.PENDING))


@pytest.mark.parametrize("gate", GATES)
@pytest.mark.parametrize("kind,handler", [
    (TaskKind.HUMAN_APPROVAL, "gb_work"),          # the step declares the gate
    (TaskKind.DETERMINISTIC, "gb_declares_gate"),  # the handler raises for the gate
])
def test_a_gate_stops_the_step_it_governs(session, gate, kind, handler):
    pid = session._project.id
    orch = Orchestrator(session, pid, [step(f"G-{gate}-{kind.value[:3]}", gate,
                                            handler=handler, kind=kind)], run_name=f"block-{gate}")
    orch.plan()
    task = orch.task(f"G-{gate}-{kind.value[:3]}")

    status = orch.execute(task)

    assert status == TaskStatus.WAITING_APPROVAL, f"{gate} via {kind}: {status}"
    assert task.status == TaskStatus.WAITING_APPROVAL
    assert RUNS.get("work", 0) == 0, f"{gate}: the governed handler ran while the gate was open"
    assert "awaiting human approval" in str(task.last_error) or "named human" in str(task.last_error)
    approval = _pending(session, pid, gate)
    assert approval is not None, f"{gate} parked without a PENDING record anyone can decide"
    assert str(approval.subject_id) == task.code, "the gate must be scoped to the step it blocks"
    assert approval.task_id == task.id


@pytest.mark.parametrize("gate", GATES)
def test_a_machine_cannot_unblock_a_parked_step(session, gate):
    pid = session._project.id
    code = f"G-{gate}"
    orch = Orchestrator(session, pid, [step(code, gate, handler="gb_work",
                                            kind=TaskKind.HUMAN_APPROVAL)], run_name=f"mach-{gate}")
    orch.plan()
    task = orch.task(code)
    assert orch.execute(task) == TaskStatus.WAITING_APPROVAL
    approval = _pending(session, pid, gate)

    for kind in ("AGENT", "AUTOMATION", "SYSTEM", ""):
        with pytest.raises(PermissionError):
            project_service.decide_approval(session, approval.id, approve=True,
                                            decided_by="Meera Krishnan", actor_kind=kind)
        session.rollback()
        assert str(_pending(session, pid, gate).state) == ApprovalState.PENDING.value, \
            f"{gate} unblocked by kind={kind!r}"
        assert orch.execute(task) == TaskStatus.WAITING_APPROVAL
    assert RUNS.get("work", 0) == 0, "an automated signer let the governed work through"


@pytest.mark.parametrize("gate", GATES)
def test_a_named_human_unblocks_and_rejection_reblocks(session, gate):
    pid = session._project.id
    code = f"H-{gate}"
    orch = Orchestrator(session, pid, [step(code, gate, handler="gb_work",
                                            kind=TaskKind.HUMAN_APPROVAL)], run_name=f"human-{gate}")
    orch.plan()
    task = orch.task(code)
    assert orch.execute(task) == TaskStatus.WAITING_APPROVAL
    approval = _pending(session, pid, gate)

    # A human says no. The step must stay stopped, and "not approved" must not read as approved.
    project_service.decide_approval(session, approval.id, approve=False,
                                    decided_by="Meera Krishnan", actor_kind="USER")
    session.commit()
    assert not project_service.is_approved(session, pid, gate, "task", code)
    again = orch.execute(orch.task(code))
    assert again == TaskStatus.WAITING_APPROVAL, f"{gate}: a rejected gate let the step through"
    assert RUNS.get("work", 0) == 0

    # A human says yes on a fresh ask for the same subject; now the work may run.
    reopened = project_service.request_approval(session, pid, gate, title="decided again",
                                                subject_type="task", subject_id=code, task_id=task.id)
    project_service.decide_approval(session, reopened.id, approve=True,
                                    decided_by="Meera Krishnan", actor_kind="USER")
    session.commit()
    assert project_service.is_approved(session, pid, gate, "task", code)
    assert orch.execute(orch.task(code)) == TaskStatus.COMPLETED
    assert RUNS["work"] == 1, "the governed handler should run exactly once, after the human"
