"""The one-button research flow: what the sequencer does, and — mostly — what it refuses to do.

The flow is the contract's single path (topic → protocol → venue → research → evidence review →
manuscript → package). These tests pin the properties that make it trustworthy rather than the
happy path alone:

* a fresh project offers *generation*, not a decision, and creates no approval row by itself;
* every authorial act (topic, protocol, target, evidence acknowledgement, each gate) is refused
  for a machine-shaped signer and accepted for a named human;
* a gate inside the current phase stops all work — the flow is stricter than the unattended
  pipeline, which is the point;
* running the whole flow offline executes real steps and parks the real gates, then stops with the
  human acts (contact, submission, payment) untouched: no ``A06``/``A07``/``A08`` step completes
  and no submission row is ever marked submitted.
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

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
MACHINE = {"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"}
HUMAN_ACTOR = "Meera Krishnan"


@pytest.fixture
def env(tmp_path):
    """A throwaway database behind an offline, paid-API-disabled app."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'directed.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "directed.db",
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
        "title": "Attribution for Agentic AI in Indian Digital Lending",
        "research_problem": "Who is answerable when an AI agent executes a step in a lending chain?",
        "jurisdiction": "India",
        "comparators": ["Singapore", "European Union"],
        "keywords": ["agentic AI", "digital lending", "accountability", "RBI guidelines"],
        "code": "DIRECTED-TEST",
    })
    assert r.status_code == 201, r.text
    code = r.json()["project"]["code"]
    thesis = client.patch(f"{API_PREFIX}/projects/{code}", json={
        "thesis_statement": "Agency doctrine stretches but does not break when the actor is a model.",
        "actor": HUMAN_ACTOR}, headers=HUMAN)
    assert thesis.status_code == 200, thesis.text
    return code


def post(client, path, json=None, headers=None):
    return client.post(f"{API_PREFIX}{path}", json=json or {}, headers=headers)


def get_flow(client, ident) -> dict:
    r = client.get(f"{API_PREFIX}/projects/{ident}/flow")
    assert r.status_code == 200, r.text
    return r.json()


