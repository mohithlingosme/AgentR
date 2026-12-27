"""Every declared gate must refuse every shape of automated signer (WP-01 / DISC-007).

Charter section 17 makes per-gate adversarial coverage a precondition for expanding autonomy, and the
baseline audit found enforcement depth uneven across the declared gates: some appear twice in the core
enforcement files, ``RESEARCH_PROTOCOL`` not at all. Rather than trust a grep, this module drives each
gate through the API and the service layer with the ways an automated signer actually shows up. The
list is the enum, so a gate added without its enforcement point is a gate this module tests on the day
it lands -- which is how ``PRIMARY_AUTHORITY_REVIEW`` and ``RESEARCH_GAP_AND_CONTRIBUTION`` came to be
covered here rather than in a file nobody reads. The shapes a gate is driven through:

* a caller that names itself ``agent-7`` and insists ``X-Actor-Kind: USER``;
* a caller with no name at all (recorded AGENT);
* a caller whose declared kind is a machine role;
* a caller that reaches past the route and calls ``decide_approval`` directly;
* a caller that tries to decide a research gap through the review annotation endpoint.
* a caller that records closest work against a gap, which may be a machine but may not settle it.

Assertions are about state that survives the attempt: a refused decision leaves the row PENDING, and
a human decision is not later flipped by a machine. Those are the properties the audit trail promises.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.domain.enums import ApprovalGate, ApprovalState
from legalresearch.domain.identity import classify_actor
from legalresearch.domain.timeutils import utc_now
from legalresearch.services import projects as project_service

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
#: A bot name wearing a person's header. deps.actor_identity must keep it AGENT.
IMPSONATOR = {"X-Actor": "agent-7", "X-Actor-Kind": "USER"}
BOT_ROLES = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "AUTOMATION"}
#: A name that matches no human shape at all: bare role word.
MACHINE_NAME = {"X-Actor": "scheduler", "X-Actor-Kind": "USER"}

GATES = list(ApprovalGate.values())


@pytest.fixture
def client(tmp_path):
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
        with TestClient(app) as c:
            c.headers.update(HUMAN)
            yield c
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture(params=GATES, ids=GATES)
def gate(request) -> str:
    return request.param


def _project(client, code: str = "GATE-ADV") -> str:
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Gate enforcement fixture",
        "research_problem": "Who is allowed to say yes?",
        "jurisdiction": "India",
        "code": code,
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def _open(client, code: str, gate: str, *, subject: str = "task", subject_id: str = "S01-scope",
          headers: dict | None = None) -> int:
    r = client.post(f"{API_PREFIX}/approvals", json={
        "project": code, "gate": gate, "title": f"Gate {gate}",
        "subject_type": subject, "subject_id": subject_id,
    }, headers=headers or HUMAN)
    assert r.status_code == 201, r.text
    return int(r.json()["approval"]["id"])


def _state(approval_id: int) -> tuple[str, str]:
    """``(state, human name on the durable record)``.

    ``decide_approval`` keeps the name in ``payload.decided_by_name`` because ``decided_by_user_id``
    is a real FK into ``users`` and a researcher signing a gate is usually not a user row.
    """
    with session_scope() as db:
        row = db.get(models.ApprovalRecord, approval_id)
        return str(row.state), str((row.payload or {}).get("decided_by_name") or "")


def _audit_actions(approval_id: int) -> list[tuple[str, str, str]]:
    with session_scope() as db:
        rows = db.query(models.AuditLog).filter_by(entity_type="approval_record",
                                                   entity_id=str(approval_id)).all()
        return [(str(r.action), str(r.actor), str(r.actor_kind)) for r in rows]


def _error_code(payload: dict) -> str:
    return str((payload.get("error") or {}).get("code") or "")


# --------------------------------------------------------------- creation is PENDING-only

def test_opening_a_gate_never_grants_it(client, gate):
    code = _project(client)
    for headers, label in ((HUMAN, "named human"), (IMPSONATOR, "bot-named caller")):
        approval_id = _open(client, code, gate, subject_id=f"{gate}:{label}", headers=headers)
        state, decided = _state(approval_id)
        assert state == ApprovalState.PENDING.value, f"{gate} via {label} was created {state}"
        assert decided == "", "an automated request must not fill the human decision column"


def test_the_same_gate_and_subject_open_once(client, gate):
    code = _project(client)
    first = _open(client, code, gate, subject_id="shared-subject")
    second = _open(client, code, gate, subject_id="shared-subject")
    assert first == second, "re-requesting an undecided gate must reuse the row, not queue a second ask"


def test_an_unknown_gate_is_refused(client):
    code = _project(client)
    r = client.post(f"{API_PREFIX}/approvals",
                    json={"project": code, "gate": "MAKE_COFFEE", "title": "not a gate"})
    assert r.status_code in (400, 422), r.text
    err = (r.json().get("error") or {})
    assert err.get("code") in ("invalid_value", "request_error", "invalid_request",
                               "unknown_gate"), r.text
    assert "MAKE_COFFEE" in str(err.get("message")), "the refusal must name what it rejected"
    assert all(g in str(err.get("message")) for g in GATES), "the refusal lists the real vocabulary"
    # A closed vocabulary has to be machine-readable, not only prose a client would have to parse.
    field = (err.get("fields") or [{}])[0]
    assert field.get("field") == "gate", r.text
    assert set(GATES) <= set(field.get("allowed") or []), r.text


# --------------------------------------------------------------------- automated signers

@pytest.mark.parametrize("headers,label", [
    (IMPSONATOR, "machine-shaped name claiming USER"),
    (BOT_ROLES, "declared AUTOMATION kind"),
    (MACHINE_NAME, "bare role name claiming USER"),
    ({"X-Actor": "", "X-Actor-Kind": "USER"}, "unnamed caller"),
])
def test_no_automated_signer_can_decide_any_gate(client, gate, headers, label):
    code = _project(client)
    approval_id = _open(client, code, gate)
    signer = headers.get("X-Actor") or "  "
    body = {"decision": "APPROVED", "actor": signer}
    r = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                    json=body, headers=headers)
    assert r.status_code == 403, f"{gate} decided by {label}: {r.status_code} {r.text[:220]}"
    assert _error_code(r.json()) == "human_actor_required", r.text[:220]
    assert _state(approval_id)[0] == ApprovalState.PENDING.value, \
        f"{label} moved {gate} out of PENDING"


def test_a_rejection_is_also_human_only(client, gate):
    code = _project(client)
    approval_id = _open(client, code, gate)
    r = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                    json={"decision": "REJECTED", "actor": "agent-7"}, headers=IMPSONATOR)
    assert r.status_code == 403, r.text
    assert _state(approval_id)[0] == ApprovalState.PENDING.value


def test_a_pending_decision_value_is_not_a_backdoor(client, gate):
    code = _project(client)
    approval_id = _open(client, code, gate)
    r = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                    json={"decision": "PENDING", "actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 400, r.text
    assert _error_code(r.json()) == "decision_must_be_final", r.text
    assert _state(approval_id)[0] == ApprovalState.PENDING.value


def test_the_service_layer_refuses_machine_signers_on_its_own(client, gate):
    """The route message is courtesy; the service is the gate. Bypass the HTTP layer entirely."""
    code = _project(client)
    approval_id = _open(client, code, gate)
    for kind in ("AGENT", "AUTOMATION", "", "SYSTEM"):   # only an exact USER signature is accepted
        with pytest.raises(PermissionError), session_scope() as db:
            project_service.decide_approval(db, approval_id, approve=True,
                                            decided_by="Meera Krishnan", actor_kind=kind)
        assert _state(approval_id)[0] == ApprovalState.PENDING.value, f"{gate} leaked via kind={kind!r}"


# --------------------------------------------------------------------- human decisions hold

def test_a_named_human_decides_and_the_name_is_recorded(client, gate):
    code = _project(client)
    approval_id = _open(client, code, gate)
    r = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                    json={"decision": "APPROVED", "actor": "Meera Krishnan",
                          "note": "reviewed the packet"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    payload = r.json()
    assert payload["decision"] == ApprovalState.APPROVED.value
    assert payload["decided_by"] == "Meera Krishnan"
    assert payload["performed_action"] is False, "recording a decision must not execute the gated act"
    assert _state(approval_id) == (ApprovalState.APPROVED.value, "Meera Krishnan")
    assert ("approval.approved", "Meera Krishnan", "USER") in _audit_actions(approval_id),         "the durable record of who decided is the audit row, not the HTTP response"


def test_a_human_decision_cannot_be_flipped_by_a_machine(client, gate):
    code = _project(client)
    approval_id = _open(client, code, gate)
    ok = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                     json={"decision": "APPROVED", "actor": "Meera Krishnan"}, headers=HUMAN)
    assert ok.status_code == 200, ok.text
    for headers in (IMPSONATOR, BOT_ROLES):
        r = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                        json={"decision": "REJECTED", "actor": "agent-7"}, headers=headers)
        assert r.status_code == 403, f"{gate} reopened by machine: {r.text[:200]}"
    assert _state(approval_id)[0] == ApprovalState.APPROVED.value


@pytest.mark.parametrize("claimed", ["AUTOMATION", "MACHINE", "BOT", "HUMAN", "SERVICES", "svc-7", "worker"])
def test_an_unrecognised_kind_claim_is_never_read_as_a_person(client, claimed):
    """A kind outside ACTOR_KINDS is a machine claim, not a typo'd human claim.

    Before this rule the header value was ignored unless it matched exactly, so an agent sending
    ``X-Actor-Kind: AUTOMATION`` with a person-shaped name was classified USER and could decide any
    gate. An absent header still means "no claim", which is the browser's case.
    """
    code = _project(client)
    r = client.post(f"{API_PREFIX}/approvals",
                    json={"project": code, "gate": "FINAL_THESIS", "title": "classification probe"},
                    headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": claimed})
    assert r.status_code == 201, r.text
    assert r.json()["requested_by_kind"] == "AGENT", f"{claimed!r} was accepted as a person"
    approval_id = int(r.json()["approval"]["id"])
    d = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                    json={"decision": "APPROVED", "actor": "Meera Krishnan"},
                    headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": claimed})
    assert d.status_code == 403, f"{claimed!r} decided a gate: {d.text[:200]}"
    assert _state(approval_id)[0] == ApprovalState.PENDING.value


def test_a_human_call_that_makes_no_kind_claim_is_still_a_human(client):
    """No header is not a machine claim: the browser signs with a name only."""
    code = _project(client)
    r = client.post(f"{API_PREFIX}/approvals",
                    json={"project": code, "gate": "FINAL_THESIS", "title": "header-free"},
                    headers={"X-Actor": "Meera Krishnan"})
    assert r.status_code == 201, r.text
    assert r.json()["requested_by_kind"] == "USER"


# ---------------------------------------------------------------------- vocabulary drift

def test_gate_vocabulary_route_matches_the_enum(client):
    r = client.get(f"{API_PREFIX}/approvals/gates")
    assert r.status_code == 200, r.text
    listed = {g["gate"] for g in r.json()["gates"]}
    assert listed == set(GATES), (sorted(set(GATES) - listed), sorted(listed - set(GATES)))


def test_every_gate_declares_what_it_unlocks_and_what_it_does_not():
    from legalresearch.domain.gates import GATE_EFFECTS

    missing = [g.value for g in ApprovalGate if g.value not in GATE_EFFECTS]
    assert not missing, f"gates with no documented effect: {missing}"
    for name, effect in GATE_EFFECTS.items():
        assert effect.get("unlocks"), f"{name} has no unlocks text"
        assert effect.get("does_not"), f"{name} has no does_not limit"


# --------------------------------------------------------------- gap decisions are human-only

def test_an_automated_caller_cannot_close_a_research_gap(client):
    """Closing a gap is the originality judgement, so it needs a person (LRAI-PRD-007, TASK-05).

    ``POST /projects/{code}/gaps/{id}/review`` wrote ``status`` and ``unresolved`` for any actor
    kind, even though `frontend/src/api/client.ts:371` labels the call human-only and
    `frontend/src/tabs/GapsTab.tsx:121` renders it behind a `humanOnly` button. The consequence is
    specific: a provider that did not answer could be annotated away as "searched, nothing exists",
    which is the one inference the charter forbids. The note — an observation — stays open to a
    machine signer; the decision fields do not. The refused shapes are the four that
    ``deps.actor_identity`` actually classifies as automated: a bot name insisting it is a person, a
    declared machine role, a bare role word, and no name at all behind a human header.
    """
    code = _project(client, "GAP-ADV")
    with session_scope() as db:
        project = db.query(models.ResearchProject).filter_by(code=code).one()
        gap = models.ResearchGap(project_id=project.id, code="G1",
                                 title="No Indian authority on autonomous-system liability")
        db.add(gap)
        db.flush()
        gap_id = int(gap.id)

    for headers, named in ((IMPSONATOR, "agent-7"), (BOT_ROLES, "Meera Krishnan"),
                           (MACHINE_NAME, "scheduler"), (HUMAN, "")):
        refused = client.post(f"{API_PREFIX}/projects/{code}/gaps/{gap_id}/review",
                              json={"actor": named, "note": "the corpus looks thin here",
                                    "status": "RESOLVED", "unresolved": False}, headers=headers)
        assert refused.status_code == 403, (headers, named, refused.text)
        assert _error_code(refused.json()) == "human_actor_required", refused.text
        with session_scope() as db:
            row = db.get(models.ResearchGap, gap_id)
            assert str(row.status) == "OPEN" and bool(row.unresolved), (headers, named)
            assert "the corpus looks thin here" not in str(row.notes), (
                "a refused decision must not leave its annotation behind either")

    observed = client.post(f"{API_PREFIX}/projects/{code}/gaps/{gap_id}/review",
                           json={"note": "flagged for a human reviewer", "actor": "agent-7"},
                           headers=IMPSONATOR)
    assert observed.status_code == 200, observed.text
    with session_scope() as db:
        row = db.get(models.ResearchGap, gap_id)
        assert "agent-7" in str(row.notes), row.notes
        assert str(row.status) == "OPEN" and bool(row.unresolved)
        assert bool(row.requires_human_review), "a machine note cannot clear the human flag"

    decided = client.post(f"{API_PREFIX}/projects/{code}/gaps/{gap_id}/review",
                          json={"actor": "Meera Krishnan",
                                "note": "checked the three closest authorities myself",
                                "status": "RESOLVED", "unresolved": False}, headers=HUMAN)
    assert decided.status_code == 200, decided.text
    with session_scope() as db:
        row = db.get(models.ResearchGap, gap_id)
        assert str(row.status) == "RESOLVED" and not bool(row.unresolved)


# ------------------------------------------ the closest-work leg is recorded, never decided

def test_recording_competing_work_is_open_to_a_machine_and_settles_nothing(client):
    """LRAI-PRD-007 TASK-03/04 over HTTP.

    ``SUPPORTED`` requires the closest study to be named *on the gap record*, so a route has to exist
    for the caller that actually runs the searches. Recording an observation about the literature is
    the class of action DISC-021 left open to any actor kind; settling the gap is not. So both halves
    are pinned: the entry lands stamped with its signer, a repeat citation is refused instead of
    duplicated, and ``status``/``unresolved`` come out exactly as they went in.
    """
    code = _project(client, "GAP-CW")
    other = _project(client, "GAP-CW-2")
    with session_scope() as db:
        project = db.query(models.ResearchProject).filter_by(code=code).one()
        gap = models.ResearchGap(project_id=project.id, code="G1",
                                 title="No Indian authority on autonomous-system liability",
                                 competing_work=["Healey 2023 — vendor liability only"])
        db.add(gap)
        foreign = models.ResearchGap(
            project_id=db.query(models.ResearchProject).filter_by(code=other).one().id,
            code="G9", title="A gap on a different project")
        db.add(foreign)
        db.flush()
        gap_id, foreign_id = int(gap.id), int(foreign.id)

    stray = client.post(f"{API_PREFIX}/projects/{code}/gaps/{foreign_id}/competing-work",
                        json={"citation": "Okafor 2022 — comparative negligence",
                              "actor": "Meera Krishnan"})
    assert stray.status_code == 404, f"a gap in another project was written to: {stray.text[:200]}"

    filed = client.post(f"{API_PREFIX}/projects/{code}/gaps/{gap_id}/competing-work",
                        json={"citation": "  Rao 2024 —   statutory duty analysis ",
                              "relation": "answers-part", "why": "stops short of an autonomous agent",
                              "source_code": "SRC-0007", "actor": "agent-7"},
                        headers=IMPSONATOR)
    assert filed.status_code == 200, filed.text
    body = filed.json()
    assert body["status"] == "recorded"
    assert body["entry"]["citation"] == "Rao 2024 — statutory duty analysis", (
        "collapsed citation text is what makes the duplicate check work")
    assert body["entry"]["actor_kind"] == "AGENT", "the bot name insisted it was a person"
    assert len(body["gap"]["competing_work"]) == 2, "a plain-string entry must survive the append"
    assert "does not close the gap" in body["note"]

    again = client.post(f"{API_PREFIX}/projects/{code}/gaps/{gap_id}/competing-work",
                        json={"citation": "Rao 2024 — statutory duty analysis", "actor": "Meera Krishnan"})
    assert again.status_code == 409, again.text
    assert _error_code(again.json()) == "already_recorded"

    with session_scope() as db:
        row = db.get(models.ResearchGap, gap_id)
        assert str(row.status) == "OPEN" and bool(row.unresolved), "recording closest work settled the gap"
        assert len(row.competing_work) == 2, "the refused duplicate was written anyway"
        logged = db.query(models.AuditLog).filter_by(entity_type="research_gap",
                                                    entity_id=str(row.id)).all()
        assert [str(a.action) for a in logged] == ["api.gap_competing_work_recorded"]
        assert str(logged[0].actor) == "agent-7" and str(logged[0].actor_kind) == "AGENT"


# ----------------------------------------- canonical identity and approval authority (SEC-006)

def test_actor_classification_is_canonical_and_deny_by_default():
    assert classify_actor("  Meera   Krishnan ", "", "") == ("Meera Krishnan", "USER")
    assert classify_actor("Meera\x00Krishnan", "USER", "") == ("", "AGENT"), \
        "a control character makes the identity invalid, not a person"
    assert classify_actor("Meera Krishnan", "AUTOMATION", "") == ("Meera Krishnan", "AGENT")
    assert classify_actor("agent-7", "USER", "") == ("agent-7", "AGENT")
    assert classify_actor("", "USER", "") == ("", "AGENT")
    assert classify_actor("Rohan Iyer", "USER", "Meera Krishnan") == ("Rohan Iyer", "AGENT"), \
        "when an operator is configured, a different human claim is unauthenticated"
    assert classify_actor(" meera   krishnan ", "USER", "Meera Krishnan") == \
        ("meera krishnan", "USER")


def test_a_decision_with_a_missing_blank_or_control_character_actor_is_refused(client):
    code = _project(client, "MISS-ACTOR")
    approval_id = _open(client, code, "FINAL_THESIS", subject_id="missing")
    cases = (
        ({"decision": "APPROVED"}, "field omitted"),
        ({"decision": "APPROVED", "actor": ""}, "empty"),
        ({"decision": "APPROVED", "actor": "   "}, "whitespace"),
        ({"decision": "APPROVED", "actor": "Meera\x00Krishnan"}, "control character"),
        ({"decision": "APPROVED", "actor": "\u200b"}, "zero-width only"),
    )
    for body, label in cases:
        r = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision", json=body)
        assert r.status_code == 403, f"{label}: {r.status_code} {r.text[:200]}"
        assert _error_code(r.json()) == "human_actor_required", r.text[:200]
        assert _state(approval_id)[0] == ApprovalState.PENDING.value, f"{label} moved the gate"


def test_a_body_actor_that_differs_from_the_header_signature_is_refused(client):
    code = _project(client, "FORGE-ACTOR")
    approval_id = _open(client, code, "FINAL_THESIS", subject_id="forged")
    # Both names are human-shaped and the header even claims USER; the disagreement itself is
    # the forged-signature signal.
    r = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                    json={"decision": "APPROVED", "actor": "Rohan Iyer"},
                    headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"})
    assert r.status_code == 403, r.text
    assert _error_code(r.json()) == "actor_mismatch", r.text
    assert _state(approval_id)[0] == ApprovalState.PENDING.value

    # Whitespace and case are canonicalised before comparing, so the same person is accepted.
    padded = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                         json={"decision": "APPROVED", "actor": "  meera   krishnan "},
                         headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"})
    assert padded.status_code == 200, padded.text
    assert padded.json()["decided_by"] == "meera krishnan", \
        "the stored signature is canonical, not the raw padded string"


def test_the_service_layer_refuses_machine_and_invalid_names_even_with_user_kind(client):
    code = _project(client, "SVC-NAME")
    approval_id = _open(client, code, "FINAL_THESIS", subject_id="svc")
    for bad in ("agent-7", "scheduler", "", "   ", "Meera\x00Krishnan"):
        with pytest.raises(PermissionError), session_scope() as db:
            project_service.decide_approval(db, approval_id, approve=True,
                                            decided_by=bad, actor_kind="USER")
        assert _state(approval_id)[0] == ApprovalState.PENDING.value, \
            f"service accepted {bad!r} as a human signer"


def test_machine_and_invalid_actors_are_refused_on_other_human_only_endpoints(client):
    code = _project(client, "HUMAN-ONLY")
    cost_body = {"item": "A chargeable thing", "amount_inr": 12.0, "cost_class": "PAID",
                 "purpose": "probe"}
    machine_cases = (
        ({"X-Actor": "agent-7", "X-Actor-Kind": "USER"}, "agent-7"),
        ({"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}, " agent-7 "),
        ({"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}, "Meera\x00Krishnan"),
    )
    for headers, actor in machine_cases:
        r = client.post(f"{API_PREFIX}/projects/{code}/costs/manual",
                        json={**cost_body, "actor": actor}, headers=headers)
        assert r.status_code == 403, f"costs manual accepted {actor!r}: {r.text[:200]}"
        assert _error_code(r.json()) == "human_actor_required", r.text[:200]

    pid = _project_id(code)
    with session_scope() as db:
        db.add(models.PublicationSubmission(project_id=pid, code="SUB-MACHINE",
                                            status="PREPARED",
                                            submission_approval_state=ApprovalState.PENDING))
    for headers, actor in machine_cases:
        r = client.patch(f"{API_PREFIX}/journals/submissions/SUB-MACHINE/record",
                         json={"submitted": True, "submitted_on": "2026-12-18",
                               "reference": "J-REF-1", "actor": actor}, headers=headers)
        assert r.status_code == 403, f"record_submission accepted {actor!r}: {r.text[:200]}"
        assert _error_code(r.json()) == "human_actor_required", r.text[:200]
    with session_scope() as db:
        row = db.query(models.PublicationSubmission).filter_by(code="SUB-MACHINE").one()
        assert str(row.status) == "PREPARED" and row.submitted_manually_on is None


def _submission(project_id: int, code: str) -> None:
    with session_scope() as db:
        db.add(models.PublicationSubmission(project_id=project_id, code=code,
                                            status="PREPARED",
                                            submission_approval_state=ApprovalState.PENDING))


def _project_id(code: str) -> int:
    with session_scope() as db:
        return int(db.query(models.ResearchProject).filter_by(code=code).one().id)


def _record(client, code: str, *, reference: str = "J-REF-42", actor: str = "Meera Krishnan",
            headers: dict | None = None):
    return client.patch(f"{API_PREFIX}/journals/submissions/{code}/record",
                        json={"submitted": True, "submitted_on": "2026-12-18",
                              "reference": reference, "actor": actor},
                        headers=headers or HUMAN)


def test_an_approved_submit_gate_is_consumed_once_and_a_replay_is_refused(client):
    code = _project(client, "CONSUME-1")
    pid = _project_id(code)
    _submission(pid, "SUB-ONE")
    _submission(pid, "SUB-TWO")
    approval_id = _open(client, code, "SUBMIT_PAPER", subject="project", subject_id="P1")
    decided = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                          json={"decision": "APPROVED", "actor": "Meera Krishnan"},
                          headers=HUMAN)
    assert decided.status_code == 200, decided.text

    first = _record(client, "SUB-ONE")
    assert first.status_code == 200, first.text
    assert first.json()["recorded_by"]["actor"] == "Meera Krishnan"
    with session_scope() as db:
        gate = db.get(models.ApprovalRecord, approval_id)
        assert gate.consumed_at is not None, "recording the human submission must consume the gate"
        assert (gate.payload or {}).get("consumed_by_name") == "Meera Krishnan"
        assert (gate.payload or {}).get("consumed_for") == "submission_recorded"
        assert project_service.find_approved(db, pid, ApprovalGate.SUBMIT_PAPER) is None, \
            "a consumed approval can no longer authorise an external transfer"
        consumed_audit = [a for a in db.query(models.AuditLog)
                          .filter_by(entity_type="approval_record", entity_id=str(approval_id))
                          .all() if a.action == "approval.consumed"]
        assert len(consumed_audit) == 1 and str(consumed_audit[0].actor) == "Meera Krishnan"

    replay = _record(client, "SUB-ONE", reference="J-REF-43")
    assert replay.status_code == 409, replay.text
    assert _error_code(replay.json()) == "approval_consumed", replay.text

    second = _record(client, "SUB-TWO", reference="J-REF-44")
    assert second.status_code == 409, second.text
    assert _error_code(second.json()) == "approval_consumed", second.text
    with session_scope() as db:
        first_row = db.query(models.PublicationSubmission).filter_by(code="SUB-ONE").one()
        second_row = db.query(models.PublicationSubmission).filter_by(code="SUB-TWO").one()
        assert first_row.submission_reference == "J-REF-42"
        assert str(second_row.status) == "PREPARED"
        assert second_row.submitted_manually_on is None


def test_an_expired_approved_gate_cannot_authorise_a_submission_or_a_gate_check(client):
    code = _project(client, "EXPIRED-1")
    pid = _project_id(code)
    _submission(pid, "SUB-EXP")
    with session_scope() as db:
        db.add(models.ApprovalRecord(
            project_id=pid, gate=ApprovalGate.SUBMIT_PAPER, subject_type="project",
            subject_id="P1", title="Approved long ago", state=ApprovalState.APPROVED,
            requested_by="Meera Krishnan", decided_at=utc_now() - timedelta(days=2),
            expires_at=utc_now() - timedelta(hours=1),
            payload={"decided_by_name": "Meera Krishnan", "decided_by_kind": "USER"}))
    with session_scope() as db:
        assert project_service.is_approved(db, pid, ApprovalGate.SUBMIT_PAPER) is False, \
            "is_approved must not treat an expired approval as live consent"
    refused = _record(client, "SUB-EXP")
    assert refused.status_code == 409, refused.text
    assert _error_code(refused.json()) == "gate_expired", refused.text
    with session_scope() as db:
        row = db.query(models.PublicationSubmission).filter_by(code="SUB-EXP").one()
        assert str(row.status) == "PREPARED" and row.submitted_manually_on is None


def test_a_gate_from_another_project_cannot_authorise_a_submission(client):
    code_a = _project(client, "XFER-A")
    code_b = _project(client, "XFER-B")
    pid_b = _project_id(code_b)
    _submission(pid_b, "SUB-B1")
    approval_id = _open(client, code_a, "SUBMIT_PAPER", subject="project", subject_id="P1")
    decided = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                          json={"decision": "APPROVED", "actor": "Meera Krishnan"},
                          headers=HUMAN)
    assert decided.status_code == 200, decided.text

    refused = _record(client, "SUB-B1")
    assert refused.status_code == 409, refused.text
    assert _error_code(refused.json()) == "gate_not_approved", refused.text
    with session_scope() as db:
        assert db.get(models.ApprovalRecord, approval_id).consumed_at is None, \
            "a refused cross-project attempt must not consume the other project's approval"
        row = db.query(models.PublicationSubmission).filter_by(code="SUB-B1").one()
        assert str(row.status) == "PREPARED" and row.submitted_manually_on is None


def test_a_gate_bound_to_a_different_submission_cannot_be_reused(client):
    code = _project(client, "SUBJECT-BIND")
    pid = _project_id(code)
    _submission(pid, "SUB-A1")
    _submission(pid, "SUB-A2")
    approval_id = _open(client, code, "SUBMIT_PAPER", subject="submission", subject_id="SUB-A1")
    decided = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                          json={"decision": "APPROVED", "actor": "Meera Krishnan"},
                          headers=HUMAN)
    assert decided.status_code == 200, decided.text

    wrong = _record(client, "SUB-A2")
    assert wrong.status_code == 409, wrong.text
    assert _error_code(wrong.json()) == "gate_subject_mismatch", wrong.text
    with session_scope() as db:
        assert db.get(models.ApprovalRecord, approval_id).consumed_at is None

    right = _record(client, "SUB-A1")
    assert right.status_code == 200, right.text


def test_a_rogue_or_legacy_gate_row_is_denied_by_default(client):
    code = _project(client, "ROGUE-GATE")
    pid = _project_id(code)
    with session_scope() as db:
        rogue = models.ApprovalRecord(
            project_id=pid, gate="MAKE_COFFEE", subject_type="project", subject_id="P1",
            title="Not a declared gate", state=ApprovalState.PENDING,
            requested_by="legacy-import")
        db.add(rogue)
        db.flush()
        rogue_id = int(rogue.id)

    refused = client.post(f"{API_PREFIX}/approvals/{rogue_id}/decision",
                          json={"decision": "APPROVED", "actor": "Meera Krishnan"},
                          headers=HUMAN)
    assert refused.status_code == 409, refused.text
    assert _error_code(refused.json()) == "unknown_gate", refused.text

    with pytest.raises(ValueError), session_scope() as db:
        project_service.decide_approval(db, rogue_id, approve=True,
                                        decided_by="Meera Krishnan", actor_kind="USER")
    with session_scope() as db:
        assert str(db.get(models.ApprovalRecord, rogue_id).state) == ApprovalState.PENDING.value
        assert project_service.is_approved(db, pid, "MAKE_COFFEE") is False


def test_a_configured_operator_name_is_the_only_human_signature(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'operator.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "operator.db",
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
        operator_name="Meera Krishnan",
    )
    settings.ensure_dirs()
    app = create_app(settings=settings)

    def _session(request: Request):
        with session_scope() as db:
            request.state.db_session = db
            yield db

    app.dependency_overrides[deps.db_session] = _session
    try:
        with TestClient(app) as c:
            c.headers.update(HUMAN)
            code = _project(c, "OP-ONLY")
            approval_id = _open(c, code, "FINAL_THESIS", subject_id="operator")

            imposter = c.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                              json={"decision": "APPROVED", "actor": "Rohan Iyer"},
                              headers={"X-Actor": "Rohan Iyer", "X-Actor-Kind": "USER"})
            assert imposter.status_code == 403, imposter.text
            assert _error_code(imposter.json()) == "human_actor_required", imposter.text
            assert _state(approval_id)[0] == ApprovalState.PENDING.value

            operator = c.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                              json={"decision": "APPROVED", "actor": " meera   krishnan "},
                              headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"})
            assert operator.status_code == 200, operator.text
            assert operator.json()["decided_by"] == "meera krishnan"
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved
