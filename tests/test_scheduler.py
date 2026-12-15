"""Timed jobs: the calendar, the switches, and what an unattended run is allowed to do.

§23 and §25 of the brief ask for scheduled runs *and* for human approval gates that survive them.
Those two requirements only sit together if three things hold, and this module checks each one from
both ends — the pure scheduling maths and the HTTP surface that exposes it:

* the schedule is **data**, not process state. A row in ``scheduled_jobs`` holds the definition, so
  the in-process timer is optional (``LRP_ENABLE_SCHEDULER``, off by default) and a restart loses
  nothing;
* nothing that can fire unattended is switched on by anything other than a named person — creating,
  enabling, running now, and running what is due are each asserted against a machine signer;
* a timed run acts as a machine. Every outcome here is attributed to ``scheduler:<name>`` with kind
  ``SCHEDULER``, which the ledger and the approval layer refuse, so no schedule can approve a gate,
  verify a claim or spend against a paid provider.

The deliberately awkward assertions — that a broken handler keeps its schedule, that a one-shot job
disables itself after running, that a finished job never runs twice — are the ones that matter most:
a silent timer is worse than no timer.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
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
from legalresearch.domain.enums import ApprovalState, JobKind, JobRunStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.scheduler import runner

HUMAN = {"X-Actor": "Meera Krishnan", "X-Actor-Kind": "USER"}
MACHINE = {"X-Actor": "agent-7", "X-Actor-Kind": "AGENT"}


@pytest.fixture
def env(tmp_path):
    """An offline app whose scheduler switch is off, exactly as shipped."""
    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    init_schema(engine, with_fts=False)
    settings = Settings(
        data_dir=tmp_path / "data",
        database_path=tmp_path / "jobs.db",
        upload_dir=tmp_path / "data" / "uploads",
        cache_dir=tmp_path / "data" / "cache",
        output_dir=tmp_path / "data" / "out",
        export_dir=tmp_path / "data" / "exports",
        log_dir=tmp_path / "data" / "logs",
        offline_mode=True,
        allow_paid_apis=False,
        enable_scheduler=False,
        default_project_budget_inr=200.0,
        default_paid_api_budget_inr=0.0,
        max_single_paid_call_inr=0.0,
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
        runner.stop_timer()
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def client(env):
    return env[0]


@pytest.fixture
def project(client):
    r = client.post(f"{API_PREFIX}/projects", json={
        "title": "Agentic AI and the Attribution Gap in Indian Digital Lending",
        "research_problem": "Who answers for a step an AI agent took without a human reviewing it?",
        "jurisdiction": "India",
        "comparators": ["Singapore"],
        "keywords": ["agentic AI", "digital lending", "accountability"],
        "code": "JOBS-TEST",
    })
    assert r.status_code == 201, r.text
    return r.json()["project"]["code"]


def err_code(response) -> str:
    body = response.json()
    assert "error" in body, f"expected the error envelope, got {body}"
    return str(body["error"]["code"])


def post(client, path, json_body=None, headers=None):
    return client.post(f"{API_PREFIX}{path}", json=json_body or {}, headers=headers)


def job_row(job_id: int) -> dict:
    with session_scope() as db:
        return runner.describe(db.get(models.ScheduledJob, job_id))


def audit_rows(action: str) -> list[dict]:
    with session_scope() as db:
        rows = db.query(models.AuditLog).filter(
            models.AuditLog.action == action).order_by(models.AuditLog.id).all()
        return [{"actor": r.actor, "kind": r.actor_kind, "after": dict(r.after or {})}
                for r in rows]


def make_job(client, ident, **body) -> dict:
    defaults = {"name": "nightly refresh", "kind": JobKind.PIPELINE_RUN.value,
                "schedule_type": "interval", "interval_minutes": 1440, "actor": "Meera Krishnan"}
    r = client.post(f"{API_PREFIX}/projects/{ident}/jobs", json={**defaults, **body}, headers=HUMAN)
    assert r.status_code == 201, r.text
    return r.json()["job"]


def enable(client, job_id) -> dict:
    r = post(client, f"/jobs/{job_id}/enable", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    return r.json()


def make_due(*job_ids: int) -> None:
    """Move the clock up to these rows, because a daily job enabled one second ago is not due yet.

    The alternative is a test that waits, and a test that fakes ``utc_now`` inside the route stops
    exercising the same ``due()`` path the timer uses. Rewriting ``next_run_at`` is the smaller lie:
    it is exactly the column ``due()`` reads, and it is what an hour of real time would have done.
    """
    with session_scope() as db:
        for job_id in job_ids:
            db.get(models.ScheduledJob, job_id).next_run_at = utc_now() - timedelta(minutes=1)


def delete_job(client, job_id, headers=None, **body):
    """DELETE with a body: ``TestClient.delete()`` takes no ``json`` keyword."""
    return client.request("DELETE", f"{API_PREFIX}/jobs/{job_id}", json=body,
                          headers=headers or HUMAN)


# ------------------------------------------------------------------ the calendar, without HTTP


def test_parse_time_yields_comparable_utc_or_nothing():
    naive = datetime(2026, 3, 4, 5, 6, 7)
    assert runner.parse_time(naive).tzinfo == timezone.utc
    assert runner.parse_time("2026-03-04T05:06:07+05:30").hour == 23
    assert runner.parse_time("2026-03-04T05:06:07Z").tzinfo == timezone.utc
    assert runner.parse_time("") is None
    assert runner.parse_time(None) is None
    assert runner.parse_time("not a timestamp") is None, "a bad payload must not raise inside a timer"


def test_cron_arithmetic_without_apscheduler():
    now = datetime(2026, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
    assert runner.next_cron_time("0 6 * * *", now) == datetime(2026, 3, 4, 6, 0, tzinfo=timezone.utc)
    assert runner.next_cron_time("*/15 * * * *", now) == datetime(2026, 3, 4, 5, 15, tzinfo=timezone.utc)
    assert runner.next_cron_time("30 9 * * 1", now) == datetime(2026, 3, 9, 9, 30, tzinfo=timezone.utc)
    assert runner.next_cron_time("0 0 29 2 *", datetime(2027, 3, 1, tzinfo=timezone.utc)) == \
        datetime(2028, 2, 29, tzinfo=timezone.utc), "a leap-day schedule must find the real leap year"
    assert runner.next_cron_time("0 6 * *", now) is None, "five fields or nothing"
    assert runner.next_cron_time("", now) is None
    assert runner.next_cron_time("70 * * * *", now) is None, "an out-of-range field is refused, not clamped"


def test_cron_lists_ranges_and_steps():
    assert runner._field_spec("1,3", 0, 59) == {1, 3}
    assert runner._field_spec("10-13", 0, 59) == {10, 11, 12, 13}
    assert runner._field_spec("0-10/5", 0, 59) == {0, 5, 10}
    assert runner._field_spec("*", 1, 12) == set(range(1, 13))
    with pytest.raises(ValueError):
        runner._field_spec("60", 0, 59)


def test_next_run_at_per_schedule_type():
    now = datetime(2026, 3, 4, 12, 0, tzinfo=timezone.utc)
    interval = models.ScheduledJob(schedule_type="interval", interval_minutes=30,
                                   last_run_at=now - timedelta(minutes=10))
    assert runner.next_run_at(interval, now=now) == now + timedelta(minutes=20)

    # An interval that lapsed while the app was closed becomes "now", not a backlog of missed runs.
    late = models.ScheduledJob(schedule_type="interval", interval_minutes=30,
                               last_run_at=now - timedelta(days=2))
    assert runner.next_run_at(late, now=now) == now

    assert runner.next_run_at(models.ScheduledJob(schedule_type="interval",
                                                  interval_minutes=0), now=now) is None

    once = models.ScheduledJob(schedule_type="once", run_at=now + timedelta(hours=3))
    assert runner.next_run_at(once, now=now) == now + timedelta(hours=3)
    ran = models.ScheduledJob(schedule_type="once", run_at=now - timedelta(hours=1),
                              last_run_at=now - timedelta(minutes=5))
    assert runner.next_run_at(ran, now=now) is None, "a one-shot job does not quietly become recurring"

    cron = models.ScheduledJob(schedule_type="cron", cron="0 6 * * *")
    assert runner.next_run_at(cron, now=now) == datetime(2026, 3, 5, 6, 0, tzinfo=timezone.utc)


def test_due_lists_only_enabled_jobs_whose_time_has_arrived(env):
    """Seeded straight into the ORM: ``due()`` is the function under test, not the HTTP layer.

    The ``env`` fixture is not decoration here. Without it this test would run against whatever
    engine the process already has, which on a developer machine is the real project database.
    """
    now = utc_now()
    with session_scope() as db:
        project = models.ResearchProject(code="DUE-1", title="A project with a schedule",
                                         jurisdiction="India")
        db.add(project)
        db.flush()
        common = dict(project_id=project.id, kind=JobKind.COST_REPORT.value, created_by="me")
        for row in (
            models.ScheduledJob(code="JOB-1", name="due", schedule_type="interval",
                                interval_minutes=60, enabled=True,
                                next_run_at=now - timedelta(minutes=1), **common),
            models.ScheduledJob(code="JOB-2", name="later", schedule_type="interval",
                                interval_minutes=60, enabled=True,
                                next_run_at=now + timedelta(days=1), **common),
            models.ScheduledJob(code="JOB-3", name="disabled", schedule_type="interval",
                                interval_minutes=60, enabled=False,
                                next_run_at=now - timedelta(days=1), **common),
            models.ScheduledJob(code="JOB-4", name="exhausted", schedule_type="interval",
                                interval_minutes=60, enabled=True, max_runs=2, runs_count=2,
                                next_run_at=now - timedelta(days=1), **common),
            models.ScheduledJob(code="JOB-5", name="no stored next time", schedule_type="interval",
                                interval_minutes=60, enabled=True,
                                last_run_at=now - timedelta(days=3), **common),
        ):
            db.add(row)
        db.flush()
        due = {j.code for j in runner.due(db, now=now)}
        by_project = {j.code for j in runner.due(db, now=now, project_id=project.id)}
    assert due == {"JOB-1", "JOB-5"}, f"disabled, future and exhausted rows must not fire: {due}"
    assert by_project == due


# --------------------------------------------------------------------------- defining a job


def test_a_new_job_starts_disabled_with_its_planned_time(client, project):
    job = make_job(client, project, name="Nightly acquisition refresh",
                   payload={"only": "S07-discovery", "max_steps": 1})
    assert job["enabled"] is False, "defining a job must not put it on the timer"
    assert job["code"].startswith("JOB-")
    assert job["kind"] == JobKind.PIPELINE_RUN.value
    assert job["next_run_at"], "a disabled job still shows when it would run"
    assert job["created_by"] == "Meera Krishnan" and job["created_by_kind"] == "USER"
    assert job["does"] and job["never"], "the kind's contract travels with the row"
    assert "gate" in job["never"] and "spend" in job["never"]
    assert job["payload"]["only"] == "S07-discovery"
    assert job["runs_count"] == 0 and job["last_status"] in (None, "")

    listed = client.get(f"{API_PREFIX}/projects/{project}/jobs").json()
    assert listed["count"] == 1 and listed["jobs"][0]["enabled"] is False
    assert listed["due_now"] == []
    assert set(listed["kinds"]) == {"PIPELINE_RUN", "LIBRARY_REFRESH", "COST_REPORT", "CFP_WATCH"}
    assert "cannot approve a gate" in listed["guarantee"]
    assert listed["scheduler"]["switch_value"] is False, "the switch stays off until .env says otherwise"

    rows = audit_rows("api.job_created")
    assert len(rows) == 1 and rows[0]["kind"] == "USER" and rows[0]["actor"] == "Meera Krishnan"


@pytest.mark.parametrize("body,code", [
    ({"kind": "TELEPORT", "schedule_type": "interval", "interval_minutes": 5}, "unknown_job_kind"),
    ({"schedule_type": "interval", "interval_minutes": 0}, "schedule_incomplete"),
    ({"schedule_type": "once", "run_at": ""}, "schedule_unreadable"),
    ({"schedule_type": "once", "run_at": "tomorrow-ish"}, "schedule_unreadable"),
    ({"schedule_type": "cron", "cron": "0 6 * *"}, "schedule_unreadable"),
    ({"schedule_type": "cron", "cron": "70 * * * *"}, "schedule_unreadable"),
    ({"schedule_type": "cron", "cron": "0 0 30 2 *"}, "schedule_never_fires"),
    ({"payload": {"only": "S07-discovery and then everything else in the workflow"}},
     "unknown_step_code"),
])
def test_a_schedule_that_could_never_fire_is_refused_at_the_door(client, project, body, code):
    payload = {"name": "A job that cannot run", "schedule_type": "interval",
               "interval_minutes": 60, "actor": "Meera Krishnan", **body}
    r = client.post(f"{API_PREFIX}/projects/{project}/jobs", json=payload, headers=HUMAN)
    assert r.status_code == 422, r.text
    assert err_code(r) == code, r.text
    assert client.get(f"{API_PREFIX}/projects/{project}/jobs").json()["count"] == 0, (
        "a refused definition is not stored to be quietly fixed later")


def test_a_valid_cron_and_a_valid_one_shot_are_accepted(client, project):
    cron = make_job(client, project, name="Monday report", schedule_type="cron", cron="0 6 * * 1")
    assert cron["schedule_type"] == "cron" and cron["next_run_at"]
    when = (utc_now() + timedelta(hours=2)).isoformat()
    once = make_job(client, project, name="Run this once", schedule_type="once", run_at=when)
    assert once["run_at"] == when[:19]
    assert once["next_run_at"] == when[:19]


# -------------------------------------------------------------------------- the two switches


def test_only_a_person_can_put_a_job_on_the_timer(client, project):
    job = make_job(client, project)

    refused = post(client, f"/jobs/{job['id']}/enable", {"actor": "scheduler-internal"}, headers=MACHINE)
    assert refused.status_code == 403, refused.text
    assert err_code(refused) == "human_actor_required"
    assert "nobody watching" in refused.json()["error"]["message"]
    assert job_row(job["id"])["enabled"] is False
    assert audit_rows("api.job_enabled") == []

    assert post(client, f"/jobs/{job['id']}/enable", {"actor": ""}).status_code == 422

    ok = enable(client, job["id"])
    enabled = ok["job"]
    assert enabled["enabled"] is True
    assert enabled["next_run_at"], "an enabled job has to have somewhere to run next"
    assert "LRP_ENABLE_SCHEDULER" in ok["warning"]
    assert ok["scheduler"]["switch_value"] is False, (
        "enabling a row does not start a process behind the researcher's back")
    assert job_row(job["id"])["enabled"] is True

    rows = audit_rows("api.job_enabled")
    assert len(rows) == 1 and rows[0]["kind"] == "USER"

    stopped = post(client, f"/jobs/{job['id']}/disable", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["job"]["enabled"] is False
    assert job_row(job["id"])["enabled"] is False, "disabling is reversible, not destructive"
    assert client.get(f"{API_PREFIX}/projects/{project}/jobs",
                      params={"enabled_only": True}).json()["count"] == 0


def test_the_in_process_timer_stays_off_unless_the_switch_says_otherwise(client, project):
    state = client.get(f"{API_PREFIX}/scheduler").json()
    assert state["switch"] == "LRP_ENABLE_SCHEDULER"
    assert state["switch_value"] is False
    assert state["running"] is False
    assert state["enabled_jobs"] == []
    assert "LRP_ENABLE_SCHEDULER=true" in state["how_to_enable"]
    assert "cannot approve a gate" in state["guarantee"]
    assert "the database" in state["note"]

    job = make_job(client, project)
    enable(client, job["id"])
    assert client.get(f"{API_PREFIX}/scheduler").json()["enabled_jobs"] == [job["code"]]

    machine = post(client, "/scheduler/start", {"actor": "agent-7"}, headers=MACHINE)
    assert machine.status_code == 403, machine.text
    assert err_code(machine) == "human_actor_required"
    assert audit_rows("api.scheduler_started") == []

    started = post(client, "/scheduler/start", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["status"] in {"disabled", "unavailable"}, body
    assert body["running"] is False, "a human may ask, but the .env switch still decides"
    assert client.get(f"{API_PREFIX}/scheduler").json()["running"] is False

    stopped = post(client, "/scheduler/stop", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["status"] == "not_running"
    assert "survives the process" in stopped.json()["note"]


def test_the_switch_is_the_only_thing_between_a_row_and_a_timer(env, client, project, monkeypatch):
    """With LRP_ENABLE_SCHEDULER true, the same request hands the rows to APScheduler."""
    _, settings = env
    if not runner.timer_state(settings)["library_installed"]:
        pytest.skip("APScheduler is not installed here; the database stays the source of truth")
    monkeypatch.setattr(settings, "enable_scheduler", True)
    job = make_job(client, project, name="Hourly", interval_minutes=60)
    enable(client, job["id"])
    started = post(client, "/scheduler/start", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["status"] == "running", body
    assert job["code"] in body["registered"]
    assert body["running"] is True
    assert client.get(f"{API_PREFIX}/scheduler").json()["running"] is True
    assert runner._ACTIVE_SCHEDULERS, "the process records what it started so it can stop it"
    assert post(client, "/scheduler/stop", {"actor": "Meera Krishnan"},
                headers=HUMAN).json()["status"] == "stopped"
    assert job_row(job["id"])["enabled"] is True, "stopping the timer does not unschedule the row"


# ---------------------------------------------------------------------------- running


def test_run_now_is_a_human_request_recorded_as_the_timers_work(client, env, project):
    _, settings = env
    job = make_job(client, project, name="Cost report now", kind=JobKind.COST_REPORT.value,
                   schedule_type="once", run_at=(utc_now() - timedelta(minutes=5)).isoformat())

    refused = post(client, f"/jobs/{job['id']}/run-now", {"actor": "retry-loop"}, headers=MACHINE)
    assert refused.status_code == 403, refused.text
    assert err_code(refused) == "human_actor_required"
    assert job_row(job["id"])["runs_count"] == 0

    r = post(client, f"/jobs/{job['id']}/run-now", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == JobRunStatus.COMPLETED.value, body
    assert body["requested_by"] == "Meera Krishnan"
    assert body["executed_as"] == f"scheduler:{job['name']}"
    assert body["executed_as_kind"] == "SCHEDULER", (
        "the audit trail names what actually ran, not who clicked")
    assert "cannot approve" in body["guarantee"]

    written = Path(body["outcome"]["written_to"])
    assert written.exists() and written.parent == settings.export_dir
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["spent_inr"] == 0 and report["budget_max_inr"] == 200.0
    assert "does not create or change any cost entry" in report["note"]
    assert report["generated_by"] == f"scheduler:{job['name']}", (
        "the file on disk says a timer wrote it, not an accountant")

    after = job_row(job["id"])
    assert after["runs_count"] == 1 and after["last_status"] == JobRunStatus.COMPLETED.value
    assert after["enabled"] is False, "a one-shot that has run is finished, not waiting"
    assert after["last_error"] in ("", None)
    assert after["history"][-1]["status"] == JobRunStatus.COMPLETED.value
    assert job_row(job["id"])["runs_count"] == 1, "running now does not schedule it again"


def test_run_due_needs_a_person_and_completes_a_one_shot_job(client, project):
    job = make_job(client, project, name="One shot", kind=JobKind.COST_REPORT.value,
                   schedule_type="once", run_at=(utc_now() - timedelta(minutes=1)).isoformat())
    enable(client, job["id"])
    assert client.get(f"{API_PREFIX}/projects/{project}/jobs").json()["due_now"] == [job["code"]]

    refused = post(client, "/scheduler/run-due", {"actor": "cron-runner"}, headers=MACHINE)
    assert refused.status_code == 403, refused.text

    r = post(client, "/scheduler/run-due", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 1 and body["requested_by"] == "Meera Krishnan"
    assert body["ran"][0]["job"] == job["code"]
    assert body["ran"][0]["actor"] == f"scheduler:{job['name']}"
    assert body["ran"][0]["actor_kind"] == "SCHEDULER"
    assert "approvals" in body["guarantee"]

    after = job_row(job["id"])
    assert (after["runs_count"], after["enabled"]) == (1, False)
    assert not after["next_run_at"]
    assert audit_rows("scheduler.job_ran")[-1]["kind"] == "SCHEDULER"

    again = post(client, "/scheduler/run-due", {"actor": "Meera Krishnan"}, headers=HUMAN).json()
    assert again["count"] == 0, "a finished one-shot never runs a second time"


def test_the_service_level_path_still_obeys_the_switch(env):
    """Only a named human's request overrides the switch; the timer's own call path does not."""
    _, settings = env
    with session_scope() as db:
        out = runner.run_due(db, respect_switch=True, settings=settings)
    assert out["status"] == "refused"
    assert out["count"] == 0 and out["ran"] == []
    assert "LRP_ENABLE_SCHEDULER is off" in out["reason"]
    assert "no timed run can approve a gate" in out["guarantee"]


def test_an_unattended_run_cannot_settle_a_gate_or_move_money(client, project):
    """§25 in one test: the pipeline runs, the gates stay shut, the ledger stays at zero."""
    job = make_job(client, project, name="Unattended pass", kind=JobKind.PIPELINE_RUN.value,
                   schedule_type="once", run_at=(utc_now() - timedelta(minutes=1)).isoformat(),
                   payload={"max_steps": 6})
    enable(client, job["id"])
    r = post(client, "/scheduler/run-due", {"actor": "Meera Krishnan"}, headers=HUMAN)
    assert r.status_code == 200, r.text
    outcome = r.json()["ran"][0]
    assert outcome["status"] == JobRunStatus.COMPLETED.value, outcome
    assert outcome["actor"] == f"scheduler:{job['name']}"
    assert outcome["outcome"]["run_id"], "the run is recorded, not merely attempted"
    assert outcome["outcome"]["steps_done"] >= 1, outcome["outcome"]

    with session_scope() as db:
        pid = db.get(models.ScheduledJob, job["id"]).project_id
        run = db.get(models.WorkflowRun, outcome["outcome"]["run_id"])
        assert run is not None and run.id == outcome["outcome"]["run_id"]
        gates = db.query(models.ApprovalRecord).filter(
            models.ApprovalRecord.project_id == pid).all()
        assert gates, "the first pass of the workflow reaches a gate worth a human"
        for g in gates:
            assert str(g.state) == ApprovalState.PENDING.value or \
                str((g.payload or {}).get("decided_by_kind")) == "USER", (
                f"gate {g.gate} was settled by something other than a person")
        assert db.query(models.CostEntry).filter(
            models.CostEntry.project_id == pid).count() == 0

    machine_settled = [a for a in audit_rows("approval.approved") if a["kind"] == "SCHEDULER"]
    assert machine_settled == [], machine_settled
    assert client.get(f"{API_PREFIX}/projects/{project}/costs").json()["budget"][
        "paid_api_spent_inr"] == 0.0
    assert client.get(f"{API_PREFIX}/projects/{project}/runs").json()["count"] == 1


def test_a_broken_handler_records_the_failure_and_keeps_the_schedule(client, project, monkeypatch):
    def boom(session, job, settings):
        raise RuntimeError("the export volume was unplugged")

    monkeypatch.setitem(runner.HANDLERS, JobKind.COST_REPORT.value, boom)
    first = make_job(client, project, name="Report A", kind=JobKind.COST_REPORT.value)
    second = make_job(client, project, name="Report B", kind=JobKind.COST_REPORT.value,
                      schedule_type="cron", cron="0 6 * * *")
    enable(client, first["id"])
    enable(client, second["id"])
    make_due(first["id"], second["id"])

    body = post(client, "/scheduler/run-due", {"actor": "Meera Krishnan"}, headers=HUMAN).json()
    assert body["count"] == 2, body
    assert {r["status"] for r in body["ran"]} == {JobRunStatus.FAILED.value}
    assert all("RuntimeError" in r["detail"] for r in body["ran"])

    for row in (first, second):
        after = job_row(row["id"])
        assert after["last_status"] == JobRunStatus.FAILED.value
        assert "unplugged" in after["last_error"]
        assert after["enabled"] is True and after["next_run_at"], (
            "one bad night must not silence the schedule")
        assert after["runs_count"] == 1 and len(after["history"]) == 1
        assert after["history"][-1]["status"] == JobRunStatus.FAILED.value


def test_an_unhandled_kind_is_skipped_rather_than_raising(client, project):
    with session_scope() as db:
        pid = db.query(models.ResearchProject).filter(
            models.ResearchProject.code == project).one().id
        row = models.ScheduledJob(project_id=pid, code="JOB-WEIRD", name="Invented kind",
                                  kind="SEND_A_LETTER", schedule_type="interval",
                                  interval_minutes=60, enabled=True, created_by="me")
        db.add(row)
        db.flush()
        job_id = row.id
        record = runner.run_job(db, row)
    assert record["status"] == JobRunStatus.SKIPPED.value
    assert "no handler" in record["detail"]
    assert record["outcome"] is None
    assert record["actor_kind"] == "SCHEDULER"
    after = job_row(job_id)
    assert after["runs_count"] == 1 and after["last_status"] == JobRunStatus.SKIPPED.value
    assert after["enabled"] is True, "an unknown kind is data the operator can fix, not a dead row"


def test_history_is_capped_and_exhaustion_stops_the_job(client, project, monkeypatch):
    job = make_job(client, project, name="Bounded", kind=JobKind.COST_REPORT.value,
                   schedule_type="interval", interval_minutes=60, max_runs=3)
    enable(client, job["id"])

    for _ in range(3):
        make_due(job["id"])
        out = post(client, "/scheduler/run-due", {"actor": "Meera Krishnan"}, headers=HUMAN).json()
        assert out["count"] == 1, out

    after = job_row(job["id"])
    assert (after["runs_count"], after["max_runs"], after["exhausted"]) == (3, 3, True)
    assert after["enabled"] is False, "a job at its run cap stops asking"
    assert len(after["history"]) == 3
    assert post(client, "/scheduler/run-due", {"actor": "Meera Krishnan"},
                headers=HUMAN).json()["count"] == 0

    with session_scope() as db:
        row = db.get(models.ScheduledJob, job["id"])
        row.history = [{"attempted_at": f"2026-01-{d:02d}T00:00:00", "status": "COMPLETED",
                        "detail": "handler returned"} for d in range(1, 81)]
    assert len(job_row(job["id"])["history"]) == 10, "the row shows the recent tail, not a wall of text"

    monkeypatch.setattr(runner, "HISTORY_LIMIT", 5)
    with session_scope() as db:
        runner.run_job(db, db.get(models.ScheduledJob, job["id"]))
    assert len(job_row(job["id"])["history"]) == 5


def test_deleting_a_job_needs_the_code_and_keeps_the_runs(client, project):
    job = make_job(client, project, name="Doomed", kind=JobKind.COST_REPORT.value,
                   schedule_type="once", run_at=(utc_now() - timedelta(minutes=2)).isoformat())
    enable(client, job["id"])
    post(client, "/scheduler/run-due", {"actor": "Meera Krishnan"}, headers=HUMAN)

    wrong = delete_job(client, job["id"], confirm_code="something-else", actor="Meera Krishnan")
    assert wrong.status_code == 409, wrong.text
    assert err_code(wrong) == "confirm_code_mismatch"

    machine = delete_job(client, job["id"], headers=MACHINE,
                         confirm_code=job["code"], actor="agent-7")
    assert machine.status_code == 403, machine.text
    assert job_row(job["id"])["id"] == job["id"], "a refused delete must not remove the row"

    gone = delete_job(client, job["id"], confirm_code=job["code"], actor="Meera Krishnan")
    assert gone.status_code == 200, gone.text
    assert gone.json()["job"]["code"] == job["code"]
    assert "workflow_runs" in gone.json()["note"]
    assert client.get(f"{API_PREFIX}/jobs/{job['id']}").status_code == 404
    assert client.get(f"{API_PREFIX}/projects/{project}/jobs").json()["count"] == 0
    assert audit_rows("api.job_deleted")[-1]["kind"] == "USER"


def test_the_job_endpoints_describe_the_contracts_they_enforce(client, project):
    listed = client.get(f"{API_PREFIX}/projects/{project}/jobs").json()
    assert listed["jobs"] == []
    assert set(listed["kinds"]) == {"PIPELINE_RUN", "LIBRARY_REFRESH", "COST_REPORT", "CFP_WATCH"}
    for kind, contract in listed["kinds"].items():
        assert contract["label"] and contract["does"] and contract["never"], kind

    job = make_job(client, project, name="Library", kind=JobKind.LIBRARY_REFRESH.value)
    one = client.get(f"{API_PREFIX}/jobs/{job['id']}").json()
    assert one["contract"] == listed["kinds"][JobKind.LIBRARY_REFRESH.value]
    assert one["job"]["id"] == job["id"]
    assert one["guarantee"] == listed["guarantee"]
    assert client.get(f"{API_PREFIX}/jobs/999999").status_code == 404

    unnamed = client.post(f"{API_PREFIX}/projects/{project}/jobs",
                          json={"schedule_type": "interval", "interval_minutes": 5}, headers=HUMAN)
    assert unnamed.status_code == 422, unnamed.text
    invented = client.post(f"{API_PREFIX}/projects/{project}/jobs",
                           json={"name": "Surprise", "schedule_type": "hourly"}, headers=HUMAN)
    assert invented.status_code == 422, f"schedule_type is a closed vocabulary: {invented.text}"
    assert client.get(f"{API_PREFIX}/projects/NO-SUCH-PROJECT/jobs").status_code == 404