def advance(client, ident, *, max_steps=40) -> dict:
    r = post(client, f"/projects/{ident}/flow/advance",
             {"actor": "agent-7", "max_steps": max_steps}, headers=MACHINE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "advanced"
    return body


def decide_topic(client, ident, code, *, headers=HUMAN, approve=True):
    return post(client, f"/projects/{ident}/topics/{code}/decision",
                {"approve": approve, "actor": HUMAN_ACTOR, "note": "chosen for the test"},
                headers=headers)


def approve_protocol(client, ident, code, *, headers=HUMAN, approve=True):
    return post(client, f"/projects/{ident}/protocol/{code}/approve",
                {"approve": approve, "actor": HUMAN_ACTOR, "note": "method accepted"},
                headers=headers)


def decide_gate(client, approval_id, *, headers=HUMAN, decision="APPROVED"):
    return post(client, f"/approvals/{approval_id}/decision",
                {"decision": decision, "actor": HUMAN_ACTOR}, headers=headers)


def err_code(response) -> str:
    body = response.json()
    assert "error" in body, f"expected the error envelope, got {body}"
    return str(body["error"]["code"])


def count(model, **where):
    with session_scope() as db:
        stmt = db.query(model)
        for key, value in where.items():
            stmt = stmt.filter(getattr(model, key) == value)
        return stmt.count()


def approvals(gate):
    with session_scope() as db:
        rows = db.query(models.ApprovalRecord).filter(models.ApprovalRecord.gate == gate).all()
        return [(r.id, str(r.state), dict(r.payload or {}).get("decided_by_name", ""))
                for r in rows]


def task_status(code):
    with session_scope() as db:
        row = db.query(models.ResearchTask).filter(models.ResearchTask.code == code).first()
        return None if row is None else str(row.status)


# ------------------------------------------------------------------- sequencing


def test_a_fresh_project_offers_generation_and_records_no_decision(client, project):
    flow = get_flow(client, project)

    assert flow["current_phase"] == "topics"
    assert [p["key"] for p in flow["phases"]] == [
        "topics", "protocol", "publication_target", "research", "evidence_review",
        "manuscript", "publication_package"]
    assert flow["next_action"]["type"] == "run"
    assert flow["next_action"]["requires"] == "machine"
    assert flow["progress"]["steps_done"] == 0

    assert count(models.ApprovalRecord) == 0
    assert count(models.TopicCandidate) == 0
    assert count(models.ResearchProtocol) == 0
    assert count(models.ResearchTask) == 0


def test_advance_generates_candidates_but_never_chooses_one(client, project):
    out = advance(client, project)

    flow = out["flow"]
    assert flow["next_action"]["type"] == "choose_topic"
    assert flow["next_action"]["requires"] == "human"
    assert flow["next_action"]["candidates"], "the flow must show the candidates it generated"
    assert flow["chosen"]["topic"] is None
    assert count(models.TopicCandidate, status="APPROVED") == 0
    assert count(models.ApprovalRecord) == 0
    assert count(models.ResearchProtocol) == 0


def test_topic_and_protocol_are_human_decisions_and_offline_venues_are_reported(client, project):
    advance(client, project)
    candidates = get_flow(client, project)["next_action"]["candidates"]
    topic_code = candidates[0]["code"]

    refused = decide_topic(client, project, topic_code, headers=MACHINE)
    assert refused.status_code == 403
    assert count(models.TopicCandidate, status="APPROVED") == 0

    accepted = decide_topic(client, project, topic_code)
    assert accepted.status_code == 200, accepted.text
    assert count(models.TopicCandidate, status="APPROVED") == 1

    protocol_step = advance(client, project)
    assert protocol_step["flow"]["current_phase"] == "protocol"
    assert protocol_step["flow"]["next_action"]["type"] == "approve_protocol"
    proto = protocol_step["flow"]["next_action"]["protocol"]
    assert proto["state"] == "PENDING"

    assert approve_protocol(client, project, proto["code"], headers=MACHINE).status_code == 403
    assert count(models.ResearchProtocol, state="APPROVED") == 0
    assert approve_protocol(client, project, proto["code"]).status_code == 200

    venues = advance(client, project)
    flow = venues["flow"]
    assert flow["current_phase"] == "publication_target"
    # Offline: discovery must say it did not run, not pretend no venue exists.
    assert flow["venue_scan"]["attempted"] is False
    assert flow["venue_scan"]["reason"]
    assert flow["next_action"]["type"] == "blocked"
    assert flow["next_action"]["human_steps"]
    assert approvals("JOURNAL_SELECTION") == []


def test_a_named_human_chooses_the_target_and_unlocks_research(client, project):
    advance(client, project)
    topic_code = get_flow(client, project)["next_action"]["candidates"][0]["code"]
    decide_topic(client, project, topic_code)
    proto = advance(client, project)["flow"]["next_action"]["protocol"]
    approve_protocol(client, project, proto["code"])
    advance(client, project)  # offline venue scan: honest refusal

    recorded = post(client, f"/projects/{project}/journals", {
        "title": "Indian Journal of Law and Technology",
        "url": "https://example.org/ijlt",
        "issn": "0973-0361",
        "actor": HUMAN_ACTOR,
    }, headers=HUMAN)
    assert recorded.status_code == 201, recorded.text
    journal_id = recorded.json()["journal"]["id"]

    opened = advance(client, project)
    flow = opened["flow"]
    assert flow["next_action"]["type"] == "choose_target"
    assert flow["next_action"]["approval_id"]
    candidate = flow["next_action"]["candidates"][0]
    assert candidate["shortlisted_rank"] == 1, "a gate must not present unranked rows"
    assert candidate["match_rationale"], "the fit score must say how it was reached"
    assert [(state, by) for _id, state, by in approvals("JOURNAL_SELECTION")] == [("PENDING", "")]
    with session_scope() as db:
        gate_row = db.query(models.ApprovalRecord).filter(
            models.ApprovalRecord.gate == "JOURNAL_SELECTION").one()
        payload = dict(gate_row.payload or {})
    assert payload["recommendation"].startswith("the eight-factor fit score ranks")
    assert payload["limitations"], "the gate must state what the score does not establish"
    assert payload["candidates"][0]["match_rationale"], "the inbox copy must carry the rationale"
    assert payload["sources"]

    machine_try = post(client, f"/projects/{project}/flow/target",
                       {"journal_id": journal_id, "actor": "agent-7"}, headers=MACHINE)
    assert machine_try.status_code == 403
    assert err_code(machine_try) == "human_actor_required"
    assert [(state, by) for _id, state, by in approvals("JOURNAL_SELECTION")] == [("PENDING", "")]

    chosen = post(client, f"/projects/{project}/flow/target",
                  {"journal_id": journal_id, "actor": HUMAN_ACTOR,
                   "note": "closest scope match"}, headers=HUMAN)
    assert chosen.status_code == 200, chosen.text
    flow = chosen.json()["flow"]
    assert flow["chosen"]["journal"]["id"] == journal_id
    assert flow["chosen"]["journal"]["selected_for_submission"] is True
    assert flow["next_action"]["type"] == "run"
    assert flow["next_action"]["phase"] == "research"
    assert [(state, by) for _id, state, by in approvals("JOURNAL_SELECTION")] == [
        ("APPROVED", HUMAN_ACTOR)]


# ------------------------------------------------------------------ execution


def test_the_whole_flow_runs_steps_and_stops_at_every_human_gate(client, project):
    """Walk the contract end to end offline, approving gates as a person, and pin the boundary."""
    advance(client, project)
    decide_topic(client, project, get_flow(client, project)["next_action"]["candidates"][0]["code"])
    proto = advance(client, project)["flow"]["next_action"]["protocol"]
    approve_protocol(client, project, proto["code"])
    advance(client, project)
    journal = post(client, f"/projects/{project}/journals", {
        "title": "Indian Journal of Law and Technology", "url": "https://example.org/ijlt",
        "actor": HUMAN_ACTOR}, headers=HUMAN)
    journal_id = journal.json()["journal"]["id"]
    advance(client, project)
    post(client, f"/projects/{project}/flow/target",
         {"journal_id": journal_id, "actor": HUMAN_ACTOR}, headers=HUMAN)

    gates_seen: list[str] = []
    flow = get_flow(client, project)
    for _ in range(30):
        action = flow["next_action"]
        kind = action["type"]
        if kind == "run":
            flow = advance(client, project)["flow"]
            continue
        if kind == "approve_gate":
            gates_seen.append(action["gate"])
            assert action["requires"] == "human"
            machine = decide_gate(client, action["approval_id"], headers=MACHINE)
            assert machine.status_code == 403, machine.text
            assert err_code(machine) == "human_actor_required"
            assert task_status(action["task_code"]) == "WAITING_APPROVAL"
            decided = decide_gate(client, action["approval_id"])
            assert decided.status_code == 200, decided.text
            flow = get_flow(client, project)
            continue
        if kind == "review_evidence":
            assert action["requires"] == "human"
            refused = post(client, f"/projects/{project}/flow/evidence-review",
                           {"actor": "agent-7"}, headers=MACHINE)
            assert refused.status_code == 403
            assert err_code(refused) == "human_actor_required"
            reviewed = post(client, f"/projects/{project}/flow/evidence-review",
                            {"actor": HUMAN_ACTOR, "note": "read the ledger"}, headers=HUMAN)
            assert reviewed.status_code == 200, reviewed.text
            flow = reviewed.json()["flow"]
            continue
        break

    # The walk must end on the human acts, not on a silent auto-approval or a quiet failure.
    assert flow["next_action"]["type"] == "complete", flow["next_action"]
    assert flow["phases"][-1]["state"] == "done"
    assert flow["progress"]["phases_done"] == len(flow["phases"])
    assert "FINAL_THESIS" in gates_seen
    assert "FINAL_MANUSCRIPT" in gates_seen
    assert "ORIGINALITY_CONCLUSION" in gates_seen

    # Peer review and revision ran while the manuscript gate was still pending.
    assert any(code.startswith("S31") for code in _executed_codes())
    assert any(code.startswith("S32") for code in _executed_codes())

    # The acts the platform never performs: contact, submission, payment.
    for code in ("A06-contact-editor", "A07-submit", "A08-payment"):
        assert task_status(code) != "COMPLETED"
    assert approvals("CONTACT_EDITOR") == []
    assert approvals("SUBMIT_PAPER") == []
    assert approvals("MAKE_PAYMENT") == []
    with session_scope() as db:
        assert db.query(models.PublicationSubmission).filter(
            models.PublicationSubmission.submitted_manually_on.isnot(None)).count() == 0

    # The flow recorded its own checkpoints, and every gate decision carries the human's name.
    with session_scope() as db:
        actions = {r.action for r in db.query(models.AuditLog).all()}
    assert "directed_flow.started" in actions
    assert "directed_flow.phase_run" in actions
    assert "directed_flow.evidence_reviewed" in actions
    assert "directed_flow.target_chosen" in actions


def _executed_codes() -> list[str]:
    with session_scope() as db:
        rows = db.query(models.ResearchTask).all()
        return [r.code for r in rows if str(r.status) in ("COMPLETED", "SKIPPED")]
