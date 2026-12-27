"""Concurrent orchestration must not reset a live step or execute it twice.

The API can run a directed-flow chunk while the in-process queue worker wakes an approved
gate. Both use the same shared ``research_tasks`` rows; planning in one thread used to treat
a RUNNING row owned by the other thread as crash-orphaned and reset it to PENDING, so the
step ran a second time simultaneously.
"""
from __future__ import annotations

import threading
import time

from sqlalchemy import select

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_for_url, session_scope, set_engine_for_url
from legalresearch.domain.enums import StageId, TaskKind, TaskStatus
from legalresearch.orchestration.engine import Orchestrator, Step, register_handler
from legalresearch.services import projects

CALLS: list[float] = []
STARTED = threading.Event()
RELEASE = threading.Event()


@register_handler("wf_slow_concurrency")
def _h_slow(ctx):
    CALLS.append(time.time())
    STARTED.set()
    assert RELEASE.wait(10), "test never released the slow handler"
    return {"headline": "slow step finished"}


def test_plan_cannot_reset_a_step_running_in_another_thread(tmp_path):
    CALLS.clear()
    STARTED.clear()
    RELEASE.clear()
    url = f"sqlite:///{(tmp_path / 'concurrency.db').as_posix()}"
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(url)
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            project = projects.create_project(db, title="Concurrency", budget_inr=50.0)
            project_id = project.id
        step = Step(code="S-slow", name="Slow step", stage=StageId.TOPIC_DISCOVERY,
                    kind=TaskKind.DETERMINISTIC, handler="wf_slow_concurrency")
        results: dict = {}

        def first_executor():
            session = session_for_url(url)
            try:
                orch = Orchestrator(session, project_id, [step], run_name="race")
                orch.plan()
                results["first"] = orch.execute(orch.task("S-slow"))
            finally:
                session.close()

        def second_planner():
            session = session_for_url(url)
            try:
                orch = Orchestrator(session, project_id, [step], run_name="race")
                orch.plan()
                results["plan_before_release"] = not RELEASE.is_set()
                results["seen"] = orch.task("S-slow").status
                orch.run(only="S-slow")
            finally:
                session.close()

        t1 = threading.Thread(target=first_executor)
        t1.start()
        assert STARTED.wait(5), "first executor never entered its handler"
        t2 = threading.Thread(target=second_planner)
        t2.start()
        # Give the second thread every chance to race the live RUNNING row.
        time.sleep(0.25)
        RELEASE.set()
        t1.join(10)
        t2.join(10)

        assert not t1.is_alive() and not t2.is_alive()
        assert results.get("first") == TaskStatus.COMPLETED
        assert results.get("plan_before_release") is False, "planning ran during a live step"
        assert results.get("seen") == TaskStatus.COMPLETED
        assert len(CALLS) == 1, "the slow step executed more than once"

        verify = session_for_url(url)
        try:
            task = verify.scalars(select(models.ResearchTask).where(
                models.ResearchTask.project_id == project_id,
                models.ResearchTask.code == "S-slow")).one()
            assert task.status == TaskStatus.COMPLETED
            assert task.attempts == 1
        finally:
            verify.close()
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved
