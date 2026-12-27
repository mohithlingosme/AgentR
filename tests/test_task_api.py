"""The manifest over HTTP, and the two things a read-only surface has to guarantee.

Phase 1 delivers visibility, not execution: ``GET /projects/{ident}/tasks/manifest`` says what the
document asks for once it is checked against this build, and ``GET /projects/{ident}/tasks/graph``
says what falls out of it. The promises worth pinning are therefore not the shapes of the JSON --
they are that nothing happened because someone looked.

Three claims carry that:

* **A read reads.** Every table holds the same row count after the calls as before, including the
  money tables. A "dashboard" that enqueues work while rendering is not a dashboard.
* **A refusal is a refusal.** When the document cannot be honoured the route reports the rejection
  code and returns ``count: 0`` rather than substituting a plan this build can run.
* **Visibility is not authority.** An ``AGENT`` caller sees the same document as a human and gains
  nothing from it, and there is no verb on these paths that settles an approval -- decisions stay on
  ``routes/approvals.py``, where the human-signature guard already lives.

Tests import ``legalresearch.db`` freely: ``scripts/check_architecture.py`` scans ``src`` only, so the
layer ceilings bind the routes under test, not this file.
"""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import text

from legalresearch.api import deps
from legalresearch.api.app import API_PREFIX, create_app
from legalresearch.config import Settings
from legalresearch.db import base as db_base
from legalresearch.db.base import Base, init_schema, session_scope, set_engine_for_url
from legalresearch.domain.task_states import MANIFEST_STATES
from legalresearch.orchestration import manifest as manifest_service

MACHINE = {"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"}
VERBS = ("get", "post", "put", "patch", "delete")
HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
TABLES = sorted(Base.metadata.tables)


