"""A step deadline reaches every outbound call, not just the check after the handler (WP4.1).

The engine cannot interrupt a Python thread, so the budget is pushed down into the network
and model gateways: a call never waits longer than the step has left, and once the budget is
spent the next call refuses to start. A handler that hangs therefore unwinds with a recorded
timeout and is retried under its attempt budget instead of parking the worker forever.
"""
from __future__ import annotations

import time

import pytest
import requests

from legalresearch import deadline
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import StageId, TaskStatus
from legalresearch.llm.gateway import LLMGateway, ModelUnavailable
from legalresearch.orchestration import engine as engine_mod
from legalresearch.orchestration.engine import Orchestrator, Step, register_handler
from legalresearch.providers import http as http_mod
from legalresearch.providers.http import HttpGateway
from legalresearch.services import projects


@pytest.fixture
def session(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'deadline.db').as_posix()}")
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def test_outside_a_step_the_configured_timeout_is_untouched():
    assert deadline.remaining(30) == 30


def test_an_expired_budget_refuses_the_call_before_the_socket(monkeypatch):
    monkeypatch.setattr(http_mod, "validate_outbound_url", lambda url: None)
    monkeypatch.setattr(http_mod.requests, "get",
                        lambda *a, **k: pytest.fail("a call was made with no budget left"))
    gateway = HttpGateway(settings=Settings(offline_mode=False))
    token = deadline.begin(0)
    try:
        with pytest.raises(TimeoutError):
            gateway._send("https://example.com/listing", headers={}, timeout=30)
    finally:
        deadline.clear(token)


def test_a_request_gets_only_the_time_the_step_has_left(monkeypatch):
    seen: dict = {}

    class _Response:
        status_code = 200
        headers: dict = {}

    def fake_get(url, headers=None, timeout=None, allow_redirects=None, stream=None):
        seen["timeout"] = timeout
        return _Response()

    monkeypatch.setattr(http_mod, "validate_outbound_url", lambda url: None)
    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    gateway = HttpGateway(settings=Settings(offline_mode=False))
    token = deadline.begin(1.5)
    try:
        gateway._send("https://example.com/listing", headers={}, timeout=600)
    finally:
        deadline.clear(token)
    assert 0 < float(seen["timeout"]) <= 1.5


def test_a_model_call_is_clamped_and_reported_as_a_timeout(monkeypatch):
    seen: dict = {}

    def fake_post(url, json=None, timeout=None, **kwargs):
        seen["timeout"] = timeout
        raise requests.Timeout("slow model")

    monkeypatch.setattr(requests, "post", fake_post)
    gateway = LLMGateway(settings=Settings(ollama_timeout_seconds=600))
    token = deadline.begin(0.75)
    try:
        with pytest.raises(ModelUnavailable) as caught:
            gateway._call_ollama("write a paragraph", "", None, None)
    finally:
        deadline.clear(token)
    assert caught.value.status == "TIMEOUT"
    assert 0 < float(seen["timeout"]) <= 0.75


def test_an_expired_budget_stops_a_model_call_before_it_is_sent(monkeypatch):
    monkeypatch.setattr(requests, "post",
                        lambda *a, **k: pytest.fail("a model call was made with no budget left"))
    gateway = LLMGateway(settings=Settings(ollama_timeout_seconds=600))
    token = deadline.begin(0)
    try:
        with pytest.raises(TimeoutError):
            gateway._call_ollama("write a paragraph", "", None, None)
    finally:
        deadline.clear(token)


@register_handler("__deadline_probe__")
def _slow_probe(ctx) -> dict:
    time.sleep(0.12)
    return {"ok": True}


def test_an_overrunning_handler_is_failed_and_the_budget_is_released(session):
    project = projects.create_project(session, title="Deadline probe")
    step = Step(code="__deadline_probe__", name="probe", stage=StageId.TOPIC_DISCOVERY,
                handler="__deadline_probe__", max_attempts=1, timeout_seconds=0.05)
    orchestrator = Orchestrator(session, project.id, [step],
                                settings=Settings(offline_mode=True), max_steps=1)
    orchestrator.plan()
    task = orchestrator.task(step.code)
    assert orchestrator.execute(task) == TaskStatus.FAILED
    assert "deadline" in (task.last_error or "")
    # The budget belongs to that attempt only; a later, unrelated call keeps its own timeout.
    assert deadline.remaining(30) == 30
    assert engine_mod.handler_for(step.code) is _slow_probe
