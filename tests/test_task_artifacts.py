"""Artifact bodies, provenance rows and contract verdicts for finished manifest tasks.

The approved plan pins three properties for this module: a finished task's ``sha256`` and provenance
chain are real, a ``required_fields`` miss makes ``contract_ok`` false and keeps the dependants
``blocked``, and ``export_artifacts`` -- a table the application never inserted into before -- now has
rows in it. Everything here runs against real SQLite files with the platform's own worker loop; the
step *handler* is the only substituted part, because what is under test is what the platform records
about an output rather than the quality of the research behind it.

Two things the tests insist on beyond the plan's list. A hash is worthless unless the bytes it names
are the bytes that were stored, so each one is recomputed from the row it is supposed to describe.
And a value the handler did not write must name the stored place it came from, because a contract
report a reader cannot re-find is an assertion, not evidence.
"""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.db.models_queue import RunQueue
from legalresearch.extraction.safe_files import sha256_bytes
from legalresearch.orchestration import contract as cs
from legalresearch.orchestration import engine as engine_module
from legalresearch.orchestration import flow_runner, manifest as mf
from legalresearch.services import readiness
from legalresearch.services import task_artifacts as ta
from legalresearch.services import tasks as ts

KEEP = ("TASK-001", "TASK-002")
STRATEGY_FIELDS = ("concepts", "query_sets", "target_sources", "jurisdictions",
                   "inclusion_criteria", "exclusion_criteria", "limitations")


# --------------------------------------------------------------------- the fixture


@pytest.fixture()
def engine(tmp_path):
    """The global engine pointed at this test's file, so the worker loop and services share a database."""
    saved = (db_base._engine, db_base._SessionFactory)
    try:
        eng = set_engine_for_url(f"sqlite:///{(tmp_path / 'art.db').as_posix()}")
        init_schema(eng, with_fts=False)
        with session_scope() as db:
            db.add(models.ResearchProject(code="MART", title="Manifest artifact fixture",
                                          jurisdiction="India",
                                          comparator_jurisdictions=["United Kingdom"],
                                          allow_network=False))
            db.commit()
        yield eng
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture()
def session(engine):
    s = Session(bind=engine, expire_on_commit=False)
    yield s
    s.close()


@pytest.fixture()
def project(session):
    return session.scalars(select(models.ResearchProject)).one()


@pytest.fixture()
def stubs(monkeypatch):
    """Deterministic handlers: a contract-conforming producer, a per-task override, and a call log."""
    from legalresearch.orchestration import handlers  # noqa: F401 - registers the real handlers first

    behaviour: dict[str, object] = {}
    calls: list[str] = []

    def produce(ctx):
        contract = dict(ctx.step.payload.get("output_contract") or {})
        name = str(contract.get("artifact_type") or "artifact")
        body = {field: {"task_id": ctx.step.code, "produced_by": "stub"}
                for field in (contract.get("required_fields") or [])}
        return {name: body or {"task_id": ctx.step.code, "produced_by": "stub"}}

    def dispatcher(ctx):
        calls.append(ctx.step.code)
        action = behaviour.get(ctx.step.code, produce)
        if callable(action):
            return action(ctx)
        return dict(action or {})

    def install(graph):
        for node in graph.nodes.values():
            monkeypatch.setitem(engine_module.HANDLERS, node.step.handler, dispatcher)

    def plan(session, project, doc, **kwargs):
        result = ts.plan_run(session, project, actor="tester", document=doc, **kwargs)
        install(ts.load_graph(document=doc))
        return result

    return SimpleNamespace(install=install, plan=plan, calls=calls, behaviour=behaviour)


# ------------------------------------------------------------------- document / readers


