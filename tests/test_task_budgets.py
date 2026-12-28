"""Per-task budgets: the ceilings one declared task asked for, enforced where the calls happen.

``legalresearch/cost/task_budget.py`` is the mechanism, and this module pins the properties the approved
plan requires of it: every declared ceiling actually fires; a refusal costs nothing while a dispatched
call costs exactly one; the totals survive two workers writing the same row; a session-less gateway still
spends and stops, and its step owner persists what it counted; a manifest that writes ``cost_limit:
null`` with paid APIs off is refused by the paid switch rather than treated as unlimited; and a step that
runs out of budget ends ``blocked`` with the ceiling named, instead of reporting the answer it managed to
produce as success.

Only the transports are substituted -- ``LLMGateway._call_ollama`` and ``requests.get`` -- so every gate,
counter, ledger row and settle path here is the platform's own. Nothing asserts that a stubbed reply
proved anything about research quality; the subject is the arithmetic and the stop.
"""
from __future__ import annotations

import copy
import json
import threading
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.config import Settings
from legalresearch.cost import task_budget as tb
from legalresearch.cost.ledger import CostController
from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, set_engine_for_url
from legalresearch.domain.enums import CostClass, TaskStatus
from legalresearch.llm.gateway import LLMGateway
from legalresearch.orchestration import engine as engine_module
from legalresearch.orchestration import manifest as mf
from legalresearch.providers import http as http_mod
from legalresearch.providers.http import HttpGateway, ProviderUnavailable
from legalresearch.services import projects as project_service
from legalresearch.services import queue as q
from legalresearch.services import tasks as ts

KEEP = ("TASK-001", "TASK-002")
HUMAN = "Prof. Rao"
PROBE = "https://example.invalid/budget-probe"


# --------------------------------------------------------------------- the fixture


@pytest.fixture()
def engine(tmp_path):
    saved = (db_base._engine, db_base._SessionFactory)
    try:
        eng = set_engine_for_url(f"sqlite:///{(tmp_path / 'budgets.db').as_posix()}")
        init_schema(eng, with_fts=False)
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
    return project_service.create_project(session, title="Budget governed project")


@pytest.fixture()
def task(session, project):
    """A declared task row, empty of usage and initially declaring no ceiling at all.

    A real ``ResearchTask`` rather than a stand-in: enforcement reads the row the step was started from
    and writes ``SET col = col + n`` against it, so the assertions below are about that row.
    """
    row = models.ResearchTask(project_id=project.id, code="TASK-001", name="Counted task")
    session.add(row)
    session.commit()
    return row


# ------------------------------------------------------------------ small helpers


def declare(**ceilings) -> dict:
    """A step payload carrying exactly the budget block the manifest compiler writes.

    Built through ``manifest.budget_block`` rather than hand-written, because the payload key and the
    ``declared`` marker are the wire between the compiler and the doors: a mismatch on either would
    disable every ceiling silently, and a hand-written fixture would let that pass as working.
    """
    return {tb.PAYLOAD_KEY: mf.budget_block(mf.ResourceBudget(**ceilings))}


def set_budget(session, task: models.ResearchTask, **ceilings) -> None:
    """Rewrite what this task declared, the way a fresh compile of a changed manifest would."""
    task.input_payload = {**(task.input_payload or {}), **declare(**ceilings)}
    session.commit()


@contextmanager
def running(task: models.ResearchTask):
    """Install the task for the body of a test, exactly as ``execute_step`` does for a step."""
    token = tb.install(task)
    try:
        yield
    finally:
        tb.clear(token)


def usage(session, task) -> dict:
    session.expire_all()
    row = session.get(models.ResearchTask, task.id)
    return {column: int(getattr(row, column) or 0) for column in tb.USAGE_COLUMNS.values()}


def cost_of(session, task) -> float:
    session.expire_all()
    return float(session.get(models.ResearchTask, task.id).actual_cost_inr or 0.0)


def llm_rows(session, project_id: int) -> list[models.LlmCall]:
    session.expire_all()
    return list(session.scalars(
        select(models.LlmCall).where(models.LlmCall.project_id == project_id)
        .order_by(models.LlmCall.id)).all())


class _FakeResponse:
    """Just enough of a ``requests`` response for the gateway's read path."""

    def __init__(self, payload, status_code: int = 200):
        self.status_code = status_code
        self.url = PROBE
        self.text = payload if isinstance(payload, str) else json.dumps(payload)
        self.content = self.text.encode("utf-8")
        self.headers = {}


@pytest.fixture()
def outbound(tmp_path, monkeypatch):
    """The real outbound gateway with ``requests.get`` replaced by a scripted queue.

    Every policy check inside ``HttpGateway.get`` stays live -- the per-run ceiling, the SSRF guard, the
    cost controller, the throttle, the retry loop -- and the task ceiling is one of them. ``calls`` is the
    evidence a refusal test needs: what actually left the machine.
    """
    cfg = Settings(cache_dir=str(tmp_path / "http-cache"), data_dir=str(tmp_path),
                   respect_robots_txt=False, request_min_interval_ms={}, http_max_retries=1,
                   max_requests_per_run=50, offline_mode=False)
    queue: list[_FakeResponse] = []
    calls: list[str] = []

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        return queue.pop(0) if queue else _FakeResponse({"hits": []})

    monkeypatch.setattr(http_mod.requests, "get", fake_get)
    return SimpleNamespace(settings=cfg, calls=calls, queue=queue)


def fetch(gw, *, n: int) -> None:
    """One document fetch; distinct URLs so the cache cannot answer any of them."""
    gw.get(f"{PROBE}-{n}", provider="crossref", cost_class=CostClass.FREE,
           purpose=f"budget probe {n}")


@pytest.fixture()
def local_model(tmp_path, monkeypatch):
    """The real LLM gateway on a loopback backend, with only the transport replaced.

    Loopback is the point: it keeps ``_is_external()`` false, so a call is governed by the task's own
    ceiling rather than by the external-upload approvals -- and no prompt can leave the machine even if
    a gate were somehow removed. ``sent`` is the proof of that.
    """
    cfg = Settings(cache_dir=str(tmp_path / "llm-cache"), data_dir=str(tmp_path),
                   llm_backend="ollama", ollama_base_url="http://127.0.0.1:11434",
                   ollama_model="test-model", offline_mode=False, auto_run_llm_tasks=True)
    sent: list[str] = []

    def fake(self, prompt, system, max_tokens, temperature, *, num_ctx=0):
        sent.append(prompt)
        return f"answer {len(sent)}", {"input_tokens": 100, "output_tokens": 25}

    monkeypatch.setattr(LLMGateway, "_call_ollama", fake)
    return SimpleNamespace(settings=cfg, sent=sent)


def ask(gw, *, n: int) -> object:
    return gw.complete(f"question {n}", purpose=f"budget probe {n}", agent="evidence_auditor")


# --------------------------------------------------------- the model-call ceiling


def test_a_task_with_no_declared_ceiling_is_not_capped_but_is_still_counted(
        session, project, task, local_model):
    """No declared rule is neither a ban nor a blank cheque: the calls simply are not capped here.

    The counters fill in regardless, because the manifest's ``actual_token_usage`` contract is a record
    of what happened, and what governs a task that named no numbers is the project budget, the paid-API
    switch and the per-run ceiling -- all of which still apply to a task that named generous ones.
    """
    gw = LLMGateway(session, project.id, local_model.settings)

    with running(task):
        statuses = [ask(gw, n=i).status for i in range(6)]

    assert statuses == ["OK"] * 6
    assert len(local_model.sent) == 6
    assert usage(session, task) == {"actual_model_calls": 6, "actual_input_tokens": 600,
                                    "actual_output_tokens": 150, "actual_external_requests": 0}

    # The same gateway outside a task belongs to no row, and must not invent one to blame.
    outside = LLMGateway(session, project.id, local_model.settings)
    assert [ask(outside, n=i).status for i in range(10, 13)] == ["OK"] * 3
    assert usage(session, task) == {"actual_model_calls": 6, "actual_input_tokens": 600,
                                    "actual_output_tokens": 150, "actual_external_requests": 0}


