"""The queue is the only execution path: routes enqueue, one worker executes.

These tests drive the real HTTP surface against a throwaway SQLite file. Nothing is mocked:
``flow_runner.drain_queue`` claims rows exactly as the in-process worker does, so the
enqueue/claim/handoff contract is exercised end to end.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import text

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import StageId, TaskKind, TaskStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.orchestration import flow_runner
from legalresearch.orchestration.engine import (
    Orchestrator, Step, StepHalt, register_handler,
)
from legalresearch.services import queue as queue_service

ROOT = Path(__file__).resolve().parents[1]
CONTENTION_WORKER = """
import os, sys, time
from legalresearch.db.base import set_engine_for_url
from legalresearch.orchestration import flow_runner

set_engine_for_url("sqlite:///" + sys.argv[1])
go = sys.argv[3]
deadline = time.time() + 30
while not os.path.exists(go):
    if time.time() > deadline:
        raise SystemExit("start barrier timed out")
    time.sleep(0.01)
print("processed:%d" % flow_runner.drain_queue(max_items=int(sys.argv[2])), flush=True)
"""

EXT_INVOCATIONS: list[str] = []
EXT_RECEIPTS: dict[str, str] = {}


@register_handler("tst006_external_effect")
def _h_external_effect(ctx):
    key = ctx.effect_key("submission_package")
    EXT_INVOCATIONS.append(key)
    EXT_RECEIPTS.setdefault(key, f"receipt-{len(EXT_RECEIPTS) + 1}")
    if EXT_INVOCATIONS.count(key) == 1:
        raise StepHalt("process died after the provider accepted the keyed effect",
                       TaskStatus.PENDING)
    return {"headline": "reconciled with the recorded keyed effect", "effect_key": key,
            "receipt": EXT_RECEIPTS[key]}


@pytest.fixture
def env(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'queue-exec.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "queue-exec.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        enable_scheduler=False,
        run_worker_in_process=False,
        llm_backend="none",
    )
    settings.ensure_dirs()
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    try:
        with TestClient(app) as client:
            yield client
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def project(env):
    r = env.post(f"{API_PREFIX}/projects", json={
        "title": "Queued execution fixture",
        "research_problem": "Who answers for an autonomous agent's decision?",
        "jurisdiction": "India",
        "keywords": ["agentic AI", "queue"],
        "code": "QUEUE-EXEC",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def _submit(client, code, *, only="", max_steps=3):
    return client.post(f"{API_PREFIX}/projects/{code}/pipeline/run",
                       json={"max_steps": max_steps, "only": only, "actor": "Meera Krishnan"})


def test_run_route_enqueues_and_the_worker_executes(env, project):
    r = _submit(env, project)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "queued" and int(body["queue_id"]) > 0
    assert int(body["run_id"]) > 0

    with session_scope() as db:
        assert db.query(models.ResearchTask).count() == 0, (
            "the route must not plan or execute steps before the worker claims the row")
        row = db.get(models.RunQueue, int(body["queue_id"]))
        assert row is not None and row.state == "QUEUED"

    assert flow_runner.drain_queue() >= 1
    with session_scope() as db:
        row = db.get(models.RunQueue, int(body["queue_id"]))
        assert row.state == "DONE", row.state
        assert db.query(models.ResearchTask).count() > 0
        done = db.query(models.RunEvent).filter_by(
            run_queue_id=int(body["queue_id"]), kind="DONE").count()
        assert done == 1


def test_double_submit_returns_the_same_queued_row(env, project):
    first = _submit(env, project).json()
    second = _submit(env, project).json()
    assert first["queue_id"] == second["queue_id"]
    with session_scope() as db:
        assert db.query(models.RunQueue).filter_by(project_id=1).count() == 1
    assert flow_runner.drain_queue() == 1


def test_resume_route_queues_and_the_same_worker_executes(env, project):
    assert flow_runner.drain_queue(max_items=1) == 0  # nothing queued yet
    assert _submit(env, project, max_steps=1).json()["status"] == "queued"
    assert flow_runner.drain_queue() == 1
    resumed = env.post(f"{API_PREFIX}/projects/{project}/pipeline/resume",
                       json={"max_steps": 1, "actor": "Meera Krishnan"})
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["status"] == "queued" and int(body["queue_id"]) > 0
    with session_scope() as db:
        row = db.get(models.RunQueue, int(body["queue_id"]))
        assert row is not None and row.state == "QUEUED"
        assert (row.payload_json or {}).get("kind") == "resume"
    assert flow_runner.drain_queue() == 1
    with session_scope() as db:
        assert db.get(models.RunQueue, int(body["queue_id"])).state == "DONE"


def test_restart_reclaims_an_expired_lease_and_runs_once(env, project):
    body = _submit(env, project).json()
    engine = db_base.get_engine()
    claimed = queue_service.claim(engine, "killed-worker", lease_seconds=1)
    assert claimed is not None and claimed["id"] == int(body["queue_id"])
    past = (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with engine.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": past, "i": int(body["queue_id"])})

    assert flow_runner.drain_queue() == 1
    assert flow_runner.drain_queue() == 0
    with session_scope() as db:
        assert db.get(models.RunQueue, int(body["queue_id"])).state == "DONE"
        assert db.query(models.RunEvent).filter_by(
            run_queue_id=int(body["queue_id"]), kind="DONE").count() == 1


def test_two_workers_never_execute_the_same_row(env, project):
    body = _submit(env, project).json()
    results: list[int] = []
    lock = threading.Lock()

    def drain() -> None:
        executed = flow_runner.drain_queue(max_items=1)
        with lock:
            results.append(executed)

    threads = [threading.Thread(target=drain) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sum(results) == 1, f"exactly one worker must execute the row, got {results}"
    with session_scope() as db:
        assert db.query(models.RunEvent).filter_by(
            run_queue_id=int(body["queue_id"]), kind="DONE").count() == 1


def test_cancelling_a_flow_cancels_its_queued_chunk(env, project):
    started = env.post(f"{API_PREFIX}/projects/{project}/flow/start",
                       json={"actor": "Meera Krishnan"},
                       headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"})
    assert started.status_code == 200, started.text
    run_id = started.json()["run"]["id"]
    with session_scope() as db:
        chunk = db.query(models.RunQueue).filter_by(flow_run_id=run_id).one()
        assert chunk.state == "QUEUED"

    cancelled = env.post(f"{API_PREFIX}/projects/{project}/flow/cancel",
                         json={"actor": "Meera Krishnan", "note": "stop"},
                         headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["run"]["status"] == flow_runner.CANCELLED
    with session_scope() as db:
        assert db.get(models.RunQueue, chunk.id).state == "CANCELLED"
    assert flow_runner.drain_queue() == 0


def test_worker_classifies_non_retryable_and_retryable_failures(env, project, monkeypatch):
    def failing_chunk(session, payload, *, lease_alive=None):
        if int(payload.get("chunk") or 0) == 0:
            raise ValueError("the chunk payload is malformed")
        raise TimeoutError("the provider did not answer in time")

    monkeypatch.setattr(flow_runner, "_execute_flow_chunk", failing_chunk)
    with session_scope() as db:
        first_id = queue_service.enqueue(
            db, project_id=1, step_code="classify", idempotency_key="classify:1",
            payload={"kind": "flow", "run_id": 0, "chunk": 0})
        second_id = queue_service.enqueue(
            db, project_id=1, step_code="classify", idempotency_key="classify:2",
            payload={"kind": "flow", "run_id": 0, "chunk": 1})
    assert flow_runner.drain_queue() == 2

    with session_scope() as db:
        first = db.get(models.RunQueue, first_id)
        second = db.get(models.RunQueue, second_id)
        assert first.state == "FAILED" and first.attempt == 1, (
            "a malformed payload must fail on its first delivery, not consume three attempts")
        assert second.state == "QUEUED" and second.attempt == 1
        failed = db.query(models.RunEvent).filter_by(
            run_queue_id=first_id, kind="FAILED").one()
        assert failed.detail_json["failure_class"] == "invalid_input"
        assert failed.detail_json["retryable"] is False
        assert failed.detail_json["exhausted"] is True
        requeued = db.query(models.RunEvent).filter_by(
            run_queue_id=second_id, kind="REQUEUED").one()
        assert requeued.detail_json["failure_class"] == "transient"
        assert requeued.detail_json["retryable"] is True
        assert requeued.detail_json["exhausted"] is False


def test_a_flow_chunk_that_committed_before_a_crash_is_stale_on_retry(env, project):
    started = env.post(f"{API_PREFIX}/projects/{project}/flow/start",
                       json={"actor": "Meera Krishnan"},
                       headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"})
    assert started.status_code == 200, started.text
    run_id = started.json()["run"]["id"]
    engine = db_base.get_engine()
    with session_scope() as db:
        chunk = db.query(models.RunQueue).filter_by(flow_run_id=run_id).one()
        chunk_id = int(chunk.id)
        payload = dict(chunk.payload_json)

    claimed = queue_service.claim(engine, "crashed-worker", lease_seconds=30)
    assert claimed is not None and claimed["id"] == chunk_id
    # The chunk commits its progress and (when applicable) its successor, then the process dies
    # before the queue acknowledgement. The row stays CLAIMED until its lease expires.
    with session_scope() as db:
        action, _outcome = flow_runner._execute_flow_chunk(db, payload)
        assert action == "done"
    with session_scope() as db:
        run = db.get(models.FlowRun, run_id)
        chunks_after_effect = int(run.chunks)
        status_after_effect = str(run.status)
        assert chunks_after_effect == 1
        assert db.get(models.RunQueue, chunk_id).state == "CLAIMED"

    past = (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with engine.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": past, "i": chunk_id})

    assert flow_runner.drain_queue(max_items=1) == 1
    with session_scope() as db:
        row = db.get(models.RunQueue, chunk_id)
        assert row.state == "DONE" and row.outcome == "stale_chunk"
        run = db.get(models.FlowRun, run_id)
        assert int(run.chunks) == chunks_after_effect, "the retried chunk must not advance twice"
        assert str(run.status) == status_after_effect
        events = db.query(models.RunEvent).filter_by(run_queue_id=chunk_id).all()
        assert [e.kind for e in events].count("CLAIMED") == 2
        assert [e.kind for e in events].count("DONE") == 1


def test_a_completed_pipeline_task_is_not_repeated_when_the_ack_crashed(env, project):
    body = _submit(env, project, only="S01-scope", max_steps=3).json()
    queue_id = int(body["queue_id"])
    engine = db_base.get_engine()
    claimed = queue_service.claim(engine, "dead-pipeline-worker", lease_seconds=30)
    assert claimed is not None and claimed["id"] == queue_id
    with session_scope() as db:
        action, outcome = flow_runner._execute_pipeline_item(
            db, int(claimed["project_id"]), str(claimed["step_code"]),
            dict(claimed["payload_json"]))
        assert action == "done" and outcome == "ok"
    with session_scope() as db:
        task = db.query(models.ResearchTask).filter_by(
            project_id=1, code="S01-scope").one()
        task_id = int(task.id)
        assert task.status == "COMPLETED" and task.attempts == 1
        assert db.get(models.RunQueue, queue_id).state == "CLAIMED"

    past = (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with engine.begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": past, "i": queue_id})

    assert flow_runner.drain_queue(max_items=1) == 1
    with session_scope() as db:
        assert db.get(models.RunQueue, queue_id).state == "DONE"
        tasks = db.query(models.ResearchTask).filter_by(project_id=1, code="S01-scope").all()
        assert len(tasks) == 1 and int(tasks[0].id) == task_id
        assert tasks[0].status == "COMPLETED" and tasks[0].attempts == 1, (
            "the retried request must reconcile with the committed step, not run it again")


def test_worker_finishes_its_current_item_then_stops_claiming(env, project, monkeypatch):
    with session_scope() as db:
        for key in ("graceful:1", "graceful:2"):
            queue_service.enqueue(
                db, project_id=1, step_code="graceful", idempotency_key=key,
                payload={"kind": "flow", "run_id": 0, "chunk": 0})

    entered = threading.Event()
    release = threading.Event()
    calls: list[dict] = []

    def blocking_chunk(session, payload, *, lease_alive=None):
        calls.append(dict(payload))
        entered.set()
        assert release.wait(10)
        return "done", "ok"

    monkeypatch.setattr(flow_runner, "_execute_flow_chunk", blocking_chunk)
    stop = threading.Event()
    worker = threading.Thread(
        target=flow_runner.run_worker_loop,
        kwargs={"stop_event": stop, "poll_seconds": 0.01})
    worker.start()
    assert entered.wait(10)
    stop.set()
    release.set()
    worker.join(timeout=10)
    assert not worker.is_alive()

    with session_scope() as db:
        rows = db.query(models.RunQueue).order_by(models.RunQueue.id).all()
        assert [row.state for row in rows] == ["DONE", "QUEUED"]
    assert len(calls) == 1

    already_stopped = threading.Event()
    already_stopped.set()
    assert flow_runner.run_worker_loop(stop_event=already_stopped, once=True) == 0
    with session_scope() as db:
        assert db.query(models.RunQueue).filter_by(state="QUEUED").count() == 1


def _child_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return env


def test_multiple_worker_processes_execute_each_row_once_under_lock_contention(env, project):
    rows, workers = 24, 4
    with session_scope() as db:
        ids = [queue_service.enqueue(
            db, project_id=1, step_code="flow_probe",
            idempotency_key=f"contention:{i}",
            payload={"kind": "flow", "run_id": 0, "chunk": 0}) for i in range(rows)]
    path = db_base.get_engine().url.database
    go = Path(str(path)).with_suffix(".go")
    procs = [subprocess.Popen(
        [sys.executable, "-c", CONTENTION_WORKER, str(path), str(rows), str(go)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT,
        env=_child_env()) for _ in range(workers)]
    started = time.monotonic()
    try:
        go.write_text("go", encoding="utf-8")
        outputs = []
        for proc in procs:
            out, err = proc.communicate(timeout=120)
            outputs.append((proc.returncode, out.strip(), err.strip()))
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
        go.unlink(missing_ok=True)
    elapsed = time.monotonic() - started
    assert all(rc == 0 for rc, _, _ in outputs), outputs
    processed = [int(out.split("processed:")[-1]) for _, out, _ in outputs]
    assert sum(processed) == rows, (processed, outputs)

    with session_scope() as db:
        queue_rows = db.query(models.RunQueue).filter(
            models.RunQueue.id.in_(ids)).order_by(models.RunQueue.id).all()
        assert len(queue_rows) == rows
        assert {row.state for row in queue_rows} == {"DONE"}
        assert {row.outcome for row in queue_rows} == {"run_gone"}
        assert {int(row.attempt) for row in queue_rows} == {1}
        assert {int(row.fencing_token) for row in queue_rows} == {1}
        owners = set()
        for row in queue_rows:
            events = db.query(models.RunEvent).filter_by(run_queue_id=row.id).all()
            kinds = [event.kind for event in events]
            assert kinds.count("CLAIMED") == 1 and kinds.count("DONE") == 1, (row.id, kinds)
            assert "REQUEUED" not in kinds and "RECLAIMED" not in kinds
            claimed = [event for event in events if event.kind == "CLAIMED"]
            detail = claimed[0].detail_json or {}
            assert int(detail.get("attempt") or 0) == 1
            owners.add(detail.get("owner"))
        assert owners and None not in owners
        assert all(":" in owner for owner in owners)
        # One owner token per worker process; no row is shared between owners.
        assert 1 <= len(owners) <= workers
    print(f"CONTENTION_MEASUREMENT rows={rows} workers={workers} "
          f"elapsed_s={elapsed:.2f} processed={processed} owners={len(owners)}")
    assert elapsed < 120, f"supported envelope exceeded: {elapsed:.2f}s"


def test_completed_task_output_and_audit_events_survive_restart_without_duplication(env, project):
    body = _submit(env, project, only="S01-scope", max_steps=3).json()
    queue_id = int(body["queue_id"])
    assert flow_runner.drain_queue(max_items=1) == 1
    with session_scope() as db:
        task = db.query(models.ResearchTask).filter_by(
            project_id=1, code="S01-scope").one()
        task_id = int(task.id)
        assert task.status == TaskStatus.COMPLETED
        attempts = int(task.attempts)
        output_before = dict(task.output_payload or {})
        done_before = db.query(models.RunEvent).filter_by(
            run_queue_id=queue_id, kind="DONE").count()
        step_done_before = db.query(models.AuditLog).filter_by(
            project_id=1, action="pipeline.step_done", entity_id=str(task_id)).count()
        assert done_before == 1 and step_done_before == 1
        audit_before = db.query(models.AuditLog).filter_by(project_id=1).count()

    path = db_base.get_engine().url.database
    db_base.dispose_engine()
    set_engine_for_url(f"sqlite:///{path}")  # new engine/factory: what a process restart sees
    with session_scope() as db:
        restarted = db.get(models.ResearchTask, task_id)
        assert restarted.status == TaskStatus.COMPLETED
        assert int(restarted.attempts) == attempts
        assert dict(restarted.output_payload or {}) == output_before
        assert db.query(models.RunEvent).filter_by(
            run_queue_id=queue_id, kind="DONE").count() == 1
        assert db.query(models.AuditLog).filter_by(project_id=1).count() == audit_before
    assert flow_runner.drain_queue() == 0

    resumed = env.post(f"{API_PREFIX}/projects/{project}/pipeline/resume",
                       json={"max_steps": 1, "actor": "Meera Krishnan"})
    assert resumed.status_code == 200, resumed.text
    resume_queue_id = int(resumed.json()["queue_id"])
    assert flow_runner.drain_queue(max_items=1) == 1
    with session_scope() as db:
        after = db.get(models.ResearchTask, task_id)
        assert int(after.attempts) == attempts, "the completed step must not execute again"
        assert dict(after.output_payload or {}) == output_before
        assert db.query(models.RunEvent).filter_by(
            run_queue_id=queue_id, kind="DONE").count() == 1
        assert db.query(models.AuditLog).filter_by(
            project_id=1, action="pipeline.step_done", entity_id=str(task_id)).count() == 1
        assert db.get(models.RunQueue, resume_queue_id).state == "DONE"


def test_retry_after_crash_following_an_external_effect_reuses_the_key_once(env, project):
    EXT_INVOCATIONS.clear()
    EXT_RECEIPTS.clear()
    step = Step(code="S-EXT", name="External effect", stage=StageId.TOPIC_DISCOVERY,
                kind=TaskKind.DETERMINISTIC, handler="tst006_external_effect")
    with session_scope() as db:
        pid = int(db.query(models.ResearchProject).filter_by(code=project).one().id)
        orch = Orchestrator(db, pid, [step], run_name="external-effect-restart")
        orch.plan()
        assert orch.execute(orch.task("S-EXT")) == TaskStatus.PENDING
        task_id = int(orch.task("S-EXT").id)
    assert len(EXT_INVOCATIONS) == 1 and len(EXT_RECEIPTS) == 1
    first_key = EXT_INVOCATIONS[0]

    with session_scope() as db:
        orch2 = Orchestrator(db, pid, [step], run_name="external-effect-restart")
        orch2.plan()
        assert orch2.execute(orch2.task("S-EXT")) == TaskStatus.COMPLETED
        task = orch2.task("S-EXT")
        assert int(task.id) == task_id and int(task.attempts) == 2
        assert task.output_payload["effect_key"] == first_key
        assert task.output_payload["receipt"] == "receipt-1"
        step_done = db.query(models.AuditLog).filter_by(
            project_id=pid, action="pipeline.step_done", entity_id=str(task_id)).count()
        assert step_done == 1, "only the settled attempt records completion"
    assert len(EXT_INVOCATIONS) == 2
    assert EXT_INVOCATIONS[0] == EXT_INVOCATIONS[1]
    assert len(EXT_RECEIPTS) == 1, "the keyed external effect must not be duplicated on retry"