def document(keep=KEEP) -> dict:
    """The shipped workflow cut to the tasks a test needs, with its real contracts left intact."""
    doc = copy.deepcopy(mf.load_manifest())
    doc["tasks"] = [copy.deepcopy(t) for t in doc["tasks"] if t["task_id"] in keep]
    flow = doc["workflows"][0]
    flow["task_ids"] = list(keep)
    flow["entry_task_ids"] = [keep[0]]
    flow["terminal_task_ids"] = [keep[-1]]
    return doc


def task(session, code: str) -> models.ResearchTask:
    return session.scalars(select(models.ResearchTask).where(
        models.ResearchTask.code == code)).one()


def artifacts(session, task_row) -> list[models.ExportArtifact]:
    return session.scalars(select(models.ExportArtifact).where(
        models.ExportArtifact.task_id == int(task_row.id)).order_by(models.ExportArtifact.id)).all()


def bodies(session, project_id: int, scope: str, key: str) -> list[models.CheckpointRecord]:
    return session.scalars(
        select(models.CheckpointRecord).where(
            models.CheckpointRecord.project_id == project_id,
            models.CheckpointRecord.scope == scope,
            models.CheckpointRecord.key == key,
        ).order_by(models.CheckpointRecord.version)).all()


def run_first(session, stubs, doc) -> int:
    """Plan and drain the graph, returning the run id. Returns once the worker loop is empty."""
    planned = stubs.plan(session, project_of(session), doc)
    graph = ts.load_graph(document=doc)
    flow_runner.drain_queue(max_items=4, pool_caps=ts.pool_caps(graph, threads=4))
    session.expire_all()
    return int(planned["run"]["id"])


def project_of(session):
    return session.scalars(select(models.ResearchProject)).one()


def verdict(session, code: str) -> dict:
    return dict((task(session, code).checkpoint or {}).get("contract") or {})


def strategy_stub(omit=()) -> dict:
    """A handler output that satisfies the search-strategy contract except for the named fields."""
    return {"search_strategy": {name: ["stub value"] for name in STRATEGY_FIELDS
                               if name not in omit}}


# ------------------------------------------------------------------------ the artifact


def test_a_finished_task_records_its_body_and_a_provenance_row_for_the_first_time(
        engine, session, project, stubs):
    """``export_artifacts`` was never inserted by application code; a manifest run is what changes that."""
    run_id = run_first(session, stubs, document())
    row = task(session, "TASK-001")
    assert row.manifest_state == "completed"

    stored = artifacts(session, row)
    assert len(stored) == 1, stored
    artifact = stored[0]
    assert artifact.kind == ta.KIND_JSON
    assert artifact.artifact_type == "search_strategy"
    assert artifact.storage == ta.STORAGE_CHECKPOINT
    assert artifact.path == "", "a JSON body is not a file, and must not look like one"
    assert artifact.project_id == project.id and artifact.task_id == int(row.id)
    assert artifact.generated_by.startswith("manifest:TASK-001:")
    assert artifact.byte_count > 0 and len(artifact.sha256) == 64

    # The body itself is a versioned checkpoint row, and the provenance row points at it by id.
    versions = bodies(session, project.id, f"{ta.SCOPE_PREFIX}TASK-001", "search_strategy")
    assert len(versions) == 1 and versions[0].is_current is True
    assert versions[0].version == 1
    verify = dict(artifact.verification or {})
    assert verify["checkpoint_record_id"] == int(versions[0].id)
    assert verify["checkpoint_version"] == 1
    assert artifact.ref == f"checkpoints:{versions[0].id}:v1"
    assert verify["run_id"] == run_id and verify["task_row_id"] == int(row.id)
    assert verify["contract_ok"] is True and verify["pass_to_dependents"] is True

    body = dict(versions[0].payload or {})
    assert body["task_id"] == "TASK-001" and body["artifact_type"] == "search_strategy"
    assert body["producer"]["step"] == "TASK-001" and body["producer"]["handler"]
    assert set(body["contract"]) >= {"ok", "pass_to_dependents", "missing_fields", "note"}
    assert task(session, "TASK-002").manifest_state != "blocked", \
        "a conforming output must let its dependant start"


