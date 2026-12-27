"""One gate, two signers: the second signature must not erase the first.

Approving a gate is the only write in this product where a *person's* name becomes the record. Two
researchers who open the same pending gate at the same moment both see ``PENDING``; before the
claim in ``services.projects.decide_approval`` existed, both wrote, the last commit won, and the
audit trail ended up naming two deciders for one decision while the row carried only the later one.
Nothing errored — which is what makes it worth a test rather than a comment.

These tests hold three things at once: the race is refused, an explicitly named precondition
(``expected_state`` or ``If-Match``) is refused too, and a plain replay of a settled decision is
still a 200 that changed nothing (``tests/test_api_areas.py`` documents that contract, and a
retrying client depends on it).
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
from legalresearch.db.base import get_session_factory, init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalGate, ApprovalState
from legalresearch.services import projects as project_service
from legalresearch.services import versioning

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
OTHER = {"X-Actor": "Arjun Shetty", "X-Actor-Kind": "USER"}


@pytest.fixture
def client(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'race.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "race.db",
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
        with TestClient(app) as made:
            yield made
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _open_gate(client, code: str) -> int:
    r = client.post(f"{API_PREFIX}/approvals", json={
        "project": code, "gate": ApprovalGate.FINAL_THESIS.value, "title": f"gate for {code}",
        "requested_by": "pipeline",
    }, headers=HUMAN)
    assert r.status_code == 201, r.text
    return int(r.json()["approval"]["id"])


def _project(client, code: str) -> str:
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": f"Concurrency fixture {code}",
        "research_problem": "Who decided this gate?",
        "jurisdiction": "India",
        "keywords": ["approval", "race"],
        "code": code,
    }, headers=HUMAN)
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def _decide(client, approval_id: int, decision: str, headers, **body):
    return client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                       json={"decision": decision, "actor": headers["X-Actor"], **body},
                       headers=headers)


def _row(approval_id: int) -> models.ApprovalRecord:
    with session_scope(commit=False) as db:
        return db.get(models.ApprovalRecord, approval_id)


def test_a_late_signature_does_not_replace_the_one_on_the_record(client):
    """The lost race is refused and the winner's name is what survives.

    Both sessions read the gate while it is PENDING, exactly as two browsers would. The first
    commits; the second's write is a claim against a state that no longer holds.
    """
    approval_id = _open_gate(client, _project(client, "RACE-01"))

    first = get_session_factory()()
    second = get_session_factory()()
    try:
        # Both references are held on purpose, exactly as a request holds the row it read at
        # `approvals.py:_approval_or_404` for the whole call. Drop the reference and the identity
        # map forgets the row, the next read re-selects, and there is no race left to lose.
        seen_first = first.get(models.ApprovalRecord, approval_id)
        seen_second = second.get(models.ApprovalRecord, approval_id)
        assert seen_first.state == ApprovalState.PENDING
        assert seen_second.state == ApprovalState.PENDING

        project_service.decide_approval(first, approval_id, approve=True,
                                        decided_by="Meera Krishnan")
        first.commit()

        with pytest.raises(versioning.StalePrecondition) as refused:
            project_service.decide_approval(second, approval_id, approve=False,
                                            decided_by="Arjun Shetty")
        second.rollback()
        assert refused.value.actual == ApprovalState.APPROVED.value
        assert seen_second.state == ApprovalState.APPROVED, \
            "the loser is shown the decision that beat it, not the one it tried to write"
    finally:
        first.close()
        second.close()

    row = _row(approval_id)
    assert row.state == ApprovalState.APPROVED, "the loser must not flip the gate"
    assert (row.payload or {}).get("decided_by_name") == "Meera Krishnan"
    with session_scope(commit=False) as db:
        actions = {(a.action, a.actor) for a in db.query(models.AuditLog)
                   .filter(models.AuditLog.entity_type == "approval_record",
                           models.AuditLog.actor.in_(["Meera Krishnan", "Arjun Shetty"])).all()}
    assert ("approval.approved", "Meera Krishnan") in actions
    assert ("approval.rejected", "Arjun Shetty") not in actions, \
        "a decision that never landed must not be remembered as one that did"


def test_expected_state_that_no_longer_holds_is_refused(client):
    code = _project(client, "RACE-02")
    approval_id = _open_gate(client, code)

    stale = _decide(client, approval_id, "APPROVED", HUMAN, expected_state="APPROVED")
    assert stale.status_code == 409, stale.text
    error = stale.json()["error"]
    assert error["code"] == "stale_version", error
    assert error["current_state"] == ApprovalState.PENDING.value
    assert error["expected_state"] == "APPROVED"
    assert _row(approval_id).state == ApprovalState.PENDING, "a refused precondition writes nothing"

    fresh = _decide(client, approval_id, "APPROVED", HUMAN, expected_state="PENDING")
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["changed"] is True


def test_if_match_names_the_same_precondition_as_the_body_field(client):
    approval_id = _open_gate(client, _project(client, "RACE-03"))

    with_version = client.post(
        f"{API_PREFIX}/approvals/{approval_id}/decision",
        json={"decision": "REJECTED", "actor": "Meera Krishnan"},
        headers={**HUMAN, "If-Match": '"PENDING"'})
    assert with_version.status_code == 200, with_version.text
    assert _row(approval_id).state == ApprovalState.REJECTED

    superseded = client.post(
        f"{API_PREFIX}/approvals/{approval_id}/decision",
        json={"decision": "APPROVED", "actor": "Arjun Shetty"},
        headers={**OTHER, "If-Match": '"PENDING"'})
    assert superseded.status_code == 409, superseded.text
    assert superseded.json()["error"]["current_state"] == ApprovalState.REJECTED.value
    assert _row(approval_id).state == ApprovalState.REJECTED


def test_a_replay_without_a_precondition_still_reports_no_change(client):
    """The documented contract for a settled gate: 200, your decision was not applied, here it is."""
    approval_id = _open_gate(client, _project(client, "RACE-04"))

    assert _decide(client, approval_id, "APPROVED", HUMAN).status_code == 200
    again = _decide(client, approval_id, "REJECTED", OTHER)
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["changed"] is False
    assert body["decision"] == ApprovalState.APPROVED.value
    assert body["decided_by"] == "Meera Krishnan", \
        "the answer names who signed, not whoever asked last"


def test_the_row_carries_the_version_a_client_needs_to_send_it_back(client):
    """A precondition is only usable if the read tells the client what to name."""
    approval_id = _open_gate(client, _project(client, "RACE-05"))
    seen = client.get(f"{API_PREFIX}/approvals/{approval_id}", headers=HUMAN)
    assert seen.status_code == 200, seen.text
    approval = seen.json()["approval"]
    assert approval["state_version"] == ApprovalState.PENDING.value
    assert approval["etag"] == f'"{ApprovalState.PENDING.value}"'
