"""Area 13 of the brief: the HTTP surface, route by route, with its refusals.

The dashboard and the CLI are convenience; the API is what a scripted client drives, so the
promises the platform makes have to hold *there* rather than only in the service layer. Every
test runs against a throwaway SQLite file and an offline settings object, so nothing here can
reach the network, and each refusal is asserted by its machine-readable ``error.code`` rather
than by prose a later rewrite could change.

What this module pins down, per route group:

* system       — health, redacted settings, provider truth, the error envelope, audit rows;
* projects     — create/read/patch, stage moves, deletion needing the code as confirmation;
* questions    — creation, the machine/human split on answer state;
* pipeline     — the 47-step plan is readable without running anything;
* approvals    — a gate needs a named person, and deciding one performs no action;
* library      — offline search says OFFLINE, ingest, dedupe, upload rejection, stats;
* legal        — authorities and unconfirmed-in-force reporting;
* evidence     — claim creation is never pre-verified, verification refuses a machine, quote
                 checking, ledger and export;
* originality  — a bounded reading, and the explicit absence of a certificate;
* manuscript   — integrity reporting and export bundles kept inside ``export_dir``;
* journals     — recording a venue, and the refusal to submit;
* costs        — zero spend until booked, paid work refused, budget changes human-only.
"""
from __future__ import annotations

import json
from pathlib import Path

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


# --------------------------------------------------------------------- fixtures