def test_a_declared_model_call_ceiling_refuses_the_call_after_it(
        session, project, task, local_model):
    set_budget(session, task, max_model_calls=2)
    gw = LLMGateway(session, project.id, local_model.settings)

    with running(task):
        first, second = ask(gw, n=1), ask(gw, n=2)
        third = ask(gw, n=3)

    assert (first.status, second.status) == ("OK", "OK")
    assert third.status == "BLOCKED"
    assert "max_model_calls" in third.fallback_reason
    assert "nothing was sent" in third.fallback_reason
    assert len(local_model.sent) == 2, "the refused call must not reach the transport"
    assert usage(session, task) == {"actual_model_calls": 2, "actual_input_tokens": 200,
                                    "actual_output_tokens": 50, "actual_external_requests": 0}


def test_a_refusal_is_recorded_without_spending_the_allowance(
        session, project, task, local_model):
    """What makes "the task ran out" distinguishable from "the task happened to stop".

    Refusals accumulate while the counters stay put. Totals alone cannot tell the two apart, and only
    the second one may complete.
    """
    set_budget(session, task, max_model_calls=1)
    gw = LLMGateway(session, project.id, local_model.settings)

    with running(task):
        ask(gw, n=1)
        assert tb.refusals() == []
        for n in range(2, 5):
            assert ask(gw, n=n).status == "BLOCKED"
        recorded = tb.refusals()

    assert [r["ceiling"] for r in recorded] == ["max_model_calls"] * 3
    assert recorded[0]["task_id"] == "TASK-001"
    assert recorded[0]["used"] == 1 and recorded[0]["limit"] == 1
    assert usage(session, task)["actual_model_calls"] == 1
    assert len(local_model.sent) == 1


def test_a_declared_zero_is_a_prohibition_and_not_an_absent_rule(session, project, task):
    """``max_model_calls: 0`` says this task may not ask the model at all.

    Every counter defaults to ``0`` in the schema, so the compiler also records which fields the document
    wrote. Reading a written zero as "no rule" would invert the manifest -- TASK-006 of the shipped
    document declares ``max_external_requests: 0`` precisely because it should fetch nothing.
    """
    set_budget(session, task, max_model_calls=0)
    token = tb.install(task)
    try:
        assert tb.current().declared == frozenset({"max_model_calls"})
        refusal = tb.model_call_refusal(session)
    finally:
        tb.clear(token)

    assert "max_model_calls" in refusal
    assert usage(session, task) == dict.fromkeys(tb.USAGE_COLUMNS.values(), 0)

    # An unwritten field is the opposite case: the same zero means nothing at all.
    set_budget(session, task, max_model_calls=0)
    task.input_payload = {**task.input_payload, tb.PAYLOAD_KEY: {
        "max_model_calls": 0, "max_input_tokens": 0, "max_output_tokens": 0,
        "max_external_requests": 0, "cost_limit": None, "currency": None}}
    session.commit()
    token = tb.install(task)
    try:
        assert tb.current().declared == frozenset(), "a payload without the marker declares nothing"
        assert tb.model_call_refusal(session) == ""
    finally:
        tb.clear(token)


def test_a_token_ceiling_refuses_on_the_side_it_names(session, project, task, local_model):
    """A token ceiling stops the task the moment its reported usage reaches it, and says which side did.

    The check runs before the dispatch, and the tokens a call reports are only known after it, so a task
    can land on its ceiling with the last call it was allowed -- 300 against 250 here -- and is refused
    the next one. That is the honest bound for a counter the provider fills in afterwards: exact for
    calls and requests, and for tokens it stops the task instead of drifting past it.
    """
    set_budget(session, task, max_input_tokens=250)
    gw = LLMGateway(session, project.id, local_model.settings)

    with running(task):
        statuses = [ask(gw, n=i).status for i in range(1, 6)]
        detail = tb.refusals()[-1]

    assert statuses == ["OK", "OK", "OK", "BLOCKED", "BLOCKED"]
    assert detail["ceiling"] == "max_input_tokens"
    assert detail["limit"] == 250 and detail["used"] == 300
    assert usage(session, task) == {"actual_model_calls": 3, "actual_input_tokens": 300,
                                    "actual_output_tokens": 75, "actual_external_requests": 0}


