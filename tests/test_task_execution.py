"""Manifest execution against the real queue, engine and gates — on real SQLite files, no mocks.

These are the properties the approved plan pins for this module: a declared task graph becomes
existing ``research_tasks`` / ``run_queue`` rows, dependencies are enforced from persisted rows
rather than from memory, ``validated`` and ``human_approved`` mean different things, a retryable
failure waits out its backoff while a terminal one does not, ``max_parallel_instances`` survives
two workers asking at the same moment, and a process killed mid-handler is picked up by the next
one instead of being lost.

The step *handlers* are the only substituted part: a deterministic producer stands in for the model
call, because what is under test here is the scheduler's bookkeeping (which rows exist, in which
state, with which lease) and not the quality of the research. Every other layer is the platform's
own: ``services.tasks``, ``orchestration.engine``, ``orchestration.flow_runner``'s worker loop and
``services.queue``'s leases. Nothing asserts that a stubbed handler proved anything about output.
"""
from __future__ import annotations

import copy
import os
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.db.models_queue import RunEvent, RunQueue
from legalresearch.domain.timeutils import utc_now
from legalresearch.orchestration import engine as engine_module
from legalresearch.orchestration import flow_runner, manifest as mf
from legalresearch.services import projects as project_service
from legalresearch.services import queue as q
from legalresearch.services import tasks as ts

ROOT = Path(__file__).resolve().parents[1]
KEEP = ("TASK-001", "TASK-002")
HUMAN = "Prof. Rao"

#: A worker that is killed while its handler is running, so the database keeps exactly the state a
#: real crash leaves: a claimed row with a live lease and a task that still says it is running.
_CRASH_SCRIPT = """
import json, sys, time
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from legalresearch.db import models
from legalresearch.orchestration import engine as eng
from legalresearch.orchestration import handlers  # noqa: F401 - register the real names first
from legalresearch.services import queue as q, tasks as ts

def slow(ctx):
    print("handler-started", flush=True)
    time.sleep(180)
    return {}

for name in ("S06-search-plan", "S07-discovery", "S03-problem"):
    eng.HANDLERS[name] = slow

engine = create_engine(f"sqlite:///{sys.argv[1]}", future=True)
session = Session(bind=engine, expire_on_commit=False)
project = session.scalars(select(models.ResearchProject)).one()
item = q.claim(engine, "dead-worker", lease_seconds=600)
if item is None:
    print("nothing-claimable", flush=True)
    raise SystemExit(1)
payload = item["payload_json"]
if isinstance(payload, str):
    payload = json.loads(payload or "{}")
ts.execute_step(session, project.id, item["step_code"], payload, actor="dead-worker")
"""


def _child_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return env


# --------------------------------------------------------------------- the fixture