def test_the_recorded_hash_is_the_hash_of_the_bytes_that_were_stored(
        engine, session, project, stubs):
    """Re-encode the stored body and re-hash it: a provenance row that does not match its bytes is noise."""
    run_first(session, stubs, document())
    artifact = artifacts(session, task(session, "TASK-001"))[0]
    body = dict(bodies(session, project.id, "task:TASK-001", "search_strategy")[0].payload)
    encoded = ta._canonical(body)

    assert artifact.sha256 == sha256_bytes(encoded)
    assert artifact.byte_count == len(encoded)
    assert json.loads(encoded.decode("utf-8"))["task_id"] == "TASK-001"
    # A different body is a different digest: the hash is over content, not over the task's name.
    tampered = dict(body)
    tampered["run_id"] = int(tampered["run_id"]) + 1
    assert sha256_bytes(ta._canonical(tampered)) != artifact.sha256


def test_a_missing_field_keeps_the_dependant_blocked_and_says_which_field(
        engine, session, project, stubs):
    """The plan's rule: ``contract_ok`` false stops propagation instead of letting a bad output ride."""
    stubs.behaviour["TASK-001"] = {"search_strategy": {"query_sets": ["art. 14 constitutional"],
                                                       "concepts": ["sovereign immunity"]}}
    run_first(session, stubs, document())
    row = task(session, "TASK-001")
    report = verdict(session, "TASK-001")

    assert row.manifest_state == "completed", "the step ran, so the task is not rewritten as a failure"
    assert report["ok"] is False and report["pass_to_dependents"] is False
    assert report["blocking_fields"] == ["target_sources", "inclusion_criteria",
                                        "exclusion_criteria", "limitations"]
    # ``concepts`` is the one field this build publishes as unemitted -- and this handler emitted it,
    # so the standing excuse is dropped rather than carried over as a free pass.
    assert report["declared_not_emitted"] == [] and "concepts" not in report["missing_fields"]
    assert report["blocking_reasons"], report

    stored = artifacts(session, row)
    assert len(stored) == 1
    assert stored[0].verification["contract_ok"] is False
    assert stored[0].verification["pass_to_dependents"] is False
    assert stored[0].verification["missing_fields"] == report["missing_fields"]

    assert task(session, "TASK-002").manifest_state == "blocked"
    graph = ts.load_graph(document=document())
    ready, blockers = ts.dependency_ready(session, project.id, graph.nodes["TASK-002"])
    assert ready is False
    assert any("failed its output contract" in b for b in blockers), blockers
    assert any("no value for" in b for b in blockers), blockers
    assert session.scalars(select(RunQueue).where(
        RunQueue.step_code == "TASK-002")).first() is None, "a blocked task is never queued"


def test_a_field_the_handler_did_not_write_is_sourced_from_the_rows_that_hold_it(
        engine, session, project, stubs):
    """Collectors read stored rows and name the source, so a contract value can be re-found by a reader."""
    session.add(models.SearchQueryLog(project_id=project.id, provider="crossref",
                                      database_label="Crossref API",
                                      query_text="constitutional sovereignty India",
                                      results_returned=12, status="OK"))
    session.add(models.ResearchProtocol(
        project_id=project.id, code="PROTO-1", version=1, is_current=True,
        fields={"screening_criteria": "- Peer-reviewed articles since 2010\n- English language",
                "scope_and_exclusions": "- Non-Indian comparative commentary\n- Blog posts"}))
    session.commit()

    stubs.behaviour["TASK-001"] = strategy_stub(
        omit=("query_sets", "inclusion_criteria", "exclusion_criteria", "jurisdictions"))
    run_first(session, stubs, document())

    report = verdict(session, "TASK-001")
    assert report["ok"] is True, report["blocking_reasons"]
    assert report["body_origin"] == "output_payload['search_strategy']"
    fields = dict(report["fields"])
    assert fields["query_sets"]["state"] == "present"
    assert fields["query_sets"]["source"].startswith("search_query_logs")
    assert "research_protocols[id=" in fields["inclusion_criteria"]["source"]
    assert "scope_and_exclusions" in fields["exclusion_criteria"]["source"]
    assert fields["jurisdictions"]["source"].startswith("research_projects.")
    assert set(report["collected_fields"]) == {"exclusion_criteria", "inclusion_criteria",
                                              "jurisdictions", "query_sets", "target_sources"}

    body = dict(bodies(session, project.id, "task:TASK-001", "search_strategy")[0].payload)
    assert "query_sets" in body["values"] and "query_sets" not in body["output_payload"]["search_strategy"]
    assert body["sources"]["query_sets"].startswith("search_query_logs")