def test_a_cache_hit_costs_no_call_and_keeps_the_task_that_asked(
        session, project, task, local_model):
    """A stored answer is inference already paid for once, so the second reading consumes nothing.

    It still carries the attribution: the audit question is what this task used, and a task that read its
    own cached answer is a task that asked once.
    """
    set_budget(session, task, max_model_calls=1)
    gw = LLMGateway(session, project.id, local_model.settings)

    with running(task):
        fresh = ask(gw, n=1)
        again = ask(gw, n=1)
        other = ask(gw, n=2)

    assert fresh.status == "OK" and other.status == "BLOCKED"
    assert again.status == "OK", "the ceiling is on calls, and a cache hit is not one"
    assert len(local_model.sent) == 1
    assert usage(session, task)["actual_model_calls"] == 1
    rows = llm_rows(session, project.id)
    assert [r.status for r in rows] == ["OK", "CACHE_HIT", "BLOCKED"]
    assert {r.task_instance_id for r in rows} == {"TASK-001"}, \
        "every usage row written while a task ran names that task"


def test_nothing_outside_a_declared_task_is_budget_governed(session, project, task, local_model):
    """A person running one agent is not a manifest task and must not borrow one's budget or blame.

    ``task_instance_id`` stays empty rather than taking the last code that was installed: an audit field
    that guesses is worse than one that says nothing.
    """
    assert tb.current() is None and tb.task_code() == ""
    assert tb.model_call_refusal(session) == ""
    assert tb.external_request_refusal(session) == ""
    assert tb.cost_rule() is None
    assert tb.view(session) == {} and tb.refusals() == []

    gw = LLMGateway(session, project.id, local_model.settings)
    assert ask(gw, n=1).status == "OK"
    assert llm_rows(session, project.id)[0].task_instance_id == ""
    tb.count_model_call(session, input_tokens=10, output_tokens=4)
    tb.flush_pending(session)
    assert usage(session, task) == dict.fromkeys(tb.USAGE_COLUMNS.values(), 0), \
        "no context, no row to write"


# ------------------------------------------------------------- the outbound ceiling


def test_an_external_request_ceiling_stops_the_request_before_it_leaves(
        session, project, task, outbound):
    set_budget(session, task, max_external_requests=1)
    gw = HttpGateway(session, project.id, outbound.settings)

    with running(task):
        fetch(gw, n=1)
        with pytest.raises(ProviderUnavailable) as refused:
            fetch(gw, n=2)

    assert refused.value.deferred is True, "nothing was sent, so a resume may run the step again"
    assert "max_external_requests" in refused.value.detail
    assert "resume on the material already fetched" in refused.value.detail
    assert len(outbound.calls) == 1, "the second request must not reach the transport"
    assert usage(session, task)["actual_external_requests"] == 1


def test_a_dispatch_counts_even_when_the_provider_does_not_answer(session, project, task, outbound):
    """The allowance is for requests, not for successes: the bytes left and were spent.

    Counting only answers would let a task retry an unreachable provider forever while the manifest's
    number said it had made one call.
    """
    set_budget(session, task, max_external_requests=2)
    outbound.queue.append(_FakeResponse({"hits": []}))
    outbound.queue.append(_FakeResponse("gateway down", status_code=503))
    gw = HttpGateway(session, project.id, outbound.settings)

    with running(task):
        fetch(gw, n=1)
        with pytest.raises(ProviderUnavailable) as failed:
            fetch(gw, n=2)
        assert "HTTP 503" in failed.value.detail
        assert tb.refusals() == [], "a dispatch that failed was still a dispatch, not a refusal"

    assert len(outbound.calls) == 2
    assert usage(session, task)["actual_external_requests"] == 2
    with running(task):
        assert "max_external_requests" in tb.external_request_refusal(session)
        assert tb.refusals()[-1]["used"] == 2 and tb.refusals()[-1]["limit"] == 2


def test_the_run_ceiling_and_the_task_ceiling_are_different_questions(
        session, project, task, outbound):
    """A task may be out of requests while its run still has room, and either one alone stops a call.

    The per-run ceiling is the platform's, the per-task one is the document's. Whichever refuses says
    so in its own words, because the two have different remedies.
    """
    set_budget(session, task, max_external_requests=5)
    cfg = outbound.settings.model_copy(update={"max_requests_per_run": 1})
    gw = HttpGateway(session, project.id, cfg)

    with running(task):
        fetch(gw, n=1)
        with pytest.raises(ProviderUnavailable) as refused:
            fetch(gw, n=2)
        assert "per-run request ceiling" in refused.value.detail
        assert tb.external_request_refusal(session) == "", "this task had four requests left"

    assert usage(session, task)["actual_external_requests"] == 1