@pytest.fixture()
def engine(tmp_path):
    """The platform's own global engine, pointed at this test's file.

    ``flow_runner`` reaches the queue through ``get_engine()``/``get_session_factory()``, so the
    worker loop is only exercised for real if those globals are aimed at the temporary database.
    """
    saved = (db_base._engine, db_base._SessionFactory)
    try:
        eng = set_engine_for_url(f"sqlite:///{(tmp_path / 'exec.db').as_posix()}")
        init_schema(eng, with_fts=False)
        with session_scope() as db:
            db.add(models.ResearchProject(code="EXEC", title="Manifest execution fixture",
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
    """Stand in for the step handlers, with a per-task behaviour and a call log.

    Installed after ``legalresearch.orchestration.handlers`` is imported, because that module
    registers the real handlers over anything set earlier -- which is why this fixture imports it
    itself before patching.
    """
    from legalresearch.orchestration import handlers  # noqa: F401 - registers the real handlers

    behaviour: dict[str, object] = {}
    calls: list[str] = []

    def produce(ctx):
        contract = dict(ctx.step.payload.get("output_contract") or {})
        name = str(contract.get("artifact_type") or "artifact")
        # A stub that runs the graph forward has to produce what the contract names, because the
        # platform now reads the contract rather than trusting that a step returned. ``{}`` below is
        # the deliberately non-conforming handler; this one is the conforming baseline.
        body = {field: {"task_id": ctx.step.code, "produced_by": "stub"}
                for field in (contract.get("required_fields") or [])}
        return {name: body or {"task_id": ctx.step.code, "produced_by": "stub"}}

    def dispatcher(ctx):
        calls.append(ctx.step.code)
        action = behaviour.get(ctx.step.code, produce)
        if isinstance(action, BaseException):
            raise action
        if callable(action):
            return action(ctx)
        return dict(action or {})

    def install(graph):
        for node in graph.nodes.values():
            monkeypatch.setitem(engine_module.HANDLERS, node.step.handler, dispatcher)

    # ``plan_run`` imports the handler module, so patching before it is undone by it. This wraps the
    # planning call so no test has to remember the order.
    def plan(session, project, doc, **kwargs):
        result = ts.plan_run(session, project, actor="tester", document=doc, **kwargs)
        install(ts.load_graph(document=doc))
        return result

    return SimpleNamespace(install=install, plan=plan, calls=calls, behaviour=behaviour)


# ----------------------------------------------------------------- document shapes


def document(keep=KEEP, **mutations) -> dict:
    """The shipped workflow cut down to the tasks a test needs, with named mutations.

    Pruning rather than authoring: the dependencies, pools, attempt budgets and output contracts
    stay the real ones, so the graph under test is the one the product ships.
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


def _condition_on_second(doc, condition):
    _task(doc, "TASK-002")["dependencies"][0]["condition"] = condition


def _terminal_on_first(doc, names):
    policy = _task(doc, "TASK-001")["failure_policy"]
    policy["terminal_errors"] = list(names)
    policy["retryable_errors"] = [e for e in policy.get("retryable_errors") or []
                                  if e not in names]


def _attempts_on_first(doc, count):
    _task(doc, "TASK-001")["execution"]["max_attempts"] = int(count)


_MUTATIONS = {
    "gate_on_first": _gate_on_first,
    "condition_on_second": _condition_on_second,
    "terminal_errors_on_first": _terminal_on_first,
    "attempts_on_first": _attempts_on_first,
}


def _task(doc, task_id) -> dict:
    return next(t for t in doc["tasks"] if t["task_id"] == task_id)


# ------------------------------------------------------------------- reading state


def rows(session, run_id: int) -> dict[str, RunQueue]:
    return {r.step_code: r for r in session.scalars(
        select(RunQueue).where(RunQueue.flow_run_id == int(run_id))).all()}


def task(session, code: str) -> models.ResearchTask:
    return session.scalars(select(models.ResearchTask).where(
        models.ResearchTask.code == code)).one()


def run(session, run_id: int) -> models.FlowRun:
    session.expire_all()
    return session.get(models.FlowRun, int(run_id))


def events(session, queue_id: int) -> list[str]:
    return [e.kind for e in session.scalars(
        select(RunEvent).where(RunEvent.run_queue_id == int(queue_id)).order_by(RunEvent.id))]


def state_notes(session, code: str, action: str = "task.state.blocked") -> list[str]:
    """The reasons ``advance`` recorded for one task: the trail is where a stop is explained.

    The blocker text is deliberately not copied onto ``research_tasks.last_error``: it is derived
    from the rows that are still moving, so a stale copy on the task would be a second, lying source.
    ``blocked_views`` re-derives it for the UI; this reads the durable record of what was said.
    """
    row = task(session, code)
    return [a.note for a in session.scalars(
        select(models.AuditLog).where(
            models.AuditLog.entity_type == "research_tasks",
            models.AuditLog.entity_id == str(row.id),
            models.AuditLog.action == action,
        ).order_by(models.AuditLog.id)).all()]


def drain(graph, *, max_items: int = 8) -> int:
    """Run the platform's own worker loop against this database, with the manifest's ceilings."""
    return flow_runner.drain_queue(max_items=max_items, pool_caps=ts.pool_caps(graph, threads=4))


def expire_lease(engine, queue_id: int, *, minutes: int = 5) -> None:
    past = utc_now() - timedelta(minutes=minutes)
    with engine.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": past.strftime("%Y-%m-%d %H:%M:%S.%f"), "i": int(queue_id)})


def push_available(engine, queue_id: int) -> None:
    """End a retry backoff without waiting for it, the way ``test_run_queue`` does."""
    past = utc_now() - timedelta(seconds=30)
    with engine.begin() as conn:
        conn.execute(text("UPDATE run_queue SET available_at=:p WHERE id=:i"),
                     {"p": past.strftime("%Y-%m-%d %H:%M:%S.%f"), "i": int(queue_id)})


# ------------------------------------------------------------------- planning rows


def test_planning_creates_rows_only_for_the_entry_task(engine, session, project, stubs):
    doc = document()
    result = stubs.plan(session, project, doc)
    session.expire_all()

    assert result["created"] is True
    assert result["planned"] == 2
    assert [r["task_id"] for r in result["ready"]] == ["TASK-001"]
    assert [t.code for t in session.scalars(
        select(models.ResearchTask).order_by(models.ResearchTask.code))] == list(KEEP)

    run_row = run(session, result["run"]["id"])
    assert run_row.active_slot == 1
    assert run_row.detail["kind"] == ts.RUN_KIND
    assert run_row.status == "RUNNING" and run_row.next_action == "worker"

    live = rows(session, run_row.id)
    assert set(live) == {"TASK-001"}, "only the entry task may be queued"
    assert live["TASK-001"].state == "QUEUED"
    assert live["TASK-001"].worker_pool == "research"
    assert live["TASK-001"].max_attempts == 2  # TASK-001's own declared budget, not the queue default
    assert live["TASK-001"].priority == 200  # "high" in the manifest, ordered high-first by the queue
    assert live["TASK-001"].payload_json["max_parallel_instances"] == 1

    entry, dependant = task(session, "TASK-001"), task(session, "TASK-002")
    assert entry.manifest_state == "ready"
    assert dependant.manifest_state == "blocked"
    assert any("TASK-001" in note for note in state_notes(session, "TASK-002"))


def test_a_run_is_planned_once_and_a_second_enqueue_collapses_onto_the_same_row(engine, session,
                                                                                project, stubs):
    doc = document()
    first = stubs.plan(session, project, doc)
    run_id = int(first["run"]["id"])
    graph = ts.load_graph(document=doc)

    again = ts.plan_run(session, project, actor="tester", document=document())
    session.expire_all()
    assert again["created"] is False
    assert again["run"]["id"] == run_id
    assert session.query(models.FlowRun).count() == 1
    assert session.query(models.ResearchTask).count() == 2  # uq_task_project_code, not a duplicate

    key = rows(session, run_id)["TASK-001"].idempotency_key
    assert key == f"task:{run_id}:TASK-001"
    for _ in range(3):
        assert ts.enqueue_task(session, project.id, graph, run_id, "TASK-001")["queue_id"] == \
            rows(session, run_id)["TASK-001"].id
    session.commit()
    assert session.query(RunQueue).count() == 1, "the entry task once; TASK-002 was never ready"

    # The collapse is the partial unique index doing the work, not a lookup that happens to agree:
    # a hand-written second active row with the same key is refused by SQLite itself.
    session.rollback()
    with pytest.raises(IntegrityError):
        session.add(RunQueue(project_id=project.id, flow_run_id=run_id, step_code="TASK-001",
                             state="QUEUED", priority=100, idempotency_key=key, payload_json={},
                             available_at=utc_now(), max_attempts=2))
        session.flush()
    session.rollback()


def test_a_second_run_cannot_share_the_projects_active_slot(session, project, stubs):
    session.add(models.FlowRun(project_id=project.id, code="flow-occupied", status="RUNNING",
                              actor=HUMAN, actor_kind="USER", active_slot=1, detail={"kind": "flow"}))
    session.commit()

    with pytest.raises(ts.ManifestRefused) as refused:
        ts.plan_run(session, project, actor="tester", document=document())
    assert refused.value.code == "flow_run_active"
    assert session.query(models.FlowRun).count() == 1


# ------------------------------------------------------------------------ execution


def test_the_graph_runs_in_dependency_order_and_closes_itself_out(engine, session, project, stubs):
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)

    assert drain(graph) == 2
    session.expire_all()

    assert stubs.calls == ["TASK-001", "TASK-002"], "the dependant cannot lead its dependency"
    first, second = task(session, "TASK-001"), task(session, "TASK-002")
    assert str(first.status.value) == "COMPLETED" == str(second.status.value)
    assert "search_strategy" in (first.output_payload or {})
    assert "literature_collection" in (second.output_payload or {})
    assert (first.manifest_state, second.manifest_state) == ("completed", "completed")

    live = rows(session, run_id)
    assert {c: r.state for c, r in live.items()} == {"TASK-001": "DONE", "TASK-002": "DONE"}
    assert "DONE" in events(session, live["TASK-001"].id)

    run_row = run(session, run_id)
    assert run_row.status == "COMPLETED" and run_row.next_action == "done"
    assert run_row.active_slot is None, "a finished run must free the project's single slot"
    assert run_row.detail["counts"]["settled"] == 2


def test_a_completed_dependency_without_its_declared_output_does_not_unlock_the_dependant(
        engine, session, project, stubs):
    """The difference between "ran" and "produced": ``validated`` reads the output, not the status."""
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)
    stubs.behaviour["TASK-001"] = {}  # a handler that returns nothing its contract names

    assert drain(graph, max_items=4) == 1
    session.expire_all()

    entry = task(session, "TASK-001")
    assert str(entry.status.value) == "COMPLETED" and entry.manifest_state == "completed"
    dependant = task(session, "TASK-002")
    assert dependant.manifest_state == "blocked"
    # Read live, not from the parked audit note: the task was already blocked when it was planned, so
    # the reason it is *still* blocked is a property of the rows as they now stand.
    ready, blockers = ts.dependency_ready(session, project.id, graph.nodes["TASK-002"])
    assert ready is False
    assert "TASK-001 completed without producing 'search_strategy'" in blockers
    assert rows(session, run_id).get("TASK-002") is None, "a blocked task is not queued"
    assert run(session, run_id).status == "FAILED"


def test_a_human_approved_dependency_waits_for_a_real_decision(engine, session, project, stubs):
    doc = document(gate_on_first="thesis_and_outline_approval", condition_on_second="human_approved")
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)

    assert flow_runner.drain_queue(max_items=4, pool_caps=ts.pool_caps(graph, threads=4)) == 1
    session.expire_all()
    assert stubs.calls == [], "the gate stops the handler, not merely the run"

    entry = task(session, "TASK-001")
    assert entry.manifest_state == "needs_human_review"
    assert str(entry.status.value) == "WAITING_APPROVAL"
    assert entry.approval_id, "the request was raised through the existing approval service"
    parked = rows(session, run_id)["TASK-001"]
    assert parked.state == "WAITING_APPROVAL" and parked.outcome == ts.OUTCOME_PARK
    assert q.claim(engine, "too-eager") is None, "a parked row is not claimable"

    run_row = run(session, run_id)
    assert run_row.status == "WAITING_HUMAN" and run_row.next_action == "approve_gate"
    assert "TASK-001" in run_row.stop_reason
    assert task(session, "TASK-002").manifest_state == "blocked"

    approval = session.get(models.ApprovalRecord, entry.approval_id)
    with pytest.raises(PermissionError):
        project_service.decide_approval(session, approval.id, approve=True,
                                        decided_by="research-agent", actor_kind="AGENT")
    session.rollback()

    project_service.decide_approval(session, approval.id, approve=True, decided_by=HUMAN)
    resumed = ts.resume_after_decision(session, project.id, run_row)
    session.expire_all()
    # The decision itself woke the row: ``handoff_approved_step`` moves the parked row into the queue
    # in the same transaction as the signature, so resuming a manifest run reports the work it found
    # already going rather than claiming a wake it did not perform.
    assert resumed["resumed"] is True and resumed["tasks"] == ["TASK-001"]
    assert resumed["already_queued"] == [parked.id] and resumed["woken"] == []
    assert rows(session, run_id)["TASK-001"].state == "QUEUED"
    assert task(session, "TASK-001").manifest_state == "ready"
    assert str(task(session, "TASK-001").status.value) == "PENDING", \
        "the release has to reach the engine's row, not only the manifest state"

    assert flow_runner.drain_queue(max_items=4, pool_caps=ts.pool_caps(graph, threads=4)) == 2
    session.expire_all()
    assert stubs.calls == ["TASK-001", "TASK-002"]
    assert task(session, "TASK-001").manifest_state == "completed"
    assert task(session, "TASK-002").manifest_state == "completed"
    assert run(session, run_id).status == "COMPLETED"


def test_an_approval_the_build_cannot_record_leaves_the_dependant_blocked(session, project, stubs):
    """No invented pass: a ``human_approved`` edge with no gate row stops and says why."""
    doc = document(condition_on_second="human_approved")  # TASK-001 declares no gate
    planned = stubs.plan(session, project, doc)
    graph = ts.load_graph(document=doc)
    flow_runner.drain_queue(max_items=4, pool_caps=ts.pool_caps(graph, threads=4))
    session.expire_all()

    assert task(session, "TASK-001").manifest_state == "completed"
    dependant = task(session, "TASK-002")
    assert dependant.manifest_state == "blocked"
    assert rows(session, int(planned["run"]["id"])).get("TASK-002") is None
    ready, blockers = ts.dependency_ready(session, project.id, graph.nodes["TASK-002"])
    assert ready is False
    assert any("cannot record" in b for b in blockers)
    ended = run(session, int(planned["run"]["id"]))
    assert ended.status == "FAILED" and "TASK-002" in ended.stop_reason, \
        "a run that cannot finish says so instead of reporting the one task that did"


def test_a_retryable_failure_spends_an_attempt_and_waits_out_the_backoff(engine, session, project,
                                                                        stubs):
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)
    stubs.behaviour["TASK-001"] = TimeoutError("provider did not answer")

    assert flow_runner.drain_queue(max_items=2, pool_caps=ts.pool_caps(graph, threads=4)) == 1
    session.expire_all()

    entry = task(session, "TASK-001")
    assert str(entry.status.value) == "PENDING", "the engine still has an attempt left"
    assert entry.manifest_state == "retry_wait"
    assert float((entry.checkpoint or {}).get("retry_at") or 0.0) > time.time()
    assert entry.error_log[-1]["failure_class"] == "transient"

    row = rows(session, run_id)["TASK-001"]
    assert row.state == "QUEUED" and row.attempt == 1
    assert "REQUEUED" in events(session, row.id)
    # SQLite hands back a naive stamp, so the comparison is against naive UTC (``utc_now`` is aware).
    assert row.available_at > utc_now().replace(tzinfo=None), \
        "the row waits for its backoff instead of spinning a worker"
    assert q.claim(engine, "impatient") is None

    push_available(engine, row.id)
    session.execute(text("UPDATE research_tasks SET checkpoint = "
                         "json_set(checkpoint, '$.retry_at', :past) WHERE id = :i"),
                    {"past": time.time() - 1, "i": entry.id})
    session.commit()

    assert flow_runner.drain_queue(max_items=2, pool_caps=ts.pool_caps(graph, threads=4)) == 1
    session.expire_all()
    entry = task(session, "TASK-001")
    assert entry.manifest_state == "failed", "TASK-001 declared max_attempts 2"
    assert str(entry.status.value) == "FAILED"
    assert rows(session, run_id)["TASK-001"].state == "FAILED"
    assert "FAILED" in events(session, row.id)
    assert task(session, "TASK-002").manifest_state == "blocked"
    assert any("TASK-001" in note for note in state_notes(session, "TASK-002"))
    run_row = run(session, run_id)
    assert run_row.status == "FAILED" and "TASK-001" in run_row.last_error


def test_a_terminal_failure_ends_the_row_without_burning_the_retry_budget(engine, session, project,
                                                                         stubs):
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)
    stubs.behaviour["TASK-001"] = ValueError("the payload is not usable")

    assert flow_runner.drain_queue(max_items=4, pool_caps=ts.pool_caps(graph, threads=4)) == 1
    session.expire_all()

    entry = task(session, "TASK-001")
    assert entry.manifest_state == "failed" and str(entry.status.value) == "FAILED"
    row = rows(session, run_id)["TASK-001"]
    assert row.state == "FAILED" and row.attempt == 1, "a permanent failure is not retried"
    kinds = events(session, row.id)
    assert "REQUEUED" not in kinds and kinds.count("FAILED") == 1
    assert session.query(RunQueue).filter_by(step_code="TASK-002").first() is None
    assert run(session, run_id).status == "FAILED"


def test_a_failure_class_the_manifest_calls_terminal_is_not_retried(engine, session, project, stubs):
    """The document may narrow the platform's willingness to retry, and this is where it does."""
    doc = document(terminal_errors_on_first=["transient"])
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)
    stubs.behaviour["TASK-001"] = TimeoutError("provider did not answer")

    assert flow_runner.drain_queue(max_items=4, pool_caps=ts.pool_caps(graph, threads=4)) == 1
    session.expire_all()

    entry = task(session, "TASK-001")
    assert entry.manifest_state == "failed", "declared terminal, so no retry_wait was recorded"
    row = rows(session, run_id)["TASK-001"]
    assert row.state == "FAILED" and row.attempt == 1, "the remaining attempt was never spent"
    assert task(session, "TASK-002").manifest_state == "blocked"


def test_max_parallel_instances_holds_when_two_workers_claim_at_once(engine, session, project, stubs):
    """Two engines, two sessions, one barrier: the ceiling is decided inside the write lock."""
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)
    # A second instance of the same task: TASK-001 declares ``max_parallel_instances: 1``.
    ts.enqueue_task(session, project.id, graph, run_id, "TASK-001", instance_key="shard-2")
    session.commit()
    assert session.query(RunQueue).filter_by(step_code="TASK-001", state="QUEUED").count() == 2

    path = str(engine.url.database)
    barrier = threading.Barrier(2)
    claimed: list[dict | None] = []
    lock = threading.Lock()

    def worker(name):
        other = create_engine(f"sqlite:///{path}", future=True)  # a genuinely separate connection
        barrier.wait(timeout=30)
        got = q.claim(other, name, pool_caps={"research": 1})
        with lock:
            claimed.append(got)
        other.dispose()

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    winners = [c for c in claimed if c]
    assert len(winners) == 1, f"exactly one lease may be held, got {len(winners)}"
    assert winners[0]["step_code"] == "TASK-001"
    session.expire_all()
    live = session.query(RunQueue).filter_by(step_code="TASK-001").all()
    assert sum(1 for r in live if r.state == "CLAIMED") == 1
    assert sum(1 for r in live if r.state == "QUEUED") == 1

    # Ending the first lease is what lets the second one start: the ceiling gates concurrency, not
    # the task itself.
    q.complete(engine, winners[0]["id"], winners[0]["owner"], outcome="released")
    follow = q.claim(engine, "after", pool_caps={"research": 1})
    assert follow is not None and follow["id"] != winners[0]["id"]


