"""Areas 7 and 8 of the brief: workflow checkpointing and approval gates.

Two halves in one module because they meet in the same place: a gate is a step that
parks, and parking is only useful if the run's state survives the process.

Everything runs against a throwaway SQLite file with locally registered test handlers.
No network, no paid provider, no wall-clock assumptions.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import init_schema, session_for_url, session_scope, set_engine_for_url
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, CostClass, StageId, TaskKind, TaskStatus,
)
from legalresearch.orchestration.engine import (
    HANDLERS, ApprovalRequired, BudgetHalt, Orchestrator, Step, StepHalt, register_handler,
    steps_overview,
)
from legalresearch.services import projects

RUNS: dict[str, int] = {}


def bump(name: str) -> int:
    RUNS[name] = RUNS.get(name, 0) + 1
    return RUNS[name]


class FakeSettings:
    def __init__(self, *, offline_mode=False, allow_paid_apis=False,
                 max_single_paid_call_inr=0.0, spend_warning_threshold=0.8,
                 checkpoint_keep_versions=5):
        self.offline_mode = offline_mode
        self.allow_paid_apis = allow_paid_apis
        self.max_single_paid_call_inr = max_single_paid_call_inr
        self.spend_warning_threshold = spend_warning_threshold
        self.checkpoint_keep_versions = checkpoint_keep_versions


# ------------------------------------------------------------------ test handlers

@register_handler("wf_ok")
def _h_ok(ctx):
    calls = bump("wf_ok")
    ctx.checkpoint({"progress": calls})
    return {"headline": "did the thing", "count": 3}


@register_handler("wf_needs_approval")
def _h_gate(ctx):
    bump("wf_gate_handler")
    raise ApprovalRequired(ApprovalGate.FINAL_MANUSCRIPT, "a human must sign the draft")


@register_handler("wf_budget_halt")
def _h_budget(ctx):
    bump("wf_budget")
    raise BudgetHalt("this step would cost more than is left")


@register_handler("wf_boom")
def _h_boom(ctx):
    bump("wf_boom")
    raise RuntimeError(f"handler exploded on attempt {RUNS['wf_boom']}")


@register_handler("wf_invalid")
def _h_invalid(ctx):
    bump("wf_invalid")
    raise ValueError("the payload is malformed")


@register_handler("wf_timeout")
def _h_timeout(ctx):
    bump("wf_timeout")
    raise TimeoutError("the provider did not answer in time")


@register_handler("wf_resume")
def _h_resume(ctx):
    bump("wf_resume")
    if ctx.done_already("phase-1"):
        return {"resumed_from": "phase-2", "headline": "phase 1 was not repeated"}
    ctx.mark_done("phase-1")
    raise StepHalt("interrupted mid-step", TaskStatus.PENDING)


@register_handler("wf_spendy")
def _h_spendy(ctx):
    bump("wf_spendy")
    return {"headline": "should never have run"}


@register_handler("wf_secondary_writer")
def _h_secondary_writer(ctx):
    """Simulate what a long model call needs: another writer must be able to commit."""
    import sqlite3

    path = ctx.session.get_bind().url.database
    con = sqlite3.connect(path, timeout=0.2)
    try:
        con.execute(
            "INSERT INTO audit_logs (project_id, actor, actor_kind, action, entity_type, "
            "entity_id, before, after, note, request_id, created_at, updated_at) "
            "VALUES (?, 'probe', 'SYSTEM', 'probe.write', 'probe', 'x', '{}', '{}', '', '', "
            "datetime('now'), datetime('now'))", (ctx.project.id,))
        con.commit()
    finally:
        con.close()
    return {"headline": "a second writer committed while the step was running"}


def step(code, *, kind=TaskKind.DETERMINISTIC, depends_on=(), handler="wf_ok", **kw):
    return Step(code=code, name=f"Step {code}", stage=kw.pop("stage", StageId.TOPIC_DISCOVERY),
                kind=kind, handler=handler, depends_on=tuple(depends_on), **kw)


@pytest.fixture
def db_file(tmp_path):
    return (tmp_path / "workflow.db").as_posix()


@pytest.fixture
def url(db_file):
    return f"sqlite:///{db_file}"


@pytest.fixture
def session(url):
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(url)
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            project = projects.create_project(db, title="Workflow project", budget_inr=50.0)
            db._project = project
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture(autouse=True)
def reset_counters():
    RUNS.clear()
    yield


# ------------------------------------------------------------------------ planning

def test_plan_creates_one_task_per_step_with_unique_keys(session):
    pid = session._project.id
    steps = [step("A"), step("B", depends_on=["A"]), step("C", depends_on=["B"])]
    orch = Orchestrator(session, pid, steps, run_name="plan-test")
    run = orch.plan()
    assert run.name == "plan-test" and run.status == TaskStatus.PENDING
    tasks = session.scalars(select(models.ResearchTask)
                            .where(models.ResearchTask.project_id == pid)).all()
    assert {t.code for t in tasks} == {"A", "B", "C"}
    keys = [t.idempotency_key for t in tasks]
    assert len(set(keys)) == 3
    # planning twice must not double-book
    orch.plan()
    again = session.scalars(select(models.ResearchTask)
                           .where(models.ResearchTask.project_id == pid)).all()
    assert len(again) == 3


def test_ready_respects_dependencies_and_blocked_reports_parked(session):
    pid = session._project.id
    steps = [step("A"), step("B", depends_on=["A"])]
    orch = Orchestrator(session, pid, steps, run_name="ready-test")
    orch.plan()
    assert [t.code for t in orch.ready()] == ["A"]
    orch.execute(orch.task("A"))
    assert [t.code for t in orch.ready()] == ["B"]
    assert orch.blocked() == []


def test_steps_overview_exposes_the_gate_metadata():
    rows = steps_overview([step("G", kind=TaskKind.HUMAN_APPROVAL,
                                approval_gate=ApprovalGate.SUBMIT_PAPER)])
    assert rows[0]["requires_approval"] is True
    assert rows[0]["gate"] == "SUBMIT_PAPER"
    assert rows[0]["handler"] == "wf_ok"


def test_summary_before_any_run_reports_planned(session):
    pid = session._project.id
    orch = Orchestrator(session, pid, [step("A")], run_name="summary-test")
    summary = orch.summary()
    assert summary["steps_total"] == 1 and summary["steps_done"] == 0
    assert summary["steps"][0]["status"] == "PLANNED"


# --------------------------------------------------------------------------- running

def test_execute_runs_the_handler_and_records_output(session):
    pid = session._project.id
    orch = Orchestrator(session, pid, [step("A")], run_name="exec-test")
    orch.plan()
    status = orch.execute(orch.task("A"))
    assert status == TaskStatus.COMPLETED
    task = orch.task("A")
    assert task.output_payload["count"] == 3
    assert task.attempts == 1 and task.finished_at is not None
    assert RUNS["wf_ok"] == 1
    assert orch.summary()["steps_done"] == 1


def test_run_with_max_steps_is_resumable_and_does_not_repeat_finished_work(session):
    pid = session._project.id
    steps = [step("A", depends_on=["B"]), step("B"), step("C"), step("D")]
    orch = Orchestrator(session, pid, steps, run_name="bounded", max_steps=2)
    first = orch.run()
    assert first["stop_reason"].startswith("max_steps reached")
    assert first["steps_done"] == 2
    assert RUNS["wf_ok"] == 2

    # second invocation on the same orchestrator finishes the rest, no repeats
    orch.max_steps = 10
    second = orch.run()
    assert second["steps_done"] == 4
    assert RUNS["wf_ok"] == 4
    assert second["run_status"] == TaskStatus.COMPLETED.value


def test_a_running_step_does_not_hold_the_database_write_lock(session):
    """A long handler must not block other writers behind an open SQLite transaction."""
    pid = session._project.id
    orch = Orchestrator(session, pid, [step("A", handler="wf_secondary_writer")],
                        run_name="lock-test")
    orch.plan()
    assert orch.execute(orch.task("A")) == TaskStatus.COMPLETED
    assert orch.task("A").status == TaskStatus.COMPLETED


def test_only_filter_runs_exactly_one_step(session):
    pid = session._project.id
    steps = [step("A"), step("B", depends_on=["A"]), step("C", depends_on=["B"])]
    orch = Orchestrator(session, pid, steps, run_name="only-test")
    orch.plan()
    result = orch.run(only="A")
    assert RUNS["wf_ok"] == 1
    assert orch.task("A").status == TaskStatus.COMPLETED
    assert orch.task("B").status == TaskStatus.PENDING
    assert orch.task("C").status == TaskStatus.PENDING
    assert result["steps_done"] == 1


def test_step_state_is_readable_after_reopening_the_database(url, session):
    pid = session._project.id
    orch = Orchestrator(session, pid, [step("A"), step("B", depends_on=["A"])],
                        run_name="persist-test")
    orch.run()
    session.commit()

    other = session_for_url(url)
    try:
        task_a = other.scalar(select(models.ResearchTask).where(
            models.ResearchTask.project_id == pid, models.ResearchTask.code == "A"))
        task_b = other.scalar(select(models.ResearchTask).where(
            models.ResearchTask.project_id == pid, models.ResearchTask.code == "B"))
        run = other.scalar(select(models.WorkflowRun).where(
            models.WorkflowRun.project_id == pid, models.WorkflowRun.name == "persist-test"))
        assert task_a.status == TaskStatus.COMPLETED
        assert task_a.output_payload["headline"] == "did the thing"
        assert task_b.status == TaskStatus.COMPLETED
        assert run.status == TaskStatus.COMPLETED
        assert run.summary["steps_done"] == 2
        assert StageId.TOPIC_DISCOVERY.value in (run.completed_stages or [])
    finally:
        other.get_bind().dispose()
        other.close()


def test_checkpoints_are_versioned_and_pruned_to_keep_versions(session):
    pid = session._project.id
    steps = [step("A")]
    orch = Orchestrator(session, pid, steps, run_name="cp-test",
                        settings=FakeSettings(checkpoint_keep_versions=3))
    orch.plan()
    for i in range(6):
        orch.save_checkpoint("A", "TSK-1", {"tick": i})
    rows = session.scalars(select(models.CheckpointRecord).where(
        models.CheckpointRecord.project_id == pid,
        models.CheckpointRecord.scope == "A")).all()
    assert len(rows) == 3
    assert {r.is_current for r in rows} == {False, True}
    assert sum(1 for r in rows if r.is_current) == 1
    assert orch.load_checkpoint("A", "TSK-1") == {"tick": 5}
    assert orch.load_checkpoint("A", "nope") == {}


def test_handler_checkpoint_survives_a_mid_step_interruption(session):
    pid = session._project.id
    steps = [step("A", handler="wf_resume")]
    orch = Orchestrator(session, pid, steps, run_name="resume-test")
    orch.plan()
    first = orch.execute(orch.task("A"))
    assert first == TaskStatus.PENDING          # interrupted, not failed
    task = orch.task("A")
    assert task.checkpoint["done"]["phase-1"]
    assert RUNS["wf_resume"] == 1

    out = orch.task("A").checkpoint
    orch2 = Orchestrator(session, pid, steps, run_name="resume-test")
    orch2.plan()
    orch2.execute(orch2.task("A"))
    assert RUNS["wf_resume"] == 2
    assert orch2.task("A").status == TaskStatus.COMPLETED
    assert orch2.task("A").output_payload["resumed_from"] == "phase-2"
    assert out["done"]["phase-1"] == orch2.task("A").checkpoint["done"]["phase-1"]


def test_resume_replans_and_runs(session):
    pid = session._project.id
    orch = Orchestrator(session, pid, [step("A"), step("B", depends_on=["A"])],
                        run_name="resume-all")
    orch.resume(max_steps=1)
    assert orch.summary()["steps_done"] == 1
    orch.resume()
    assert orch.summary()["steps_done"] == 2


# ------------------------------------------------------------------- failure handling

def test_a_raising_handler_is_retried_up_to_max_attempts(session):
    pid = session._project.id
    steps = [step("A", handler="wf_boom", max_attempts=3)]
    orch = Orchestrator(session, pid, steps, run_name="retry-test")
    orch.plan()
    assert orch.execute(orch.task("A")) == TaskStatus.PENDING
    assert orch.task("A").attempts == 1
    assert orch.task("A").checkpoint["next_retry_after_seconds"] == 4
    orch.execute(orch.task("A"))
    assert orch.execute(orch.task("A")) == TaskStatus.FAILED
    task = orch.task("A")
    assert task.attempts == 3
    assert len(task.error_log) == 3
    assert "RuntimeError" in task.last_error
    assert RUNS["wf_boom"] == 3


def test_a_non_retryable_handler_failure_fails_immediately_without_retry(session):
    pid = session._project.id
    steps = [step("A", handler="wf_invalid", max_attempts=3)]
    orch = Orchestrator(session, pid, steps, run_name="non-retryable-test")
    orch.plan()
    assert orch.execute(orch.task("A")) == TaskStatus.FAILED
    task = orch.task("A")
    assert task.attempts == 1, "an invalid payload must not burn the remaining attempts"
    assert "ValueError" in task.last_error
    assert not (task.checkpoint or {}).get("retry_at")
    assert not (task.checkpoint or {}).get("next_retry_after_seconds")
    assert task.checkpoint["last_failure"]["retryable"] is False
    assert task.checkpoint["last_failure"]["class"] == "invalid_input"
    assert task.error_log[-1]["retryable"] is False
    assert task.error_log[-1]["failure_class"] == "invalid_input"
    assert RUNS["wf_invalid"] == 1


def test_a_retryable_handler_failure_records_its_class_and_backoff(session):
    pid = session._project.id
    steps = [step("A", handler="wf_timeout", max_attempts=3)]
    orch = Orchestrator(session, pid, steps, run_name="retryable-test")
    orch.plan()
    assert orch.execute(orch.task("A")) == TaskStatus.PENDING
    task = orch.task("A")
    assert task.attempts == 1
    assert task.error_log[-1]["retryable"] is True
    assert task.error_log[-1]["failure_class"] == "transient"
    assert task.checkpoint["last_failure"]["retryable"] is True
    assert task.checkpoint["next_retry_after_seconds"] == 4
    assert task.checkpoint["retry_at"] > 0


def test_failure_classifier_separates_input_errors_from_transient_faults():
    import sqlite3

    from legalresearch.cancellation import RequestCancelled
    from legalresearch.failures import classify_failure

    for exc, category in (
        (ValueError("bad"), "invalid_input"),
        (PermissionError("denied"), "permission"),
        (FileNotFoundError("gone"), "configuration"),
        (sqlite3.IntegrityError("duplicate"), "conflict"),
        (RequestCancelled("stopped"), "cancelled"),
    ):
        info = classify_failure(exc)
        assert info["retryable"] is False, (type(exc).__name__, info)
        assert info["category"] == category
    for exc, category in (
        (TimeoutError("slow"), "transient"),
        (ConnectionError("reset"), "transient"),
        (RuntimeError("unexpected"), "unknown"),
    ):
        info = classify_failure(exc)
        assert info["retryable"] is True, (type(exc).__name__, info)
        assert info["category"] == category


def test_effect_key_is_stable_for_one_task_and_scoped_by_effect_name(session):
    pid = session._project.id
    steps = [step("A", handler="wf_ok")]
    orch = Orchestrator(session, pid, steps, run_name="effect-key-test")
    orch.plan()
    task = orch.task("A")
    from legalresearch.orchestration.engine import StepContext

    ctx = StepContext(engine=orch, task=task, step=steps[0])
    first = ctx.effect_key("export_bundle")
    assert first == ctx.effect_key("export_bundle")
    assert first != ctx.effect_key("run_report")
    assert first.startswith(task.idempotency_key)


def test_a_failed_step_waits_out_its_jittered_backoff_before_being_ready(session):
    """The recorded retry delay is enforced, not decoration: ready() must ignore it."""
    import time as _time

    from legalresearch.orchestration.engine import flag_modified

    pid = session._project.id
    steps = [step("A", handler="wf_boom", max_attempts=3)]
    orch = Orchestrator(session, pid, steps, run_name="backoff-test")
    orch.plan()
    assert orch.execute(orch.task("A")) == TaskStatus.PENDING
    task = orch.task("A")
    assert task.checkpoint["retry_at"] > _time.time()
    assert task.checkpoint["next_retry_after_seconds"] == 4
    assert orch.ready() == [], "a step inside its backoff window is not ready"
    task.checkpoint = {**task.checkpoint, "retry_at": _time.time() - 1}
    flag_modified(task, "checkpoint")
    assert [t.code for t in orch.ready()] == ["A"]


def test_a_failed_step_halts_a_non_optional_run(session):
    pid = session._project.id
    steps = [step("A", handler="wf_boom", max_attempts=1)]
    orch = Orchestrator(session, pid, steps, run_name="halt-test", halt_on_block=True)
    result = orch.run()
    assert result["run_status"] == TaskStatus.FAILED.value
    assert "step A failed" in result["stop_reason"]
    assert result["blocked"][0]["code"] == "A"


def test_missing_handler_skips_instead_of_failing(session):
    pid = session._project.id
    orch = Orchestrator(session, pid, [step("A", handler="wf_no_such_handler")],
                        run_name="missing-handler")
    orch.plan()
    assert orch.execute(orch.task("A")) == TaskStatus.SKIPPED
    assert "no handler registered" in orch.task("A").last_error
    assert "wf_no_such_handler" not in HANDLERS


def test_duplicate_idempotency_key_is_skipped(session):
    pid = session._project.id
    # Two steps that plan to run the identical work item.
    a, b = step("A"), step("B")
    b.payload = a.payload
    orch = Orchestrator(session, pid, [a, b], run_name="dedup-run")
    orch.plan()
    orch.task("B").idempotency_key = orch.task("A").idempotency_key
    session.flush()
    orch.run()
    assert orch.task("A").status == TaskStatus.COMPLETED
    assert orch.task("B").status == TaskStatus.SKIPPED
    assert "duplicate of completed task A" in orch.task("B").last_error


# ------------------------------------------------------------------ budget coupling

def test_a_paid_step_is_skipped_when_the_network_is_off(session):
    pid = session._project.id
    paid = step("A", kind=TaskKind.EXTERNAL_FETCH, handler="wf_spendy",
                cost_class=CostClass.PAID, estimated_cost_inr=5.0, provider="elsevier")
    orch = Orchestrator(session, pid, [paid], run_name="offline",
                        settings=FakeSettings(offline_mode=True))
    orch.plan()
    assert orch.execute(orch.task("A")) == TaskStatus.SKIPPED
    assert RUNS.get("wf_spendy", 0) == 0
    assert session.scalar(select(func.coalesce(func.sum(models.CostEntry.amount_inr), 0.0)).where(
        models.CostEntry.project_id == pid)) == 0.0


def test_a_paid_step_parks_for_approval_when_only_the_money_is_missing(session):
    pid = session._project.id
    paid = step("A", kind=TaskKind.EXTERNAL_FETCH, handler="wf_spendy",
                cost_class=CostClass.PAID, estimated_cost_inr=400.0, provider="elsevier")
    orch = Orchestrator(session, pid, [paid], run_name="budget-park",
                        settings=FakeSettings())
    orch.plan()
    status = orch.execute(orch.task("A"))
    assert status in (TaskStatus.WAITING_APPROVAL, TaskStatus.BUDGET_HALTED)
    assert RUNS.get("wf_spendy", 0) == 0
    assert orch.task("A").last_error


# ------------------------------------------------------- area 8: approval gates

def test_a_gate_step_parks_and_opens_a_pending_approval(session):
    pid = session._project.id
    gate = step("A", kind=TaskKind.HUMAN_APPROVAL, handler="wf_ok",
                approval_gate=ApprovalGate.FINAL_MANUSCRIPT)
    orch = Orchestrator(session, pid, [gate], run_name="gate-test")
    result = orch.run()
    task = orch.task("A")
    assert task.status == TaskStatus.WAITING_APPROVAL
    assert task.approval_id is not None
    approval = session.get(models.ApprovalRecord, task.approval_id)
    assert approval.state == ApprovalState.PENDING
    assert approval.gate == ApprovalGate.FINAL_MANUSCRIPT
    assert approval.subject_type == "task" and approval.subject_id == "A"
    # the gated act never happened
    assert RUNS.get("wf_ok", 0) == 0
    assert result["blocked"][0]["gate"] == "FINAL_MANUSCRIPT"
    assert "parked" in " ".join(result["notes"])


def test_request_approval_is_deduplicated_per_gate_and_subject(session):
    pid = session._project.id
    a = projects.request_approval(session, pid, ApprovalGate.JOURNAL_SELECTION,
                                  subject_type="task", subject_id="S35")
    b = projects.request_approval(session, pid, ApprovalGate.JOURNAL_SELECTION,
                                  subject_type="task", subject_id="S35")
    assert a.id == b.id
    assert a.state == ApprovalState.PENDING
    assert len(projects.pending_approvals(session, pid)) == 1
    c = projects.request_approval(session, pid, ApprovalGate.JOURNAL_SELECTION,
                                  subject_type="task", subject_id="S36")
    assert c.id != a.id
    assert len(projects.pending_approvals(session, pid)) == 2


def test_an_unknown_gate_is_refused(session):
    with pytest.raises(ValueError):
        projects.request_approval(session, session._project.id, "SEND_THE_TAXES")


def test_pending_approvals_can_be_listed_across_projects(session):
    p1 = session._project.id
    p2 = projects.create_project(session, title="Second project").id
    projects.request_approval(session, p1, ApprovalGate.SHARE_CONFIDENTIAL,
                              subject_type="project", subject_id=str(p1))
    projects.request_approval(session, p2, ApprovalGate.MAKE_PAYMENT,
                              subject_type="project", subject_id=str(p2))
    assert {a.project_id for a in projects.pending_approvals(session)} == {p1, p2}
    assert {a.project_id for a in projects.pending_approvals(session, p1)} == {p1}


def test_a_machine_actor_cannot_decide_a_gate(session):
    pid = session._project.id
    approval = projects.request_approval(session, pid, ApprovalGate.SUBMIT_PAPER,
                                         subject_type="task", subject_id="A07")
    with pytest.raises(PermissionError) as exc:
        projects.decide_approval(session, approval.id, approve=True,
                                 decided_by="orchestrator", actor_kind="AGENT")
    assert "only be resolved by a human" in str(exc.value)
    assert approval.state == ApprovalState.PENDING
    with pytest.raises(PermissionError):
        projects.decide_approval(session, approval.id, approve=True,
                                 decided_by="system", actor_kind="SYSTEM")
    assert approval.state == ApprovalState.PENDING


def test_approving_records_the_decision_and_performs_no_act(session):
    pid = session._project.id
    submission = models.PublicationSubmission(
        project_id=pid, code="SUB-0001", package_path="", status="PREPARED",
        submission_approval_state=ApprovalState.PENDING, submitted_manually_on=None,
        submission_reference="",
    )
    session.add(submission)
    approval = projects.request_approval(session, pid, ApprovalGate.SUBMIT_PAPER,
                                         subject_type="submission", subject_id="SUB-0001")
    out = projects.decide_approval(session, approval.id, approve=True,
                                   decided_by="Prof. Meera Rao", note="send it once I check")
    session.flush()
    assert out.state == ApprovalState.APPROVED
    assert out.decision_note == "send it once I check"
    assert out.decided_at is not None
    # nothing was actually submitted
    assert submission.status == "PREPARED"
    assert submission.submitted_manually_on is None
    assert submission.submission_reference == ""
    assert projects.is_approved(session, pid, ApprovalGate.SUBMIT_PAPER,
                               "submission", "SUB-0001") is True
    assert projects.pending_approvals(session, pid) == []
    log_row = session.scalar(select(models.AuditLog).where(
        models.AuditLog.action == "approval.approved"))
    assert log_row.actor == "Prof. Meera Rao"
    assert log_row.actor_kind == "USER"


def test_rejecting_a_gate_leaves_the_step_parked(session):
    pid = session._project.id
    gate = step("A", kind=TaskKind.HUMAN_APPROVAL, handler="wf_ok",
                approval_gate=ApprovalGate.FINAL_MANUSCRIPT)
    orch = Orchestrator(session, pid, [gate], run_name="reject-test")
    orch.run()
    approval = session.get(models.ApprovalRecord, orch.task("A").approval_id)
    projects.decide_approval(session, approval.id, approve=False, decided_by="Prof. Rao",
                             note="not yet")
    session.flush()
    assert approval.state == ApprovalState.REJECTED
    assert projects.is_approved(session, pid, ApprovalGate.FINAL_MANUSCRIPT, "task", "A") is False

    orch.run()                                   # resuming must not unlock a rejected gate
    assert orch.task("A").status == TaskStatus.WAITING_APPROVAL
    assert RUNS.get("wf_ok", 0) == 0


def test_an_approval_releases_the_gate_but_never_runs_the_step_itself(session):
    """Documented contract: approving records consent; it does not execute the gated act.

    `resume()` also refuses to pick the step back up — a parked step stays parked, so no
    code path can turn a human "yes" into an irreversible action by accident.
    """
    pid = session._project.id
    gate = step("A", kind=TaskKind.HUMAN_APPROVAL, handler="wf_ok",
                approval_gate=ApprovalGate.FINAL_MANUSCRIPT)
    orch = Orchestrator(session, pid, [gate], run_name="approve-then-run")
    orch.run()
    assert RUNS.get("wf_ok", 0) == 0
    approval = session.get(models.ApprovalRecord, orch.task("A").approval_id)
    projects.decide_approval(session, approval.id, approve=True, decided_by="Prof. Rao")
    session.commit()

    assert projects.is_approved(session, pid, ApprovalGate.FINAL_MANUSCRIPT, "task", "A") is True
    result = orch.resume()
    assert orch.task("A").status == TaskStatus.WAITING_APPROVAL
    assert RUNS.get("wf_ok", 0) == 0
    assert result["blocked"] and result["blocked"][0]["status"] == "WAITING_APPROVAL"
    assert "resumed" not in str(orch.task("A").output_payload)


def test_a_handler_raising_approval_also_opens_the_gate(session):
    pid = session._project.id
    gate = step("A", handler="wf_needs_approval")
    orch = Orchestrator(session, pid, [gate], run_name="raise-gate")
    orch.run()
    task = orch.task("A")
    assert task.status == TaskStatus.WAITING_APPROVAL
    assert task.approval_id
    approval = session.get(models.ApprovalRecord, task.approval_id)
    assert approval.gate == ApprovalGate.FINAL_MANUSCRIPT
    assert approval.state == ApprovalState.PENDING


def test_budget_halt_is_a_distinct_terminal_state(session):
    pid = session._project.id
    stopper = step("A", handler="wf_budget_halt")
    orch = Orchestrator(session, pid, [stopper, step("B", depends_on=["A"])],
                        run_name="budget-halt", halt_on_block=True)
    result = orch.run()
    assert orch.task("A").status == TaskStatus.BUDGET_HALTED
    assert result["run_status"] == TaskStatus.BUDGET_HALTED.value
    assert orch.task("B").status == TaskStatus.PENDING
    assert RUNS["wf_budget"] == 1


def test_gate_vocabulary_matches_the_documented_list(session):
    gates = list(ApprovalGate)
    assert len(gates) == 16
    for expected in ("FINAL_MANUSCRIPT", "JOURNAL_SELECTION", "SUBMIT_PAPER", "MAKE_PAYMENT",
                     "PAID_API_SPEND", "HUMAN_SUBJECTS", "SHARE_CONFIDENTIAL",
                     "EXTERNAL_MODEL_UPLOAD", "CONTACT_EDITOR", "ORIGINALITY_CONCLUSION",
                     "RESEARCH_PROTOCOL", "TOPIC_SELECTION", "PRIMARY_AUTHORITY_REVIEW",
                     "RESEARCH_GAP_AND_CONTRIBUTION"):
        assert expected in {g.name for g in gates}
    # A gate a client cannot interpret is a gate it will misread: every one of them has to state
    # what approving it unlocks and what it deliberately does not do.
    from legalresearch.domain.gates import GATE_EFFECTS

    assert set(GATE_EFFECTS) == {g.value for g in gates}


def test_decide_approval_on_a_missing_record_raises(session):
    with pytest.raises(ValueError):
        projects.decide_approval(session, 424242, approve=True, decided_by="Prof. Rao")


def test_a_numeric_human_identifier_still_records_the_decision(session, url):
    """A researcher whose name is a staff number must not abort the gate.

    `decided_by_user_id` is a real FK; linking it to a user row that does not exist used to raise
    sqlite3.IntegrityError on flush, after the in-session record had already been flipped.
    """
    pid = session._project.id
    approval = projects.request_approval(session, pid, ApprovalGate.MAKE_PAYMENT,
                                         subject_type="project", subject_id=str(pid))
    out = projects.decide_approval(session, approval.id, approve=True, decided_by="12345")
    session.commit()
    assert out.state == ApprovalState.APPROVED
    assert out.decided_by_user_id is None, "no users row, so no link — the name is on the payload"
    assert out.payload.get("decided_by_name") == "12345"
    other = session_for_url(url)
    try:
        stored = other.get(models.ApprovalRecord, approval.id)
        assert stored.state == ApprovalState.APPROVED
        assert (stored.payload or {}).get("decided_by_name") == "12345"
    finally:
        other.get_bind().dispose()
        other.close()


def test_a_linkable_user_id_is_still_linked(session):
    pid = session._project.id
    person = models.User(username="mrao", email="rao@university.ac.in",
                         display_name="Prof. Meera Rao")
    session.add(person)
    session.flush()
    approval = projects.request_approval(session, pid, ApprovalGate.JOURNAL_SELECTION,
                                         subject_type="project", subject_id=str(pid))
    projects.decide_approval(session, approval.id, approve=True, decided_by=str(person.id))
    assert approval.decided_by_user_id == person.id
    assert approval.payload.get("decided_by_name") == str(person.id)


def test_two_requests_for_one_gate_are_resolved_by_one_decision(session):
    """The pipeline and a domain service can both open the same gate; one answer settles both.

    Leaving the sibling PENDING would ask the researcher to decide twice and let the report and
    the workflow disagree about what was signed, so each sibling is closed with its own audit row.
    """
    pid = session._project.id
    task_gate = projects.request_approval(session, pid, ApprovalGate.ORIGINALITY_CONCLUSION,
                                          subject_type="task", subject_id="A02-originality",
                                          title="Confirm the originality conclusion")
    report_gate = projects.request_approval(session, pid, ApprovalGate.ORIGINALITY_CONCLUSION,
                                            subject_type="originality_report", subject_id="7",
                                            title="Originality conclusion ORG-0001 (v1)",
                                            requested_by="originality_engine")
    assert task_gate.id != report_gate.id, "each artifact keeps its own row"
    assert len(projects.pending_approvals(session, pid)) == 2

    closed = projects.cascade_gate_siblings(
        session, task_gate, approve=True, decided_by="Prof. Meera Rao", note="the gap holds")
    session.flush()
    assert closed == 1
    assert report_gate.state == ApprovalState.APPROVED
    assert "decision recorded on approval" in report_gate.decision_note
    assert report_gate.payload["decided_by_name"] == "Prof. Meera Rao"
    assert report_gate.payload["cascaded_from"] == task_gate.id
    assert [a.id for a in projects.pending_approvals(session, pid)] == [task_gate.id], \
        "the helper closes the siblings, not the record the decision was written on"
    audit_rows = session.scalars(select(models.AuditLog).where(
        models.AuditLog.entity_id == str(report_gate.id),
        models.AuditLog.action == "approval.approved")).all()
    assert audit_rows, "the cascade must be on the record, not silent"
    assert audit_rows[0].after["cascaded_from"] == task_gate.id
    assert audit_rows[0].actor == "Prof. Meera Rao"


def test_deciding_a_gate_through_the_service_cascades_its_sibling(session):
    pid = session._project.id
    task_gate = projects.request_approval(session, pid, ApprovalGate.FINAL_THESIS,
                                          subject_type="task", subject_id="A01-thesis")
    twin = projects.request_approval(session, pid, ApprovalGate.FINAL_THESIS,
                                     subject_type="project", subject_id=str(pid))
    projects.decide_approval(session, task_gate.id, approve=False,
                             decided_by="Prof. Meera Rao", note="rework the question")
    session.flush()
    assert task_gate.state == ApprovalState.REJECTED
    assert twin.state == ApprovalState.REJECTED
    assert twin.payload["cascaded_from"] == task_gate.id
    assert projects.pending_approvals(session, pid) == []