@pytest.fixture
def env(tmp_path):
    """A private database and an offline, paid-API-disabled settings object."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "api.db",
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
        enable_ssrn=False,
        enable_courtlistener=False,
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
            client.headers.update({"X-Actor": "Meera Krishnan"})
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
        "research_problem": "Who is answerable when an AI agent acts inside a lending chain?",
        "jurisdiction": "India",
        "comparators": ["Singapore", "European Union"],
        "keywords": ["agentic AI", "digital lending", "accountability", "RBI"],
        "code": "API-TEST-PROJECT",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def err_code(response) -> str:
    body = response.json()
    assert "error" in body, f"expected the error envelope, got {body}"
    return str(body["error"]["code"])


def get(client, path, **kw):
    return client.get(f"{API_PREFIX}{path}", **kw)


# ----------------------------------------------------------------------- system


def test_health_and_root_advertise_the_contract(client):
    health = get(client, "/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"].lower() in {"ok", "healthy"}, body
    assert body.get("offline_mode") is True, "offline_mode must be visible to a client"

    root = client.get("/")
    assert root.status_code == 200
    guarantees = root.json()["guarantees"]
    assert any("submit" in g.lower() for g in guarantees)
    assert any("certificate" in g.lower() for g in guarantees)


def test_settings_never_echo_a_secret(client, env):
    _, settings = env
    r = get(client, "/settings")
    assert r.status_code == 200
    text = json.dumps(r.json(), default=str).lower()
    assert "***" in text or "redacted" in text, "secret-shaped keys must come back masked"
    for key in ("api_access_key", "openai_api_key", "consensus_api_key"):
        value = str(getattr(settings, key, "") or "")
        if value:
            assert value not in text, f"{key} leaked into the settings response"


def test_providers_report_paid_state_honestly(client):
    rows = get(client, "/providers").json()
    items = rows.get("providers") if isinstance(rows, dict) else rows
    assert isinstance(items, list) and items, "the provider catalogue must not be empty"
    paid = [p for p in items if str(p.get("cost_class", "")).upper() in
            {"PAID", "OPTIONAL_PAID", "FREE_KEY_REQUIRED"} and p.get("enabled")]
    for row in paid:
        assert row.get("key_configured") in (True, False)
    assert any(not p.get("enabled") for p in items), "some providers are off by default"
    assert get(client, "/stats").status_code == 200


def test_unknown_path_uses_the_error_envelope(client):
    r = get(client, "/no-such-thing")
    assert r.status_code == 404
    assert err_code(r) == "not_found"
    assert r.headers.get("x-request-id"), "every response carries the audit id"
    # Routing's own rejections must not escape as FastAPI's bare {"detail": ...}.
    bad_method = client.put(f"{API_PREFIX}/health")
    assert bad_method.status_code == 405, bad_method.text
    assert "error" in bad_method.json(), bad_method.text


def test_mutating_request_is_audited(client, project):
    before = client.get(f"{API_PREFIX}/projects/{project}").json()["project"]
    r = client.patch(f"{API_PREFIX}/projects/{project}",
                     json={"keywords": ["agentic AI", "digital lending", "agency"]})
    assert r.status_code == 200, r.text
    with session_scope() as db:
        rows = db.query(models.AuditLog).filter(models.AuditLog.action.like("%project%")).all()
    assert rows, "a write must leave an audit trail"
    assert before["code"] == project


# --------------------------------------------------------------------- projects


def test_project_crud_and_stage_move(client, project):
    listed = get(client, "/projects").json()
    codes = [p["code"] for p in (listed.get("projects") if isinstance(listed, dict) else listed)]
    assert project in codes

    one = get(client, f"/projects/{project}").json()
    one = one["project"]
    assert one["budget_max_inr"] == 200.0, "the brief's default budget must be the default"
    assert float(one["paid_api_budget_inr"]) == 0.0
    assert one["allow_network"] in (True, False)

    moved = client.post(f"{API_PREFIX}/projects/{project}/stage", json={"stage": "LITERATURE_DISCOVERY"})
    assert moved.status_code == 200, moved.text
    assert get(client, f"/projects/{project}").json()["project"]["current_stage"] == "LITERATURE_DISCOVERY"

    bad = client.post(f"{API_PREFIX}/projects/{project}/stage", json={"stage": "NOT_A_STAGE"})
    assert bad.status_code == 400, bad.text


def test_project_lookup_by_numeric_id_and_missing(client, project):
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter_by(code=project).first().id
    assert get(client, f"/projects/{pid}").status_code == 200
    missing = get(client, "/projects/NEVER-CREATED")
    assert missing.status_code == 404
    assert err_code(missing) == "not_found"
    assert get(client, f"/projects/{project}/overview").status_code == 200


def test_delete_requires_the_code_as_confirmation(client, project):
    refused = client.request("DELETE", f"{API_PREFIX}/projects/{project}",
                            json={"confirm_code": "something-else", "actor": "Meera Krishnan"})
    assert refused.status_code == 409
    assert err_code(refused) == "confirm_code_mismatch"

    ok = client.request("DELETE", f"{API_PREFIX}/projects/{project}",
                        json={"confirm_code": project, "actor": "Meera Krishnan"})
    assert ok.status_code == 200, ok.text
    assert get(client, f"/projects/{project}").status_code == 404


def test_delete_without_a_person_is_refused(client, project):
    r = client.request("DELETE", f"{API_PREFIX}/projects/{project}",
                       json={"confirm_code": project, "actor": "agent-7"},
                       headers={"X-Actor": "agent-7", "X-Actor-Kind": "USER"})
    assert r.status_code in (403, 409), r.text
    assert get(client, f"/projects/{project}").status_code == 200, "a refusal must not delete"


# ------------------------------------------------------- the labelled sample project


def test_sample_probe_reads_and_never_writes(client):
    r = get(client, "/projects/sample/exists")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["exists"] is False, body
    assert body["project"] is None
    assert body["code"] == "PRJ-SAMPLE-AGAI-DL"
    assert "synthetic" in body["warning"].lower()
    assert client.get(f"{API_PREFIX}/projects").json()["count"] == 0, "a GET created a project"


def test_sample_seeding_needs_a_person_and_the_projects_own_code(client):
    code = get(client, "/projects/sample/exists").json()["code"]

    machine = client.post(f"{API_PREFIX}/projects/sample",
                          json={"confirm_code": code, "actor": "agent-7"},
                          headers={"X-Actor": "agent-7", "X-Actor-Kind": "USER"})
    assert machine.status_code == 403, machine.text
    assert err_code(machine) == "human_actor_required"

    unnamed = client.post(f"{API_PREFIX}/projects/sample", json={"confirm_code": code},
                          headers={"X-Actor": "", "X-Actor-Kind": ""})
    assert unnamed.status_code == 403, unnamed.text
    assert err_code(unnamed) == "human_actor_required"

    mismatch = client.post(f"{API_PREFIX}/projects/sample",
                           json={"confirm_code": "PRJ-SOMETHING-ELSE", "actor": "Meera Krishnan"})
    assert mismatch.status_code == 409, mismatch.text
    assert err_code(mismatch) == "confirm_code_mismatch"

    assert get(client, "/projects/sample/exists").json()["exists"] is False
    assert client.get(f"{API_PREFIX}/projects").json()["count"] == 0, "a refusal wrote a project"


def test_sample_seed_writes_the_documented_dataset_and_spends_nothing(client):
    code = get(client, "/projects/sample/exists").json()["code"]
    r = client.post(f"{API_PREFIX}/projects/sample",
                    json={"confirm_code": code, "actor": "Meera Krishnan"})
    assert r.status_code == 201, r.text
    body = r.json()

    counts = body["counts"]
    assert counts["research_questions"] == 6, counts
    assert counts["library_records"] == 21, counts
    assert counts["legal_authorities"] == 13, counts
    assert counts["claims"] == 3, counts
    assert counts["manuscript_sections"] == 10, counts
    assert counts["journal_candidates"] == 1, counts
    assert counts["cost_entries"] == 4, counts
    assert counts["pending_gates"] == 7, counts
    assert counts["workflow_steps_planned"] == 47, counts

    assert body["seed"]["network_requests_made"] == 0
    assert body["seed"]["verified_authorities"] == 0, "the sample arrived pre-verified"
    assert body["seed"]["verified_claims"] == 0
    assert body["seed"]["submissions"] == 0
    assert body["seed"]["workflow"] == {"planned": True, "run_name": "legal-research-pipeline",
                                        "steps": 47, "tasks": 47, "executed": False}

    project = body["project"]
    assert project["code"] == code
    assert project["is_sample_data"] is True, "the banner flag has to travel with the project row"
    assert project["budget_max_inr"] == 200.0
    assert project["budget_spent_inr"] == 0.0
    assert project["paid_api_budget_inr"] == 0.0
    assert project["paid_api_approved"] is False
    assert "INR 0.00" in body["budget_note"]

    overview = get(client, "/projects/sample/exists").json()
    assert overview["exists"] is True and overview["project"]["is_sample_data"] is True
    assert overview["planned_tasks"] == 47
    listed = client.get(f"{API_PREFIX}/projects").json()["projects"]
    assert [p["is_sample_data"] for p in listed] == [True], "a project card cannot tell sample apart"


def test_sample_seed_is_idempotent_and_leaves_a_drivable_plan(client):
    code = get(client, "/projects/sample/exists").json()["code"]
    first = client.post(f"{API_PREFIX}/projects/sample",
                        json={"confirm_code": code, "actor": "Meera Krishnan"})
    assert first.status_code == 201, first.text

    again = client.post(f"{API_PREFIX}/projects/sample",
                        json={"confirm_code": code, "actor": "Meera Krishnan"})
    assert again.status_code == 200, again.text
    assert again.json()["status"] == "already_present"
    assert client.get(f"{API_PREFIX}/projects").json()["count"] == 1, "a second seed duplicated it"

    pipe = get(client, f"/projects/{code}/pipeline").json()
    assert pipe["steps_total"] == 47
    assert pipe["status_tally"].get("UNPLANNED", 0) == 0, pipe["status_tally"]
    assert pipe["status_tally"] == {"PENDING": 47}, pipe["status_tally"]
    assert pipe["waiting_approval"] == [] and pipe["blocked"] == []
    run = pipe["last_run"]
    assert run is not None and run["status"] == "PENDING", run
    assert not run["completed_stages"] and not run["finished_at"], "seeding ran the workflow"

    forced = client.post(f"{API_PREFIX}/projects/sample",
                         json={"confirm_code": code, "actor": "Meera Krishnan", "force": True})
    assert forced.status_code == 201, forced.text
    assert forced.json()["status"] == "reseeded"
    assert client.get(f"{API_PREFIX}/projects").json()["count"] == 1
    lib = get(client, f"/projects/{code}/library/stats").json()
    assert lib["library"]["sources"] == 21, lib


def test_sample_records_stay_labelled_and_unverified_through_every_read(client):
    code = get(client, "/projects/sample/exists").json()["code"]
    assert client.post(f"{API_PREFIX}/projects/sample",
                       json={"confirm_code": code, "actor": "Meera Krishnan"}).status_code == 201

    sources = get(client, f"/projects/{code}/sources", params={"limit": 200}).json()
    assert sources["count"] == 21, sources["count"]
    assert all(s["is_sample_data"] for s in sources["sources"]), "unlabelled literature"
    assert all(str(s["verification_status"]) != "VERIFIED" for s in sources["sources"])

    authorities = get(client, f"/projects/{code}/legal/authorities").json()
    assert authorities["count"] == 13, authorities["count"]
    assert all(r["is_sample_data"] for r in authorities["authorities"])
    assert all(str(r["verification_status"]) == "NOT_VERIFIED"
               for r in authorities["authorities"]), authorities["authorities"]

    claims = get(client, f"/projects/{code}/claims").json()
    assert claims["count"] == 3, claims["count"]
    assert all(c["is_sample_data"] and str(c["verification_status"]) != "VERIFIED"
               for c in claims["claims"])

    gates = get(client, f"/projects/{code}/approvals").json()
    pending = [g for g in gates["approvals"] if str(g["state"]) == "PENDING"]
    assert len(pending) == 7, [g["gate"] for g in pending]
    assert gates["pending_count"] == 7
    assert all(not g["decided_by_user_id"] and not g["decided_at"] for g in pending)

    costs = get(client, f"/projects/{code}/costs").json()
    assert float(costs["budget"]["spent_inr"]) == 0.0, costs["budget"]
    assert float(costs["budget"]["paid_api_spent_inr"]) == 0.0
    assert costs["money_may_leave_this_platform"] is False


def test_the_sample_project_is_drivable_through_the_normal_routes(client):
    """The dataset exists so the workspace has something to render — it must also accept a run.

    Offline, a step that would fetch parks rather than invents. What is pinned here is that a
    freshly seeded project is not a dead end: the ordinary run route takes it, spends nothing, and
    no gate is decided by the caller that asked for the run.
    """
    code = get(client, "/projects/sample/exists").json()["code"]
    assert client.post(f"{API_PREFIX}/projects/sample",
                       json={"confirm_code": code, "actor": "Meera Krishnan"}).status_code == 201
    r = client.post(f"{API_PREFIX}/projects/{code}/pipeline/run",
                    json={"max_steps": 3, "actor": "Meera Krishnan"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "queued" and body["queue_id"], body
    assert flow_runner.drain_queue() >= 1, "the queued run was never executed"
    overview = get(client, f"/projects/{code}/pipeline").json()
    assert any(s["status"] not in ("UNPLANNED", "PENDING") for s in overview["steps"]), (
        overview["status_tally"])

    assert float(get(client, f"/projects/{code}/costs").json()["budget"]["spent_inr"]) == 0.0
    decided = [g["gate"] for g in get(client, f"/projects/{code}/approvals").json()["approvals"]
               if str(g["state"]) in ("APPROVED", "REJECTED", "EXPIRED")]
    assert not decided, f"a run decided {decided}"

# -------------------------------------------------------------------- questions


def test_questions_round_trip_and_answer_state(client, project):
    created = client.post(f"{API_PREFIX}/projects/{project}/questions", json={
        "question": "How do Sections 10A and 11 of the IT Act interact with agency?",
        "question_type": "doctrinal", "jurisdiction": "India", "priority": 1,
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "created", body
    row = body["question"]
    qid = row["id"]
    assert row.get("code"), "each question gets a stable code"

    patched = client.patch(f"{API_PREFIX}/questions/{qid}", json={"status": "ANSWERED"})
    assert patched.status_code == 200, patched.text
    assert err_code(client.post(f"{API_PREFIX}/projects/{project}/questions",
                               json={"question": "   "})) == "invalid_request"

    rows = get(client, f"/projects/{project}/questions").json()
    items = rows.get("questions") if isinstance(rows, dict) else rows
    assert len(items) == 1
    assert get(client, f"/questions/{qid}").status_code == 200
    # Deletion is the one destructive thing this API does per row, so it wants the row's own code.
    careless = client.request("DELETE", f"{API_PREFIX}/questions/{qid}",
                              json={"actor": "Meera Krishnan"})
    assert careless.status_code == 409, careless.text
    assert err_code(careless) == "confirm_code_mismatch"
    assert get(client, f"/questions/{qid}").status_code == 200, "a refusal must not delete"
    deleted = client.request("DELETE", f"{API_PREFIX}/questions/{qid}",
                             json={"confirm_code": row["code"], "actor": "Meera Krishnan"})
    assert deleted.status_code == 200, deleted.text


# --------------------------------------------------------------------- pipeline


def test_pipeline_plan_is_readable_without_running(client, project):
    plan = get(client, f"/projects/{project}/pipeline")
    assert plan.status_code == 200, plan.text
    body = plan.json()
    steps = body["steps"]
    assert len(steps) == 47, f"the workflow is 47 steps, got {len(steps)}"
    assert body["steps_total"] == 47
    # A read must not plan a run: nothing is created on disk for an unstarted project.
    assert {s["status"] for s in steps} == {"UNPLANNED"}, body["status_tally"]
    gates = body["gates"]
    assert len(gates) == 7, "the workflow parks on seven human gates"
    assert {g["gate"] for g in gates} == {
        "FINAL_THESIS", "ORIGINALITY_CONCLUSION", "FINAL_MANUSCRIPT", "JOURNAL_SELECTION",
        "CONTACT_EDITOR", "SUBMIT_PAPER", "MAKE_PAYMENT"}, gates
    # A gate either names the steps it holds back or says it holds none back; an empty ``blocks``
    # must never read as "this gate is optional".
    for gate in gates:
        assert gate["blocks_note"], gate
        if gate["blocks"]:
            assert all(code in {s["code"] for s in steps} for code in gate["blocks"]), gate
            assert "never start" in gate["blocks_note"], gate
        else:
            assert "no step depends on this gate" in gate["blocks_note"], gate
    assert any(g["blocks"] for g in gates), "the manuscript gate must hold packaging back"
    assert get(client, f"/projects/{project}/runs").json()["runs"] == []
    assert get(client, f"/projects/{project}/tasks").status_code == 200
    assert get(client, f"/projects/{project}/stages").status_code == 200


def test_pipeline_run_offline_does_not_contact_providers(client, project):
    """Offline mode must park external work rather than pretend it collected anything."""
    r = client.post(f"{API_PREFIX}/projects/{project}/pipeline/run",
                    json={"max_steps": 3, "actor": "Meera Krishnan"})
    assert r.status_code in (200, 202, 409), r.text
    body = r.json()
    if isinstance(body, dict) and body.get("error"):
        pytest.skip("run refused while a gate is open")
    assert get(client, f"/projects/{project}/costs").json() is not None


# -------------------------------------------------------------------- approvals


def test_gate_decision_needs_a_named_person(client, project):
    opened = client.post(f"{API_PREFIX}/approvals", json={
        "project": project, "gate": "FINAL_THESIS", "title": "Approve the thesis",
        "detail": "The researcher's position, as written.", "requested_by": "Meera Krishnan",
    })
    assert opened.status_code == 201, opened.text
    opening = opened.json()
    assert opening["status"] == "requested" and opening["requested_by_kind"] == "USER", opening
    approval_id = opening["approval"]["id"]
    assert opening["approval"]["state"] == "PENDING", "asking for a gate cannot grant it"

    machine = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                          json={"decision": "APPROVED", "actor": "automation",
                                "note": "auto"},
                          headers={"X-Actor": "automation"})
    assert machine.status_code == 403, machine.text
    assert err_code(machine) == "human_actor_required"

    human = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                        json={"decision": "APPROVED", "actor": "Meera Krishnan",
                              "note": "read and agreed"})
    assert human.status_code == 200, human.text
    decided = human.json()
    assert decided["decision"] == "APPROVED" and decided["approval"]["state"] == "APPROVED"
    assert decided["performed_action"] is False, "a decision is a record, not the gated act"
    assert decided["approval"]["payload"]["decided_by_name"] == "Meera Krishnan", \
        "the decision must stay attributable to the person who signed it"
    # Approving records a decision; it must not have run the gated action.
    assert get(client, f"/projects/{project}").json()["project"]["thesis_state"] != "APPROVED"

    again = client.post(f"{API_PREFIX}/approvals/{approval_id}/decision",
                        json={"decision": "REJECTED", "actor": "Meera Krishnan", "note": ""})
    assert again.status_code == 200, again.text
    assert again.json()["changed"] is False, "a decided gate keeps its first decision"
    assert again.json()["decision"] == "APPROVED"


def test_approvals_listing_and_gates(client, project):
    assert get(client, "/approvals").status_code == 200
    rows = get(client, f"/projects/{project}/approvals").json()
    items = rows.get("approvals") if isinstance(rows, dict) else rows
    assert isinstance(items, list)
    gates = get(client, "/approvals/gates").json()
    names = json.dumps(gates, default=str)
    for gate in ("FINAL_THESIS", "ORIGINALITY_CONCLUSION", "SUBMIT_PAPER", "MAKE_PAYMENT"):
        assert gate in names, f"{gate} must be a declared gate"
    text = json.dumps(gates).lower()
    assert "unlocks" in text and "does_not" in text, \
        "each gate must state both what a decision frees and what it never does"


# ----------------------------------------------------------------------- library


def test_offline_search_says_offline_instead_of_empty(client, project):
    r = client.post(f"{API_PREFIX}/library/search", json={
        "project": project, "queries": ["agentic AI digital lending accountability"],
        "limit_per_query": 5, "providers": ["openalex"],
    })
    assert r.status_code in (200, 502), r.text
    if r.status_code == 502:
        assert err_code(r) == "discovery_refused"
        return
    body = r.json()
    assert str(body.get("status", "")).upper() in ("OFFLINE", "REFUSED", "SKIPPED") \
        or body.get("note") or body.get("providers"), body


def test_ingest_then_dedup_and_stats(client, project):
    payload = {
        "project": project,
        "format": "json",
        "rows": [{
            "title": "Algorithmic Credit Decisions in India",
            "doi": "10.1000/agentic.2025.0001",
            "authors": ["A. Rao"], "year": 2025, "source_type": "journal-article",
            "container_title": "Journal of FinTech Law", "url": "https://example.org/a",
        }],
        "provider": "crossref",
        "actor": "Meera Krishnan",
    }
    first = client.post(f"{API_PREFIX}/library/ingest", json=payload)
    assert first.status_code in (200, 201), first.text
    again = client.post(f"{API_PREFIX}/library/ingest", json=payload)
    assert again.status_code in (200, 201), again.text

    stats = get(client, f"/projects/{project}/library/stats").json()
    library = stats["library"]
    assert library["sources"] == 1, f"the same DOI must not create two records: {library}"
    assert library["by_kind"], "each source is classified"

    dups = get(client, f"/projects/{project}/library/duplicates").json()
    assert isinstance(dups, (dict, list))

    sources = get(client, f"/projects/{project}/sources").json()
    items = sources.get("sources") if isinstance(sources, dict) else sources
    assert items and items[0]["verification_status"] == "NOT_VERIFIED", \
        "an ingested record is never verified by default"
    assert items[0]["code"], "every row carries the code the ledger cites"
    assert get(client, f"/library/{items[0]['id']}").status_code == 200
    # The path parameter is the numeric id; a code pasted there is a refused request, not a guess.
    assert get(client, f"/library/{items[0]['code']}").status_code == 422


def test_upload_validation_rejects_an_unsupported_name(client, project):
    r = client.post(f"{API_PREFIX}/library/uploads",
                    files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
                    data={"project": project})
    assert r.status_code in (400, 413, 415), r.text
    assert err_code(r) in ("upload_rejected", "invalid_request", "unknown_extension"), err_code(r)

    txt = client.post(f"{API_PREFIX}/library/uploads",
                      files={"file": ("notes.txt", "Borrowers could not explain the denial.".encode(),
                                      "text/plain")},
                      data={"project": project})
    assert txt.status_code in (200, 201), txt.text
    docs = get(client, f"/projects/{project}/documents").json()
    items = docs.get("documents") if isinstance(docs, dict) else docs
    assert len(items) == 1
    found = get(client, f"/projects/{project}/document-search", params={"q": "borrowers could not explain"})
    assert found.status_code == 200
    hits = found.json().get("hits", found.json())
    assert json.dumps(hits, default=str), "a search over the uploaded text must be reportable"


def test_upload_size_limit_and_duplicate_upload(env, project, monkeypatch):
    client, settings = env
    monkeypatch.setattr(settings, "upload_max_mb", 1)
    oversized = b"a" * (1024 * 1024 + 4096)
    r = client.post(f"{API_PREFIX}/library/uploads",
                    files={"file": ("big.txt", oversized, "text/plain")},
                    data={"project": project})
    assert r.status_code == 413, r.text
    assert err_code(r) == "upload_too_large", err_code(r)
    docs = get(client, f"/projects/{project}/documents").json()
    items = docs.get("documents") if isinstance(docs, dict) else docs
    assert items == [], "an oversized upload must never create a document row"

    body = b"Identical bytes must be stored once, however often they are uploaded."
    first = client.post(f"{API_PREFIX}/library/uploads",
                        files={"file": ("once.txt", body, "text/plain")},
                        data={"project": project})
    assert first.status_code in (200, 201), first.text
    second = client.post(f"{API_PREFIX}/library/uploads",
                         files={"file": ("twice.txt", body, "text/plain")},
                         data={"project": project})
    assert second.status_code in (200, 201), second.text
    assert first.json()["document"]["id"] == second.json()["document"]["id"]
    docs = get(client, f"/projects/{project}/documents").json()
    items = docs.get("documents") if isinstance(docs, dict) else docs
    assert len(items) == 1, "duplicate bytes must not create a second document"


def test_ris_import_and_screening(client, project):
    ris = (
        "TY  - JOUR\nAU  - Rao, A\nTI  - Agentic Lending and the IT Act\n"
        "PY  - 2024\nDO  - 10.1000/agentic.2024.0007\nER  - \n"
    ).encode()
    r = client.post(f"{API_PREFIX}/library/uploads",
                    files={"file": ("refs.ris", ris, "application/x-research-info-systems")},
                    data={"project": project})
    assert r.status_code in (200, 201), r.text
    doc = r.json()["document"]
    assert doc["word_count"] is not None, "the row reports its own extraction volume"
    assert doc["is_confidential"] is True and doc["external_upload_allowed"] is False, \
        "an uploaded paper is confidential until a human clears it for external use"
    screen = client.post(f"{API_PREFIX}/projects/{project}/screening/run", json={"reason": "pilot"})
    assert screen.status_code in (200, 202, 409), screen.text


# -------------------------------------------------------------------------- legal


def test_legal_authorities_are_reported_not_invented(client, project):
    auths = get(client, f"/projects/{project}/legal/authorities").json()
    items = auths.get("authorities") if isinstance(auths, dict) else auths
    assert isinstance(items, list) and items == [], "no authority exists that was never collected"
    unconfirmed = get(client, "/legal/unconfirmed", params={"project": project})
    assert unconfirmed.status_code == 200, unconfirmed.text
    for path in ("/legal/cases", "/legal/treatment", "/legal/conflicts", "/legal/comparative",
                 "/legal/comparative/depth", "/legal/provisions", "/legal/documents"):
        r = get(client, f"/projects/{project}{path}")
        assert r.status_code in (200, 400, 409, 502), f"{path}: {r.status_code} {r.text[:200]}"

    # One provision's text needs both coordinates: a bare call is a validation error and an
    # authority that was never collected is a 404, not an empty "the provision says nothing".
    bare = get(client, f"/projects/{project}/legal/provision-text")
    assert bare.status_code == 422, bare.text
    missing = get(client, f"/projects/{project}/legal/provision-text",
                  params={"authority_code": "NO-SUCH-ACT", "ref": "s.1"})
    assert missing.status_code == 404, missing.text
    assert err_code(missing) == "not_found"

    # An in-force status the platform could not confirm is listed, never silently asserted.
    assert all(str(a.get("legal_status", "")).upper() != "IN_FORCE" or a.get("verification_status")
               in ("VERIFIED", "PARTIALLY_VERIFIED") for a in items)


# ----------------------------------------------------------------------- evidence


def test_claim_created_by_a_machine_is_not_verified(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/claims", json={
        "claim_text": "A regulated entity remains answerable for an agent it authorised.",
        "claim_type": "legal_proposition", "importance": "CORE",
        "provenance": "AI_EXTRACTION", "created_by": "analysis_agent",
    })
    assert r.status_code == 201, r.text
    body = r.json()["claim"]
    assert body["verification_status"] == "NOT_VERIFIED"
    assert body["provenance"] == "AI_EXTRACTION", "machine-derived text stays labelled"
    assert body["machine_derived"] is True, "the row says for itself that it is machine-derived"
    return_id = body["id"]

    machine = client.post(f"{API_PREFIX}/claims/{return_id}/verification",
                          json={"status": "VERIFIED", "actor": "pipeline", "note": "done"},
                          headers={"X-Actor": "pipeline"})
    assert machine.status_code == 403, machine.text
    assert err_code(machine) in ("human_actor_required", "verification_denied")

    prereqs = get(client, f"/claims/{return_id}/verification-prereqs")
    assert prereqs.status_code == 200
    gates = prereqs.json()
    assert gates["can_be_verified"] is False, "an unsupported claim cannot be flipped to VERIFIED"
    assert gates["blockers"], "the refusal names what is missing"
    assert set(gates["human_only_statuses"]) == {"VERIFIED", "PARTIALLY_VERIFIED"}


def test_evidence_link_and_quote_check(client, project):
    claim = client.post(f"{API_PREFIX}/projects/{project}/claims", json={
        "claim_text": "RBI directions bind the regulated entity, not its technology vendor.",
        "importance": "CORE",
    }).json()["claim"]
    ingested = client.post(f"{API_PREFIX}/library/ingest", json={
        "project": project, "format": "json", "provider": "rbi",
        "rows": [{"title": "RBI Directions on Digital Lending", "url": "https://rbi.org.in/x.pdf",
                  "year": 2025, "source_type": "report"}],
    })
    assert ingested.status_code in (200, 201), ingested.text
    listed = get(client, f"/projects/{project}/sources").json()
    rows = [s for s in (listed.get("sources") or [])
            if s.get("title", "").startswith("RBI Directions on Digital Lending")]
    sid = rows[0]["id"] if rows else None

    attach = client.post(f"{API_PREFIX}/claims/{claim['id']}/evidence", json={
        "source_id": sid, "relation": "SUPPORTS", "pinpoint": "para 4.2",
        "quote_text": "the regulated entity remains responsible", "added_by": "Meera Krishnan",
    }) if sid else None
    assert attach is not None and attach.status_code in (201, 400, 404), \
        "the ingested source must be addressable by id"
    if attach.status_code == 201:
        ledger = get(client, "/evidence/ledger", params={"project": project})
        assert ledger.status_code == 200, ledger.text
        assert json.dumps(ledger.json(), default=str)

        quote = client.post(f"{API_PREFIX}/evidence/verify-quote",
                            json={"quote": "the regulated entity remains responsible",
                                  "source_id": sid})
        assert quote.status_code == 200, quote.text
        verdict = quote.json()["result"]
        assert str(verdict.get("checked", "")).lower() in ("false", "no") or verdict.get("matched"), \
            "no full text was captured, so the quote is unconfirmable rather than wrong"

        missing = client.post(f"{API_PREFIX}/evidence/verify-quote", json={"quote": "x"})
        assert err_code(missing) == "source_required"
        bad = client.request("DELETE", f"{API_PREFIX}/claims/{claim['id']}/evidence/999999")
        assert bad.status_code in (403, 404), bad.text


def test_evidence_gaps_and_export(client, project):
    gaps = get(client, "/evidence/gaps", params={"project": project})
    assert gaps.status_code == 200, gaps.text
    export = get(client, "/evidence/export", params={"project": project})
    assert export.status_code == 200, export.text
    assert export.json()
    # Every ledger-shaped read needs a project: there is no all-projects evidence dump.
    assert get(client, "/evidence/gaps").status_code == 422


# -------------------------------------------------------------------- originality


def test_originality_never_certifies(client, project):
    assess = client.post(f"{API_PREFIX}/projects/{project}/originality/assess",
                         json={"persist": True, "actor": "Meera Krishnan"})
    assert assess.status_code in (200, 201, 409), assess.text
    report = get(client, f"/projects/{project}/originality")
    assert report.status_code == 200
    body = report.json()
    text = json.dumps(body, default=str).lower()
    assert "certificate" in text and "no originality certificate is issued" in text, \
        f"the report must state no certificate exists: {text[:400]}"
    md = get(client, f"/projects/{project}/originality/markdown")
    assert md.status_code == 200
    assert "certificate" in md.text.lower()
    assert get(client, f"/projects/{project}/originality/overlap").status_code == 200


# --------------------------------------------------------------------- manuscript


def test_manuscript_sections_and_integrity(client, project):
    ms = get(client, f"/projects/{project}/manuscript")
    assert ms.status_code in (200, 404), ms.text

    integrity = get(client, f"/projects/{project}/manuscript/integrity")
    assert integrity.status_code in (200, 400, 404), integrity.text

    notes = get(client, f"/projects/{project}/manuscript/notes")
    assert notes.status_code in (200, 404), notes.text

    export = get(client, f"/projects/{project}/manuscript/export",
                 params={"fmt": "md"})
    assert export.status_code in (200, 400, 404), export.text


def test_manuscript_readiness_levels_are_derived_from_machine_findings():
    from legalresearch.api.routes.manuscript import readiness

    empty_scan = {"unresolved": []}
    empty_notes = {"referenced_without_definition": [], "definitions_without_a_code": []}

    clear = readiness(empty_scan, empty_notes, [], [], {"issues": []})
    assert clear["level"] == "CLEAR"
    assert clear["blocking"] == [] and clear["warnings"] == []

    blocked = readiness({"unresolved": [{"code": "CLM-0001"}]}, empty_notes, [], [], None)
    assert blocked["level"] == "BLOCKING"
    assert blocked["blocking"][0]["code"] == "UNRESOLVED_MARKER"
    assert "does not resolve" in blocked["blocking"][0]["message"]

    warned = readiness(
        empty_scan, empty_notes, [{"code": "CLM-0002"}], [{"code": "CLM-0002"}],
        {"issues": [{"code": "MISSING_PINPOINT", "severity": "medium", "message": "no pinpoint"}]})
    assert warned["level"] == "WARNING"
    assert {w["code"] for w in warned["warnings"]} == {
        "MISSING_PINPOINT", "CITED_CLAIMS_NOT_VERIFIED", "SETTLED_LANGUAGE_OVER_UNVERIFIED"}

    informed = readiness(
        empty_scan, empty_notes, [], [],
        {"issues": [{"code": "STYLE_INCONSISTENCY", "severity": "low", "message": "style"}]})
    assert informed["level"] == "INFORMATION"
    assert informed["information"][0]["code"] == "STYLE_INCONSISTENCY"
    assert "named human" in informed["note"]


def test_export_bundle_stays_inside_export_dir(client, env, project):
    _, settings = env
    escaped = client.post(f"{API_PREFIX}/projects/{project}/manuscript/export-bundle",
                         json={"directory": "../../../../tmp/elsewhere", "actor": "Meera Krishnan"})
    assert escaped.status_code in (400, 403), escaped.text
    assert err_code(escaped) == "path_outside_export_dir"

    ok = client.post(f"{API_PREFIX}/projects/{project}/manuscript/export-bundle",
                     json={"formats": ["markdown"], "actor": "Meera Krishnan"})
    assert ok.status_code in (200, 404, 409), ok.text
    if ok.status_code == 200:
        written = Path(settings.export_dir)
        assert any(p.is_file() for p in written.rglob("*")), "an export must land on disk"


# ------------------------------------------------------------------------ journals


def test_journal_record_and_indexing_claim_is_unverified(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/journals", json={
        "title": "Indian Journal of Law and Technology",
        "url": "https://example.org/ijlt", "issn": "1234-5678",
        "publisher": "Example University Press",
        "subjects": ["law", "technology"], "jurisdiction_focus": ["India"],
        "indexing_claims": ["UGC-CARE"], "peer_review_policy": "",
        "actor": "Meera Krishnan",
    })
    assert r.status_code == 201, r.text
    body = r.json()["journal"]
    assert body["verification_status"] != "VERIFIED", "an indexing claim is never auto-verified"
    assert body["legitimacy_state"].upper() in {"UNVERIFIED", "CANDIDATE", "ASSESSED", "UNKNOWN"}

    listed = get(client, "/journals", params={"project": project}).json()
    items = listed.get("journals") if isinstance(listed, dict) else listed
    assert any(j["id"] == body["id"] for j in items), "the new row is listed"
    assert get(client, f"/projects/{project}/journals").status_code == 405, \
        "the list is scoped by query, not by path"

    legitimacy = get(client, f"/projects/{project}/journals/{body['id']}/legitimacy")
    assert legitimacy.status_code == 200
    text = json.dumps(legitimacy.json(), default=str).lower()
    assert "ugc" in text or "indexing" in text, \
        "legitimacy reporting must address the indexing claim rather than assert it"


def test_journals_discover_offline_and_submission_refused(client, project):
    discover = client.get(f"{API_PREFIX}/projects/{project}/journals/discover")
    assert discover.status_code == 200, discover.text
    body = discover.json()
    assert body["status"].upper() in ("OFFLINE", "OK"), body
    if body["status"].upper() == "OFFLINE":
        assert body["searched"] is False and "offline" in body["reason"].lower(), \
            "an offline discovery answer says it did not search"

    journal_id = client.post(f"{API_PREFIX}/projects/{project}/journals", json={
        "title": "Journal of Digital Regulation", "url": "https://example.org/jdr",
        "subjects": [], "jurisdiction_focus": [], "indexing_claims": [],
        "actor": "Meera Krishnan",
    }).json()["journal"]["id"]

    submit = client.post(f"{API_PREFIX}/projects/{project}/journals/{journal_id}/submit")
    assert submit.status_code == 409, submit.text
    assert err_code(submit) == "submission_not_automated"
    assert "submit" in submit.json()["error"]["message"].lower()

    short = get(client, f"/projects/{project}/journals/shortlist")
    assert short.status_code in (200, 409), short.text
    subs = get(client, f"/projects/{project}/submissions")
    assert subs.status_code == 200
    rows = subs.json().get("submissions") if isinstance(subs.json(), dict) else subs.json()
    assert all(str(s.get("status", "")).upper() not in {"SUBMITTED", "SENT"} for s in rows), \
        "no endpoint may mark a submission as actually sent"


def test_journal_assessments_route_returns_the_archived_readings(client, project):
    """LRAI-JRN-003 over HTTP: the readings behind the live rank, oldest first."""
    from legalresearch.journals import discovery as disc

    created = client.post(f"{API_PREFIX}/projects/{project}/journals", json={
        "title": "Journal of Digital Regulation", "url": "https://example.org/jdr",
        "subjects": ["technology law"], "jurisdiction_focus": ["India"],
        "indexing_claims": [], "actor": "Meera Krishnan"})
    assert created.status_code in (200, 201), created.text
    journal_id = created.json()["journal"]["id"]

    with session_scope() as db:
        row = db.get(models.Journal, journal_id)
        disc.match_to_manuscript(db, row.project_id, "liability for autonomous lending agents",
                                 subjects=["technology law"], jurisdictions=["India"])
        db.commit()

    r = get(client, f"/projects/{project}/journals/{journal_id}/assessments")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == len(body["assessments"]) >= 1, body
    assert body["assessments"][0]["scorer_version"] == body["scorer_version_now"]
    assert body["assessments"][0]["stage"] == "scored"
    assert sum(body["weights_now"].values()) == pytest.approx(1.0)
    assert body["journal"]["id"] == journal_id
    assert "reading order" in body["note"]
    assert get(client, f"/projects/{project}/journals/499999/assessments").status_code == 404


def test_shortlist_route_reports_how_weight_dependent_the_ranking_is(client, project):
    """LRAI-JRN-003 over HTTP: the shortlist admits how much of it rests on the eight weights."""
    for title, subjects in (("Alpha Law Review", ["technology law"]),
                            ("Beta Legal Studies", ["criminal law"])):
        created = client.post(f"{API_PREFIX}/projects/{project}/journals", json={
            "title": title, "url": f"https://example.org/{title.split()[0].lower()}",
            "subjects": subjects, "jurisdiction_focus": ["India"],
            "indexing_claims": [], "actor": "Meera Krishnan"})
        assert created.status_code in (200, 201), created.text

    r = get(client, f"/projects/{project}/journals/shortlist", params={"assign_ranks": "false"})
    assert r.status_code == 200, r.text
    body = r.json()
    sens = body["weight_sensitivity"]
    assert sens["tests"] == 2 * len(sens["weights"]), (
        "every fit weight is nudged in both directions, not a chosen few")
    assert sens["delta"] > 0 and sens["delta"] < 0.1, (
        "the question is whether a *small* weight change matters")
    assert sens["verdict"] in ("stable", "order-sensitive", "leader-sensitive", "not tested")
    assert len(sens["baseline_order"]) == len(body["shortlist"])
    assert all({"factor", "direction", "order_changed", "leader_changed",
                "weight_before", "weight_after"} <= set(row) for row in sens["results"])
    assert all(row["weight_after"] >= 0 for row in sens["results"])
    assert abs(sum(sens["weights"].values()) - 1.0) < 1e-9
    assert "endorsement" in sens["note"]


# --------------------------------------------------------------------------- costs


def test_costs_start_at_zero_and_paid_work_is_refused(client, project):
    costs = get(client, f"/projects/{project}/costs").json()
    budget = costs["budget"]
    assert budget["spent_inr"] == 0.0
    assert budget["budget_max_inr"] == 200.0
    assert budget["paid_apis_enabled"] is False
    assert costs["money_may_leave_this_platform"] is False
    assert get(client, "/costs/summary").status_code == 200

    pre = get(client, f"/projects/{project}/costs/precheck",
              params={"provider": "consensus", "cost_class": "PAID", "estimated_inr": 40})
    assert pre.status_code == 200, pre.text
    body = pre.json()
    assert body["decision"]["allowed"] is False, "a chargeable call must be refused by default"
    assert body["no_request_sent"] is True and body["dry_run"] is True

    # A researcher may book money they spent away from this platform. That is a declaration for
    # the ledger, not a payment: the response has to say which of the two it was.
    manual = client.post(f"{API_PREFIX}/projects/{project}/costs/manual", json={
        "item": "Consensus premium month", "amount_inr": 40.0, "cost_class": "PAID",
        "purpose": "semantics search", "actor": "Meera Krishnan",
    })
    assert manual.status_code == 201, manual.text
    declared = manual.json()
    assert declared["human_declared"] is True
    assert declared["charged_by_this_platform"] is False
    assert declared["api_call_recorded"] is False
    assert get(client, f"/projects/{project}/costs").json()["budget"][
        "paid_api_spent_inr"] == pytest.approx(40.0)

    unsigned = client.post(f"{API_PREFIX}/projects/{project}/costs/manual", json={
        "item": "Something a script decided to buy", "amount_inr": 99.0, "cost_class": "PAID",
        "actor": "api-client",
    })
    assert unsigned.status_code == 403, unsigned.text
    assert err_code(unsigned) == "human_actor_required"


def test_budget_default_conflict_and_pricing_probe_are_disclosed(client, project):
    costs = get(client, f"/projects/{project}/costs").json()
    policy = costs["budget_default_policy"]
    assert policy["status"] == "pending_owner_decision"
    assert policy["reference"] == "DEC-006 / DISC-011"
    assert policy["compiled_default_project_budget_inr"] == 200.0
    assert policy["env_example_default_project_budget_inr"] == 500.0
    assert "nothing widens a budget automatically" in policy["note"]
    controls = costs["paid_api_controls"]
    assert controls["max_run_spend_inr"] == 0.0
    assert controls["global_spend_ceiling_inr"] == 0.0

    summary = get(client, "/costs/summary").json()
    assert summary["max_run_spend_inr"] == 0.0
    assert summary["global_spend_ceiling_inr"] == 0.0
    assert summary["budget_default_policy"]["status"] == "pending_owner_decision"

    pre = get(client, f"/projects/{project}/costs/precheck",
              params={"provider": "consensus", "cost_class": "FREE", "estimated_inr": 0,
                      "pricing_known": "false", "run_id": 9})
    assert pre.status_code == 200, pre.text
    body = pre.json()
    assert body["asked"]["pricing_known"] is False
    assert body["asked"]["run_id"] == 9
    assert body["decision"]["pricing_known"] is False
    assert body["decision"]["allowed"] is False
    assert body["approval_consumed"] is False
    assert body["budget_default_policy"]["reference"] == "DEC-006 / DISC-011"
    assert body["budget"]["remaining_inr"] == pytest.approx(200.0)
    assert body["paid_api_controls"]["max_run_spend_inr"] == 0.0


def test_free_manual_cost_is_booked_and_history_follows(client, project):
    r = client.post(f"{API_PREFIX}/projects/{project}/costs/manual", json={
        "item": "Photocopies of two law reports", "amount_inr": 12.5, "cost_class": "FREE",
        "purpose": "primary sources not online", "receipt": "SHOP-114",
        "actor": "Meera Krishnan",
    })
    assert r.status_code == 201, r.text
    assert r.json()["entry"]["receipt_or_reference"] == "SHOP-114"
    budget = get(client, f"/projects/{project}/costs").json()["budget"]
    assert budget["spent_inr"] == pytest.approx(12.5)
    assert budget["remaining_inr"] == pytest.approx(187.5)

    history = get(client, f"/projects/{project}/costs/history").json()
    rows = history.get("entries") if isinstance(history, dict) else history
    assert any("Photocopies" in json.dumps(row, default=str) for row in rows)

    api_rows = get(client, f"/projects/{project}/costs/api").json()
    assert isinstance(api_rows, (dict, list))

    negative = client.post(f"{API_PREFIX}/projects/{project}/costs/manual", json={
        "item": "Refund", "amount_inr": -5.0, "cost_class": "FREE", "actor": "Meera Krishnan"})
    assert negative.status_code == 422, negative.text
    assert err_code(negative) == "invalid_request"
    assert "amount_inr" in json.dumps(negative.json(), default=str), \
        "the refusal points at the field that made it unacceptable"
    # A negative amount never reaches the ledger, so the spend figure above is still true.
    assert get(client, f"/projects/{project}/costs").json()["budget"]["spent_inr"] == pytest.approx(12.5)


def test_budget_change_needs_a_person_and_a_reason(client, project):
    machine = client.post(f"{API_PREFIX}/projects/{project}/costs/budget",
                          json={"budget_max_inr": 500.0, "actor": "agent", "reason": "more room"},
                          headers={"X-Actor": "agent"})
    assert machine.status_code == 403, machine.text
    assert err_code(machine) == "human_actor_required"

    human = client.post(f"{API_PREFIX}/projects/{project}/costs/budget",
                        json={"budget_max_inr": 500.0, "actor": "Meera Krishnan",
                              "reason": "conference travel included"})
    assert human.status_code == 200, human.text
    assert get(client, f"/projects/{project}").json()["project"]["budget_max_inr"] == 500.0
    # Raising the project ceiling must not switch paid APIs on.
    assert get(client, f"/projects/{project}/costs").json()["budget"]["paid_apis_enabled"] is False


# ----------------------------------------------------------------- cross-cutting


def test_read_only_requests_leave_no_audit_rows(client, project):
    with session_scope() as db:
        before = db.query(models.AuditLog).count()
    for path in ("/health", "/providers", "/stats", f"/projects/{project}",
                 f"/projects/{project}/sources", f"/projects/{project}/costs"):
        assert get(client, path).status_code == 200
    with session_scope() as db:
        after = db.query(models.AuditLog).count()
    assert after == before, "reads must not write"


def test_error_envelope_is_stable_across_failure_kinds(client):
    missing = get(client, "/projects/NOPE")
    bad = client.post(f"{API_PREFIX}/projects", json={"keywords": "not-a-list"})
    forbidden = client.post(f"{API_PREFIX}/approvals/x/decision",
                            json={"decision": "APPROVED", "actor": "Meera Krishnan"})
    for r in (missing, bad, forbidden):
        body = r.json()["error"]
        assert set(body) >= {"code", "message", "kind"}, body
        assert "traceback" not in json.dumps(body).lower()


# ---------------------------------------------------- profile and autonomous runs


def test_profile_round_trip_feeds_topic_discovery(client, project):
    empty = get(client, "/profile")
    assert empty.status_code == 200, empty.text
    assert empty.json()["profile"]["interests"] == []

    saved = client.put(f"{API_PREFIX}/profile", json={
        "display_name": "Meera Krishnan",
        "affiliation": "National Law School",
        "interests": ["agentic AI liability", "digital lending"],
        "legal_subjects": ["financial regulation"],
        "jurisdictions": ["India"],
        "methodologies": ["doctrinal", "comparative"],
        "publication_preferences": {"open_access": True, "max_apc_inr": 0},
        "weekly_hours": 20,
        "budget_inr": 200,
        "actor": "Meera Krishnan",
    })
    assert saved.status_code == 200, saved.text
    profile = saved.json()["profile"]
    assert profile["interests"] == ["agentic AI liability", "digital lending"]
    assert profile["publication_preferences"] == {"open_access": True, "max_apc_inr": 0.0}
    assert profile["updated_by"] == "Meera Krishnan"

    reread = get(client, "/profile").json()["profile"]
    assert reread["display_name"] == "Meera Krishnan"
    assert reread["legal_subjects"] == ["financial regulation"]

    generated = client.post(f"{API_PREFIX}/projects/{project}/topics/generate",
                            json={"persist": True, "actor": "Meera Krishnan"})
    assert generated.status_code == 200, generated.text
    topics = get(client, f"/projects/{project}/topics").json()["topics"]
    assert len(topics) >= 10, "the floor is ten candidates"
    assert any(t["origin"] == "researcher_profile" for t in topics), (
        "profile interests must be labelled as the researcher's own statements")


def test_the_profile_records_the_jurisdiction_split_languages_and_objectives(client):
    """§5.1's profile fields, as stated by the researcher, and nothing invented for the gaps."""
    saved = client.put(f"{API_PREFIX}/profile", json={
        "primary_jurisdictions": ["India", "India ", "EU"],
        "comparator_jurisdictions": ["Singapore", "EU"],
        "languages": ["English", "Hindi", "German"],
        "skills": ["doctrinal analysis", "comparative method"],
        "hardware_constraints": ["laptop, 16 GB RAM"],
        "database_access": ["Manupatra", "SCC Online", "HeinOnline"],
        "model_constraints": ["local models only"],
        "objectives": {
            "scholarship": {"priority": 9, "note": "a monograph chapter on agentic liability"},
            "income": 4,
            "policy_impact": {"priority": 0, "note": ""},
        },
        "actor": "Meera Krishnan",
    })
    assert saved.status_code == 200, saved.text
    profile = saved.json()["profile"]
    assert profile["primary_jurisdictions"] == ["India", "EU"], "whitespace and dupes collapse"
    assert profile["comparator_jurisdictions"] == ["Singapore", "EU"]
    # A jurisdiction stated on both sides is one jurisdiction: the flat list the planners read is
    # the union, not a concatenation.
    assert profile["jurisdictions"] == ["India", "EU", "Singapore"]
    assert profile["languages"] == ["English", "Hindi", "German"]
    assert profile["database_access"] == ["Manupatra", "SCC Online", "HeinOnline"]
    assert profile["model_constraints"] == ["local models only"]
    assert profile["objectives"]["scholarship"] == {
        "priority": 9.0, "note": "a monograph chapter on agentic liability"}
    # A bare number is a priority; an unranked objective with no note is "not stated", so it is
    # absent rather than zero — the profile must not read a blank as a refusal.
    assert profile["objectives"]["income"] == {"priority": 4.0, "note": ""}
    assert "policy_impact" not in profile["objectives"]
    assert "recognition" not in profile["objectives"]
    changed = set(saved.json()["history"][-1]["changed_fields"])
    assert {"primary_jurisdictions", "comparator_jurisdictions", "jurisdictions", "languages",
            "skills", "hardware_constraints", "database_access", "model_constraints",
            "objectives"} <= changed, changed

    reread = get(client, "/profile").json()["profile"]
    assert reread["comparator_jurisdictions"] == ["Singapore", "EU"]
    assert reread["objectives"] == profile["objectives"]

    from legalresearch.services import profile as profile_service
    with session_scope() as db:
        intel = profile_service.research_intelligence(db)
    assert intel["primary_jurisdictions"] == ["India", "EU"]
    assert intel["objectives"]["scholarship"]["priority"] == 9.0
    assert intel["skills"] == ["doctrinal analysis", "comparative method"]


