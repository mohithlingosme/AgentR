"""Gate decisions and their successor work commit together (WP4 / DATA-03).

An APPROVED row that did not also wake the step it governs would be a decision the system
never carries out. These tests hold the hand-off to one transaction: it happens once, it
respects the approval's scope, and a failure between the two writes leaves neither behind.
"""
from __future__ import annotations

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.db.models_queue import QUEUED, WAITING_APPROVAL
from legalresearch.domain.enums import ApprovalGate, ApprovalState
from legalresearch.services import projects as project_service
from legalresearch.services import queue as queue_service

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}


@pytest.fixture
def env(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'gates.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "gates.db",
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
def client(env):
    return env


def _project(client) -> int:
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Gate transaction fixture",
        "research_problem": "When is a gate decision complete?",
        "jurisdiction": "India",
        "keywords": ["approval", "queue"],
        "code": "GATE-TXN",
    }, headers=HUMAN)
    assert r.status_code == 201, r.text
    code = r.json()["project"]["code"]
    with session_scope() as db:
        return db.query(models.ResearchProject).filter_by(code=code).one().id


def _seed(project_id: int, *, step: str = "S01-scope", scope: dict | None = None,
          parked: bool = False) -> tuple[int, int | None]:
    with session_scope() as db:
        task = models.ResearchTask(
            project_id=project_id, code=step, name=step,
            stage="TOPIC_DISCOVERY", kind="HUMAN_APPROVAL", status="PENDING",
            requires_approval=True, approval_gate=ApprovalGate.RESEARCH_PROTOCOL,
        )
        db.add(task)
        db.flush()
        approval = project_service.request_approval(
            db, project_id, ApprovalGate.RESEARCH_PROTOCOL,
            title="Protocol version", subject_type="task", subject_id=task.id, task_id=task.id)
        approval.scope_json = scope
        db.flush()
        assert approval.state == ApprovalState.PENDING
        queue_id = None
        if parked:
            queue_id = queue_service.enqueue(
                db, project_id=project_id, step_code=step,
                idempotency_key=f"test:parked:{step}", payload={})
            db.get(models.RunQueue, queue_id).state = WAITING_APPROVAL
        return approval.id, queue_id


def _decide(client, approval_id: int, decision: str = "APPROVED"):
    return client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                       json={"decision": decision, "actor": "Meera Krishnan"},
                       headers=HUMAN)


def _queue_rows(project_id: int) -> list[models.RunQueue]:
    with session_scope() as db:
        return list(db.query(models.RunQueue)
                    .filter(models.RunQueue.project_id == project_id)
                    .order_by(models.RunQueue.id))


def test_approving_enqueues_the_governed_step_exactly_once(client):
    project_id = _project(client)
    approval_id, _ = _seed(project_id)

    first = _decide(client, approval_id)
    assert first.status_code == 200, first.text
    assert first.json()["performed_action"] is False

    rows = _queue_rows(project_id)
    assert len(rows) == 1, "one approval must queue one step, not a chain"
    assert rows[0].state == QUEUED and rows[0].step_code == "S01-scope"

    second = _decide(client, approval_id)
    assert second.status_code == 200, second.text
    assert second.json()["changed"] is False
    assert len(_queue_rows(project_id)) == 1, "a repeated decision must not queue again"

    with session_scope() as db:
        approval = db.get(models.ApprovalRecord, approval_id)
        assert approval.state == ApprovalState.APPROVED
        assert approval.consumed_at is not None, "the decision was used to authorise the step"
        events = db.query(models.RunEvent).filter(
            models.RunEvent.project_id == project_id,
            models.RunEvent.kind == "gate_decided").all()
        assert len(events) == 1, "the hand-off is recorded once"


def test_a_parked_step_is_woken_in_place_not_duplicated(client):
    project_id = _project(client)
    approval_id, queue_id = _seed(project_id, parked=True)

    decided = _decide(client, approval_id)
    assert decided.status_code == 200, decided.text

    rows = _queue_rows(project_id)
    assert [r.id for r in rows] == [queue_id]
    assert rows[0].state == QUEUED


def test_an_approval_scoped_to_another_step_wakes_nothing(client):
    project_id = _project(client)
    approval_id, _ = _seed(project_id, scope={"step": "S24-evidence"})

    decided = _decide(client, approval_id)
    assert decided.status_code == 200, decided.text

    assert _queue_rows(project_id) == []
    with session_scope() as db:
        approval = db.get(models.ApprovalRecord, approval_id)
        assert approval.state == ApprovalState.APPROVED
        assert approval.consumed_at is None, "an unused approval is not consumed"


def test_a_failed_handoff_leaves_the_gate_pending(client, monkeypatch):
    project_id = _project(client)
    approval_id, _ = _seed(project_id)

    def boom(*args, **kwargs):
        raise RuntimeError("queue unavailable")

    monkeypatch.setattr(project_service.queue_service, "enqueue", boom)
    with pytest.raises(RuntimeError):
        _decide(client, approval_id)

    with session_scope() as db:
        approval = db.get(models.ApprovalRecord, approval_id)
        assert approval.state == ApprovalState.PENDING, (
            "an approved gate with no successor must not survive the failed write")
        assert approval.consumed_at is None
    assert _queue_rows(project_id) == []