def test_pool_capacity_is_counted_with_the_lease(engine, session, project, stubs):
    doc = document()
    stubs.plan(session, project, doc)
    graph = ts.load_graph(document=doc)
    assert ts.pool_caps(graph, threads=4) == {"research": 1, "connectors": 4}

    held = q.claim(engine, "holder", pool_caps={"research": 1})
    assert held is not None
    assert q.claim(engine, "other", pool_caps={"research": 1}) is None
    assert q.claim(engine, "other", pool_caps=None) is None, "TASK-002 still awaits its dependency"
    q.release(engine, held["id"], "holder")
    assert q.claim(engine, "other", pool_caps={"research": 1}) is not None


# ------------------------------------------------------------------- lease and crash


def test_a_stale_lease_is_taken_over_and_settled_once(engine, session, project, stubs):
    planned = stubs.plan(session, project, document())
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=document())
    claimed = q.claim(engine, "gone", lease_seconds=600)
    assert claimed is not None
    stubs.behaviour["TASK-001"] = {}

    expire_lease(engine, claimed["id"])
    assert q.reclaim_expired(engine) == 1
    session.expire_all()
    row = rows(session, run_id)["TASK-001"]
    assert row.state == "QUEUED" and row.owner == ""
    assert events(session, row.id).count("RECLAIMED") == 1
    # The dead owner cannot settle it after the fact; only the new lease holder can.
    assert q.complete(engine, row.id, "gone", outcome="too-late",
                      fencing_token=claimed["fencing_token"]) is False

    assert drain(graph, max_items=2) == 1
    session.expire_all()
    entry = task(session, "TASK-001")
    # Two deliveries, one execution: the queue counts what it handed out and the task counts what it
    # actually ran. Neither number is allowed to stand in for the other after a takeover.
    assert rows(session, run_id)["TASK-001"].attempt == 2
    assert entry.attempts == 1 and entry.manifest_state == "completed"
    assert events(session, row.id).count("DONE") == 1, "the row is settled exactly once"