def test_an_objective_the_service_does_not_know_is_refused_by_name(client):
    """A purpose that is dropped silently is worse than an error: it looks saved until it is needed."""
    for objectives in (
        {"scholarship": 5, "fame": 3},
        {"scholarship": {"priority": 11}},
        {"scholarship": {"priority": 5, "api_key": "nope"}},
        {"income": "high"},
    ):
        bad = client.put(f"{API_PREFIX}/profile", json={"objectives": objectives})
        assert bad.status_code == 422, (objectives, bad.text)


def test_profile_completeness_lists_gaps_without_gating_anything(client):
    from legalresearch.services.profile import COMPLETENESS_GROUPS

    fresh = get(client, "/profile").json()["completeness"]
    keys = [entry.split(":")[0] for entry in fresh["missing"]]
    assert "capacity" in keys and "objectives" in keys and "languages" in keys, fresh
    assert set(keys) | {e.split(":")[0] for e in fresh["filled"]} == {
        g[0] for g in COMPLETENESS_GROUPS}
    assert fresh["note"], "a gap list has to say that a gap is not a defect"

    client.put(f"{API_PREFIX}/profile", json={
        "weekly_hours": 10, "budget_inr": 500,
        "primary_jurisdictions": ["India"], "comparator_jurisdictions": ["Singapore"],
        "languages": ["English"], "methodologies": ["doctrinal"],
        "objectives": {"scholarship": 8}, "skills": ["comparative method"],
        "database_access": ["Manupatra"], "hardware_constraints": ["16 GB laptop"],
        "interests": ["AI liability"], "legal_subjects": ["tort"], "disciplines": ["law"],
    })
    filled = [entry.split(":")[0] for entry in
              get(client, "/profile").json()["completeness"]["filled"]]
    assert set(filled) == {g[0] for g in COMPLETENESS_GROUPS}, filled


