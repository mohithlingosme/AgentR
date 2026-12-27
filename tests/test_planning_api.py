"""Topic discovery and the research protocol, tested through HTTP rather than in the service layer.

These two endpoints are where §5 and §6 of the brief become observable: *"at least 10 scored research
topics"* and *"generate a research protocol … the user must be able to approve or edit it."* The
promises worth pinning are not the happy paths — they are the two failure modes that would make the
feature a lie. First, a floor of ten candidates has to be reachable from a project's own rows, and
every candidate has to say where it came from, because ten invented topics would satisfy the number
while destroying the point. Second, the machine/human split: an agent may generate a candidate list
and a protocol draft, but it may not choose a topic, promote one to a research question, edit the
method, or approve the plan. Those four refusals are asserted by ``error.code`` and by the stored row
afterwards, so a refusal that half-writes is caught too.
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
from legalresearch.planning import protocol as protocol_service

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
MACHINE = {"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"}


@pytest.fixture
def env(tmp_path):
    """A throwaway database behind an offline, paid-API-disabled app."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'planning.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "planning.db",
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
        "code": "PLANNING-TEST",
    })
    assert r.status_code == 201, r.text
    code = r.json()["project"]["code"]
    thesis = client.patch(f"{API_PREFIX}/projects/{code}", json={
        "thesis_statement": "Agency doctrine stretches but does not break when the actor is a model.",
        "actor": "Meera Krishnan"}, headers=HUMAN)
    assert thesis.status_code == 200, thesis.text
    return code


@pytest.fixture
def topics(client, project):
    """A generated, persisted candidate list — the state a researcher actually opens the tab in."""
    r = client.post(f"{API_PREFIX}/projects/{project}/topics/generate",
                    json={"persist": True}, headers=MACHINE)
    assert r.status_code == 200, r.text
    return r.json()


def err_code(response) -> str:
    body = response.json()
    assert "error" in body, f"expected the error envelope, got {body}"
    return str(body["error"]["code"])


def audit_rows(action=None):
    with session_scope() as db:
        stmt = db.query(models.AuditLog)
        if action:
            stmt = stmt.filter(models.AuditLog.action == action)
        return [{"action": r.action, "actor": r.actor, "kind": r.actor_kind,
                 "after": dict(r.after or {})} for r in stmt.order_by(models.AuditLog.id).all()]


def post(client, path, json=None, headers=None):
    return client.post(f"{API_PREFIX}{path}", json=json or {}, headers=headers)


def generate(client, ident, *, headers=None, **body):
    return post(client, f"/projects/{ident}/topics/generate", body, headers)


# ------------------------------------------------------------------------ the candidate floor


def test_ten_candidates_come_from_the_projects_own_rows(client, project):
    """The floor must be met by a project with nothing but its own metadata — no invented literature."""
    r = generate(client, project, headers=MACHINE, persist=True, note="first pass")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["floor"] == 10
    assert body["candidate_count"] >= body["floor"], body["candidate_count"]
    assert body["floor_met"] is True
    assert len(body["candidates"]) == body["candidate_count"]

    for cand in body["candidates"]:
        assert cand["origin"], f"{cand['working_title']!r} does not say where it came from"
        assert cand["basis"], "a candidate with no record behind it is an invented topic"
        assert set(cand["scores"]) == set(body["rubric_weights"])
        for key, sub in cand["scores"].items():
            assert 0.0 <= float(sub["value"]) <= 5.0, (key, sub)
            assert sub["inputs"], f"{key} is a number with no stated derivation"
        assert 0.0 <= cand["composite"] <= 5.0
        assert any("not" in lim.lower() for lim in cand["limitations"]), cand["limitations"]

    # Ranked, and the ranking is the composite rather than a narrative claim.
    assert [c["rank"] for c in body["candidates"]] == list(range(1, len(body["candidates"]) + 1))
    composites = [c["composite"] for c in body["candidates"]]
    assert composites == sorted(composites, reverse=True)