def test_a_worker_killed_mid_handler_is_recovered_by_the_next_process(engine, session, project,
                                                                      stubs):
    planned = stubs.plan(session, project, document())
    run_id = int(planned["run"]["id"])
    path = str(engine.url.database)

    proc = subprocess.Popen([sys.executable, "-c", _CRASH_SCRIPT, path],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            cwd=str(ROOT), env=_child_env())
    try:
        started = proc.stdout.readline().strip()
        assert started == "handler-started", f"child did not reach the handler: {started!r}"
        proc.kill()
        proc.wait(timeout=60)
    finally:
        if proc.poll() is None:  # pragma: no cover - only if the kill is refused
            proc.kill()
    session.expire_all()

    crashed = rows(session, run_id)["TASK-001"]
    assert crashed.state == "CLAIMED" and crashed.owner == "dead-worker"
    entry = task(session, "TASK-001")
    assert entry.manifest_state == "running" and str(entry.status.value) == "RUNNING", \
        "the engine had committed RUNNING before the handler started"

    expire_lease(engine, crashed.id)
    recovered = ts.recover(engine)
    assert recovered["reclaimed"] == 1 and recovered["runs"] == 1
    assert not recovered.get("error"), recovered
    session.expire_all()
    assert rows(session, run_id)["TASK-001"].state == "QUEUED"
    revived = task(session, "TASK-001")
    assert revived.manifest_state in ("retry_wait", "ready"), \
        "recovery stops showing a worker that no longer exists, without inventing an ending"
    assert revived.manifest_state != "running"
    assert revived.attempts == 1, "the interrupted attempt was already counted, and stays counted"
    assert revived.error_log[-1]["failure_class"] == "worker_stopped"
    assert task(session, "TASK-002").manifest_state == "blocked", "no dependant runs ahead of it"
    assert not state_notes(session, "TASK-001", "task.state.completed"), \
        "recovery does not hand out a completion the dead worker never earned"

    graph = ts.graph_for_run(session.get(models.FlowRun, run_id))
    assert flow_runner.drain_queue(max_items=6, pool_caps=ts.pool_caps(graph, threads=4)) == 2
    session.expire_all()
    assert [task(session, c).manifest_state for c in KEEP] == ["completed", "completed"]
    assert task(session, "TASK-001").attempts == 2, "the resumed run spent its second attempt"
    finished = run(session, run_id)
    assert finished.status == "COMPLETED" and finished.active_slot is None