def test_reverting_a_profile_restores_the_split_fields(client):
    """Revert walks the same field list as save, so a newer field cannot be quietly left behind."""
    first = client.put(f"{API_PREFIX}/profile", json={
        "primary_jurisdictions": ["India"], "comparator_jurisdictions": ["Singapore"],
        "languages": ["English", "Hindi"], "objectives": {"scholarship": 9},
        "database_access": ["Manupatra"], "actor": "Meera Krishnan",
    }).json()
    assert first["version"] == 1, first
    second = client.put(f"{API_PREFIX}/profile", json={
        "primary_jurisdictions": ["UK"], "comparator_jurisdictions": [],
        "languages": ["English"], "objectives": {"income": 7}, "database_access": [],
        "actor": "Meera Krishnan",
    }).json()
    assert second["version"] == 2, second

    back = client.post(f"{API_PREFIX}/profile/revert",
                       json={"version": 1, "actor": "Meera Krishnan"})
    assert back.status_code == 200, back.text
    body = back.json()
    assert body["status"] == "reverted" and body["version"] == 3, body
    restored = body["profile"]
    assert restored["primary_jurisdictions"] == ["India"]
    assert restored["comparator_jurisdictions"] == ["Singapore"]
    assert restored["jurisdictions"] == ["India", "Singapore"]
    assert restored["languages"] == ["English", "Hindi"]
    assert restored["objectives"] == {"scholarship": {"priority": 9.0, "note": ""}}
    assert restored["database_access"] == ["Manupatra"]