def test_the_floor_survives_a_project_with_only_a_title(client):
    """No keywords, no comparators, no profile: the project statement alone must fill the floor."""
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Liability for Algorithmic Credit Scoring in Indian Consumer Lending",
        "code": "BARE-TOPIC-TEST",
    })
    assert r.status_code == 201, r.text
    code = r.json()["project"]["code"]
    body = generate(client, code, headers=MACHINE, persist=True).json()
    assert body["floor_met"] is True, body["candidate_count"]
    assert body["candidate_count"] >= 10
    for cand in body["candidates"]:
        assert cand["origin"], cand["working_title"]
        assert cand["basis"], cand["working_title"]
    origins = {c["origin"] for c in body["candidates"]}
    assert "signal_derived_framing" in origins, origins


def test_generation_stores_and_reruns_without_duplicating(client, project, topics):
    listed = client.get(f"{API_PREFIX}/projects/{project}/topics").json()
    assert listed["count"] == topics["candidate_count"]
    assert listed["tally"]["count"] == topics["candidate_count"]
    assert listed["floor"] == 10
    assert listed["statuses_allowed"], "the client needs the vocabulary to filter on"
    assert listed["rubric"] == topics["rubric_weights"]

    again = generate(client, project, headers=MACHINE, persist=True).json()
    after = client.get(f"{API_PREFIX}/projects/{project}/topics").json()
    assert after["count"] == listed["count"], (
        "a re-run updates each candidate in place; it must not stack a second copy of the list")
    assert {t["working_title"] for t in after["topics"]} == {
        c["working_title"] for c in topics["candidates"]}
    assert again["stored"]
    assert {t["code"] for t in after["topics"]} == {t["code"] for t in listed["topics"]}


def test_persist_false_leaves_the_database_alone(client, project):
    r = generate(client, project, headers=MACHINE, persist=False)
    assert r.status_code == 200, r.text
    assert r.json()["stored"] == []
    assert client.get(f"{API_PREFIX}/projects/{project}/topics").json()["count"] == 0


def test_researcher_topics_are_kept_as_researcher_input(client, project):
    mine = "Whether a lending agent's logs satisfy the record-keeping rules it operates under"
    r = generate(client, project, headers=HUMAN, persist=True,
                 candidates=[{"working_title": mine,
                              "problem_statement": "Attribution depends on what the operator kept.",
                              "friction_type": "institutional",
                              "basis": ["researcher-notebook"]}],
                 note="from the reading list")
    assert r.status_code == 200, r.text
    stored = {c["working_title"]: c for c in r.json()["candidates"]}
    assert mine in stored
    assert stored[mine]["origin"] == "researcher_input"
    assert "researcher-notebook" in stored[mine]["basis"]
    assert any("researcher" in lim.lower() for lim in stored[mine]["limitations"]), (
        "a hand-entered topic must not borrow a derived topic's provenance silently")


def test_a_generated_candidate_is_not_sold_as_a_finding(client, topics, project):
    joined = " ".join([topics["note"], client.get(
        f"{API_PREFIX}/projects/{project}/topics").json()["note"]]).lower()
    assert "not a claim" in joined
    assert "unexamined" in joined or "original" in joined, joined


# --------------------------------------------------------------------- the human-only decisions


def test_topic_list_is_readable_before_anyone_decides(client, project, topics):
    code = client.get(f"{API_PREFIX}/projects/{project}/topics").json()["topics"][0]["code"]
    one = client.get(f"{API_PREFIX}/projects/{project}/topics/{code}")
    assert one.status_code == 200, one.text
    row = one.json()["topic"]
    assert row["status"] == "PROPOSED"
    assert not row["decided_by"], "nothing may be decided without a person"
    assert row["promoted_question_id"] is None
    assert row["model_used"].startswith("api:deterministic")
    assert set(one.json()["decision_effects"]) == {"approved", "rejected"}
    assert client.get(f"{API_PREFIX}/projects/{project}/topics/TOP-9999").status_code == 404


