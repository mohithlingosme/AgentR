"""The manifest over HTTP, and the things this surface has to guarantee about itself.

Phase 1 delivered two reads: ``GET /projects/{ident}/tasks/manifest`` says what the document asks for
once it is checked against this build, and ``GET /projects/{ident}/tasks/graph`` says what falls out of
it. Phase 4 added the run commands (``run``, ``resume``), the board reads (``board``, ``workers``,
``blocked``, ``artifacts``, ``events``, ``{code}``) and three human commands (``retry``, ``cancel``,
``release``). The promises worth pinning are still not the shapes of the JSON -- they are what a
caller may not infer from a 200.

Four claims carry that:

* **A read reads.** Every table holds the same row count after each read as before, including the
  money tables. A "dashboard" that enqueues work while rendering is not a dashboard.
* **A refusal is a refusal.** When the document cannot be honoured a read reports the rejection code
  with ``count: 0`` rather than substituting a plan this build can run, and a write answers with an
  HTTP status, because a command that was not carried out must not look like one that was.
* **Visibility is not authority.** An ``AGENT`` caller sees the same document as a human and gains
  nothing from it, and no verb on these paths settles an approval -- decisions stay on
  ``routes/approvals.py``, where the human-signature guard already lives.
* **A command stops at the row.** Planning, resuming, retrying, cancelling and releasing move
  database state. None of them submits, contacts, pays, or records a decision a person did not make.

Tests import ``legalresearch.db`` freely: ``scripts/check_architecture.py`` scans ``src`` only, so the
layer ceilings bind the routes under test, not this file.
"""
from __future__ import annotations

import ast
import json
import re
from datetime import timedelta
from pathlib import Path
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
from legalresearch.domain.timeutils import utc_now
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


#: Tables a task-surface read or refused command must never touch. ``audit_logs`` is deliberately
#: absent: a refused write *is* recorded there, which is the point of having an audit table.
INERT = ("research_tasks", "run_queue", "run_events", "flow_runs", "cost_ledger", "api_usage",
         "llm_calls", "export_artifacts", "approval_records")


def inert_counts() -> dict[str, int]:
    counts = row_counts()
    return {table: counts[table] for table in INERT}


def get(client, project, suffix, headers=None):
    return client.get(f"{API_PREFIX}/projects/{project}/tasks/{suffix}", headers=headers)


def post(client, project, suffix, body=None, headers=None):
    return client.post(f"{API_PREFIX}/projects/{project}/tasks/{suffix}",
                       json=body if body is not None else {}, headers=headers)


def hold_lease(step_code: str, owner: str = "probe-worker", *, lease_seconds: int = 600) -> None:
    """Put a queue row in the state a live worker would leave it in, without running one.

    The timestamps are written in ``queue_service._stamp``'s form (UTC, offset removed) rather than
    with SQLite's ``datetime('now')``, because that is the only format the claim path produces and a
    board row fabricated in another one would test the reader against a state no worker can create.
    A negative ``lease_seconds`` is how an expired lease is simulated: the reclaim sweep, not the
    worker, decides that row is available again.
    """
    moment = (utc_now() + timedelta(seconds=lease_seconds)).strftime("%Y-%m-%d %H:%M:%S.%f")
    with session_scope() as db:
        db.execute(text(
            "UPDATE run_queue SET state='CLAIMED', owner=:owner,"
            " lease_until=:lease, heartbeat_at=:beat WHERE step_code=:code"),
            {"owner": owner, "lease": moment, "beat": moment, "code": step_code})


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
    """Every read on the task surface must be observably inert, now that writes exist beside it.

    Phase 1 had only two reads; Phase 4 added a board, a pool view, a blocked list, artifacts, events
    and a task detail beside the run and resume commands. The promise did not change: a screen that
    enqueues work while rendering is not a screen.
    """
    before = row_counts()
    assert sum(before.values()) > 0, "the fixture wrote no project, so this proves nothing"
    first = get(client, project, "manifest").json()
    again = get(client, project, "manifest", headers=MACHINE).json()
    for suffix in ("manifest", "graph", "board", "workers", "blocked", "artifacts", "events",
                   "TASK-001"):
        assert get(client, project, suffix, headers=MACHINE).status_code == 200, suffix
    assert row_counts() == before, "a dashboard that enqueues work while rendering is not a dashboard"
    assert first == again, "the same document must not read differently to a machine"
    # No run, no task rows, no spend, no events: the plan is described, never instantiated.
    assert {t: before[t] for t in INERT} == dict.fromkeys(INERT, 0), (
        "these tables hold nothing but the project row in this fixture, so a row in any of them "
        "is a write made by these reads")
    assert before["audit_logs"] > 0, (
        "the audit table already has rows, so the equality above would catch a GET that logged itself")


