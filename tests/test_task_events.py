"""The manifest's event stream, read back out of the queue's own ``run_events`` table.

The approved plan pins four properties for this module: the sixteen declared event names are complete,
the eleven required audit fields are non-null on every record, replay is ordered by a cursor that a
restart can resume from, and one project's stream does not contain another's rows. Everything here runs
against a real SQLite file driven by the platform's own worker loop -- the step *handler* is the only
substituted part, because what is under test is what the platform records rather than the research.

Three things beyond the plan's list are insisted on, because each is a way an event log can look
complete and still mislead:

* **The ledger and the stream cannot disagree.** Every hop writes an ``AuditLog`` row and an event, so
  the tests compare the two records field by field rather than trusting either alone.
* **A row has to hang on a real attempt.** ``run_events.run_queue_id`` is a non-null foreign key, so an
  event for a task that never reached the queue would need an invented parent; the tests prove the
  emitter returns nothing instead.
* **A name with no writer stays unfilled.** Two declared events have no emission point in this build.
  They are reported as a gap, and the tests assert the emitter *refuses* them -- synthesising a row to
  make a count line up is the same fabrication as a sample output passed off as a run.
"""
from __future__ import annotations

import copy
from collections import Counter
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from legalresearch.db import base as db_base
from legalresearch.db import models, models_queue
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.db.models_queue import RunEvent, RunQueue
from legalresearch.domain import task_events as de
from legalresearch.domain.task_states import MANIFEST_STATES
from legalresearch.orchestration import engine as engine_module
from legalresearch.orchestration import flow_runner, manifest as mf, manifest_authority
from legalresearch.services import task_events as te
from legalresearch.services import tasks as ts

KEEP = ("TASK-001", "TASK-002")
#: Fields the document asks for that a record can legitimately leave empty: an artifact id list is
#: empty when none was read, and the agent columns are empty when no agent ran.
OPTIONALLY_EMPTY = frozenset({"agent_role", "agent_version", "input_artifact_ids",
                              "output_artifact_ids"})


# --------------------------------------------------------------------- the fixture