def test_a_session_less_gateway_still_spends_and_stops_its_attempt(
        session, project, task, outbound):
    """A worker-thread gateway with no session is not a licence to skip the accounting.

    ``HttpGateway(None, None, ...)`` is how a research tool fans out: it must not touch the single-writer
    database, so the deltas wait on the attempt -- where the next ceiling check still sees them -- and the
    step's own session writes them once at the boundary.
    """
    set_budget(session, task, max_external_requests=2)
    gw = HttpGateway(None, None, outbound.settings)

    with running(task):
        fetch(gw, n=1)
        fetch(gw, n=2)
        with pytest.raises(ProviderUnavailable):
            fetch(gw, n=3)
        assert tb.current().unwritten["actual_external_requests"] == 2
        assert usage(session, task)["actual_external_requests"] == 0, \
            "the worker thread must not be the one writing the row"
        tb.flush_pending(session)
        session.commit()
        assert tb.current().unwritten["actual_external_requests"] == 0, \
            "a flushed delta is applied once, not left to be written again"

    assert len(outbound.calls) == 2
    assert usage(session, task)["actual_external_requests"] == 2


# ------------------------------------------------------------------------- money


class FakeSettings:
    """The knobs ``CostController`` consults, without reading a settings file."""

    def __init__(self, *, offline_mode=False, allow_paid_apis=False, max_single_paid_call_inr=1000.0,
                 spend_warning_threshold=0.8, currency="INR", default_project_budget_inr=200.0,
                 default_paid_api_budget_inr=0.0, max_run_spend_inr=0.0, global_spend_ceiling_inr=0.0):
        self.offline_mode = offline_mode
        self.allow_paid_apis = allow_paid_apis
        self.max_single_paid_call_inr = max_single_paid_call_inr
        self.spend_warning_threshold = spend_warning_threshold
        self.currency = currency
        self.default_project_budget_inr = default_project_budget_inr
        self.default_paid_api_budget_inr = default_paid_api_budget_inr
        self.max_run_spend_inr = max_run_spend_inr
        self.global_spend_ceiling_inr = global_spend_ceiling_inr


def money(session, project, **settings_kw) -> CostController:
    ctl = CostController(session, project.id)
    ctl.settings = FakeSettings(**settings_kw)
    return ctl


def approve_paid(session, project) -> None:
    project.paid_api_approved = True
    project.paid_api_budget_inr = 100.0
    session.flush()


def test_cost_limit_null_with_paid_apis_off_is_unset_not_unlimited(session, project, task):
    """The plan's own sentence, enforced: ``null`` hands the decision back to the platform.

    A task that named no money ceiling still cannot make a paid call while ``LRP_ALLOW_PAID_APIS`` is
    false -- and the refusal is the paid switch's, not a budget one, so no ``blocked`` verdict is pinned
    on a task that merely met a platform-wide control.
    """
    approve_paid(session, project)
    set_budget(session, task, cost_limit=None)
    ctl = money(session, project, allow_paid_apis=False)

    with running(task):
        assert tb.cost_rule() is None
        decision = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=50.0,
                                purpose="paid probe")

    assert decision.allowed is False
    assert "LRP_ALLOW_PAID_APIS" in decision.reason
    assert tb.refusals() == [], "the budget did not refuse this call; the paid switch did"
    assert cost_of(session, task) == 0.0


def test_a_task_cost_limit_refuses_the_next_charge_and_names_the_ceiling(session, project, task):
    approve_paid(session, project)
    set_budget(session, task, cost_limit=5.0, currency="INR")
    ctl = money(session, project, allow_paid_apis=True)

    with running(task):
        assert tb.cost_rule() == 5.0
        spent = ctl.record_spend("elsevier", 5.0, purpose="paid document",
                                 cost_class=CostClass.PAID, approved_by=HUMAN)
        session.flush()
        decision = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=1.0,
                                purpose="another paid document")
        recorded = tb.refusals()

    assert spent.task_id == task.id, "the spend belongs to the task whose work cost it"
    assert cost_of(session, task) == pytest.approx(5.0), \
        "and ResearchTask.actual_cost_inr finally has a writer"
    assert decision.allowed is False
    assert "its manifest declares" in decision.reason
    assert "resource_budget.cost_limit" in decision.reason
    assert [r["ceiling"] for r in recorded] == ["cost_limit"]
    assert recorded[0]["limit"] == 5.0 and recorded[0]["used"] == 5.0


