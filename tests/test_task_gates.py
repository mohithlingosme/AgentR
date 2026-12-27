"""The five gates a shipped manifest parks on, and who is allowed to release them.

Critical tier: this is the layer where an autonomy promise is either real or decorative. A declared
``human_gate`` has to stop the work it governs, and nothing the runtime does may take the decision on
the researcher's behalf. The manifest used to be unable to say that about two of its five gates --
``primary_authority_review`` and ``research_gap_and_contribution_approval`` had no ``ApprovalGate``
member, so those tasks simply ran. Phase 3 added both members *with* the enforcement site, and this
module is that proof: it drives the committed ``config/tasks.json`` through the platform's own worker
loop and asserts the run stops five times, in the declared order, on the five named gates.

What the gate-side of execution is *not* covered by: the generic "no automated signer may decide a
gate" property, which ``tests/test_gate_adversarial.py`` and ``tests/test_gate_blocking.py`` already
assert per gate across the whole enum (both modules read ``list(ApprovalGate)``, so the two new gates
were in their parametrised set the moment they became members). What is pinned here is the manifest's
own behaviour around a gate: which row is parked, what a worker may and may not do with it, what a
refusal costs, and whose name has to be on the release.

Only the step handlers are substituted, exactly as in ``test_task_execution.py``: a deterministic
producer stands in for the model call so the assertion is about the gate, not about research quality.
``legalresearch.services.projects.decide_approval`` and ``request_approval`` are the platform's real
approval service, and the real ``ApprovalRecord`` rows are what the assertions read.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.db.models_queue import RunQueue
from legalresearch.domain.enums import ApprovalGate
from legalresearch.domain.gates import effect_of
from legalresearch.orchestration import engine as engine_module
from legalresearch.orchestration import flow_runner, manifest as mf
from legalresearch.services import projects as project_service
from legalresearch.services import queue as q
from legalresearch.services import tasks as ts

ALL_TASKS = tuple(f"TASK-00{i}" for i in range(1, 9))
HUMAN = "Prof. Rao"
MACHINE = "research-agent"

#: The five gates ``config/tasks.json`` declares, in the order the dependency graph reaches them.
#: TASK-003 gates the authority reading, TASK-005 the gap and contribution claim, and the last three
#: are the thesis, manuscript and venue decisions the workflow has always had.
DECLARED_ORDER = [
    ("TASK-003", "PRIMARY_AUTHORITY_REVIEW"),
    ("TASK-005", "RESEARCH_GAP_AND_CONTRIBUTION"),
    ("TASK-006", "FINAL_THESIS"),
    ("TASK-007", "FINAL_MANUSCRIPT"),
    ("TASK-008", "JOURNAL_SELECTION"),
]


@pytest.fixture()
def engine(tmp_path):
    """The platform's global engine aimed at this test's file, so the worker loop runs for real."""
    saved = (db_base._engine, db_base._SessionFactory)
    try:
        eng = set_engine_for_url(f"sqlite:///{(tmp_path / 'gates.db').as_posix()}")
        init_schema(eng, with_fts=False)
        with session_scope() as db:
            db.add(models.ResearchProject(code="MGATES", title="Manifest gate fixture",
                                          jurisdiction="India", allow_network=True))
            db.commit()
        yield eng
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture()
def session(engine):
    s = Session(bind=engine, expire_on_commit=False)
    yield s
    s.close()


@pytest.fixture()
def project(session):
    return session.scalars(select(models.ResearchProject)).one()


@pytest.fixture()
def stubs(monkeypatch):
    """Deterministic step handlers behind a call log; nothing else in the stack is replaced."""
    from legalresearch.orchestration import handlers  # noqa: F401 - registers the real handlers

    calls: list[str] = []

    def dispatcher(ctx):
        calls.append(ctx.step.code)
        contract = dict(ctx.step.payload.get("output_contract") or {})
        name = str(contract.get("artifact_type") or "artifact")
        # Every field the contract declares, so the graph moves for the reason this module is about --
        # a gate -- and not because a stub happened to leave a contract unsatisfied and blocked it.
        body = {field: {"task_id": ctx.step.code, "produced_by": "stub"}
                for field in (contract.get("required_fields") or [])}
        return {name: body or {"task_id": ctx.step.code, "produced_by": "stub"}}

    def install(graph):
        for node in graph.nodes.values():
            monkeypatch.setitem(engine_module.HANDLERS, node.step.handler, dispatcher)

    def plan(session, project, doc, **kwargs):
        result = ts.plan_run(session, project, actor="tester", document=doc, **kwargs)
        install(ts.load_graph(document=doc))
        return result

    return SimpleNamespace(install=install, plan=plan, calls=calls)


# --------------------------------------------------------------------- the document


def document(keep=ALL_TASKS, **mutations) -> dict:
    """The shipped workflow, cut down and with named mutations applied.

    Pruning rather than authoring: gates, dependency conditions, pools and output contracts stay the
    ones the product ships, so a pass here describes a real run and not a convenient fixture.
    """
    doc = copy.deepcopy(mf.load_manifest())
    doc["tasks"] = [copy.deepcopy(t) for t in doc["tasks"] if t["task_id"] in keep]
    flow = doc["workflows"][0]
    flow["task_ids"] = list(keep)
    flow["entry_task_ids"] = [keep[0]]
    flow["terminal_task_ids"] = [keep[-1]]
    for name, value in mutations.items():
        _MUTATIONS[name](doc, value)
    return doc


def _gate_on_first(doc, approval_type):
    _task(doc, "TASK-001")["human_gate"] = {
        "required": True, "approval_type": approval_type,
        "gate_behavior": "pause_until_approved",
    }


def _no_gate_on_first(doc, _value=None):
    _task(doc, "TASK-001")["human_gate"] = {
        "required": False, "approval_type": None, "gate_behavior": "continue_with_flags",
    }


_MUTATIONS = {"gate_on_first": _gate_on_first, "no_gate_on_first": _no_gate_on_first}


def _task(doc, task_id) -> dict:
    return next(t for t in doc["tasks"] if t["task_id"] == task_id)


# --------------------------------------------------------------------- reading state


def task(session, code: str) -> models.ResearchTask:
    return session.scalars(select(models.ResearchTask).where(
        models.ResearchTask.code == code)).one()


def rows(session, run_id: int) -> dict[str, RunQueue]:
    return {r.step_code: r for r in session.scalars(
        select(RunQueue).where(RunQueue.flow_run_id == int(run_id))).all()}


def run(session, run_id: int) -> models.FlowRun:
    session.expire_all()
    return session.get(models.FlowRun, int(run_id))


def parked(session) -> list[str]:
    """Every manifest task currently stopped for a human, in graph order."""
    return [c for c in ALL_TASKS
            if session.scalars(select(models.ResearchTask).where(
                models.ResearchTask.code == c)).first() is not None
            and task(session, c).manifest_state == "needs_human_review"]


def approval_for(session, code: str) -> models.ApprovalRecord:
    row = task(session, code)
    assert row.approval_id, f"{code} stopped without raising its approval request"
    return session.get(models.ApprovalRecord, row.approval_id)


def drain(graph, *, max_items: int = 8) -> int:
    return flow_runner.drain_queue(max_items=max_items, pool_caps=ts.pool_caps(graph, threads=4))


# ------------------------------------------------------------------------- the spine


def test_the_shipped_manifest_stops_at_each_of_its_five_gates_in_order(engine, session, project,
                                                                       stubs):
    """Five declared gates, five real stops -- and a machine cannot supply any of the yeses."""
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)

    seen: list[tuple[str, str]] = []
    for _ in range(len(ALL_TASKS) + len(DECLARED_ORDER)):
        drain(graph)
        session.expire_all()
        stopped = parked(session)
        if not stopped:
            break
        assert len(stopped) == 1, f"two gates parked at once: {stopped}"
        code = stopped[0]
        row = task(session, code)
        seen.append((code, str(row.approval_gate)))

        with pytest.raises(PermissionError):
            project_service.decide_approval(session, row.approval_id, approve=True,
                                            decided_by=MACHINE, actor_kind="AGENT")
        session.rollback()
        assert str(session.get(models.ApprovalRecord, row.approval_id).state) == "PENDING"
        assert q.claim(engine, "impatient-worker") is None, \
            "a parked row must not be claimable while it waits"

        project_service.decide_approval(session, row.approval_id, approve=True, decided_by=HUMAN)
        out = ts.resume_after_decision(session, project.id, run(session, run_id))
        assert out["resumed"] is True and out["tasks"] == [code], (code, out)
        session.expire_all()
        assert task(session, code).manifest_state == "ready", code

    assert seen == DECLARED_ORDER
    assert [task(session, c).manifest_state for c in ALL_TASKS] == ["completed"] * len(ALL_TASKS)
    assert run(session, run_id).status == "COMPLETED"
    assert stubs.calls == list(ALL_TASKS), "each gated task ran exactly once, after its release"


def test_a_parked_gate_blocks_its_dependants_rather_than_running_anyway(engine, session, project,
                                                                        stubs):
    """TASK-004 needs TASK-003's output; while 003 waits for a human, 004 says so instead of starting.

    This is the row the two new gates used to be able to skip: with no ``ApprovalGate`` member the
    task ran, produced nothing the manifest could check, and left its dependant waiting on work that
    had already been reported as finished.
    """
    doc = document()
    stubs.plan(session, project, doc)
    graph = ts.load_graph(document=doc)
    drain(graph)
    session.expire_all()

    assert parked(session) == ["TASK-003"]
    assert task(session, "TASK-003").status.value == "WAITING_APPROVAL"
    assert stubs.calls == ["TASK-001", "TASK-002"], stubs.calls
    assert task(session, "TASK-004").manifest_state == "blocked"
    ready, blockers = ts.dependency_ready(session, project.id, graph.nodes["TASK-004"])
    assert ready is False
    assert any("TASK-003" in b for b in blockers), blockers
    record = approval_for(session, "TASK-003")
    assert record.gate == ApprovalGate.PRIMARY_AUTHORITY_REVIEW
    assert (record.subject_type, record.subject_id) == ("task", "TASK-003")
    assert str(record.requested_by) != HUMAN, "the request is raised by the runner, not by a person"
    # A gate with no stated effect is a gate a client will misread; GATE_EFFECTS covers all 16.
    assert set(effect_of("PRIMARY_AUTHORITY_REVIEW")) == {"unlocks", "does_not"}
    assert set(effect_of("RESEARCH_GAP_AND_CONTRIBUTION")) == {"unlocks", "does_not"}


def test_the_runtime_asks_for_approvals_and_never_grants_one(engine, session, project, stubs,
                                                             monkeypatch):
    """Zero ``decide_approval`` calls originate from the worker path, counted rather than inferred."""
    decisions: list[str] = []
    requested: list[str] = []
    allow = {"human": False}
    real_decide = project_service.decide_approval
    real_request = engine_module.request_approval

    def watch_decide(*args, **kwargs):
        if not allow["human"]:
            decisions.append(f"{kwargs.get('decided_by')!r}/{kwargs.get('actor_kind')}")
            raise AssertionError("the worker path decided a gate")
        return real_decide(*args, **kwargs)

    def watch_request(*args, **kwargs):
        requested.append(str(args[2] if len(args) > 2 else kwargs.get("gate")))
        return real_request(*args, **kwargs)

    monkeypatch.setattr(project_service, "decide_approval", watch_decide)
    monkeypatch.setattr(engine_module, "request_approval", watch_request)

    doc = document(keep=("TASK-001", "TASK-002"),
                   gate_on_first="research_gap_and_contribution_approval")
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)

    drain(graph)
    session.expire_all()
    assert parked(session) == ["TASK-001"]
    assert requested == ["RESEARCH_GAP_AND_CONTRIBUTION"], requested
    assert decisions == []
    assert str(approval_for(session, "TASK-001").state) == "PENDING"
    assert stubs.calls == [], "a parked task's handler never ran, so nothing was produced to approve"

    allow["human"] = True
    record = approval_for(session, "TASK-001")
    project_service.decide_approval(session, record.id, approve=True, decided_by=HUMAN)
    ts.resume_after_decision(session, project.id, run(session, run_id))
    drain(graph)
    session.expire_all()
    assert decisions == [] and requested == ["RESEARCH_GAP_AND_CONTRIBUTION"]
    assert task(session, "TASK-001").manifest_state == "completed"
    decided = session.get(models.ApprovalRecord, record.id)
    assert str(decided.state) == "APPROVED" and decided.decided_at is not None
    assert (decided.payload or {}).get("decided_by_name") == HUMAN, decided.payload


def test_an_unparked_call_from_a_worker_still_stops_at_the_gate(engine, session, project, stubs):
    """Skipping the queue does not skip the gate: ``execute_step`` parks again and runs nothing."""
    doc = document(keep=("TASK-001", "TASK-002"), gate_on_first="primary_authority_review")
    planned = stubs.plan(session, project, doc)
    graph = ts.load_graph(document=doc)
    drain(graph, max_items=4)
    session.expire_all()
    assert parked(session) == ["TASK-001"]
    stubs.calls.clear()

    row = rows(session, int(planned["run"]["id"]))["TASK-001"]
    payload = row.payload_json if isinstance(row.payload_json, dict) else {}
    action, outcome = ts.execute_step(session, project.id, "TASK-001", payload, actor=MACHINE)
    session.expire_all()

    assert stubs.calls == [], "a direct call must not be a way past a human gate"
    assert task(session, "TASK-001").manifest_state == "needs_human_review"
    assert str(approval_for(session, "TASK-001").state) == "PENDING"
    assert (action, outcome) == (ts.ACTION_PARK, ts.OUTCOME_PARK), (action, outcome)


def test_a_refused_gate_costs_the_gated_work_and_leaves_no_output(engine, session, project, stubs):
    """A human saying no is a decision, not a permission slip: the task blocks and says who refused."""
    doc = document(keep=("TASK-001", "TASK-002"), gate_on_first="primary_authority_review")
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)
    drain(graph, max_items=4)
    session.expire_all()

    record = approval_for(session, "TASK-001")
    project_service.decide_approval(session, record.id, approve=False, decided_by=HUMAN)
    out = ts.resume_after_decision(session, project.id, run(session, run_id))
    session.expire_all()

    assert out["resumed"] is False and out["tasks"] == [], out
    assert out["refused"] == [rows(session, run_id)["TASK-001"].id], out
    assert task(session, "TASK-001").manifest_state == "blocked"
    assert task(session, "TASK-001").output_payload in ({}, None)
    assert stubs.calls == []
    assert run(session, run_id).status in ("FAILED", "WAITING_HUMAN", "BLOCKED")
    # A second machine attempt after the refusal cannot resurrect it either.
    with pytest.raises(PermissionError):
        project_service.decide_approval(session, record.id, approve=True, decided_by=MACHINE,
                                        actor_kind="AGENT")
    session.rollback()
    assert str(session.get(models.ApprovalRecord, record.id).state) == "REJECTED"


def test_another_projects_decision_does_not_unlock_this_projects_gate(engine, session, project,
                                                                      stubs):
    """Approvals are project-scoped, including the two gates a manifest run now depends on."""
    doc = document(keep=("TASK-001", "TASK-002"), gate_on_first="primary_authority_review")
    stubs.plan(session, project, doc)
    graph = ts.load_graph(document=doc)
    drain(graph, max_items=4)
    session.expire_all()

    other = models.ResearchProject(code="MGATES-B", title="Other project", jurisdiction="India")
    session.add(other)
    session.commit()
    record = project_service.request_approval(
        session, int(other.id), ApprovalGate.PRIMARY_AUTHORITY_REVIEW,
        title="Same gate, different project", subject_type="task", subject_id="TASK-001")
    project_service.decide_approval(session, record.id, approve=True, decided_by=HUMAN)
    session.commit()

    assert ts.is_approved(session, int(other.id), ApprovalGate.PRIMARY_AUTHORITY_REVIEW,
                          "task", "TASK-001") is True
    assert ts.is_approved(session, project.id, ApprovalGate.PRIMARY_AUTHORITY_REVIEW,
                          "task", "TASK-001") is False
    assert parked(session) == ["TASK-001"]
    assert q.claim(engine, "worker") is None, "a cross-project approval must not wake this row"
    drain(graph, max_items=4)
    session.expire_all()
    assert task(session, "TASK-001").manifest_state == "needs_human_review"
    assert stubs.calls == [], "the other project's yes cannot run this project's task"


def test_continue_with_flags_completes_without_raising_an_approval(engine, session, project,
                                                                    stubs):
    """TASK-004's behaviour is a pass with flags recorded, not a stop: no gate row, no park."""
    doc = document(keep=("TASK-001", "TASK-002"), no_gate_on_first=True)
    planned = stubs.plan(session, project, doc)
    graph = ts.load_graph(document=doc)
    drain(graph, max_items=4)
    session.expire_all()

    assert parked(session) == []
    assert task(session, "TASK-001").manifest_state == "completed"
    assert task(session, "TASK-001").approval_id is None
    assert session.scalars(select(models.ApprovalRecord)).first() is None, \
        "a task that declares no approval type must not open a gate"
    assert stubs.calls == ["TASK-001", "TASK-002"], stubs.calls
    assert run(session, int(planned["run"]["id"])).status == "COMPLETED"
