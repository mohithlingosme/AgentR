"""The queue is the only execution path: routes enqueue, one worker executes.

These tests drive the real HTTP surface against a throwaway SQLite file. Nothing is mocked:
``flow_runner.drain_queue`` claims rows exactly as the in-process worker does, so the
enqueue/claim/handoff contract is exercised end to end.
"""
from __future__ import annotations

import threading
from datetime import timedelta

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
from legalresearch.domain.timeutils import utc_now
from legalresearch.orchestration import flow_runner
from legalresearch.services import queue as queue_service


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