def test_a_zero_cost_limit_refuses_paid_work_and_leaves_free_work_alone(session, project, task):
    """``cost_limit: 0`` is a rule, and a call that costs nothing still fits inside it."""
    approve_paid(session, project)
    set_budget(session, task, cost_limit=0.0, currency="INR")
    ctl = money(session, project, allow_paid_apis=True)

    with running(task):
        paid = ctl.precheck("elsevier", cost_class=CostClass.PAID, estimated_inr=0.01,
                            purpose="the cheapest paid call imaginable")
        free = ctl.precheck("crossref", cost_class=CostClass.FREE, estimated_inr=0.0,
                            purpose="a free registry lookup")
        recorded = tb.refusals()

    assert paid.allowed is False and free.allowed is True
    assert [r["ceiling"] for r in recorded] == ["cost_limit"]


def test_a_task_from_another_project_is_never_stamped(session, project, task):
    """Attribution is checked against the project that is spending, not trusted from the context.

    ``CostEntry.task_id`` is a real foreign key with ``PRAGMA foreign_keys=ON``, so a deleted row id would
    raise at insert; a live id from someone else's project would quietly move the money. Neither is
    acceptable, so the ledger validates before it stamps -- and a row it will not attribute to is a row
    whose totals it will not raise either.
    """
    other = project_service.create_project(session, title="Another researcher's project")
    foreign = models.ResearchTask(project_id=other.id, code="TASK-001", name="Elsewhere",
                                  input_payload=declare(max_model_calls=1))
    session.add(foreign)
    session.commit()
    ctl = money(session, project, allow_paid_apis=True)

    with running(foreign):
        entry = ctl.record_spend("crossref", 3.0, purpose="work attributed elsewhere",
                                 cost_class=CostClass.FREE)
        session.commit()

    assert entry.task_id is None, "spend cannot be parked on a project this run does not own"
    assert cost_of(session, foreign) == 0.0
    assert cost_of(session, task) == 0.0


# ---------------------------------------------------------------- concurrency


def test_two_sessions_counting_the_same_row_both_land(engine, session, task):
    """``SET col = col + n`` is why forty dispatches are forty, whatever the interleaving.

    A read-then-write would lose part of one thread's work here. Each worker gets its own Session,
    because two Sessions sharing one connection would prove nothing about the database.
    """
    def worker():
        with Session(bind=engine, expire_on_commit=False) as own:
            row = own.get(models.ResearchTask, task.id)
            token = tb.install(row)
            try:
                for _ in range(20):
                    tb.count_model_call(own, input_tokens=3, output_tokens=1)
                    own.commit()
            finally:
                tb.clear(token)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert usage(session, task) == {"actual_model_calls": 40, "actual_input_tokens": 120,
                                    "actual_output_tokens": 40, "actual_external_requests": 0}


# ------------------------------------------------------------- through the graph


def document(keep=KEEP, **mutations) -> dict:
    """The shipped workflow cut to two tasks, with named mutations.

    Pruning rather than authoring: dependencies, attempt budgets and output contracts stay the real ones,
    so the ceiling being enforced is one a compiled step actually carries.
    """
    doc = copy.deepcopy(mf.load_manifest())
    doc["tasks"] = [copy.deepcopy(t) for t in doc["tasks"] if t["task_id"] in keep]
    flow = doc["workflows"][0]
    flow["task_ids"] = list(keep)
    flow["entry_task_ids"] = [keep[0]]
    flow["terminal_task_ids"] = [keep[-1]]
    for name, value in mutations.items():
        _MUTATIONS[name](doc, value)
    return doc


def _budget_on_first(doc, values) -> None:
    doc["tasks"][0]["resource_budget"].update(values)


