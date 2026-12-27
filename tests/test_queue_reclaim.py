"""A worker that is killed mid-claim loses its lease, not its work.

The parent enqueues one row, starts a *real* child interpreter that claims it, then kills the
child. The row stays ``CLAIMED`` under a dead owner token. Rather than sleeping the queue's
30-second minimum lease, the test moves the deadline into the past; the same ``drain_queue``
the product uses then reclaims and executes the row exactly once.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.timeutils import utc_now
from legalresearch.orchestration import flow_runner
from legalresearch.services import queue as queue_service

#: Runs in a separate interpreter. ``run_id=0`` makes the handler resolve to ``run_gone``
#: without any network call, so what is measured is the queue's lease behaviour, not a step.
CHILD = """
import sys, time
from sqlalchemy import create_engine
from legalresearch.services import queue

engine = create_engine("sqlite:///" + sys.argv[1])
row = queue.claim(engine, "killed-child", lease_seconds=60)
print("claimed:%d" % int(row["id"]) if row else "none", flush=True)
time.sleep(120)
"""

ROOT = Path(__file__).resolve().parents[1]


def _child_env() -> dict:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return env


@pytest.fixture
def db(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    path = tmp_path / "reclaim.db"
    engine = set_engine_for_url(f"sqlite:///{path.as_posix()}")
    init_schema(engine, with_fts=False)
    with session_scope() as session:
        project = models.ResearchProject(code="RECLAIM", title="Killed worker")
        session.add(project)
        session.flush()
        queue_id = queue_service.enqueue(
            session, project_id=project.id, step_code="flow_probe",
            idempotency_key="reclaim:1",
            payload={"kind": "flow", "run_id": 0, "chunk": 0})
    try:
        yield path, queue_id
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def test_a_killed_worker_loses_its_lease_and_the_row_runs_once(db):
    path, queue_id = db
    # `pyproject.toml` hands the *pytest* process its import path through `pythonpath = ["src"]`, and a
    # subprocess inherits neither that ini option nor a parent's `sys.path` edits. Same helper shape as
    # `tests/test_run_queue.py::_child_env`, so this test measures the queue's lease rather than whether
    # the project happens to be installed into the interpreter running the suite.
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(path)],
        cwd=str(path.parent), env=_child_env(), stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)
    try:
        line = child.stdout.readline().strip()
        assert line == f"claimed:{queue_id}", (line, child.stderr.read())
        with session_scope() as session:
            assert session.get(models.RunQueue, queue_id).state == "CLAIMED"
    finally:
        child.kill()
        child.wait(timeout=30)

    past = (utc_now() - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with db_base.get_engine().begin() as conn:
        conn.execute(text("UPDATE run_queue SET lease_until=:p WHERE id=:i"),
                     {"p": past, "i": queue_id})

    assert flow_runner.drain_queue() == 1
    assert flow_runner.drain_queue() == 0
    with session_scope() as session:
        row = session.get(models.RunQueue, queue_id)
        assert row.state == "DONE" and row.outcome == "run_gone"
        assert int(row.attempt) == 2, "the child claimed once; the reclaimer claimed once"
        kinds = [e.kind for e in session.query(models.RunEvent)
                 .filter_by(run_queue_id=queue_id).all()]
        assert kinds.count("CLAIMED") == 2
        assert kinds.count("DONE") == 1