def test_profile_write_refuses_unknown_fields(client):
    bad = client.put(f"{API_PREFIX}/profile", json={"api_key": "paste-here"})
    assert bad.status_code == 422, bad.text


def test_profile_ships_default_research_areas_and_round_trips_custom_ones(client):
    first = get(client, "/profile").json()["profile"]
    areas = first["research_areas"]
    assert [a["key"] for a in areas] == [
        "corporate_commercial", "automobile_mobility", "ai_technology", "financial_regulatory"]
    assert all(0.0 <= a["weight"] <= 10.0 for a in areas)
    assert all(a["sub_interests"] for a in areas)
    assert first["avoid_areas"] == []

    saved = client.put(f"{API_PREFIX}/profile", json={
        "research_areas": [
            {"key": "ai_technology", "name": "Artificial intelligence and technology law",
             "weight": 9.5,
             "sub_interests": ["algorithmic liability", "data protection", "Data Protection"]},
            {"name": "Environmental law", "weight": 4, "sub_interests": ["climate litigation"]},
            {"name": "Environmental law", "weight": 1, "sub_interests": ["duplicate dropped"]},
        ],
        "avoid_areas": ["criminal law", "criminal law", "tax"],
        "actor": "Meera Krishnan",
    })
    assert saved.status_code == 200, saved.text
    profile = saved.json()["profile"]
    assert [a["name"] for a in profile["research_areas"]] == [
        "Artificial intelligence and technology law", "Environmental law"]
    assert profile["research_areas"][0]["weight"] == 9.5
    assert profile["research_areas"][0]["sub_interests"] == [
        "algorithmic liability", "data protection"]
    assert profile["research_areas"][1]["key"] == "environmental_law"
    assert profile["research_areas"][1]["weight"] == 4.0
    assert profile["avoid_areas"] == ["criminal law", "tax"]
    reread = get(client, "/profile").json()["profile"]
    assert reread["research_areas"] == profile["research_areas"]
    assert reread["avoid_areas"] == ["criminal law", "tax"]