def test_a_published_shortfall_is_carried_forward_rather_than_rescued(
        engine, session, project, stubs):
    """``concepts`` is declared but not emitted by this build: reported, excused, and still not a pass."""
    stubs.behaviour["TASK-001"] = strategy_stub(omit=("concepts",))
    run_first(session, stubs, document())
    row = task(session, "TASK-001")
    report = verdict(session, "TASK-001")

    assert report["missing_fields"] == ["concepts"]
    assert report["blocking_fields"] == [] and report["declared_not_emitted"] == ["concepts"]
    assert report["fields"]["concepts"]["declared_not_emitted"] is True
    assert report["ok"] is False, "a declared gap is still a gap"
    assert report["pass_to_dependents"] is True, "and it is not a new failure the graph must stop for"
    assert "refused" not in report["note"]
    assert row.manifest_state == "completed" and task(session, "TASK-002").manifest_state != "blocked"
    # The same shortfall was published from the manifest before anything ran, not invented afterwards.
    gaps = [g for g in ts.load_graph(document=document()).gaps
            if g.get("code") == "contract_partially_covered"]
    planning = [g for g in gaps if g.get("task_id") == "TASK-001"]
    assert planning and "concepts" in planning[0]["not_emitted"], gaps


def test_recording_twice_reuses_one_artifact_row_and_writes_a_second_body_version(
        engine, session, project, stubs):
    """Idempotent by content, versioned by intent: the unique triple is one row, the checkpoint is history."""
    run_id = run_first(session, stubs, document())
    row = task(session, "TASK-001")
    node = ts.load_graph(document=document()).nodes["TASK-001"]
    settings = SimpleNamespace(checkpoint_keep_versions=3)

    again = ta.record(session, project.id, node, row, settings=settings, run_id=run_id)
    session.commit()
    assert again["artifact_reused"] is True, "the same bytes must not add a second provenance row"
    assert len(artifacts(session, row)) == 1
    versions = bodies(session, project.id, "task:TASK-001", "search_strategy")
    assert [v.version for v in versions] == [1, 2], "a re-run is history, not an overwrite"
    assert sum(1 for v in versions if v.is_current) == 1
    assert versions[1].is_current is True

    row.output_payload = {"search_strategy": {"query_sets": ["a second answer"]}}
    session.commit()
    ta.record(session, project.id, node, row, settings=settings, run_id=run_id)
    session.commit()
    assert [v.version for v in bodies(session, project.id, "task:TASK-001", "search_strategy")] \
        == [1, 2, 3]
    assert len(artifacts(session, row)) == 2, "a different output is a different artifact"

    ta.record(session, project.id, node, row, settings=SimpleNamespace(checkpoint_keep_versions=1),
              run_id=run_id)
    session.commit()
    kept = bodies(session, project.id, "task:TASK-001", "search_strategy")
    assert [v.version for v in kept] == [4], "pruning follows the engine's own keep-count"
    assert kept[0].is_current is True