def test_an_agent_may_not_choose_a_topic(client, project, topics):
    code = client.get(f"{API_PREFIX}/projects/{project}/topics").json()["topics"][0]["code"]

    refused = post(client, f"/projects/{project}/topics/{code}/decision",
                   {"approve": True, "actor": "agent-7"}, headers=MACHINE)
    assert refused.status_code == 403, refused.text
    assert err_code(refused) == "refused_by_policy"
    assert "authorial" in refused.json()["error"]["message"].lower()

    row = client.get(f"{API_PREFIX}/projects/{project}/topics/{code}").json()["topic"]
    assert row["status"] == "PROPOSED", "a refusal must not half-apply the decision"
    assert not row["decided_by"]
    assert not audit_rows("topic.decided"), "a refused decision is not a decision"

    # A human name insisting it is a bot stays a bot.
    insist = post(client, f"/projects/{project}/topics/{code}/decision",
                  {"approve": True, "actor": "Meera Krishnan"},
                  headers={"X-Actor": "Meera Krishnan", "X-Actor-Kind": "AGENT"})
    assert insist.status_code == 403, insist.text

    # And an unnamed caller has no signature to hold to account.
    anonymous = post(client, f"/projects/{project}/topics/{code}/decision", {"approve": True})
    assert anonymous.status_code in (403, 422), anonymous.text


def test_a_human_decision_writes_the_topic_and_the_gate_together(client, project, topics):
    codes = [t["code"] for t in client.get(
        f"{API_PREFIX}/projects/{project}/topics").json()["topics"][:2]]
    take, drop = codes

    ok = post(client, f"/projects/{project}/topics/{take}/decision",
              {"approve": True, "actor": "Meera Krishnan",
               "note": "closest to the recorded gap"}, headers=HUMAN)
    assert ok.status_code == 200, ok.text
    decided = ok.json()
    assert decided["gate"] == "TOPIC_SELECTION"
    assert decided["signer"] == {"actor": "Meera Krishnan", "kind": "USER"}
    assert decided["topic"]["status"] == "APPROVED"
    assert decided["topic"]["decided_by"] == "Meera Krishnan"
    assert decided["topic"]["decision_note"] == "closest to the recorded gap"
    assert "promoted to a research question" in decided["effect"]
    assert "not a finding" in decided["effect"]

    no = post(client, f"/projects/{project}/topics/{drop}/decision",
              {"approve": False, "actor": "Meera Krishnan",
               "note": "the corpus already answers it"}, headers=HUMAN)
    assert no.status_code == 200, no.text
    assert no.json()["topic"]["status"] == "REJECTED"
    assert no.json()["topic"]["working_title"]

    tally = client.get(f"{API_PREFIX}/projects/{project}/topics").json()["tally"]["by_status"]
    assert tally["APPROVED"] == 1 and tally["REJECTED"] == 1, tally
    assert tally["PROPOSED"] == topics["candidate_count"] - 2, (
        "deciding two candidates leaves the rest untouched, not deleted")
    assert client.get(f"{API_PREFIX}/projects/{project}/topics",
                      params={"status": "approved"}).json()["count"] == 1

    gates = [a for a in client.get(f"{API_PREFIX}/projects/{project}/approvals").json()["approvals"]
             if a["gate"] == "TOPIC_SELECTION"]
    assert len(gates) == 2, gates
    assert {a["state"] for a in gates} == {"APPROVED", "REJECTED"}, gates
    assert {a["payload"]["decided_by_name"] for a in gates} == {"Meera Krishnan"}
    assert all(a["subject_type"] == "topic_candidate" for a in gates)

    rows = audit_rows("topic.decided")
    assert len(rows) == 2, rows
    assert all(r["kind"] == "USER" and r["actor"] == "Meera Krishnan" for r in rows)