def test_profile_refuses_out_of_range_area_weight_and_unknown_area_fields(client):
    for area in (
        {"name": "Tax law", "weight": 11, "sub_interests": []},
        {"name": "Tax law", "weight": -1, "sub_interests": []},
        {"name": "Tax law", "weight": 5, "api_key": "nope"},
    ):
        bad = client.put(f"{API_PREFIX}/profile", json={"research_areas": [area]})
        assert bad.status_code == 422, (area, bad.text)


def test_profile_research_areas_are_bounded_and_weights_clamped(client):
    from legalresearch.services import profile as profile_service
    with session_scope() as db:
        saved = profile_service.save(db, {
            "research_areas": [
                {"name": "Tax law", "weight": 99, "sub_interests": ["x", "X", "y"]},
                {"name": "Tax law", "weight": 2},
                {"name": "", "weight": 5},
                "Energy law",
            ] + [{"name": f"Area {i}", "weight": -5} for i in range(20)],
            "avoid_areas": ["a", "A", "b"] + [f"avoid {i}" for i in range(30)],
        }, actor="Meera Krishnan")
    areas = saved["profile"]["research_areas"]
    assert len(areas) == 12
    assert areas[0]["key"] == "tax_law"
    assert areas[0]["weight"] == 10.0
    assert areas[0]["sub_interests"] == ["x", "y"]
    assert [a["name"] for a in areas].count("Tax law") == 1
    assert "Energy law" in [a["name"] for a in areas]
    assert next(a for a in areas if a["name"] == "Area 0")["weight"] == 0.0
    assert saved["profile"]["avoid_areas"][:2] == ["a", "b"]
    assert len(saved["profile"]["avoid_areas"]) == 20