@pytest.fixture()
def engine(tmp_path):
    """The global engine on this test's file, with two projects so isolation has something to prove."""
    saved = (db_base._engine, db_base._SessionFactory)
    try:
        eng = set_engine_for_url(f"sqlite:///{(tmp_path / 'events.db').as_posix()}")
        init_schema(eng, with_fts=False)
        with session_scope() as db:
            for code, title in (("MEV1", "Event stream fixture"), ("MEV2", "The other researcher")):
                db.add(models.ResearchProject(code=code, title=title, jurisdiction="India",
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
def stubs(monkeypatch):
    """A deterministic handler, so the state changes and artifacts under test are real ones."""
    from legalresearch.orchestration import handlers  # noqa: F401 - registers the real handlers first

    def produce(ctx):
        contract = dict(ctx.step.payload.get("output_contract") or {})
        name = str(contract.get("artifact_type") or "artifact")
        body = {field: {"task_id": ctx.step.code, "produced_by": "stub"}
                for field in (contract.get("required_fields") or [])}
        return {name: body or {"task_id": ctx.step.code}}

    def install(graph):
        for node in graph.nodes.values():
            monkeypatch.setitem(engine_module.HANDLERS, node.step.handler, produce)

    return SimpleNamespace(install=install)


# ---------------------------------------------------------------------- the helpers


def document(keep=KEEP) -> dict:
    """The shipped workflow cut to the tasks a test needs, with its real contracts left intact."""
    doc = copy.deepcopy(mf.load_manifest())
    doc["tasks"] = [copy.deepcopy(t) for t in doc["tasks"] if t["task_id"] in keep]
    flow = doc["workflows"][0]
    flow["task_ids"] = list(keep)
    flow["entry_task_ids"] = [keep[0]]
    flow["terminal_task_ids"] = [keep[-1]]
    return doc


def project_by(session, code: str) -> models.ResearchProject:
    return session.scalars(select(models.ResearchProject)
                           .where(models.ResearchProject.code == code)).one()


def task(session, code: str, project_id: int) -> models.ResearchTask:
    return session.scalars(select(models.ResearchTask).where(
        models.ResearchTask.project_id == project_id,
        models.ResearchTask.code == code)).one()


def plan_and_drain(session, stubs, project, doc) -> dict:
    """Plan the graph, run every task the queue can execute, and hand back what a test needs."""
    graph = ts.load_graph(document=doc)
    stubs.install(graph)
    planned = ts.plan_run(session, project, actor="tester", document=doc)
    flow_runner.drain_queue(max_items=8, pool_caps=ts.pool_caps(graph, threads=4))
    session.expire_all()
    return {"graph": graph, "run_id": int(planned["run"]["id"]),
            "project_id": int(project.id)}


def raw_events(session) -> list[models.RunEvent]:
    return list(session.scalars(select(models.RunEvent).order_by(models.RunEvent.id)))


def ledger_rows(session, project_id: int) -> list[models.AuditLog]:
    return list(session.scalars(
        select(models.AuditLog)
        .where(models.AuditLog.project_id == project_id,
               models.AuditLog.action.like("task.state.%"))
        .order_by(models.AuditLog.id)))


# --------------------------------------------------------------- the vocabulary itself


def test_the_document_sixteen_names_are_the_platforms_whole_vocabulary():
    """The tuple is the manifest's list, in the manifest's order, with nothing added or dropped."""
    declared = list(mf.load_manifest()["observability"]["emit_events"])
    assert list(de.TASK_EVENTS) == declared, "the vocabulary drifted from the document it came from"
    assert len(de.TASK_EVENTS) == 16 and len(set(de.TASK_EVENTS)) == 16
    assert all(de.is_task_event(name) for name in declared)
    assert de.is_task_event("task.done") is False and de.is_task_event("") is False
    assert de.is_task_event(7) is False, "a name is a string; anything else is not the vocabulary"


def test_the_document_eleven_audit_fields_each_name_a_column_that_exists(engine, session):
    """``required_audit_fields`` has to resolve to storage, not to a key inside ``detail_json``."""
    doc = mf.load_manifest()["observability"]
    assert list(de.AUDIT_FIELDS) == list(doc["required_audit_fields"])
    assert len(de.AUDIT_FIELDS) == 11 and set(de.AUDIT_FIELDS) == set(de.AUDIT_FIELD_COLUMNS)

    live = {str(row[1]) for row in session.execute(text("PRAGMA table_info(run_events)"))}
    for field in de.AUDIT_FIELDS:
        table, _, column = de.audit_field(field).partition(".")
        assert table == "run_events", f"{field} was mapped outside the event log"
        assert column in live, f"{field} points at a column that the table does not have"
        assert hasattr(models.RunEvent, column), f"{field} has no attribute to write through"
    assert de.audit_field("not_a_declared_field") == ""


def test_the_event_maps_agree_with_the_declared_state_machine():
    """Two mappings describe the same hops; this is what stops them drifting apart silently."""
    assert set(de.STATE_EVENTS) == set(MANIFEST_STATES), "every declared state is accounted for"
    assert set(de.HOP_EVENT) <= set(MANIFEST_STATES)
    for state, event in de.HOP_EVENT.items():
        assert event in de.STATE_EVENTS[state], f"{state} is mapped by HOP_EVENT but not by STATE_EVENTS"
        assert event in de.HOP_EVENTS and event in de.WRITTEN_EVENTS
        assert de.hop_event(state) == event
    assert de.hop_event("blocked") == "" and de.hop_event("not_a_state") == ""

    # ``validating`` has no incoming-edge name on purpose: arriving says nothing about the verdict.
    assert "validating" not in de.HOP_EVENT
    assert set(de.STATE_EVENTS["validating"]) == {"task.validation_passed",
                                                 "task.validation_failed"}
    assert set(de.HOP_VERDICT) == set(de.HOP_EVENT)
    assert set(de.HOP_VERDICT.values()) <= set(de.POLICY_VERDICTS)

    assert de.WRITTEN_EVENTS == de.HOP_EVENTS | de.DECISION_EVENTS
    assert de.UNWRITTEN_EVENTS == set(de.TASK_EVENTS) - set(de.WRITTEN_EVENTS)
    assert set(de.UNWRITTEN_REASON) == set(de.UNWRITTEN_EVENTS)
    assert all(de.UNWRITTEN_REASON[name] for name in de.UNWRITTEN_EVENTS)


def test_a_policy_verdict_is_one_the_reader_recognises():
    """``policy_decision`` is queryable because its first word comes from a closed set."""
    assert de.policy_decision("allowed", "every declared dependency is satisfied") \
        == "allowed: every declared dependency is satisfied"
    assert de.policy_decision("REFUSED") == "refused", "the verdict is normalised, not stored raw"
    assert de.policy_decision("halted", "a   great   many   words") == "halted: a great many words"
    assert len(de.policy_decision("allowed", "x" * 900)) == 300
    with pytest.raises(ValueError, match="not one of"):
        de.policy_decision("probably-fine")
    # ``ACTOR_TYPES`` is the platform's own set, not a fourth kind invented for the log.
    from legalresearch.domain import identity

    assert de.ACTOR_TYPES == identity.ACTOR_KINDS


# ------------------------------------------------------------------------ the emitter


@pytest.fixture()
def run(engine, session, stubs):
    """One drained two-task manifest run, which is the record the rest of the module reads."""
    return plan_and_drain(session, stubs, project_by(session, "MEV1"), document())


def test_the_emitter_refuses_a_name_it_has_no_reason_to_write(engine, session, run):
    """An event is a record of something that happened, so an unwritten name raises rather than rows."""
    pid = run["project_id"]
    row = task(session, "TASK-001", pid)
    queue_id = te.queue_row_id(session, pid, "TASK-001", run["run_id"])
    before = len(raw_events(session))

    for name in sorted(de.UNWRITTEN_EVENTS):
        with pytest.raises(ValueError, match="no emission point"):
            te.emit(session, event=name, project_id=pid, queue_id=queue_id, task=row)
    with pytest.raises(ValueError, match="not one of the sixteen"):
        te.emit(session, event="task.finished", project_id=pid, queue_id=queue_id, task=row)
    with pytest.raises(ValueError, match="is not one of"):
        te.emit(session, event="task.completed", project_id=pid, queue_id=queue_id, task=row,
                who="ROBOT")
    with pytest.raises(ValueError, match="not one of"):
        te.emit(session, event="task.completed", project_id=pid, queue_id=queue_id, task=row,
                decision="probably-fine")
    session.rollback()
    assert len(raw_events(session)) == before, "a refused emit must not leave a half-written row"


def test_an_event_without_an_attempt_is_declined_rather_than_given_a_parent(engine, session, run):
    """``run_queue_id`` is not null: a task with no queue row belongs to the ledger, not the stream."""
    pid = run["project_id"]
    row = task(session, "TASK-001", pid)
    before = len(raw_events(session))

    assert te.emit(session, event="task.cancelled", project_id=pid, queue_id=0, task=row) is None
    assert te.for_hop(session, row, "cancelled", run_id=999_999) is None
    session.commit()
    assert len(raw_events(session)) == before

    # And every task event that does exist names a queue row that really is there.
    orphans = session.scalar(
        select(func.count()).select_from(RunEvent).where(
            RunEvent.task_id != "",
            RunEvent.run_queue_id.not_in(select(RunQueue.id))))
    assert orphans == 0, "an event that describes no attempt is not evidence of one"


def test_a_state_change_with_no_event_still_reaches_the_access_ledger(engine, session, run):
    """The two records have different reach: a cancelled, never-queued task is only in the ledger."""
    pid = run["project_id"]
    row = models.ResearchTask(project_id=pid, code="TASK-900", name="never queued",
                              depends_on=[], input_payload={"agent_role": "gap_analyst"},
                              # What ``plan_run`` seeds for a declared row: an empty column means
                              # "never declared in a manifest", and nothing can hop out of that.
                              manifest_state="pending")
    session.add(row)
    session.commit()
    ledger_before = len(ledger_rows(session, pid))

    ended = ts.advance(session, row, "cancelled", reason="the run was stopped before it started",
                       actor="Meera Krishnan", human=True, run_id=run["run_id"])
    session.commit()
    assert ended == "cancelled"
    assert len(ledger_rows(session, pid)) == ledger_before + 1, "the ledger records every state change"
    assert te.replay(session, pid, task_code="TASK-900") == []


# ----------------------------------------------------------- a run, read back out


def test_a_drained_run_records_the_events_in_the_order_the_work_happened(engine, session, run):
    """Created, then offered, then leased, then run, then judged, then ended -- never a tidied-up lie."""
    pid = run["project_id"]
    rows = te.replay(session, pid, task_code="TASK-001")
    kinds = [row.kind for row in rows]
    assert kinds == ["task.created", "task.ready", "task.claimed", "task.started",
                     "task.artifact_created", "task.validation_passed", "task.completed"], kinds
    assert [row.id for row in rows] == sorted(row.id for row in rows)

    second = [row.kind for row in te.replay(session, pid, task_code="TASK-002")]
    assert second[:4] == ["task.created", "task.ready", "task.claimed", "task.started"], second
    # TASK-002 is skipped by the shipped workflow, and the manifest names no event for a skip: the
    # compiler publishes that as a gap rather than the emitter borrowing another name for it.
    assert task(session, "TASK-002", pid).manifest_state == "skipped"
    assert "task.completed" not in second

    # The lease log is not duplicated into the task stream: queue rows carry no task code.
    internal = [row.kind for row in raw_events(session) if not row.task_id]
    assert internal and all(name in models_queue.QUEUE_STATES for name in internal)
    assert all(row.task_id for row in te.replay(session, pid))


def test_every_event_carries_the_fields_the_document_asks_for(engine, session, run):
    """Eleven audit fields, on every manifest event, as columns -- the plan's central requirement."""
    pid = run["project_id"]
    rows = te.replay(session, pid)
    assert rows, "a real run has to have produced a real stream"
    graph = run["graph"]

    for row in rows:
        view = te.event_view(row)
        assert set(de.AUDIT_FIELDS) <= set(view)
        assert len(view["event_id"]) == 36
        assert view["task_instance_id"] in KEEP
        assert view["project_id"] == pid
        assert view["timestamp"] and view["action"] in de.TASK_EVENTS
        assert view["actor_type"] in de.ACTOR_TYPES
        verdict, _, _ = view["policy_decision"].partition(":")
        assert verdict in de.POLICY_VERDICTS, view["policy_decision"]
        assert ": " in view["policy_decision"], "a verdict with no reason is a claim, not a decision"
        assert isinstance(view["input_artifact_ids"], list)
        assert isinstance(view["output_artifact_ids"], list)
        assert view["detail"]["task_row_id"] > 0

        node = graph.nodes[view["task_instance_id"]]
        assert view["detail"]["manifest_role"] == node.step.payload["agent_role"]
        if node.step.agent:
            assert view["agent_role"] == node.step.agent
            assert len(view["agent_version"]) == 12
        else:
            assert view["agent_role"] == "" and view["agent_version"] == "", \
                "no agent ran this step, so the record must not name one"

        # The only fields allowed to be empty are the four that mean "there was nothing here".
        empty = {f for f in de.AUDIT_FIELDS if not view[f]}
        assert empty <= OPTIONALLY_EMPTY, (view["action"], sorted(empty))


def test_the_agent_behind_a_step_is_recorded_with_its_content_digest(engine, session, run):
    """``agent_version`` is a digest of the registered agent, because no role has a release number."""
    pid = run["project_id"]
    row = task(session, "TASK-001", pid)
    queue_id = te.queue_row_id(session, pid, "TASK-001", run["run_id"])
    row.agent_name = "indian_legal_research"
    session.commit()

    event = te.emit(session, event="task.started", project_id=pid, queue_id=queue_id, task=row,
                    reason="the step handler started")
    expected = manifest_authority.agent_version("indian_legal_research")
    assert event.agent_role == "indian_legal_research"
    assert event.agent_version == expected["agent_version"]
    assert expected["version_kind"] == "content_digest", "the field is labelled for what it is"

    row.agent_name = "an_agent_this_build_does_not_register"
    event = te.emit(session, event="task.completed", project_id=pid, queue_id=queue_id, task=row,
                    reason="it ended")
    assert event.agent_role == "an_agent_this_build_does_not_register"
    assert event.agent_version == "", "an unknown agent has no version; blank says so, a guess does not"


def test_the_artifact_and_its_verdict_are_two_rows_about_one_output(engine, session, run):
    """A body can be stored faithfully and still fail its contract: the stream keeps those apart."""
    pid = run["project_id"]
    rows = {row.kind: row for row in te.replay(session, pid, task_code="TASK-001")}
    stored, judged = rows["task.artifact_created"], rows["task.validation_passed"]

    assert stored.output_artifact_ids and all(isinstance(i, int) for i in
                                              stored.output_artifact_ids)
    # "Ids, not contents": the event names the row, and the row is where the digest lives.
    artifact = session.get(models.ExportArtifact, int(stored.output_artifact_ids[0]))
    assert len(artifact.sha256) == 64 and artifact.byte_count > 0
    assert "sha256" not in stored.detail_json, "a second copy of the digest is a second thing to drift"
    assert stored.detail_json["reused"] is False
    # The ids follow the act: the rows the step *produced* are outputs on the creation event, and the
    # same rows are the *inputs* of the event that checked them. A verdict that names nothing could be
    # about any artifact the task ever wrote.
    assert judged.input_artifact_ids == stored.output_artifact_ids
    assert judged.output_artifact_ids == [], "a validation decides, it does not produce"
    assert judged.policy_decision == "allowed: contract satisfied"
    assert judged.detail_json["missing_fields"] == []
    assert judged.detail_json["pass_to_dependents"] is True
    assert int(stored.run_queue_id) == int(judged.run_queue_id), \
        "both describe the same attempt, not one invented for the verdict"


def test_a_human_decision_is_recorded_as_a_person_acting(engine, session, run):
    """Gate answers are where ``actor_type`` matters most, so it must not read as SYSTEM."""
    pid = run["project_id"]
    row = task(session, "TASK-001", pid)
    queue_id = te.queue_row_id(session, pid, "TASK-001", run["run_id"])

    asked = te.emit(session, event="task.human_approval_requested", project_id=pid,
                    queue_id=queue_id, task=row, human=True, actor="Meera Krishnan",
                    reason="the manuscript is ready for a person",
                    detail={"gate": "FINAL_MANUSCRIPT"})
    approved = te.emit(session, event="task.human_approved", project_id=pid, queue_id=queue_id,
                       task=row, human=True, actor="Meera Krishnan", reason="signed by hand")
    rejected = te.emit(session, event="task.human_rejected", project_id=pid, queue_id=queue_id,
                       task=row, human=True, decision="refused", actor="Meera Krishnan",
                       reason="the contribution claim is unsupported")
    stated = te.emit(session, event="task.retry_scheduled", project_id=pid, queue_id=queue_id,
                     task=row, who="AGENT", reason="the agent asked for another attempt")

    assert asked.actor_type == approved.actor_type == rejected.actor_type == "USER"
    assert rejected.policy_decision.startswith("refused:")
    assert asked.detail_json["gate"] == "FINAL_MANUSCRIPT"
    assert asked.detail_json["actor"] == "Meera Krishnan", "who acted is answerable without a join"
    assert stated.actor_type == "AGENT", "AGENT is stated by a caller that knows, never inferred"


def test_the_record_is_readable_as_the_workbench_will_read_it(engine, session, run):
    """``event_view`` is the API's row shape, so the eleven names arrive under the document's spelling."""
    pid = run["project_id"]
    first = te.replay(session, pid, task_code="TASK-001")[0]
    view = te.event_view(first)
    assert view["action"] == "task.created"
    assert view["cursor"] == int(first.id) and view["queue_id"] == int(first.run_queue_id)
    assert set(de.AUDIT_FIELDS) <= set(view)
    assert "detail_json" not in view, "the raw column is not the reader's contract"


# ------------------------------------------------------------- the ledger alongside it


def test_each_hop_writes_exactly_one_event_and_one_ledger_row_about_the_same_act(engine, session,
                                                                                run):
    """One audit record per state change, not one per progress tick -- and the two must agree."""
    pid = run["project_id"]
    events = te.replay(session, pid)
    rows = ledger_rows(session, pid)
    inverse = {event: state for state, event in de.HOP_EVENT.items()}

    paired = Counter((f"task.state.{inverse[row.kind]}", row.actor_type,
                      row.detail_json.get("actor", ""))
                     for row in events if row.kind in inverse)
    from_ledger = Counter((row.action, row.actor_kind, row.actor) for row in rows
                          if row.action.rsplit(".", 1)[-1] in de.HOP_EVENT)
    assert paired == from_ledger, "the stream and the access ledger disagree about who did what"
    assert paired, "a drained run that paired nothing would pass this test vacuously"

    # ``blocked`` and ``skipped`` have no declared event, so they reach the ledger alone: the ledger is
    # never shorter than the hop stream, and the difference is exactly the unnamed states.
    assert len(rows) >= sum(paired.values())
    unnamed = [row.action for row in rows if row.action.rsplit(".", 1)[-1] not in de.HOP_EVENT]
    assert set(unnamed) <= {"task.state.blocked", "task.state.skipped"}, unnamed

    # A decision event adds no ledger row of its own: an artifact and a verdict are progress.
    borrowed = session.scalar(
        select(func.count()).select_from(models.AuditLog).where(
            models.AuditLog.project_id == pid,
            models.AuditLog.action.in_(sorted(de.DECISION_EVENTS))))
    assert borrowed == 0, "the ledger records the platform's decisions, not each tick of a step"
    assert any(row.kind == "task.artifact_created" for row in events)


# -------------------------------------------------------------------------- replay


def test_a_replay_cursor_resumes_without_repeating_or_losing_a_row(engine, session, run):
    """The cursor is ``run_events.id``: a worker that died at row N asks for N and gets the rest."""
    pid = run["project_id"]
    whole = te.replay(session, pid)
    assert len(whole) >= 8
    mid = whole[3].id

    tail = te.replay(session, pid, after=mid)
    assert [row.id for row in tail] == [row.id for row in whole[4:]]
    assert all(row.id > mid for row in tail)
    assert te.replay(session, pid, after=whole[-1].id) == []
    # A limit is honoured, and the page boundary is itself a usable cursor.
    page = te.replay(session, pid, limit=3)
    assert [row.id for row in page] == [row.id for row in whole[:3]]
    assert te.replay(session, pid, after=page[-1].id, limit=3)[0].id == whole[3].id


def test_one_projects_stream_contains_nothing_from_another(engine, session, run, stubs):
    """Same task codes, same workflow, two projects: neither reads the other's record."""
    pid_a = run["project_id"]
    second = plan_and_drain(session, stubs, project_by(session, "MEV2"), document())
    pid_b = second["project_id"]

    stream_a, stream_b = te.replay(session, pid_a), te.replay(session, pid_b)
    assert stream_a and stream_b
    assert {row.project_id for row in stream_a} == {pid_a}
    assert {row.project_id for row in stream_b} == {pid_b}
    assert not {row.id for row in stream_a} & {row.id for row in stream_b}
    assert {row.task_id for row in stream_a} == {row.task_id for row in stream_b} == set(KEEP), \
        "the isolation is by project, not by which task happened to run"

    # The attempt lookup is scoped the same way, so an event cannot be hung on another project's lease.
    queue_a = te.queue_row_id(session, pid_a, "TASK-001", run["run_id"])
    queue_b = te.queue_row_id(session, pid_b, "TASK-001", second["run_id"])
    assert queue_a and queue_b and queue_a != queue_b
    assert te.queue_row_id(session, pid_a, "TASK-001", second["run_id"]) == 0
    assert te.replay(session, pid_a, task_code="TASK-002") == \
        [row for row in stream_a if row.task_id == "TASK-002"]
    assert te.replay(session, 999_999) == []


def test_the_compiler_publishes_the_events_this_build_cannot_write(engine, session, run):
    """Declared, in the vocabulary, and unfilled: reported as a gap instead of quietly dropped."""
    del run, session
    gaps = [g for g in ts.load_graph().gaps if g.get("code") == "event_not_written"]
    assert {g["kind"] for g in gaps} == {"event"}
    assert {g["task_id"] for g in gaps} == {"*"}, "the gap is about the vocabulary, not one task"
    names = {g["detail"].split("'")[1] for g in gaps}
    assert names == set(de.UNWRITTEN_EVENTS) == {"task.tool_requested", "task.tool_completed"}
    assert all("no manifest handler invokes an external tool" in g["detail"] for g in gaps)
    assert not names & set(de.WRITTEN_EVENTS), "a written event must not be reported as missing"


def test_states_without_an_incoming_event_are_published_at_plan_time(engine, session, run):
    """The two states a hop cannot name are a documented limit of the document, not of this build."""
    del run, session
    gaps = [g for g in ts.load_graph().gaps if g.get("code") == "state_without_event"]
    named = {g["detail"].split("'")[1] for g in gaps}
    silent = {s for s, evts in de.STATE_EVENTS.items() if not evts}
    assert named == silent == {"blocked", "skipped"}, named