def test_an_unrecordable_artifact_blocks_dependants_instead_of_passing_silently(
        engine, session, project, stubs, monkeypatch):
    """If the record cannot be written, the row says so and the graph stops -- an absent verdict is not a pass."""
    run_first(session, stubs, document())
    row = task(session, "TASK-001")
    graph = ts.load_graph(document=document())

    def explode(*args, **kwargs):
        raise RuntimeError("the export directory is unwritable")

    monkeypatch.setattr(ta, "record", explode)
    reason = ts._record_output(session, project.id, graph.nodes["TASK-001"], row, settings=None,
                               run_id=1, reason="task_completed")
    verdict_row = verdict(session, "TASK-001")

    assert verdict_row["state"] == "recording_failed"
    assert verdict_row["pass_to_dependents"] is False and verdict_row["ok"] is False
    assert "could not be recorded" in verdict_row["blocking_reasons"][0]
    assert "dependents stay blocked" in reason
    ready, blockers = ts.dependency_ready(session, project.id, graph.nodes["TASK-002"])
    assert ready is False and any("output contract" in b for b in blockers), blockers


def test_a_task_body_row_does_not_count_as_a_delivered_export(engine, session, project, stubs):
    """``exports_delivered`` measures an artifact the author can open, not any row in the table."""
    run_first(session, stubs, document())
    check = next(c for c in readiness.assess(session, project, persist=False)["checks"]
                 if c["id"] == "exports_delivered")
    assert check["status"] == "NOT_RUN", check
    assert "0 file-backed" in check["evidence"]
    assert "1 task-body row(s) not counted" in check["evidence"]

    session.add(models.ExportArtifact(project_id=project.id, kind="DOCX", storage=ta.STORAGE_FILE,
                                      path="/tmp/paper.docx", sha256="0" * 64, byte_count=10,
                                      verification={}, generated_by="tester"))
    session.commit()
    check = next(c for c in readiness.assess(session, project, persist=False)["checks"]
                 if c["id"] == "exports_delivered")
    assert check["status"] == "PASS" and "1 file-backed" in check["evidence"]


def test_the_view_the_workbench_will_read_carries_the_verdict(engine, session, project, stubs):
    """``artifact_view`` is what ``GET .../tasks/artifacts`` will return, so it must be readable already."""
    stubs.behaviour["TASK-001"] = {"search_strategy": {"query_sets": ["x"]}}
    run_first(session, stubs, document())
    rows = ta.artifact_view(session, project.id)
    assert len(rows) == 1
    row = rows[0]
    assert row["task_code"] == "TASK-001" and row["artifact_type"] == "search_strategy"
    assert row["storage"] == "checkpoint" and row["path"] == ""
    assert row["contract_ok"] is False and row["pass_to_dependents"] is False
    assert row["missing_fields"] and row["declared_not_emitted"] == ["concepts"]
    assert row["failed_checks"] == ["schema_validation"], \
        "the manifest's own schema check is the field pass, so it fails with the fields"
    assert row["checkpoint_version"] == 1 and len(row["sha256"]) == 64
    assert row["bytes"] > 0 and row["generated_by"].startswith("manifest:")


# --------------------------------------------------------------------- the mechanism itself