def _budget_on_second(doc, values) -> None:
    doc["tasks"][1]["resource_budget"].update(values)


def _attempts_on_first(doc, count) -> None:
    doc["tasks"][0]["execution"]["max_attempts"] = int(count)


_MUTATIONS = {"budget_on_first": _budget_on_first, "budget_on_second": _budget_on_second,
              "attempts_on_first": _attempts_on_first}


@pytest.fixture()
def stubs(monkeypatch):
    """Stand in for the step handlers, with a per-task behaviour chosen by each test."""
    from legalresearch.orchestration import handlers  # noqa: F401 - registers the real handlers first

    behaviour: dict[str, object] = {}
    calls: list[str] = []

    def contract_shaped(ctx):
        contract = dict(ctx.step.payload.get("output_contract") or {})
        name = str(contract.get("artifact_type") or "artifact")
        body = {field: {"task_id": ctx.step.code, "produced_by": "stub"}
                for field in (contract.get("required_fields") or [])}
        return {name: body or {"task_id": ctx.step.code}}

    def dispatcher(ctx):
        calls.append(ctx.step.code)
        action = behaviour.get(ctx.step.code, contract_shaped)
        if isinstance(action, BaseException):
            raise action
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


def graph_task(session, code: str) -> models.ResearchTask:
    session.expire_all()
    return session.scalars(select(models.ResearchTask).where(
        models.ResearchTask.code == code)).one()


def run_row(session, run_id: int) -> models.FlowRun:
    session.expire_all()
    return session.get(models.FlowRun, int(run_id))


def test_the_compiled_ceilings_reach_the_row_the_step_runs_from(session, project, stubs):
    """The whole chain at once: document, compiler, task row, enforcement context.

    This is the seam that breaks silently if the payload key or the ``declared`` marker drifts, because
    each side keeps working on its own.
    """
    doc = document(budget_on_first={"max_model_calls": 3},
                   budget_on_second={"max_external_requests": 0})
    stubs.plan(session, project, doc)

    first = graph_task(session, "TASK-001").input_payload[tb.PAYLOAD_KEY]
    second = graph_task(session, "TASK-002").input_payload[tb.PAYLOAD_KEY]
    assert first["max_model_calls"] == 3 and "max_model_calls" in first["declared"]
    assert second["max_external_requests"] == 0
    assert "max_external_requests" in second["declared"]

    row = graph_task(session, "TASK-002")
    token = tb.install(row)
    try:
        assert tb.current().ceilings["max_external_requests"] == 0
        assert tb.external_request_refusal(session) != "", \
            "a task that declared no fetching is refused its very first fetch"
        assert tb.model_call_refusal(session) == "", "its model allowance is a different field"
    finally:
        tb.clear(token)


