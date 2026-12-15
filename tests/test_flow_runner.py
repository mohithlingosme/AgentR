"""The persistent backend runner behind START AUTONOMOUS RESEARCH.

These tests exercise the properties the one-click contract depends on: one run per project, a
run that parks on a human gate instead of asking for repeated Continue clicks, cancellation that
does not delete anything, restart recovery, and automatic resumption when the human decision the
run is waiting for is recorded.

Everything runs offline with paid APIs disabled, so the test never contacts a provider or spends.
"""
from __future__ import annotations

import time

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.orchestration import flow_runner

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
HUMAN_ACTOR = "Meera Krishnan"


@pytest.fixture
def env(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'runner.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "runner.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
        enable_scheduler=False,
        run_worker_in_process=True,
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
            yield client, settings
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def client(env):
    return env[0]


@pytest.fixture
def project(client):
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Autonomous run fixture",
        "research_problem": "Who is accountable when an agent acts?",
        "jurisdiction": "India",
        "keywords": ["agentic AI", "accountability"],
        "code": "RUNNER-TEST",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def post(client, path, json=None, headers=None):
    return client.post(f"{API_PREFIX}{path}", json=json or {}, headers=headers)


def flow(client, ident) -> dict:
    r = client.get(f"{API_PREFIX}/projects/{ident}/flow")
    assert r.status_code == 200, r.text
    return r.json()


def wait_for(client, ident, predicate, timeout=45.0) -> dict:
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = flow(client, ident)
        if predicate(last):
            return last
        time.sleep(0.15)
    raise AssertionError(f"flow did not reach the expected state; last run={last.get('run')}")


def run_rows() -> list[models.FlowRun]:
    with session_scope() as db:
        return db.query(models.FlowRun).order_by(models.FlowRun.id).all()


def test_start_creates_one_persistent_run_and_parks_on_topic(client, project):
    r = post(client, f"/projects/{project}/flow/start",
             {"actor": "Meera Krishnan", "max_steps": 4}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] is True
    assert body["run"]["code"].startswith("FLOW-")

    state = wait_for(client, project, lambda f: (
        f["run"] and f["run"]["status"] == flow_runner.WAITING_HUMAN
        and f["next_action"]["type"] == "choose_topic"))
    assert state["run_active"] is True
    assert state["run"]["chunks"] >= 1
    assert state["next_action"]["candidates"], "topics should be on file"

    # A second click is not a second run.
    second = post(client, f"/projects/{project}/flow/start",
                  {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert second.status_code == 200, second.text
    assert second.json()["created"] is False
    assert second.json()["run"]["id"] == body["run"]["id"]
    assert len(run_rows()) == 1

    # The runner generated topics only: nothing is approved under a machine name.
    with session_scope() as db:
        approved = db.query(models.ApprovalRecord).filter(
            models.ApprovalRecord.state == "APPROVED").count()
    assert approved == 0


def test_human_topic_decision_auto_resumes_the_waiter(client, project):
    post(client, f"/projects/{project}/flow/start", {"actor": HUMAN_ACTOR}, headers=HUMAN)
    state = wait_for(client, project, lambda f: (
        f["run"] and f["run"]["status"] == flow_runner.WAITING_HUMAN
        and f["next_action"]["type"] == "choose_topic"))
    code = state["next_action"]["candidates"][0]["code"]
    before = state["run"]["chunks"]

    decided = post(client, f"/projects/{project}/topics/{code}/decision",
                   {"approve": True, "actor": HUMAN_ACTOR, "note": "accepted"},
                   headers=HUMAN)
    assert decided.status_code == 200, decided.text
    assert decided.json()["run"]["resumed"] is True

    after = wait_for(client, project, lambda f: (
        f["run"] and f["run"]["status"] == flow_runner.WAITING_HUMAN
        and f["next_action"]["type"] == "approve_protocol"))
    assert after["run"]["chunks"] > before
    assert after["chosen"]["topic"]["code"] == code


def test_cancel_stops_the_waiter_and_start_can_begin_a_new_run(client, project):
    started = post(client, f"/projects/{project}/flow/start",
                   {"actor": HUMAN_ACTOR}, headers=HUMAN).json()["run"]
    wait_for(client, project, lambda f: f["run"] and f["run"]["status"] == flow_runner.WAITING_HUMAN)

    cancelled = post(client, f"/projects/{project}/flow/cancel",
                     {"actor": HUMAN_ACTOR, "note": "stop for now"}, headers=HUMAN)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["run"]["status"] == flow_runner.CANCELLED
    assert cancelled.json()["run"]["active"] is False

    # Runtime state and every generated row survive cancellation.
    with session_scope() as db:
        run = db.get(models.FlowRun, started["id"])
        assert run is not None and run.status == flow_runner.CANCELLED
        assert db.query(models.TopicCandidate).count() >= 1

    fresh = post(client, f"/projects/{project}/flow/start",
                 {"actor": HUMAN_ACTOR}, headers=HUMAN)
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["created"] is True
    assert fresh.json()["run"]["id"] != started["id"]
    wait_for(client, project, lambda f: f["run"] and f["run"]["status"] == flow_runner.WAITING_HUMAN)


def test_restart_recovery_marks_interrupted_run_paused_and_start_resumes(client, project):
    with session_scope() as db:
        proj = db.query(models.ResearchProject).filter(
            models.ResearchProject.code == project).one()
        stale = models.FlowRun(project_id=proj.id, code="FLOW-STALE0001", status="RUNNING",
                               active_slot=1, actor=HUMAN_ACTOR, max_steps=4)
        db.add(stale)
    report = flow_runner.recover_stale()
    assert report["paused"] >= 1
    with session_scope() as db:
        row = db.query(models.FlowRun).filter(
            models.FlowRun.code == "FLOW-STALE0001").one()
        assert row.status == flow_runner.PAUSED
        assert "restart" in row.stop_reason

    resumed = post(client, f"/projects/{project}/flow/start",
                   {"actor": HUMAN_ACTOR}, headers=HUMAN)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["created"] is False
    assert resumed.json()["resumed"] is True
    wait_for(client, project, lambda f: (
        f["run"] and f["run"]["status"] == flow_runner.WAITING_HUMAN))


def test_machine_cannot_cancel_its_way_to_an_approval(client, project):
    """Cancellation is a stop, never a resolution: gates stay exactly as they were."""
    post(client, f"/projects/{project}/flow/start", {"actor": HUMAN_ACTOR}, headers=HUMAN)
    wait_for(client, project, lambda f: f["run"] and f["run"]["status"] == flow_runner.WAITING_HUMAN)
    post(client, f"/projects/{project}/flow/cancel", {"actor": "agent-7", "note": "bye"},
         headers={"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"})
    with session_scope() as db:
        assert db.query(models.ApprovalRecord).filter(
            models.ApprovalRecord.state == "APPROVED").count() == 0
