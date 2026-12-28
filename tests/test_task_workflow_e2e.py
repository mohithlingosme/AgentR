"""The shipped manifest, run end to end by the platform's own handlers, with nothing on the wire.

Every other manifest module substitutes one layer and says so: ``test_task_execution.py`` replaces the
handlers to watch the scheduler's bookkeeping, ``test_task_artifacts.py`` feeds contracts by hand,
``test_task_authority.py`` interrogates the tool resolver. This module replaces **only the provider
adapters** and runs the real eight-step graph — ``S06-search-plan``, ``S07-discovery``,
``S13-legal-discovery``, ``S26-synthesis``, ``S05-originality``, ``S03-problem``, ``S28-draft``,
``S36-package`` — through ``orchestration/engine.py``, ``orchestration/flow_runner.py``,
``services/queue.py``, ``services/task_artifacts.py`` and ``services/gates.py``. It answers the
question the others cannot: does the compiled manifest actually execute, and where does it stop?

The substitution boundary is narrow on purpose. ``providers/registry.py``'s adapter list is replaced by
three deterministic adapters so the collection paths run without keys, money or an internet connection.
Offline mode is **not** used: ``providers/base.py`` disables every adapter under it, so the fan-out,
ingest and dedupe code would never run and the proof would be about nothing. Instead ``HttpGateway.get``
and ``requests.get``/``requests.post`` are tripwires that record and raise, so a leak fails loudly
rather than opening a socket. ``tests/test_offline_guard.py`` stays the offline-path proof.

What the walk reaches is not a finish line, and that is the most important thing asserted here.
TASK-001 and TASK-002 complete for real; TASK-003 parks on ``PRIMARY_AUTHORITY_REVIEW``, is decided by
a named person, runs, and produces a legal authority register that is empty — because an empty register
is exactly what a build with no legal-publisher access genuinely has. Its contract refuses it, TASK-004
is never queued, and the run ends ``FAILED`` naming the five tasks that did not finish. Seeding sample
authorities would turn that honest stop into a fabricated pass, so nothing here is seeded: the
assertions cover how far it got, that the stop is reasoned from stored rows, and that it cost nothing.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.config import Settings, activate_settings, get_settings
from legalresearch.cost.ledger import CostController
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.db.models_queue import RunEvent, RunQueue
from legalresearch.domain import task_events as de
from legalresearch.domain.enums import (ApprovalGate, ApprovalState, CostClass, SourceKind,
                                        SourceType, TaskStatus)
from legalresearch.orchestration import engine as engine_module
from legalresearch.orchestration import flow_runner, handlers, manifest as mf
from legalresearch.planning import protocol as protocol_service
from legalresearch.providers import http as http_mod
from legalresearch.providers import registry
from legalresearch.providers.base import ProviderAdapter, SearchResponse
from legalresearch.providers.http import HttpGateway
from legalresearch.services import projects as project_service
from legalresearch.services import tasks as ts

HUMAN = "Prof. Rao"
DRIVER = "workflow-e2e"

#: The manifest's own handlers, keyed by the task that compiles onto them.
GRAPH_HANDLERS = {
    "TASK-001": "S06-search-plan", "TASK-002": "S07-discovery", "TASK-003": "S13-legal-discovery",
    "TASK-004": "S26-synthesis", "TASK-005": "S05-originality", "TASK-006": "S03-problem",
    "TASK-007": "S28-draft", "TASK-008": "S36-package",
}

#: The ids the stub registry installs. Scholarly indexes only: no legal publisher is stood in for,
#: which is why TASK-003's register is genuinely empty rather than invented.
STUB_IDS = ("stub-scholar", "stub-legal", "stub-archive")


def _text(value: object) -> str:
    return str(getattr(value, "value", value) or "")


class StubAdapter(ProviderAdapter):
    """A deterministic, free, keyless stand-in for one index.

    ``search`` returns three records with stable identifiers so the collector's ingest/dedupe path runs
    over real rows. It never touches the ``http`` argument it is handed, which is the point: the adapter
    is the only substituted part, and the tripwires show no handler reaches past it.
    """

    id = "stub-scholar"
    label = "Stub Scholar"
    cost_class = CostClass.FREE
    capabilities = {"keyword_search", "title_search", "doi_lookup"}
    requires_key = False
    default_enabled = True

    def search(self, http, request):
        recs = self.records(range(3), lambda i: self.make_record(
            provider_record_id=f"{self.id}-{i}",
            title=f"{request.query[:40]} studied from angle {i}",
            authors=["R. Rao"], year=2019 + i, venue="Journal of Stub Studies",
            doi=f"10.5555/stub.{self.id}.{i}",
            abstract="A record produced by a deterministic test adapter, with no network call.",
            source_type=SourceType.ACADEMIC_ARTICLE, kind=SourceKind.SCHOLARLY_PUBLICATION,
            peer_reviewed=True, peer_review_basis="stub venue", is_open_access=True,
        ))
        return SearchResponse(provider=self.id, query_text=request.query, records=recs,
                              total_available=len(recs), status="OK")


class Tripwire:
    """Records an attempted call, then fails the way an unreachable host would."""

    def __init__(self, name: str, seen: list[str]):
        self.name = name
        self.seen = seen

    def __call__(self, url, *args, **kwargs):
        self.seen.append(f"{self.name}:{url}")
        raise AssertionError(f"the manifest walkthrough attempted a network call: "
                             f"{self.name} {url}")


# --------------------------------------------------------------------- the walkthrough


@pytest.fixture(scope="module")
def walk(tmp_path_factory):
    """Plan the shipped workflow, drain it, decide its gates as a person, keep what happened.

    Module-scoped because the whole walk costs a few seconds and every test below reads the same frozen
    outcome: one execution, many assertions, and no test able to nudge the graph forward for another.
    Everything global the test borrows is saved and restored by hand, since ``monkeypatch`` is
    function-scoped and cannot outlive one test.
    """
    root = tmp_path_factory.mktemp("workflow-e2e")
    saved = (db_base._engine, db_base._SessionFactory)
    saved_adapters = registry._ADAPTER_TYPES
    saved_gateway = HttpGateway.get
    saved_requests = (http_mod.requests.get, http_mod.requests.post)
    gateway_calls: list[str] = []
    wire_calls: list[str] = []

    engine = set_engine_for_url(f"sqlite:///{(root / 'e2e.db').as_posix()}")
    init_schema(engine, with_fts=False)
    # ``llm_backend`` stays at its default of ``none``: the deterministic agents write their own
    # sections, so the whole graph runs without one model call. Paid APIs stay off, as always.
    settings = Settings(
        data_dir=root / "data", database_path=root / "e2e.db",
        upload_dir=root / "u", cache_dir=root / "c", output_dir=root / "o",
        export_dir=root / "e", log_dir=root / "l",
        offline_mode=False, allow_paid_apis=False, run_worker_in_process=False,
    )
    settings.ensure_dirs()
    # Gateways and the cost controller are built deep inside a service call from ``get_settings()``, so
    # these switches only hold if they are the process-wide ones for the duration of the walk.
    previous = activate_settings(settings)
    registry._ADAPTER_TYPES = tuple(
        type(f"Stub{i}", (StubAdapter,), {
            "id": pid, "label": pid,
            "capabilities": {"keyword_search", "title_search", "doi_lookup"}})
        for i, pid in enumerate(STUB_IDS))
    HttpGateway.get = Tripwire("gateway", gateway_calls)
    http_mod.requests.get = Tripwire("requests.get", wire_calls)
    http_mod.requests.post = Tripwire("requests.post", wire_calls)

    session = Session(bind=engine, expire_on_commit=False)
    try:
        with session_scope() as db:
            project = models.ResearchProject(
                code="E2E", title="Judicial review of emergency provisions in India",
                research_problem="How has the Supreme Court's reading of Article 359 changed since 1976?",
                jurisdiction="India", keywords=["emergency", "judicial review", "Article 359"],
                allow_network=True, budget_max_inr=200.0, currency="INR", status="ACTIVE")
            db.add(project)
            db.commit()
            pid = int(project.id)

        # A protocol derived by the platform from the project's own rows -- TASK-001's contract reads
        # its screening criteria from it, so it has to be generated rather than supplied.
        with session_scope() as db:
            protocol_service.generate(db, pid, actor=DRIVER, settings=settings)
            db.commit()

        doc = mf.load_manifest()
        graph = ts.load_graph(settings, document=doc)
        planned = ts.plan_run(session, _project(session, pid), actor=DRIVER,
                              settings=settings, document=doc)
        session.expire_all()

        drains: list[int] = []
        decisions: list[str] = []
        releases: list[str] = []
        for _ in range(12):
            drains.append(flow_runner.drain_queue(
                max_items=8, pool_caps=ts.pool_caps(graph, threads=4)))
            session.expire_all()
            if drains[-1] == 0:
                break
            # A person works the inbox, then asks the platform to resume what it parked. This is the
            # product's own pair of calls: ``decide_approval`` (USER actor) and ``release_task``.
            for rec in session.scalars(select(models.ApprovalRecord).where(
                    models.ApprovalRecord.project_id == pid,
                    models.ApprovalRecord.state == ApprovalState.PENDING)).all():
                project_service.decide_approval(session, int(rec.id), approve=True,
                                                decided_by=HUMAN, note="walkthrough decision")
                decisions.append(_text(rec.gate))
            session.commit()
            for parked in session.scalars(select(models.ResearchTask).where(
                    models.ResearchTask.project_id == pid,
                    models.ResearchTask.manifest_state == "needs_human_review")).all():
                ts.release_task(session, pid, str(parked.code), actor=HUMAN, settings=settings)
                releases.append(str(parked.code))
                session.commit()
        session.expire_all()

        adapters = [a for a in registry.all_adapters(settings) if a.is_enabled()]
        tasks = {str(t.code): t for t in session.scalars(
            select(models.ResearchTask).where(models.ResearchTask.project_id == pid))}
        yield SimpleNamespace(
            settings=settings, pid=pid, graph=graph, planned=planned, drains=drains,
            decisions=decisions, releases=releases, session=session, tasks=tasks,
            contracts={c: dict((tasks[c].checkpoint or {}).get("contract") or {}) for c in tasks},
            run=session.scalars(select(models.FlowRun).where(
                models.FlowRun.id == int(planned["run"]["id"]))).one(),
            queue_rows={r.step_code: r for r in session.scalars(
                select(RunQueue).where(RunQueue.project_id == pid))},
            artifacts=list(session.scalars(select(models.ExportArtifact)
                                           .order_by(models.ExportArtifact.id))),
            events=list(session.scalars(select(RunEvent).order_by(RunEvent.id))),
            approvals=list(session.scalars(select(models.ApprovalRecord)
                                           .order_by(models.ApprovalRecord.id))),
            adapter_ids=[a.id for a in adapters],
            paid_adapters=[a.id for a in adapters if _text(a.cost_class) != CostClass.FREE.value],
            handler_modules={code: engine_module.HANDLERS[name].__module__
                             for code, name in GRAPH_HANDLERS.items()},
            source_count=int(session.scalar(select(func.count(models.ResearchSource.id))) or 0),
            llm_calls=int(session.scalar(select(func.count(models.LlmCall.id))) or 0),
            api_usage=int(session.scalar(select(func.count(models.ApiUsage.id))) or 0),
            cost_rows=int(session.scalar(select(func.count(models.CostEntry.id))) or 0),
            cost=CostController(session, pid).summary(),
            activated=get_settings() is settings,
            gateway_calls=gateway_calls, wire_calls=wire_calls,
        )
    finally:
        session.close()
        HttpGateway.get = saved_gateway
        http_mod.requests.get, http_mod.requests.post = saved_requests
        registry._ADAPTER_TYPES = saved_adapters
        activate_settings(previous)
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def _project(session: Session, pid: int) -> models.ResearchProject:
    return session.scalars(select(models.ResearchProject)
                           .where(models.ResearchProject.id == pid)).one()


# ------------------------------------------------------------------- the plan it made


def test_the_shipped_workflow_plans_all_eight_declared_tasks(walk):
    assert walk.planned["status"] == "ok" and walk.planned["planned"] == 8
    assert len(walk.tasks) == 8, "one row per manifest task, no more"
    assert [r["task_id"] for r in walk.planned["ready"]] == ["TASK-001"], (
        "the entry task is the only one with nothing waiting on it")
    assert walk.planned["gaps"] > 0, "the declared capability gaps travel with the plan"


def test_only_the_provider_layer_was_replaced(walk):
    assert walk.settings.offline_mode is False, (
        "offline mode disables every adapter, which would leave the collection paths untested")
    assert walk.adapter_ids == list(STUB_IDS)
    assert walk.paid_adapters == []
    assert walk.activated, "the walk ran under its own settings, not the process defaults"
    # The eight steps are the platform's own handlers, not test doubles.
    assert set(walk.handler_modules) == set(walk.tasks)
    for code, module in walk.handler_modules.items():
        assert module == handlers.__name__, f"{code} ran a handler from {module}"


# ---------------------------------------------------------------- what actually ran


def test_the_first_two_tasks_complete_on_real_handler_output(walk):
    first, second = walk.tasks["TASK-001"], walk.tasks["TASK-002"]
    assert (_text(first.status), _text(second.status)) == ("COMPLETED", "COMPLETED")
    assert (first.manifest_state, second.manifest_state) == ("completed", "completed")
    assert first.started_at and first.finished_at and first.attempts == 1
    # The payload is the search-plan handler's own summary keys, not a test-authored document.
    assert {"queries", "providers_enabled"} <= set(first.output_payload or {})
    assert second.approval_gate in (None, ""), "TASK-002 declares no gate and so waits on none"
    assert walk.source_count > 0, "the discovery step ingested the stub records for real"
    assert sum(walk.drains) == 4, "two dependants, one parked task and its release"


def test_a_completed_step_leaves_an_artifact_row_with_a_digest(walk):
    """``export_artifacts`` was never inserted by application code before the manifest ran."""
    owner = {str(n.task.output_contract.artifact_type): int(walk.tasks[c].id)
             for c, n in walk.graph.nodes.items()}
    by_type = {a.artifact_type: a for a in walk.artifacts}
    assert set(by_type) >= {"search_strategy", "literature_collection", "legal_authority_register"}
    for row in walk.artifacts:
        assert int(row.task_id) == owner[row.artifact_type], "provenance points at the right task"
        assert len(str(row.sha256)) == 64 and int(row.byte_count) > 0
        assert row.storage == "checkpoint", "the body lives in the versioned checkpoint table"
        assert "contract_ok" in (row.verification or {})


def test_a_declared_shortfall_carries_forward_and_a_clean_contract_passes(walk):
    """The two honest outcomes a finished task can have, both read back off stored rows.

    TASK-002 satisfies every field its contract names, so ``ok`` and ``pass_to_dependents`` are both
    true. TASK-001 is short one field the manifest itself lists as not emitted by this build, so ``ok``
    is false while the dependants still start: the shortfall is carried as a recorded flag instead of
    being hidden, and instead of stopping a graph whose gap was declared in advance.
    """
    full, flagged = walk.contracts["TASK-002"], walk.contracts["TASK-001"]
    assert full["ok"] is True and full["pass_to_dependents"] is True
    assert full["missing_fields"] == []
    assert flagged["ok"] is False and flagged["pass_to_dependents"] is True
    assert flagged["missing_fields"] == ["concepts"]
    assert flagged["declared_not_emitted"] == ["concepts"]


def test_a_gate_parks_the_task_until_a_named_person_decides(walk):
    third = walk.tasks["TASK-003"]
    assert _text(third.approval_gate) == ApprovalGate.PRIMARY_AUTHORITY_REVIEW.value
    assert third.approval_id, "parking raised the approval through the existing approval service"
    assert walk.decisions.count(ApprovalGate.PRIMARY_AUTHORITY_REVIEW.value) == 1
    assert walk.releases == ["TASK-003"]
    assert walk.queue_rows["TASK-003"].attempt == 2, "the same row was claimed again after release"
    decided = [a for a in walk.approvals if _text(a.gate) == ApprovalGate.PRIMARY_AUTHORITY_REVIEW.value]
    assert len(decided) == 1 and _text(decided[0].state) == "APPROVED"
    assert (decided[0].payload or {}).get("decided_by_name") == HUMAN
    assert (decided[0].payload or {}).get("decided_by_kind") == "USER"
    assert _text(third.status) == TaskStatus.COMPLETED.value, "release resumed the same task row"
    kinds = {(e.kind, e.task_id) for e in walk.events}
    for expected in ("task.human_approval_requested", "task.human_approved", "task.ready"):
        assert (expected, "TASK-003") in kinds, f"the audit trail is missing {expected}"


# ------------------------------------------------------------------- the honest stop


def test_an_empty_authority_register_is_refused_instead_of_passed_on(walk):
    register = walk.contracts["TASK-003"]
    assert register["ok"] is False and register["pass_to_dependents"] is False
    assert set(register["missing_fields"]) == {"authorities", "jurisdiction", "official_source",
                                              "pinpoint_locator", "decision_or_commencement_date",
                                              "status", "verification_gaps"}
    assert register["blocking_fields"] == register["missing_fields"], (
        "none of this gap was declared in advance, so none of it is excused")
    ready, blockers = ts.dependency_ready(walk.session, walk.pid, walk.graph.nodes["TASK-004"])
    assert ready is False
    assert any("legal_authority_register" in b and "output contract" in b for b in blockers), blockers


def test_the_graph_stops_at_the_refusal_without_the_dependent_being_queued(walk):
    assert "TASK-004" not in walk.queue_rows, "a blocked task is never handed a lease"
    fourth = walk.tasks["TASK-004"]
    assert fourth.manifest_state == "blocked" and fourth.attempts == 0
    assert _text(walk.run.status) == "FAILED"
    assert "TASK-004" in str(walk.run.stop_reason)


def test_the_later_tasks_wait_on_their_own_declared_gates(walk):
    expected = {
        "TASK-005": ApprovalGate.RESEARCH_GAP_AND_CONTRIBUTION,
        "TASK-006": ApprovalGate.FINAL_THESIS,
        "TASK-007": ApprovalGate.FINAL_MANUSCRIPT,
        "TASK-008": ApprovalGate.JOURNAL_SELECTION,
    }
    for code, gate in expected.items():
        task = walk.tasks[code]
        assert _text(task.approval_gate) == gate.value, f"{code} should carry {gate.value}"
        assert task.manifest_state == "blocked" and _text(task.status) == "PENDING"
        ready, blockers = ts.dependency_ready(walk.session, walk.pid, walk.graph.nodes[code])
        assert ready is False and any(b.startswith("awaits TASK-") for b in blockers), blockers
        assert code not in walk.queue_rows
    # A gate raises its approval record when its own task reaches it, not at planning time: only the
    # protocol gate and TASK-003's were ever asked of a human.
    assert [_text(a.gate) for a in walk.approvals] == [
        ApprovalGate.RESEARCH_PROTOCOL.value, ApprovalGate.PRIMARY_AUTHORITY_REVIEW.value]


# ------------------------------------------------------- nothing was bought, sent, or paid


def test_the_walkthrough_touched_no_network_and_spent_nothing(walk):
    assert walk.gateway_calls == [], f"the transport gateway was reached: {walk.gateway_calls}"
    assert walk.wire_calls == [], f"an outbound request was attempted: {walk.wire_calls}"
    assert walk.llm_calls == 0, "at these defaults the deterministic agents need no model call"
    assert walk.api_usage == 0 and walk.cost_rows == 0
    assert float(walk.cost.spent_inr) == 0.0


def test_a_declared_shortfall_is_recorded_as_deferred_not_refused(walk):
    """The audit trail has to agree with what the scheduler did.

    TASK-001's artifact is short ``concepts``, a field the manifest lists among this build's declared
    gaps, so its dependants started. An event reading ``refused`` there would tell a reviewer the
    platform stopped a graph it in fact carried, which is the disagreement ``policy_decision`` exists
    to prevent. TASK-003's register was not declared short of anything, so ``refused`` is correct for
    it, with the contract's own reasons attached.
    """
    carried = [e for e in walk.events if e.kind == "task.validation_failed"
               and e.task_id == "TASK-001"]
    assert len(carried) == 1
    assert carried[0].policy_decision.startswith("deferred:")
    assert "concepts" in carried[0].policy_decision
    stopped = [e for e in walk.events if e.kind == "task.validation_failed"
               and e.task_id == "TASK-003"]
    assert len(stopped) == 1 and stopped[0].policy_decision.startswith("refused:")
    assert "authorities" in stopped[0].policy_decision


def test_the_event_stream_records_who_moved_every_task(walk):
    kinds = {e.kind for e in walk.events if e.task_id}
    assert {"task.created", "task.ready", "task.claimed", "task.started",
            "task.artifact_created", "task.completed"} <= kinds
    for event in walk.events:
        if not event.task_id:
            continue  # a lease row (QUEUED/CLAIMED/DONE) predates the manifest block on purpose
        assert event.event_id, f"event {event.id} has no stable id"
        assert event.actor_type in de.ACTOR_TYPES, f"{event.kind} names {event.actor_type!r}"
        verdict, _, reason = event.policy_decision.partition(": ")
        assert verdict in de.POLICY_VERDICTS, event.policy_decision
        assert reason.strip(), f"{event.kind} records a verdict with no reason"
        assert (event.detail_json or {}).get("manifest_role"), (
            f"{event.kind} lost the role the document declared")
    # ``agent_role`` is the agent that actually ran, not the role the document asked for. TASK-003 went
    # through a registered agent; the first two steps are deterministic code with no agent to name, so
    # inventing one on their rows would be exactly the fabricated capability this build refuses.
    third = [e for e in walk.events if e.task_id == "TASK-003"]
    assert {e.agent_role for e in third} == {"indian_legal_research"}
    assert all(len(str(e.agent_version)) == 12 for e in third), "the version is a content digest"
    first = [e for e in walk.events if e.task_id == "TASK-001"]
    assert {e.agent_role for e in first} == {""}
    assert {e.detail_json.get("manifest_role") for e in first} == {"literature_research"}
