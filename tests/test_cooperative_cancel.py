"""Cancellation reaches a handler that is already running (WP3.6).

The queue can cancel a row that has not started. A run that is mid-network-loop is stopped
cooperatively: the flow worker installs a predicate, gateways ask it before each call, and
the engine records the interrupted step as BLOCKED rather than spending its retry budget on
a run a human already stopped.
"""
from __future__ import annotations

import pytest

from legalresearch import cancellation
from legalresearch.cancellation import RequestCancelled
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import StageId, TaskStatus
from legalresearch.orchestration import flow_runner
from legalresearch.orchestration.engine import Orchestrator, Step, register_handler
from legalresearch.providers import http as http_mod
from legalresearch.providers.http import HttpGateway
from legalresearch.services import projects


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'cancel.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def test_without_a_check_nothing_is_cancelled():
    cancellation.checkpoint()  # a no-op outside a flow chunk


def test_an_installed_check_stops_the_next_request_before_the_socket(monkeypatch):
    monkeypatch.setattr(http_mod, "validate_outbound_url", lambda url: None)
    monkeypatch.setattr(http_mod.requests, "get",
                        lambda *a, **k: pytest.fail("a request was sent after cancellation"))
    gateway = HttpGateway(settings=Settings(offline_mode=False))
    token = cancellation.install(lambda: "the run was cancelled by the researcher")
    try:
        with pytest.raises(RequestCancelled):
            gateway._send("https://example.com/listing", headers={}, timeout=30)
    finally:
        cancellation.remove(token)
    cancellation.checkpoint()  # removal restores the no-op


def test_the_watch_reads_the_stored_flag(session):
    project = projects.create_project(session, title="Cancel watch")
    run = models.FlowRun(project_id=project.id, code="FLOWCANCEL", cancel_requested=True,
                         detail={})
    session.add(run)
    session.commit()
    watch = flow_runner._cancellation_watch(run.id)
    assert "cancelled" in (watch() or "")


@register_handler("__cancel_probe__")
def _cancel_probe(ctx) -> dict:
    raise RequestCancelled("the run was cancelled by the researcher")


def test_a_cancelled_step_is_blocked_not_failed_and_burns_no_retries(session):
    project = projects.create_project(session, title="Cancel probe")
    step = Step(code="__cancel_probe__", name="probe", stage=StageId.TOPIC_DISCOVERY,
                handler="__cancel_probe__", max_attempts=3)
    orchestrator = Orchestrator(session, project.id, [step],
                                settings=Settings(offline_mode=True), max_steps=1)
    orchestrator.plan()
    task = orchestrator.task(step.code)
    assert orchestrator.execute(task) == TaskStatus.BLOCKED
    assert task.status == TaskStatus.BLOCKED
    assert task.attempts == 1
    assert "cancelled" in (task.last_error or "")
    assert not (task.checkpoint or {}).get("retry_at")
    cancellation_state = (task.checkpoint or {}).get("cancellation") or {}
    assert cancellation_state.get("state") == "cancelled"
    assert "cancelled" in str(cancellation_state.get("reason") or "")