def test_a_step_that_runs_out_of_budget_ends_blocked_and_is_not_requeued(
        engine, session, project, stubs, local_model):
    """A handler's success is not the step's: a ceiling that fired during it blocks the task.

    With ``allow_fallback=True`` a refused model call yields a deterministic answer, so the handler runs
    to completion and returns what its contract names. Nothing in that path says "budget", which is why
    the refusals ride on the attempt and are read at the step boundary. The block then has to hold: a
    scheduling pass that lifts dependency blocks, and a lease handed back to a worker, must both leave a
    spent task alone.
    """
    doc = document(budget_on_first={"max_model_calls": 2})
    planned = stubs.plan(session, project, doc)
    run_id = int(planned["run"]["id"])
    asked: list[str] = []

    def three_questions(ctx):
        gw = LLMGateway(ctx.session, ctx.project.id, local_model.settings)
        for n in range(1, 4):
            asked.append(gw.complete(f"question {n}", purpose=f"budget probe {n}",
                                     agent="evidence_auditor").status)
        return {"research_findings": {"task_id": ctx.step.code}}

    stubs.behaviour["TASK-001"] = three_questions
    claimed = q.claim(engine, "runner")
    assert claimed is not None

    action, outcome = ts.execute_step(session, project.id, "TASK-001", claimed["payload_json"],
                                      actor="runner")

    assert asked == ["OK", "OK", "BLOCKED"]
    assert action == ts.ACTION_ERROR, "a spent budget must end the queue row failed, not done"
    assert outcome.startswith("task_budget_exhausted")
    assert "max_model_calls" in outcome, "the queue trail names the ceiling, not only that one fired"
    row = graph_task(session, "TASK-001")
    assert row.status == TaskStatus.BUDGET_HALTED
    assert row.manifest_state == "blocked"
    block = (row.checkpoint or {}).get("budget") or {}
    assert block["code"] == "task_budget_exhausted"
    assert block["exhausted"] == ["max_model_calls"]
    assert block["ceilings"]["max_model_calls"] == 2
    assert block["used"]["actual_model_calls"] == 2
    assert "max_model_calls" in row.last_error
    assert run_row(session, run_id).last_error.startswith("TASK-001")

    # The graph does not run forward past a blocked task, and a second scheduling pass must not undo the
    # halt. This is the pass that used to write ``ready`` back over ``blocked``: lifting a dependency
    # block and lifting a spent budget are the same call unless the row's own halt is answered where
    # readiness is asked.
    assert "TASK-002" not in stubs.calls
    revived = ts.unlock_ready(session, project.id, ts.load_graph(document=doc), run_id,
                              actor="tester")
    session.commit()
    assert [row["task_id"] for row in revived] == [], "nothing here is runnable"
    assert graph_task(session, "TASK-001").manifest_state == "blocked"
    assert graph_task(session, "TASK-001").status == TaskStatus.BUDGET_HALTED

    # And a stale lease handed back to a worker cannot spend the ceiling a person has not raised yet.
    action_again, reason_again = ts.execute_step(session, project.id, "TASK-001",
                                                 claimed["payload_json"], actor="runner")
    assert action_again == ts.ACTION_ERROR and "resource_budget spent" in reason_again
    assert len(local_model.sent) == 2, "the refused step must not reach the transport again"
    assert graph_task(session, "TASK-002").manifest_state in ("pending", "blocked")


def test_a_handler_failure_keeps_its_own_story_beside_the_budget(engine, session, project, stubs,
                                                                local_model):
    """A real bug is not relabelled as a budget stop.

    The block still lands on the row as evidence of what was refused, and the task still reads as the
    failure it was -- because a defect hidden behind a budget message is a defect nobody goes to fix.
    """
    doc = document(budget_on_first={"max_model_calls": 1}, attempts_on_first=1)
    stubs.plan(session, project, doc)

    def break_after_exhausting(ctx):
        gw = LLMGateway(ctx.session, ctx.project.id, local_model.settings)
        gw.complete("question 1", purpose="budget probe 1", agent="evidence_auditor")
        gw.complete("question 2", purpose="budget probe 2", agent="evidence_auditor")
        raise RuntimeError("unusable source text")

    stubs.behaviour["TASK-001"] = break_after_exhausting
    claimed = q.claim(engine, "runner")
    assert claimed is not None

    action, outcome = ts.execute_step(session, project.id, "TASK-001", claimed["payload_json"],
                                      actor="runner")

    row = graph_task(session, "TASK-001")
    block = (row.checkpoint or {}).get("budget") or {}
    assert block["code"] == "task_budget_exhausted", "the refusal is still recorded"
    assert row.status == TaskStatus.FAILED and row.manifest_state == "failed"
    assert "RuntimeError: unusable source text" in row.last_error
    assert action == ts.ACTION_ERROR and outcome.startswith("task_failed")
    assert len(local_model.sent) == 1


def test_the_task_view_reports_ceilings_and_usage_together(session, project, task, outbound):
    """What a workbench row needs: the declared numbers beside the used ones, with unset left unset.

    ``None`` is the honest rendering of "the document said nothing". A zero there would read as "spent
    none of a budget of none", which is exactly how a gap becomes invisible.
    """
    set_budget(session, task, max_external_requests=2)
    gw = HttpGateway(session, project.id, outbound.settings)

    with running(task):
        fetch(gw, n=1)
        snapshot = tb.view(session)

    assert snapshot["task_id"] == "TASK-001"
    assert snapshot["ceilings"] == {"max_external_requests": 2, "max_model_calls": None,
                                   "max_input_tokens": None, "max_output_tokens": None}
    assert snapshot["cost_limit"] is None
    assert snapshot["used"]["actual_external_requests"] == 1
    assert snapshot["refused"] == 0