def test_promotion_needs_an_approved_topic_and_a_person(client, project, topics):
    code = client.get(f"{API_PREFIX}/projects/{project}/topics").json()["topics"][0]["code"]

    early = post(client, f"/projects/{project}/topics/{code}/promote",
                 {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert early.status_code == 403, early.text
    assert "approve" in early.json()["error"]["message"].lower()
    assert client.get(f"{API_PREFIX}/projects/{project}/questions").json()["count"] == 0

    machine = post(client, f"/projects/{project}/topics/{code}/promote",
                   {"actor": "pipeline-3"}, headers=MACHINE)
    assert machine.status_code == 403, machine.text
    assert client.get(f"{API_PREFIX}/projects/{project}/questions").json()["count"] == 0

    post(client, f"/projects/{project}/topics/{code}/decision",
         {"approve": True, "actor": "Meera Krishnan"}, headers=HUMAN)
    out = post(client, f"/projects/{project}/topics/{code}/promote",
               {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert out.status_code == 200, out.text
    body = out.json()
    assert body["status"] == "promoted"
    assert body["topic"] == code
    assert body["question"].startswith("RQ-"), body["question"]

    questions = client.get(f"{API_PREFIX}/projects/{project}/questions").json()["questions"]
    assert [q["code"] for q in questions] == [body["question"]]
    row = questions[0]
    topic = client.get(f"{API_PREFIX}/projects/{project}/topics/{code}").json()["topic"]
    assert row["question"] == topic["working_title"]
    assert code in row["rationale"] and "Promoted from topic" in row["rationale"], row["rationale"]
    assert topic["promoted_question_id"] == body["question_id"]
    assert audit_rows("topic.promoted")[-1]["kind"] == "USER"

    summary = client.get(f"{API_PREFIX}/projects/{project}/planning/summary").json()
    assert summary["topics"]["floor"] == 10
    assert summary["topics"]["floor_met"] is True
    assert summary["topics"]["by_status"]["APPROVED"] == 1
    assert summary["questions"] == 1
    assert summary["protocol"] is None


# --------------------------------------------------------------------------- the protocol


def test_protocol_has_the_fifteen_fields_and_stays_pending(client, project):
    empty = client.get(f"{API_PREFIX}/projects/{project}/protocol").json()
    assert empty["status"] == "none"
    assert empty["protocol"] is None
    assert len(empty["field_order"]) == 15
    assert "protocol/generate" in empty["how_to_start"]

    r = post(client, f"/projects/{project}/protocol/generate", {"actor": "agent-7"}, headers=MACHINE)
    assert r.status_code == 200, r.text
    body = r.json()
    proto = body["protocol"]
    assert body["gate"] == "RESEARCH_PROTOCOL"
    assert proto["code"].startswith("PRO-")
    assert proto["version"] == 1
    assert proto["state"] == "PENDING", "generation may not approve its own plan"
    assert proto["is_current"] is True
    assert proto["field_order"] == protocol_service.FIELD_NAMES
    assert list(proto["fields"]) == protocol_service.FIELD_NAMES, "the contract is fifteen fields, in order"
    assert not proto["approved_by"]
    assert proto["settled_only_by_human"] is True
    assert proto["generated_by"].endswith(":AGENT")
    assert proto["filled"] == 15 - len(proto["missing_fields"])
    assert any("approval is a human act" in lim for lim in proto["limitations"])

    for name, entry in proto["fields"].items():
        assert entry["label"] == protocol_service.FIELD_LABELS[name]
        assert entry["state"] in {"derived", "needs_input"}, (name, entry["state"])
        if entry["state"] == "needs_input":
            assert entry["why_empty"], f"{name} is blank without saying why"
        else:
            assert entry["value"].strip(), f"{name} claims to be derived but is empty"
            assert entry["basis"], f"{name} is derived from nothing"
    assert proto["missing_fields"] == [
        n for n in proto["field_order"] if proto["fields"][n]["state"] == "needs_input"]

    # The fields describe rows that exist, in words the platform can prove.
    assert "India" in proto["fields"]["jurisdictions_and_comparators"]["value"]
    assert "Singapore" in proto["fields"]["jurisdictions_and_comparators"]["value"]
    assert "disabled" in proto["fields"]["source_plan"]["value"].lower(), (
        "paid providers are off here; the protocol has to say so")
    assert "test, not to assert" in proto["fields"]["hypothesis"]["label"]
    hypo = proto["fields"]["hypothesis"]["value"].lower()
    assert "a hypothesis to test" in hypo and "has yet established it" in hypo, (
        "the stored thesis must be framed as unproven, never as a conclusion")

    gate = [a for a in client.get(f"{API_PREFIX}/projects/{project}/approvals").json()["approvals"]
            if a["gate"] == "RESEARCH_PROTOCOL"]
    assert len(gate) == 1 and gate[0]["state"] == "PENDING", gate
    assert gate[0]["subject_id"] == proto["code"]


def test_the_protocol_quotes_the_profile_split_as_the_researchers_own_words(client, project):
    """§5.1 fields have to reach the plan, labelled as stated by the researcher (§5.1/§5.2).

    The project's own jurisdiction rows stay authoritative; what the profile adds is a starting
    scope, and each added line names the profile as its basis so a reader can tell the two apart.
    """
    saved = client.put(f"{API_PREFIX}/profile", json={
        "primary_jurisdictions": ["South Africa"],
        "comparator_jurisdictions": ["EU"],
        "languages": ["English", "Portuguese"],
        "skills": ["comparative method", "quantitative content analysis"],
        "database_access": ["Juta's Law", "Manupatra"],
        "hardware_constraints": ["16 GB laptop, no GPU"],
        "model_constraints": ["local models only"],
        "objectives": {"policy_impact": {"priority": 8, "note": "a consultation response"}},
        "actor": "Meera Krishnan",
    })
    assert saved.status_code == 200, saved.text

    generated = client.post(f"{API_PREFIX}/projects/{project}/protocol/generate",
                            json={"actor": "Meera Krishnan"})
    assert generated.status_code == 200, generated.text
    proto = generated.json()["protocol"]
    fields = proto["fields"]

    juris = fields["jurisdictions_and_comparators"]
    assert "South Africa" in juris["value"] and "EU" in juris["value"], juris["value"]
    assert "Researcher's stated primary jurisdictions" in juris["value"]
    assert "profile:primary_jurisdictions" in juris["basis"]
    assert "profile:comparator_jurisdictions" in juris["basis"]
    assert "profile:jurisdictions" not in juris["basis"], (
        "the computed union restates the split, so it is not attributed a second time")

    scope = fields["scope_and_exclusions"]
    assert "South Africa" in scope["value"] and "profile:primary_jurisdictions" in scope["basis"]

    method = fields["methodology"]
    assert "Portuguese" in method["value"] and "profile:languages" in method["basis"]
    assert "quantitative content analysis" in method["value"]
    assert "profile:skills" in method["basis"]
    assert "default screen excludes non-English" in method["value"], (
        "a stated language has to be read against the screen that would drop those sources")

    objectives = fields["objectives"]
    assert "Researcher's stated purpose" in objectives["value"], objectives["value"]
    assert "Change how a rule is applied or written (priority 8/10)" in objectives["value"]
    assert "a consultation response" in objectives["value"]
    assert "profile:objective:policy_impact" in objectives["basis"]

    timeline = fields["timeline_and_stages"]
    for fragment, basis in (("Juta's Law", "profile:database_access"),
                            ("no GPU", "profile:hardware_constraints"),
                            ("local models only", "profile:model_constraints")):
        assert fragment in timeline["value"], (fragment, timeline["value"])
        assert basis in timeline["basis"], (basis, timeline["basis"])


def test_an_unset_profile_adds_nothing_to_the_protocol(client, project):
    """The honest negative: no stated field, no invented attribution."""
    proto = client.post(f"{API_PREFIX}/projects/{project}/protocol/generate",
                        json={"actor": "Meera Krishnan"}).json()["protocol"]
    fields = proto["fields"]
    bases = {str(b) for entry in fields.values() for b in entry["basis"]}
    from legalresearch.services import profile as profile_service

    stated = {f"profile:{key}" for key, _, _ in profile_service.LIST_FIELDS}
    assert not bases & stated, bases & stated
    assert not [b for b in bases if b.startswith("profile:objective:")], bases
    assert "Researcher's stated" not in fields["jurisdictions_and_comparators"]["value"]
    assert "Researcher's stated purpose" not in fields["objectives"]["value"]


def test_a_flat_jurisdiction_list_is_still_read_when_the_split_was_never_filled(client, project):
    """Older installations wrote one list; the plan must keep quoting it rather than lose the fact."""
    client.put(f"{API_PREFIX}/profile", json={"jurisdictions": ["Malaysia"],
                                              "actor": "Meera Krishnan"})
    fields = client.post(f"{API_PREFIX}/projects/{project}/protocol/generate",
                         json={"actor": "Meera Krishnan"}).json()["protocol"]["fields"]
    juris = fields["jurisdictions_and_comparators"]
    assert "Malaysia" in juris["value"], juris["value"]
    assert "profile:jurisdictions" in juris["basis"]
    assert "profile:primary_jurisdictions" not in juris["basis"]


def test_an_approved_topic_becomes_the_protocols_research_question(client, project, topics):
    """Promotion is human-only; the protocol must still say what the approved topic asks."""
    assert topics["floor_met"] is True
    first = client.get(f"{API_PREFIX}/projects/{project}/topics").json()["topics"][0]
    decided = client.post(f"{API_PREFIX}/projects/{project}/topics/{first['code']}/decision",
                          json={"approve": True, "actor": "Meera Krishnan"}, headers=HUMAN)
    assert decided.status_code == 200, decided.text
    proto = post(client, f"/projects/{project}/protocol/generate",
                 {"actor": "agent-7"}, headers=MACHINE).json()["protocol"]

    questions = proto["fields"]["research_questions"]
    assert questions["state"] == "derived"
    assert first["working_title"][:60] in questions["value"]
    assert first["code"] in questions["basis"]
    assert proto["fields"]["objectives"]["state"] == "derived"
    assert proto["fields"]["objectives"]["basis"]


def test_protocol_markdown_shows_every_field_and_names_every_blank(client, project):
    proto = post(client, f"/projects/{project}/protocol/generate",
                 {"actor": "Meera Krishnan"}, headers=HUMAN).json()["protocol"]
    r = client.get(f"{API_PREFIX}/projects/{project}/protocol/markdown")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 1 and body["code"] == proto["code"]
    assert body["chars"] == len(body["markdown"])
    md = body["markdown"]
    for name in protocol_service.FIELD_NAMES:
        assert protocol_service.FIELD_LABELS[name] in md, name
    if proto["missing_fields"]:
        assert "Needs the researcher's input" in md
        for name in proto["missing_fields"]:
            assert name in proto["fields"] and proto["fields"][name]["why_empty"]
    assert "Approving this protocol is a human act" in md


def test_the_machine_may_draft_a_protocol_but_not_shape_it(client, project):
    code = post(client, f"/projects/{project}/protocol/generate",
                {"actor": "agent-7"}, headers=MACHINE).json()["protocol"]["code"]

    edited = client.patch(f"{API_PREFIX}/projects/{project}/protocol/{code}", json={
        "fields": {"methodology": "an agent rewrote the method"},
        "actor": "agent-7"}, headers=MACHINE)
    assert edited.status_code == 403, edited.text
    assert "accountable" in edited.json()["error"]["message"].lower()

    approved = post(client, f"/projects/{project}/protocol/{code}/approve",
                    {"approve": True, "actor": "agent-7"}, headers=MACHINE)
    assert approved.status_code == 403, approved.text
    assert err_code(approved) == "refused_by_policy"

    current = client.get(f"{API_PREFIX}/projects/{project}/protocol").json()["protocol"]
    assert current["code"] == code and current["version"] == 1
    assert current["state"] == "PENDING", "a protocol that approves itself is not a control"
    assert current["fields"]["methodology"]["value"] != "an agent rewrote the method"
    assert len(client.get(f"{API_PREFIX}/projects/{project}/protocol/history").json()["versions"]) == 1
    assert not audit_rows("protocol.edited")


def test_a_human_edit_becomes_a_new_version_the_old_one_still_shows(client, project):
    first = post(client, f"/projects/{project}/protocol/generate",
                 {"actor": "Meera Krishnan"}, headers=HUMAN).json()["protocol"]
    blank = next((n for n in protocol_service.FIELD_NAMES
                  if first["fields"][n]["state"] == "needs_input"), "methodology")

    r = client.patch(f"{API_PREFIX}/projects/{project}/protocol/{first['code']}", json={
        "fields": {blank: "Doctrinal reading of the captured text, then functionalist comparison.",
                   "not_a_protocol_field": "ignored, and said so"},
        "actor": "Meera Krishnan", "note": "narrowed to the recorded material"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    second = r.json()["protocol"]

    assert r.json()["supersedes"] == first["code"]
    assert r.json()["rejected_keys"] == ["not_a_protocol_field"], (
        "an unrecognised key is listed back, never quietly accepted or dropped")
    assert second["version"] == 2 and second["is_current"] is True
    assert second["code"] != first["code"]
    assert second["state"] == "PENDING", "an edit reopens the decision; it does not settle it"
    assert second["fields"][blank]["state"] == "human_written"
    assert "edited_by:Meera Krishnan" in second["fields"][blank]["basis"]
    assert second["fields"][blank]["value"].startswith("Doctrinal reading")
    assert blank not in second["missing_fields"]
    assert any("human edits" in lim and blank in lim for lim in second["limitations"])
    assert second["filled"] > first["filled"] or blank not in second["missing_fields"]

    history = client.get(f"{API_PREFIX}/projects/{project}/protocol/history").json()["versions"]
    assert [v["version"] for v in history] == [2, 1]
    assert history[1]["code"] == first["code"] and history[1]["is_current"] is False
    assert not history[0]["approved_by"]
    assert f"protocol:{first['code']}" in second["source_records"], (
        "the new version records the version it replaced")

    # An edit with nothing recognisable in it is refused, not stored as a blank version.
    junk = client.patch(f"{API_PREFIX}/projects/{project}/protocol/{second['code']}",
                        json={"fields": {"whatever": "text"}, "actor": "Meera Krishnan"}, headers=HUMAN)
    assert junk.status_code == 400, junk.text
    assert err_code(junk) == "invalid_value"
    assert len(client.get(f"{API_PREFIX}/projects/{project}/protocol/history").json()["versions"]) == 2


def test_a_human_approval_settles_the_gate_and_starts_nothing(client, project):
    code = post(client, f"/projects/{project}/protocol/generate",
                {"actor": "Meera Krishnan"}, headers=HUMAN).json()["protocol"]["code"]
    r = post(client, f"/projects/{project}/protocol/{code}/approve",
             {"approve": True, "actor": "Meera Krishnan",
              "note": "this is the plan I will be answerable for"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "approved"
    assert body["protocol"]["state"] == "APPROVED"
    assert body["protocol"]["approved_by"] == "Meera Krishnan"
    assert body["protocol"]["approved_at"]
    assert "nothing is run" in body["protocol"]["effect_of_approving"]
    assert "does not authorise a paid call" in body["protocol"]["does_not_do"]

    gate = [a for a in client.get(f"{API_PREFIX}/projects/{project}/approvals").json()["approvals"]
            if a["gate"] == "RESEARCH_PROTOCOL"]
    assert len(gate) == 1 and gate[0]["state"] == "APPROVED", gate

    # Approving a protocol is not a licence to spend or to run.
    budget = client.get(f"{API_PREFIX}/projects/{project}/costs").json()["budget"]
    assert budget["spent_inr"] == 0.0 and budget["paid_api_spent_inr"] == 0.0
    assert budget["paid_apis_enabled"] is False
    assert client.get(f"{API_PREFIX}/projects/{project}/runs").json()["runs"] == []

    rejected = post(client, f"/projects/{project}/protocol/{code}/approve",
                    {"approve": False, "actor": "Meera Krishnan", "note": "scope is too wide"},
                    headers=HUMAN)
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["protocol"]["state"] == "REJECTED"

    # The changed mind must not leave the two views of the decision disagreeing.
    gates = [a for a in client.get(f"{API_PREFIX}/projects/{project}/approvals").json()["approvals"]
             if a["gate"] == "RESEARCH_PROTOCOL" and a["subject_id"] == code]
    assert [g["state"] for g in gates] == ["REJECTED", "APPROVED"], (
        "the newest record carries the current verdict; the first decision keeps its own row")
    assert gates[0]["payload"]["reconsidered"] is True
    assert gates[0]["payload"]["superseded_verdict"] == "APPROVED"
    assert gates[1]["payload"]["decided_by_name"] == "Meera Krishnan"


def test_generating_twice_supersedes_the_first_draft(client, project):
    a = post(client, f"/projects/{project}/protocol/generate",
             {"actor": "Meera Krishnan"}, headers=HUMAN).json()["protocol"]
    b = post(client, f"/projects/{project}/protocol/generate",
             {"actor": "Meera Krishnan"}, headers=HUMAN).json()["protocol"]
    assert (a["version"], b["version"]) == (1, 2)
    assert b["is_current"] is True
    current = client.get(f"{API_PREFIX}/projects/{project}/protocol").json()["protocol"]
    assert current["code"] == b["code"]
    versions = client.get(f"{API_PREFIX}/projects/{project}/protocol/history").json()["versions"]
    assert [v["is_current"] for v in versions] == [True, False], (
        "exactly one version is the plan of record")

    summary = client.get(f"{API_PREFIX}/projects/{project}/planning/summary").json()
    assert summary["protocol"] == {"code": b["code"], "version": 2, "state": "PENDING",
                                   "missing_fields": b["missing_fields"], "fields_total": 15}


def test_protocol_refusals_use_the_error_envelope(client, project):
    assert err_code(client.get(f"{API_PREFIX}/projects/{project}/protocol/PRO-9999/markdown")
                    ) == "not_found"
    missing = client.patch(f"{API_PREFIX}/projects/{project}/protocol/PRO-9999",
                           json={"fields": {"methodology": "text"}, "actor": "Meera Krishnan"},
                           headers=HUMAN)
    assert missing.status_code == 400, missing.text
    assert err_code(missing) == "invalid_value"
    assert "protocol" in missing.json()["error"]["message"].lower()


def test_bad_planning_requests_are_cleanly_refused(client, project):
    assert client.get(f"{API_PREFIX}/projects/{project}/topics").json()["count"] == 0
    assert client.get(f"{API_PREFIX}/projects/NOTHING-HERE/topics").status_code == 404
    assert client.post(f"{API_PREFIX}/projects/{project}/topics/generate",
                       json={"persist": True, "surprise": 1}).status_code == 422
    assert client.post(f"{API_PREFIX}/projects/{project}/topics/TOP-0001/decision",
                       json={"approve": True, "actor": ""}).status_code == 422, (
        "a route that needs a named person cannot accept an empty one")
    assert client.post(f"{API_PREFIX}/projects/{project}/protocol/generate",
                       json={"actor": "Meera Krishnan"}, headers=HUMAN).status_code == 200
    assert client.patch(f"{API_PREFIX}/projects/{project}/protocol/PRO-0001",
                        json={"fields": {}, "actor": "Meera Krishnan"},
                        headers=HUMAN).status_code == 422, "an empty edit body is rejected outright"