def test_an_empty_list_is_a_result_only_when_the_collector_vouched_it():
    """The distinction the mechanism exists for: "we looked and found nothing" versus "nobody looked"."""
    both = {"artifact_type": "evidence_map", "format": "application/json",
            "required_fields": ["counter_evidence", "authorities"]}
    output = {"evidence_map": {"counter_evidence": [], "authorities": []}}

    strict = cs.validate_contract(both, output=output)
    assert strict["ok"] is False and strict["missing_fields"] == ["counter_evidence", "authorities"]
    assert strict["pass_to_dependents"] is False
    assert strict["fields"]["counter_evidence"]["state"] == "empty"
    assert any("no value for" in r for r in strict["blocking_reasons"])

    # The collector read the rows and found none: that is the finding, and the report says which.
    vouched = cs.validate_contract(both, output=output, empty_ok=["counter_evidence"],
                                  sources={"counter_evidence": "claim_evidence: 0 CONTRADICTS rows"})
    assert vouched["missing_fields"] == ["authorities"]
    assert vouched["blocking_fields"] == ["authorities"]
    assert vouched["fields"]["counter_evidence"] == {
        "state": "present", "source": "output_payload['evidence_map']", "value_empty": True,
        "empty_is_a_result": True, "declared_not_emitted": False}

    only = {"artifact_type": "evidence_map", "format": "application/json",
            "required_fields": ["counter_evidence"]}
    clean = cs.validate_contract(only, output=output, empty_ok=["counter_evidence"])
    assert clean["ok"] is True and clean["missing_fields"] == []
    assert clean["note"] == "the contract is satisfied by values this build can point at"

    # ``0`` and ``False`` are results too: a search that found nothing is not an omission.
    numeric = cs.validate_contract(
        {"artifact_type": "x", "format": "application/json", "required_fields": ["count", "flag"]},
        output={"x": {"count": 0, "flag": False}})
    assert numeric["ok"] is True and numeric["missing_fields"] == []


def test_an_unsupported_format_is_refused_even_when_every_field_is_present():
    """A body stored as JSON cannot be labelled as something else, however complete its fields are."""
    report = cs.validate_contract(
        {"artifact_type": "manuscript", "format": "application/vnd.openxmlformats",
         "required_fields": ["sections"]},
        output={"manuscript": {"sections": ["intro"]}})
    assert report["format_supported"] is False
    assert report["ok"] is False and report["pass_to_dependents"] is False
    assert report["missing_fields"] == []
    assert any("is not one this build persists" in r for r in report["blocking_reasons"])


def test_a_reused_readiness_verdict_that_failed_blocks_and_says_which_id_it_borrowed():
    """Reusing a verdict is not running a check -- but a borrowed FAIL is still a real signal."""
    contract = {"artifact_type": "draft", "format": "application/json",
                "required_fields": ["citation_report"]}
    verdicts = {"citation_integrity": {"status": "FAIL", "severity": "critical",
                                       "evidence": "3 markers unresolved"}}
    report = cs.validate_contract(
        contract, quality_checks=["citation_resolution_check", "argument_coherence_check"],
        output={"draft": {"citation_report": {"unresolved": 3}}}, verdicts=verdicts)

    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["citation_resolution_check"]["status"] == "failed"
    assert by_name["citation_resolution_check"]["readiness_check"] == "citation_integrity"
    assert "3 markers unresolved" in by_name["citation_resolution_check"]["detail"]
    assert by_name["argument_coherence_check"]["status"] == "declared_unimplemented"
    assert report["failed_checks"] == ["citation_resolution_check"]
    assert report["checks_not_run"] == ["argument_coherence_check"]
    assert report["pass_to_dependents"] is False

    # With no persisted assessment at all, the check is reported as not run -- never as passed.
    absent = cs.validate_contract(contract, quality_checks=["citation_resolution_check"],
                                 output={"draft": {"citation_report": {"unresolved": 0}}})
    assert absent["checks"][0]["status"] == "not_run"
    assert absent["failed_checks"] == [] and absent["ok"] is True


def test_collectors_never_invent_a_value_for_a_field_this_build_cannot_read(
        engine, session, project, stubs):
    """A task with no stored rows behind it gets an absent field, not an empty dict dressed up as data."""
    stubs.behaviour["TASK-001"] = {"search_strategy": {"concepts": ["x"]}}
    run_first(session, stubs, document())
    fields = dict(verdict(session, "TASK-001")["fields"])

    assert fields["target_sources"]["state"] == "absent"
    assert fields["target_sources"]["source"] is None
    assert fields["inclusion_criteria"]["state"] == "absent", "no protocol row exists to read"
    assert fields["jurisdictions"]["state"] == "present", "the project record itself holds this one"
    assert cs.field_state({}) == "empty" and cs.field_state(None) == "absent"