#: The whole task surface, in declaration order. The literal paths come before ``{code}`` because
#: FastAPI matches in order, and a misfiled route would answer ``task_not_in_manifest`` for "board".
TASK_ROUTES: list[tuple[str, list[str]]] = [
    ("/projects/{ident}/tasks/manifest", ["GET"]),
    ("/projects/{ident}/tasks/graph", ["GET"]),
    ("/projects/{ident}/tasks/manifest/validate", ["POST"]),
    ("/projects/{ident}/tasks/board", ["GET"]),
    ("/projects/{ident}/tasks/workers", ["GET"]),
    ("/projects/{ident}/tasks/blocked", ["GET"]),
    ("/projects/{ident}/tasks/artifacts", ["GET"]),
    ("/projects/{ident}/tasks/events", ["GET"]),
    ("/projects/{ident}/tasks/run", ["POST"]),
    ("/projects/{ident}/tasks/resume", ["POST"]),
    ("/projects/{ident}/tasks/{code}", ["GET"]),
    ("/projects/{ident}/tasks/{code}/retry", ["POST"]),
    ("/projects/{ident}/tasks/{code}/cancel", ["POST"]),
    ("/projects/{ident}/tasks/{code}/release", ["POST"]),
]


def test_the_task_paths_expose_no_verb_that_can_start_or_approve_anything(client):
    import inspect
    from legalresearch.api.routes import tasks as tasks_module
    from legalresearch.api.routes.tasks import router as tasks_router

    # What Phase 4 added, and nothing else: the reads, two run commands, three human commands.
    assert [(r.path, sorted(r.methods)) for r in tasks_router.routes] == TASK_ROUTES, \
        tasks_router.routes
    # There is no verb here that reaches a gate. ``release`` moves a task whose decision a person has
    # already recorded, and the route that records it is on ``routes/approvals.py``.
    for route in tasks_router.routes:
        words = ("approve", "reject", "decision", "sign")
        assert not any(w in route.path.lower() for w in words), route.path
        assert not any(w in str(route.name or "").lower() for w in words), route.name
    tree = ast.parse(inspect.getsource(tasks_module))
    imported = {str(node.module) for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "legalresearch.db" not in imported and "legalresearch.db.models" not in imported, (
        f"the api -> db edge is frozen at its ceiling: {sorted(imported)}")
    assert not any(m.startswith("legalresearch.services.projects") for m in imported), (
        "importing the approval service would put a second approval system behind these paths")
    app = client.app
    paths = app.openapi()["paths"]
    # Permanent, across the whole surface: no task path may grow an approval verb.
    for path in paths:
        if "/tasks" in path:
            assert not any(w in path.lower() for w in ("approve", "reject", "decision", "sign")), path
    # Every task path is a read or one of the commands above; nothing was added underneath them.
    task_paths = {p: sorted(m for m in methods if m in VERBS)
                  for p, methods in paths.items() if "/tasks" in p}
    assert set(task_paths) == {f"{API_PREFIX}{path}" for path, _ in TASK_ROUTES} | {
        # These two already served the agent monitor before the manifest existed, and this phase
        # extended their rows rather than re-adding them under a new name.
        f"{API_PREFIX}/projects/{{ident}}/tasks", f"{API_PREFIX}/runs/{{run_id}}/tasks"}, \
        sorted(task_paths)
    monitor_paths = {f"{API_PREFIX}/projects/{{ident}}/tasks", f"{API_PREFIX}/runs/{{run_id}}/tasks"}
    for path, methods in task_paths.items():
        assert set(methods) <= {"get", "post"}, (path, methods)
        if path in monitor_paths:
            # The agent monitor's own listing stays a read: it was never given command verbs, and the
            # manifest surface did not take them away.
            assert methods == ["get"], (path, methods)


#: The board's own file, so the guard below fails with the name of the screen that broke.
FRONTEND_SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"


def test_the_workbench_never_asks_a_task_read_for_a_page_it_refuses(client, project):
    """A ``limit`` above a route's ceiling is a 422, which the panel shows instead of its rows.

    Neither suite can see this alone: the Python tests hold the route to its own contract, the vitest
    tests mock the helper, and the browser is the only place the two meet. So the literal page sizes the
    client sends are read out of the frontend source and held against the schema this app publishes.
    """
    ceilings: dict[str, int] = {}
    for path, item in client.app.openapi()["paths"].items():
        if "/tasks/" not in path:
            continue
        for op in item.values():
            for param in op.get("parameters", []):
                schema = param.get("schema") or {}
                if param.get("name") == "limit" and isinstance(schema.get("maximum"), int):
                    ceilings[path.rstrip("/").rsplit("/", 1)[-1]] = int(schema["maximum"])
    assert set(ceilings) >= {"artifacts", "events"}, (
        f"the page-taking reads lost their bound, so this guard proves nothing: {ceilings}")

    helpers = dict(re.findall(r"(\w+):\s*\(ident[^)]*\)\s*=>\s*\w+\(`[^`]*?/tasks/([^`?]+)",
                              (FRONTEND_SRC / "api" / "client.ts").read_text(encoding="utf-8")))
    assert {"artifacts", "events"} <= set(helpers), sorted(helpers)

    offenders = []
    for source in sorted(FRONTEND_SRC.rglob("*.ts*")):
        if ".test." in source.name:
            continue
        for line in source.read_text(encoding="utf-8", errors="replace").splitlines():
            for name, args in re.findall(r"api\.tasks\.(\w+)\(([^)]*)\)", line):
                asked = re.search(r"limit:\s*(\d+)", args)
                if asked is None:
                    continue
                suffix = helpers.get(name, "").rsplit("/", 1)[-1]
                cap = ceilings.get(suffix)
                if cap is None or int(asked.group(1)) > cap:
                    offenders.append(f"{source.name}: api.tasks.{name} asks limit={asked.group(1)}, "
                                     f"the route accepts at most {cap}")
    assert offenders == [], offenders

    # The bound is real in both directions, and the unqualified call the board now makes is the one the
    # route is happy to serve.
    assert get(client, project, "artifacts").status_code == 200
    assert get(client, project, f"artifacts?limit={ceilings['artifacts'] + 1}").status_code == 422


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
    for suffix in ("manifest", "graph", "board", "workers", "blocked", "artifacts", "events",
                   "TASK-001"):
        r = client.get(f"{API_PREFIX}/projects/NOTHING-HERE/tasks/{suffix}")
        assert r.status_code == 404, (suffix, r.text)
        assert r.json()["error"]["code"] == "not_found", r.text
        assert r.json()["error"]["kind"] == "http_error", r.json()["error"]
        assert r.json()["error"]["request_id"], "an error a log cannot be found by is not an error"
    for suffix in ("run", "resume"):
        r = client.post(f"{API_PREFIX}/projects/NOTHING-HERE/tasks/{suffix}", json={})
        assert r.status_code == 404, (suffix, r.text)


def test_a_caller_without_a_human_signature_still_cannot_reach_a_write(client, project):
    """GET needs no signature; the absence of one must not imply a state-changing verb exists.

    Phase 4 added writes, so the claim moved: not "there is no POST" but "the POSTs that reopen, stop
    or release a task belong to a named human, and an automated caller is refused before it touches a
    row".
    """
    before = inert_counts()
    logged = row_counts()["audit_logs"]
    for suffix in ("manifest", "graph", "board", "workers", "blocked", "artifacts", "events"):
        assert get(client, project, suffix, headers=MACHINE).status_code == 200, suffix
        assert client.post(f"{API_PREFIX}/projects/{project}/tasks/{suffix}").status_code == 405, suffix
    assert get(client, project, "manifest", headers=HUMAN).json() == \
        get(client, project, "manifest", headers=MACHINE).json()
    assert inert_counts() == before, "these reads stay inert whoever asks for them"

    for suffix in ("retry", "cancel", "release"):
        # An agent-shaped name, however it arrives, is not a person with a decision recorded.
        refused = post(client, project, f"TASK-001/{suffix}", {"actor": "agent-7"}, headers=MACHINE)
        assert refused.status_code == 403, (suffix, refused.text)
        assert refused.json()["error"]["code"] == "human_actor_required", refused.json()
        assert refused.json()["error"]["kind"] == "policy_refusal", refused.json()
        # A caller that names nobody is refused by the body itself, not defaulted into a signature.
        assert post(client, project, f"TASK-001/{suffix}", {}).status_code == 422, suffix
    assert inert_counts() == before, (
        "a refused command must not have moved anything: the task rows, the queue, the gates and the "
        "money tables are all counted")
    assert row_counts()["audit_logs"] > logged, (
        "an automated caller being turned away is exactly the kind of thing the audit trail exists "
        "to show afterwards")


def test_a_run_command_refuses_a_document_this_build_cannot_honour(client, project, monkeypatch):
    """Reads report a refusal as an answer; writes refuse with an HTTP status.

    One document, two routes, two envelopes: a screen has to be able to render the first, and a caller
    that asked for work must not have to parse a body to learn that nothing was asked of the queue.
    """
    def _boom(*args, **kwargs):
        raise manifest_service.ManifestRejected(
            "manifest_unsafe_permission", "the manifest asks to relax a prohibition this platform "
            "will not lift")

    monkeypatch.setattr(manifest_service, "load_manifest", _boom)
    before = inert_counts()
    read = get(client, project, "board")
    assert read.status_code == 200, read.text
    assert read.json()["status"] == "rejected" and read.json()["count"] == 0
    assert read.json()["error"]["code"] == "manifest_unsafe_permission"
    assert get(client, project, "workers").json()["status"] == "rejected"
    assert get(client, project, "blocked").json()["status"] == "rejected"
    assert get(client, project, "TASK-001").json()["status"] == "rejected"
    refused = post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert refused.status_code == 400, refused.text
    err = refused.json()["error"]
    assert err["code"] == "manifest_unsafe_permission" and err["kind"] == "validation", err
    # Resume has no verdict of its own to repeat: there is no run to resume, because the run command
    # refused to plan one. A 404 naming the missing row is truer than restating a validation error
    # for a document this call never got as far as reading.
    nothing = post(client, project, "resume", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert nothing.status_code == 404, nothing.text
    assert nothing.json()["error"]["code"] == "no_manifest_run", nothing.text
    assert inert_counts() == before, "a document this build cannot honour may not leave rows behind"


# --------------------------------------------------------------------- planning a run


def test_planning_a_run_creates_the_rows_the_board_then_reads(client, project):
    """``POST /tasks/run`` writes rows in the existing tables and performs no gated act."""
    before = row_counts()
    r = post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["created"] is True
    assert body["planned"] == 8 and body["count"] == len(body["ready"]) == 1
    assert body["ready"][0]["task_id"] == "TASK-001", body["ready"]
    assert body["performs_gated_action"] is False
    assert "submitted" in body["guarantee"] and "approval was decided" in body["guarantee"]
    assert body["actor"] == "Meera Krishnan" and body["actor_kind"] == "USER"
    after = row_counts()
    assert after["flow_runs"] == before["flow_runs"] + 1, "a manifest run is a flow_runs row"
    assert after["research_tasks"] == before["research_tasks"] + 8
    assert after["run_queue"] > before["run_queue"], "planning must reach the queue the worker reads"
    assert after["run_events"] > before["run_events"], "the plan is auditable from the moment it exists"
    for table in ("approval_records", "cost_ledger", "api_usage", "llm_calls", "export_artifacts"):
        assert after[table] == before[table], f"{table}: planning a run neither opened a gate nor spent"
    # Idempotent: a second call re-plans the same run instead of competing with it.
    again = post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert again.status_code == 200, again.text
    assert again.json()["created"] is False, "a double click cannot start two runs of one project"
    assert row_counts()["research_tasks"] == after["research_tasks"], "no duplicate task rows"
    board = get(client, project, "board").json()
    assert board["run"] and board["count"] == 8
    assert sum(board["states"].values()) == 8, board["states"]
    assert board["states"].get("ready") == 1 and board["states"].get("blocked") == 7, board["states"]
    assert board["waiting_human"] == [], "no gate was decided, so none can be shown as waiting"


def test_a_task_with_a_live_lease_is_not_replanned_under_the_worker(client, project):
    """409 ``task_already_active``: the board says which task, and nothing moves while it runs."""
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    before = row_counts()
    hold_lease("TASK-001")
    r = post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 409, r.text
    err = r.json()["error"]
    assert err["code"] == "task_already_active" and err["kind"] == "conflict", err
    assert err["run_code"], "a refusal that does not name the run cannot be looked up in the audit"
    assert row_counts()["research_tasks"] == before["research_tasks"]
    pools = get(client, project, "workers").json()
    assert pools["active"] == 1, "the pool view must show the lease the refusal is about"
    holder = [p for p in pools["pools"] if p["active"]]
    assert holder and holder[0]["held_by"][0]["task_id"] == "TASK-001", pools["pools"]
    assert holder[0]["held_by"][0]["lease_expired"] is False, holder[0]["held_by"]
    assert holder[0]["held_by"][0]["lease_until"].endswith("+00:00"), holder[0]["held_by"]

    # The same row with its lease in the past: the board says so, and the refusal still stands,
    # because it is the reclaim sweep that decides a dead worker's row is queueable again -- not a
    # re-plan that would quietly re-seed a task whose owner may still be writing its output.
    hold_lease("TASK-001", lease_seconds=-30)
    expired = [p for p in get(client, project, "workers").json()["pools"] if p["active"]][0]
    assert expired["held_by"][0]["lease_expired"] is True, expired["held_by"]
    stale = post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert stale.status_code == 409, stale.text
    assert stale.json()["error"]["code"] == "task_already_active", stale.text


def test_one_project_holds_one_run_at_a_time(client, project):
    """409 ``flow_run_active``: the manifest queue and the directed flow share one active slot.

    This is the conflict the plan named rather than worked around. Two schedulers writing one
    project's task rows is how a run ends up half-planned by each of them.
    """
    started = client.post(f"{API_PREFIX}/projects/{project}/flow/start",
                          json={"actor": "Meera Krishnan", "max_steps": 1}, headers=HUMAN)
    assert started.status_code == 200, started.text
    r = post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 409, r.text
    err = r.json()["error"]
    assert err["code"] == "flow_run_active" and err["kind"] == "conflict", err
    assert err["run_code"].startswith("FLOW-"), err
    assert get(client, project, "board").json()["run"] is None, (
        "the manifest board must not invent a run of its own beside the flow run")


def test_resume_reports_what_is_still_waiting_on_a_person(client, project):
    """A resume with no decision recorded changes the plan's readiness, never a gate."""
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    before = row_counts()
    r = post(client, project, "resume", {"actor": "directed-flow"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok" and body["count"] == len(body["released"]) == 0
    assert body["performs_gated_action"] is False
    assert set(body["waiting_human"]) <= {"TASK-003", "TASK-005", "TASK-006", "TASK-007", "TASK-008"}
    assert row_counts()["approval_records"] == before["approval_records"], (
        "resuming a run may read approvals, it may not create or settle one")


@pytest.mark.parametrize(("verb", "code"), [("retry", "retry_not_allowed"),
                                            ("release", "task_not_parked")])
def test_a_human_command_refuses_a_task_whose_state_does_not_allow_it(client, project, verb, code):
    """The state machine is the authority, so a signed command still cannot walk an illegal edge."""
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    before = row_counts()
    # TASK-001 is ``ready``: it has no failed attempt to reopen and no gate parked on a person.
    r = post(client, project, f"TASK-001/{verb}", {"actor": "Meera Krishnan", "note": "because"},
             headers=HUMAN)
    assert r.status_code == 409, (verb, r.text)
    err = r.json()["error"]
    assert err["code"] == code, err
    assert err["kind"] == "conflict", err
    assert row_counts()["run_queue"] == before["run_queue"], (verb, "a refused command wrote a row")


def test_cancelling_a_task_stops_its_queued_row_and_names_what_it_took_with_it(client, project):
    """``ready -> cancelled`` is a declared edge, so the command is carried out rather than refused.

    The part worth pinning is not the task row -- it is that the queue stops offering work the
    researcher has called off, and that the dependents say *why* they are blocked now.
    """
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    before = row_counts()
    r = post(client, project, "TASK-001/cancel",
             {"actor": "Meera Krishnan", "note": "the research question changed"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "cancelled", body
    assert body["leases_released"] == 1, body
    assert body["left_to_finish"] == [], body
    assert set(body["dependents_blocked"]) >= {"TASK-002", "TASK-003"}, body
    assert "2 dependent task(s)" in body["note"], body["note"]
    with session_scope() as db:
        stored = {row[0]: str(row[1]) for row in db.execute(text(
            "SELECT step_code, state FROM run_queue WHERE step_code IN ('TASK-001','TASK-002')"))}
    assert stored == {"TASK-001": "CANCELLED"}, stored
    board = {t["task_id"]: t for t in get(client, project, "board").json()["tasks"]}
    assert board["TASK-001"]["manifest_state"] == "cancelled", board["TASK-001"]
    assert board["TASK-002"]["manifest_state"] == "blocked", board["TASK-002"]
    assert board["TASK-002"]["queue_state"] == "", (
        "a task that was never ready has no queue row to cancel, and inventing one would be a lie")
    assert "blocks TASK-001 (cancelled)" in board["TASK-002"]["blockers"], board["TASK-002"]["blockers"]
    assert row_counts()["approval_records"] == before["approval_records"], (
        "a cancellation is not a decision and must not read as one")


def test_cancelling_a_task_leaves_an_in_flight_lease_to_finish(client, project):
    """A handler mid-model-call is not stolen: the cancellation stops the *next* thing it would run."""
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    hold_lease("TASK-001")
    r = post(client, project, "TASK-001/cancel", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["leases_released"] == 0 and len(body["left_to_finish"]) == 1, body
    assert "in-flight" in body["note"], body["note"]


def test_an_unknown_task_code_is_a_four_oh_four_not_an_empty_detail(client, project):
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    r = get(client, project, "TASK-999")
    assert r.status_code == 404, r.text
    err = r.json()["error"]
    assert err["code"] == "task_not_in_manifest" and err["kind"] == "http_error", err
    assert err["request_id"], "an error a log cannot be found by is not an error"


def test_the_detail_route_answers_from_the_declaration_and_the_row(client, project):
    """One read holds both halves: what the document asked for and what the database recorded."""
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    body = get(client, project, "TASK-001").json()
    assert body["status"] == "ok" and body["count"] == 1
    assert set(body) >= {"task", "declared", "budget", "row", "artifacts", "events", "run", "note"}
    assert body["task"]["task_id"] == "TASK-001" and body["task"]["ready"] is True
    assert body["declared"]["task_id"] == "TASK-001"
    assert body["declared"]["step"]["code"] == "TASK-001"
    assert body["budget"]["ceilings"], "a budget block with no ceilings cannot be enforced or read"
    assert set(body["budget"]["used"]) == {"model_calls", "input_tokens", "output_tokens",
                                          "external_requests"}
    assert body["budget"]["halted_by"] == {}
    assert body["artifacts"] == [] and body["row"]["task_status"] in ("", "PENDING", "QUEUED")
    assert body["row"]["max_attempts"] == body["task"]["max_attempts"]
    assert "null cost_limit" in body["budget"]["unset_means"], "an unset ceiling must not read as none"


def test_the_board_and_the_manifest_describe_one_plan(client, project):
    """Two routes, one graph: a board that disagreed with the plan would be a second opinion."""
    post(client, project, "run", {"actor": "Meera Krishnan"}, headers=HUMAN)
    board = get(client, project, "board").json()
    graph = get(client, project, "graph").json()
    assert [t["task_id"] for t in board["tasks"]] == graph["graph"]["order"]
    assert {g["code"] for g in board["gaps"]} == {g["code"] for g in graph["graph"]["gaps"]}
    assert board["platform_states"] == list(MANIFEST_STATES)
    blocked = get(client, project, "blocked").json()
    assert blocked["count"] == sum(1 for t in board["tasks"] if not t["ready"])
    for row in blocked["tasks"]:
        assert row["needs"], f"{row['task_id']} is stuck without saying what would move it"