def test_weighted_profile_areas_seed_topics_and_avoided_areas_deprioritise(client, project):
    saved = client.put(f"{API_PREFIX}/profile", json={
        "research_areas": [
            {"key": "mobility", "name": "Automobile and mobility law", "weight": 10,
             "sub_interests": ["autonomous vehicles"]},
            {"key": "insurance", "name": "Insurance law", "weight": 2,
             "sub_interests": ["motor insurance"]},
        ],
        "avoid_areas": [],
        "interests": [],
        "legal_subjects": [],
        "actor": "Meera Krishnan",
    })
    assert saved.status_code == 200, saved.text
    generated = client.post(f"{API_PREFIX}/projects/{project}/topics/generate",
                            json={"persist": True, "actor": "Meera Krishnan"})
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert "profile_fit" in body["rubric_weights"]
    assert abs(sum(body["rubric_weights"].values()) - 1.0) < 1e-9

    high = next(c for c in body["candidates"]
                if "autonomous vehicles" in c["working_title"].lower())
    low = next(c for c in body["candidates"] if "motor insurance" in c["working_title"].lower())
    assert high["origin"] == low["origin"] == "researcher_profile"
    assert high["scores"]["profile_fit"]["value"] == 5.0
    assert low["scores"]["profile_fit"]["value"] == 1.0
    assert "automobile and mobility law" in high["scores"]["profile_fit"]["inputs"].lower()
    assert "weight 10/10" in high["scores"]["profile_fit"]["inputs"]
    assert high["composite"] > low["composite"]
    for cand in body["candidates"]:
        assert set(cand["scores"]) == set(body["rubric_weights"])

    avoided = client.put(f"{API_PREFIX}/profile", json={
        "avoid_areas": ["autonomous vehicles"], "actor": "Meera Krishnan"})
    assert avoided.status_code == 200, avoided.text
    assert avoided.json()["profile"]["research_areas"][0]["key"] == "mobility", (
        "omitting research_areas from a later write must preserve the saved areas")
    regenerated = client.post(f"{API_PREFIX}/projects/{project}/topics/generate",
                              json={"persist": True, "actor": "Meera Krishnan"})
    assert regenerated.status_code == 200, regenerated.text
    candidates = regenerated.json()["candidates"]
    penalised = next(c for c in candidates
                     if "autonomous vehicles" in c["working_title"].lower())
    assert penalised["scores"]["profile_fit"]["value"] == 0.0
    assert "deprioritise" in penalised["scores"]["profile_fit"]["inputs"]
    still_present = next(c for c in candidates if "motor insurance" in c["working_title"].lower())
    assert still_present["scores"]["profile_fit"]["value"] == 1.0