# --------------------------------------------------------------------- cancellation


def test_cancelling_a_run_closes_queued_rows_and_frees_the_slot(session, project, stubs):
    planned = stubs.plan(session, project, document())
    run_id = int(planned["run"]["id"])
    run_row = run(session, run_id)
    session.refresh(run_row)

    result = ts.cancel_run(session, project, run_row, actor=HUMAN, note="changed my mind")
    assert result["cancelled"] is True
    assert result["queued_rows"], "the queued entry task must stop being claimable"
    session.expire_all()

    assert run(session, run_id).status == "CANCELLED"
    assert run(session, run_id).active_slot is None
    assert task(session, "TASK-001").manifest_state == "cancelled"
    assert rows(session, run_id)["TASK-001"].state == "CANCELLED"
    assert str(task(session, "TASK-001").status.value) != "COMPLETED", \
        "a stopped task is not recorded as one that finished"

    # The slot is free, so a fresh plan is allowed; the old rows stay as the record of what stopped.
    fresh = ts.plan_run(session, project, actor=HUMAN, document=document())
    assert fresh["created"] is True


def test_a_step_that_finished_before_the_stop_lands_is_recorded_as_finished(engine, session,
                                                                           project, stubs):
    """Truthfulness over tidiness: a completed task is not relabelled because someone cancelled."""
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    claimed = q.claim(engine, "runner")
    assert claimed is not None
    run_row = session.get(models.FlowRun, run_id)
    run_row.cancel_requested = True
    session.commit()

    action, outcome = ts.execute_step(session, project.id, "TASK-001",
                                      claimed["payload_json"], actor="runner")
    assert (action, outcome) == (ts.ACTION_DONE, ts.OUTCOME_DONE)
    session.expire_all()
    assert task(session, "TASK-001").manifest_state == "completed"
    assert task(session, "TASK-002").manifest_state != "completed"
    assert run(session, run_id).status == "CANCELLED"