@pytest.fixture
def env(tmp_path):
    """A throwaway database behind an app with paid APIs off and no worker thread."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'tasks.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "tasks.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        allow_paid_apis=False,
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
        "code": "TASKAPI-TEST",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def row_counts() -> dict[str, int]:
    with session_scope() as db:
        return {name: int(db.execute(text(f'SELECT COUNT(*) FROM "{name}"')).scalar() or 0)
                for name in TABLES}


def get(client, project, suffix, headers=None):
    return client.get(f"{API_PREFIX}/projects/{project}/tasks/{suffix}", headers=headers)


# ------------------------------------------------------------------- the manifest read


def test_the_manifest_route_returns_the_validated_document(client, project):
    r = get(client, project, "manifest")
    assert r.status_code == 200, r.text
    body = r.json()
    # The repo's envelope: status, the singular payload key, a count, and a note that says what to
    # read it as. A caller must not have to open the payload to know whether the answer was yes.
    assert body["status"] == "ok"
    assert body["project"] == project
    assert set(body) >= {"status", "project", "count", "manifest", "note"}
    assert body["count"] == body["manifest"]["counts"]["tasks"] == 8
    doc = body["manifest"]
    assert doc["accepted"] is True
    assert doc["manifest_type"] == manifest_service.MANIFEST_TYPE
    assert doc["schema_version"] == manifest_service.MANIFEST_SCHEMA_ID
    assert doc["schema_version"].endswith("/v1")
    assert doc["workflow"]["workflow_id"] == "WF-RESEARCH-TO-PUBLICATION"
    assert doc["workflow"]["entry_task_ids"] == ["TASK-001"]
    assert doc["task_count"] == len(doc["tasks"]) == 8
    document = manifest_service.validate_manifest(manifest_service.load_manifest())
    requested = {t.task_id: set(t.permitted_tools) for t in document.tasks}
    for row in doc["tasks"]:
        assert row["task_id"].startswith("TASK-")
        got = {outcome["tool"] for outcome in row["tools"]}
        assert got == requested[row["task_id"]], (
            f"{row['task_id']}: the endpoint must answer every capability the task asks for, "
            "not only the ones it can satisfy")
        assert row["prohibited_actions"], row["task_id"]
        assert row["roles"], row["task_id"]
        for outcome in row["tools"]:
            assert outcome["status"] in manifest_service.TOOL_OUTCOMES, outcome
            assert outcome["backing"], f"{outcome['tool']} has a status with nothing behind it"
            if outcome["status"] != "available":
                assert outcome["gate"] or outcome["note"], (
                    f"{outcome['tool']} is {outcome['status']} without saying why")
    assert "request, not a grant" in body["note"]


def test_the_manifest_route_publishes_the_state_vocabulary_it_enforces(client, project):
    doc = get(client, project, "manifest").json()["manifest"]
    state = doc["runtime_state_contract"]
    assert state["storage"] == "database"
    assert state["platform_states"] == list(MANIFEST_STATES)
    # The document forbids editing these in a manifest; the platform answers where each one lives.
    assert state["fields_not_editable_in_manifest"]
    for field in state["fields_not_editable_in_manifest"]:
        assert field in state["field_destinations"], f"{field} is refused without saying where it goes"
        dest = state["field_destinations"][field]
        assert dest["attribute"].count(".") == 1, dest
    assert len(doc["observability"]["emit_events"]) == 16
    assert len(doc["observability"]["required_audit_fields"]) == 11


def test_the_policies_are_echoed_rather_than_reinterpreted(client, project):
    doc = get(client, project, "manifest").json()["manifest"]
    assert doc["policies"]["cross_project_policy"], "an empty policy string would read as permission"
    assert doc["defaults"]["idempotency"] == "required"
    assert doc["defaults"]["project_isolation"] == "strict"
    # Nothing here is a summary the route invented: each block is the document's own fields.
    assert doc["defaults"] == manifest_service.load_manifest()["defaults"]
    assert doc["policies"] == manifest_service.load_manifest()["policies"]


# ------------------------------------------------------------------------ the graph read


def test_the_graph_route_compiles_an_order_and_lists_what_blocks_it(client, project):
    r = get(client, project, "graph")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["project"] == project
    assert body["count"] == len(body["graph"]["order"]) == 8
    assert set(body["graph"]["order"]) == {f"TASK-00{i}" for i in range(1, 9)}
    assert body["graph"]["order"][0] == "TASK-001"
    assert body["graph"]["workflow_id"] == "WF-RESEARCH-TO-PUBLICATION"
    assert len(body["graph"]["edges"]) == 10
    assert body["platform_states"] == list(MANIFEST_STATES)
    # Every edge must respect the order, otherwise the "order" is a list rather than a schedule.
    position = {tid: i for i, tid in enumerate(body["graph"]["order"])}
    for edge in body["graph"]["edges"]:
        assert position[edge["from"]] < position[edge["to"]], edge
    assert "stop for a named human" in body["note"]


def test_the_graph_routes_the_steps_it_inherits_and_the_gates_it_declares(client, project):
    body = get(client, project, "graph").json()
    nodes = {n["task_id"]: n for n in body["graph"]["nodes"]}
    for tid, node in nodes.items():
        assert node["step"]["code"] == tid, "a manifest step must not collide with the 47 workflow steps"
        assert node["step"]["handler"] == node["base_step_code"], node
        assert node["gap_count"] == len([g for g in body["graph"]["gaps"]
                                         if g.get("task_id") == tid]), tid
    gates = {g["task_id"]: g for g in body["gates"]}
    assert set(gates) == {"TASK-003", "TASK-005", "TASK-006", "TASK-007", "TASK-008"}
    assert gates["TASK-003"]["gate"] == "PRIMARY_AUTHORITY_REVIEW"
    assert gates["TASK-005"]["gate"] == "RESEARCH_GAP_AND_CONTRIBUTION"
    assert gates["TASK-006"]["gate"] == "FINAL_THESIS"
    assert gates["TASK-007"]["gate"] == "FINAL_MANUSCRIPT"
    assert gates["TASK-008"]["gate"] == "JOURNAL_SELECTION"
    # Every gate the document asks for is a member the platform enforces, so none of them is
    # reported as pending any more; the panel's shortfall list stays for the things still missing.
    for tid in ("TASK-003", "TASK-005"):
        assert gates[tid]["declared"] is True, tid
        assert not any(g["code"] == "gate_pending_implementation" and tid in g.get("task_ids", [])
                       for g in body["graph"]["gaps"]), tid
    assert all(g["behavior"] for g in body["gates"]), "a gate with no stated behavior is a guess"


def test_the_gap_panel_names_the_shortfalls_rather_than_counting_them(client, project):
    body = get(client, project, "graph").json()
    gaps = body["graph"]["gaps"]
    assert gaps, "a build this far from the document has no gaps only if the compiler stopped looking"
    for gap in gaps:
        assert gap["kind"] in {"tool", "role", "gate", "input", "contract", "policy", "budget",
                               "state", "event", "workflow"}, gap
        assert gap["code"] and gap["detail"], gap
        assert len(gap["detail"]) > 60, f"{gap['code']} reports a detail too short to act on"
        assert gap["task_id"], f"{gap['code']} is attributed to neither a task nor the whole graph"
    kinds = {g["kind"] for g in gaps}
    assert {"tool", "role", "input"} <= kinds, kinds
    # `gate` was in this list until Phase 3 gave TASK-003 and TASK-005 their real gates. The kind is
    # still part of the vocabulary (asserted above), and `test_manifest_graph.py` keeps proving a
    # pending gate is reported -- but this document no longer has one, and a stale gap line in the
    # panel would tell a reviewer to go approve something that is already enforced.
    assert "gate" not in kinds, kinds
    # An unavailable capability arrives with its reason, never as a silent omission from the tool list.
    refused = [g for g in gaps if g["kind"] == "tool"]
    assert refused and all(g["code"] == "capability_unavailable" for g in refused), refused
    assert all("fabricat" in g["detail"].lower() for g in refused), refused


def test_the_environment_can_narrow_a_capability_but_never_widen_it(client, project, env):
    settings = env[1]
    assert settings.allow_paid_apis is False
    doc = get(client, project, "manifest").json()["manifest"]
    order = {"available": 0, "gated": 1, "unavailable": 2}
    seen: dict[str, str] = {}
    for task in doc["tasks"]:
        for outcome in task["tools"]:
            previous = seen.get(outcome["tool"])
            if previous is not None:
                assert previous == outcome["status"], (
                    f"{outcome['tool']} resolves differently in two tasks of one response")
            seen[outcome["tool"]] = outcome["status"]
    tally = doc["counts"]
    assert tally["tools_available"] + tally["tools_gated"] + tally["tools_unavailable"] == \
        tally["distinct_tools"] == len(seen)
    for tool, status in seen.items():
        recorded = manifest_service.TOOL_CAPABILITIES[tool].outcome
        assert order[status] >= order[recorded], (
            f"{tool} reads {status} here but {recorded} in the audit table; an endpoint may demote "
            "a request for this environment, it may never satisfy one")


# ------------------------------------------------------------------------ the read-only promise


def test_reading_the_plan_writes_nothing_at_all(client, project):
    """``GET`` is the whole surface of Phase 1, so it must be observably inert."""
    before = row_counts()
    assert sum(before.values()) > 0, "the fixture wrote no project, so this proves nothing"
    first = get(client, project, "manifest").json()
    get(client, project, "graph").json()
    again = get(client, project, "manifest", headers=MACHINE).json()
    assert row_counts() == before, "a dashboard that enqueues work while rendering is not a dashboard"
    assert first == again, "the same document must not read differently to a machine"
    # No run, no task rows, no spend, no events: the plan is described, never instantiated.
    inert = ("research_tasks", "run_queue", "run_events", "flow_runs", "cost_ledger", "api_usage",
             "llm_calls", "export_artifacts", "approval_records")
    assert {t: before[t] for t in inert} == dict.fromkeys(inert, 0), (
        "these tables hold nothing but the project row in this fixture, so a row in any of them "
        "is a write made by these reads")
    assert before["audit_logs"] > 0, (
        "the audit table already has rows, so the equality above would catch a GET that logged itself")


def test_the_task_paths_expose_no_verb_that_can_start_or_approve_anything(client):
    from legalresearch.api.routes.tasks import router as tasks_router

    # What this phase added, and nothing else: two reads on one router.
    assert [(r.path, sorted(r.methods)) for r in tasks_router.routes] == [
        ("/projects/{ident}/tasks/manifest", ["GET"]),
        ("/projects/{ident}/tasks/graph", ["GET"])], tasks_router.routes
    app = client.app
    paths = app.openapi()["paths"]
    # Across the whole surface, every task path is a read. `GET /projects/{ident}/tasks` and
    # `GET /runs/{run_id}/tasks` already existed for the agent monitor; this phase did not re-add them.
    task_paths = {p: sorted(m for m in methods if m in VERBS)
                  for p, methods in paths.items() if "/tasks" in p}
    assert set(task_paths) == {f"{API_PREFIX}/projects/{{ident}}/tasks",
                               f"{API_PREFIX}/runs/{{run_id}}/tasks",
                               f"{API_PREFIX}/projects/{{ident}}/tasks/manifest",
                               f"{API_PREFIX}/projects/{{ident}}/tasks/graph"}, sorted(task_paths)
    for path, methods in task_paths.items():
        assert methods == ["get"], (path, methods)
    # Permanent: the tasks surface must never grow its own approval system.
    decision_words = ("approve", "reject", "decision", "sign")
    for path in paths:
        if "/tasks" in path:
            assert not any(word in path.lower() for word in decision_words), path


# --------------------------------------------------------------------------- refusals


def _refuse_route_reads(client, project, monkeypatch, suffix: str, expected: str) -> dict[str, Any]:
    """Ask a route to render a document the compiler refuses, and read what it says."""
    def _boom(*args, **kwargs):
        raise manifest_service.ManifestRejected(
            expected, "the manifest asks to relax a prohibition this platform will not lift")

    monkeypatch.setattr(manifest_service, "load_manifest", _boom)
    r = get(client, project, suffix)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("suffix", ["manifest", "graph"])
def test_a_refused_document_is_reported_instead_of_repaired(client, project, monkeypatch, suffix):
    body = _refuse_route_reads(client, project, monkeypatch, suffix, "manifest_unsafe_permission")
    assert body["status"] == "rejected"
    assert body["count"] == 0, "a refused plan is not a plan of any size"
    assert body["project"] == project
    assert body["error"]["code"] == "manifest_unsafe_permission"
    assert body["error"]["kind"] == "validation", "a refusal is a validation answer, not a server fault"
    # Both routes refuse in their own words; neither may claim a plan exists.
    assert "refus" in body["note"].lower(), body["note"]
    assert "cannot honour" in body["note"] or "fall back" in body["note"], body["note"]


@pytest.mark.parametrize("suffix", ["manifest", "graph"])
def test_a_malformed_document_fails_strict_validation_not_a_default(client, project, monkeypatch, suffix):
    document = manifest_service.load_manifest()
    document["surprise_section"] = {"looks": "important"}
    monkeypatch.setattr(manifest_service, "load_manifest", lambda *a, **k: document)
    body = get(client, project, suffix).json()
    assert body["status"] == "rejected" and body["count"] == 0
    assert body["error"]["code"] == "manifest_schema"
    assert "surprise_section" in json.dumps(body["error"]), "the refusal must name the offending key"


def test_a_missing_manifest_file_is_a_refusal_not_an_empty_plan(client, project, monkeypatch):
    def _gone(path=None):
        raise manifest_service.ManifestRejected(
            "manifest_not_found", "config/tasks.json is not on disk", kind="validation")

    monkeypatch.setattr(manifest_service, "load_manifest", _gone)
    for suffix in ("manifest", "graph"):
        body = get(client, project, suffix).json()
        assert body["status"] == "rejected", suffix
        assert body["error"]["code"] == "manifest_not_found", suffix
        assert body["count"] == 0, suffix


def test_an_unknown_project_is_a_four_oh_four_on_both_reads(client, project):
    for suffix in ("manifest", "graph"):
        r = client.get(f"{API_PREFIX}/projects/NOTHING-HERE/tasks/{suffix}")
        assert r.status_code == 404, (suffix, r.text)
        assert r.json()["error"]["code"] == "not_found", r.text
        assert r.json()["error"]["kind"] == "http_error", r.json()["error"]
        assert r.json()["error"]["request_id"], "an error a log cannot be found by is not an error"


def test_a_caller_without_a_human_signature_still_cannot_reach_a_write(client, project):
    """GET needs no signature; the absence of one must not imply a verb exists."""
    for suffix in ("manifest", "graph"):
        assert get(client, project, suffix, headers=MACHINE).status_code == 200, suffix
        assert client.post(f"{API_PREFIX}/projects/{project}/tasks/{suffix}").status_code == 405, suffix
        assert client.post(f"{API_PREFIX}/projects/{project}/tasks/run").status_code == 404
    assert get(client, project, "manifest", headers=HUMAN).json() == \
        get(client, project, "manifest", headers=MACHINE).json()