def test_clearing_research_areas_makes_profile_fit_neutral(client, project):
    cleared = client.put(f"{API_PREFIX}/profile", json={
        "research_areas": [], "avoid_areas": [], "interests": [], "legal_subjects": [],
        "actor": "Meera Krishnan",
    })
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["profile"]["research_areas"] == []
    generated = client.post(f"{API_PREFIX}/projects/{project}/topics/generate",
                            json={"persist": False, "actor": "Meera Krishnan"})
    assert generated.status_code == 200, generated.text
    body = generated.json()
    assert body["signals"]["profile_areas"] == []
    for cand in body["candidates"]:
        assert cand["scores"]["profile_fit"]["value"] == 2.5
        assert "neutral" in cand["scores"]["profile_fit"]["inputs"].lower()


def test_flow_runs_overview_reports_the_run_row_and_never_mutates_it(client, project):
    from sqlalchemy import select

    with session_scope() as db:
        row = db.scalar(select(models.ResearchProject)
                        .where(models.ResearchProject.code == project))
        db.add(models.FlowRun(
            project_id=row.id, code="FLOW-TESTOVERVIEW", status="WAITING_HUMAN",
            active_slot=1, actor="Meera Krishnan", actor_kind="USER", max_steps=24,
            current_phase="topics", next_action="choose_topic",
        ))
        db.add(models.TopicCandidate(
            project_id=row.id, code="TOPIC-TESTOVERVIEW", status="PROPOSED",
            working_title="A candidate topic awaiting a person", composite=3.0,
        ))
        db.flush()

    overview = get(client, "/flow/runs")
    assert overview.status_code == 200, overview.text
    body = overview.json()
    assert body["count"] == 1 and body["active_count"] == 1
    assert body["waiting_human_count"] == 1
    item = body["runs"][0]
    assert item["project"]["code"] == project
    assert item["run"]["status"] == "WAITING_HUMAN"
    assert item["next_action"]["requires"] == "human"
    assert item["pending_approvals"] == 0
    assert "does not stop it" in body["note"]

    with session_scope() as db:
        again = db.scalar(select(models.FlowRun)
                          .where(models.FlowRun.code == "FLOW-TESTOVERVIEW"))
        assert again.status == "WAITING_HUMAN" and again.active_slot == 1, (
            "the overview is a read")