def test_a_row_redelivered_for_a_failed_task_ends_failed_not_done(engine, session, project, stubs):
    """A failed task must not look successful in the queue because its row was offered twice."""
    doc = document()
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    graph = ts.load_graph(document=doc)
    stubs.behaviour["TASK-001"] = ValueError("unusable")
    flow_runner.drain_queue(max_items=2, pool_caps=ts.pool_caps(graph, threads=4))
    session.expire_all()
    assert task(session, "TASK-001").manifest_state == "failed"

    # Force the impossible-looking case the queue can still reach: a row offered again after the
    # task row already settled as failed (a manual requeue by an operator, for instance).
    row = rows(session, run_id)["TASK-001"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE run_queue SET state='QUEUED', attempt=1, max_attempts=3, "
                          "available_at=:n WHERE id=:i"),
                     {"n": utc_now().strftime("%Y-%m-%d %H:%M:%S.%f"), "i": row.id})
    claimed = q.claim(engine, "redelivered")
    assert claimed is not None and claimed["id"] == row.id
    action, outcome = ts.execute_step(session, project.id, "TASK-001", claimed["payload_json"],
                                      actor="redelivered")
    assert action == ts.ACTION_ERROR, "the queue row must end failed"
    assert outcome == "not_run_failed"
    q.fail(engine, row.id, "redelivered", error=outcome, retryable=False)
    session.expire_all()
    assert rows(session, run_id)["TASK-001"].state == "FAILED"
    assert task(session, "TASK-001").manifest_state == "failed"


def test_task_views_report_the_state_the_rows_hold(session, project, stubs):
    stubs.plan(session, project, document())
    graph = ts.load_graph(document=document())
    views = {v["task_id"]: v for v in ts.task_views(session, project.id, graph)}

    assert set(views) == set(KEEP)
    assert views["TASK-001"]["manifest_state"] == "ready"
    assert views["TASK-001"]["queue_state"] == "QUEUED"
    assert views["TASK-001"]["worker_pool"] == "research"
    assert views["TASK-001"]["artifact_type"] == "search_strategy"
    assert views["TASK-001"]["ready"] is True and views["TASK-001"]["blockers"] == []
    assert views["TASK-002"]["manifest_state"] == "blocked"
    assert any("TASK-001" in b for b in views["TASK-002"]["blockers"])

    blocked = {v["task_id"]: v for v in ts.blocked_views(session, project.id, graph)}
    assert set(blocked) == {"TASK-002"}
    assert blocked["TASK-002"]["needs"]
