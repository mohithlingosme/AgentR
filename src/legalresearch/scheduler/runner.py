"""Timer glue between ``scheduled_jobs`` rows and the pipeline.

Three things this module is, and one it deliberately is not.

*It is* a hydration layer: the durable definition of a job is a row in ``scheduled_jobs``, so a
restart does not lose it and the UI can show a schedule without owning a process. APScheduler, when
it is installed **and** ``LRP_ENABLE_SCHEDULER=true``, only decides when a row is attempted.

*It is* gated: ``start_timer`` refuses to build a scheduler while the setting is off, which is the
default. A job that has never been switched on by a named human cannot fire on a timer, and
``run_due`` with ``respect_switch=True`` (the API's path) obeys the same switch.

*It is* uninteresting to the money and approval layers: every job runs as an automated actor
(``scheduler:<name>``, kind ``SCHEDULER``). That kind fails the human-only checks in
:mod:`legalresearch.evidence.ledger`, so no timed run can verify a claim, approve a gate, contact an
editor, or pay. ``run_due`` says so in its own result rather than leaving it to be inferred.

*It is not* a way to make the platform act unattended on something irreversible. The most a job can
do on its own is what ``legalresearch run --yes`` does with a human holding the keyboard.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.config import get_settings
from legalresearch.db import models
from legalresearch.domain.enums import JobKind, JobRunStatus
from legalresearch.domain.timeutils import parse_iso, utc_now

log = logging.getLogger(__name__)

#: How many outcomes a row keeps. A year of hourly runs is not history, it is noise.
HISTORY_LIMIT = 50
#: A job runs as a machine. The name is what lands in audit rows, so it must read as one.
ACTOR_PREFIX = "scheduler"
#: Steps that re-acquire material. LIBRARY_REFRESH is these and nothing else, so a timed job
#: cannot quietly become "the whole pipeline" because a step was reordered.
LIBRARY_STEP_CODES = ("S07-discovery", "S08-enrich", "S09-screening")

#: What each kind is allowed to touch, stated for the UI and the operator, not for enforcement.
KIND_CONTRACT: dict[str, dict[str, Any]] = {
    JobKind.PIPELINE_RUN.value: {
        "label": "Run the research workflow",
        "does": "executes planned steps, checkpointing each; a gate it reaches stays PENDING",
        "never": "decides a gate, verifies a claim, or spends against a paid provider",
        "payload_keys": {"only": "optional single step code", "max_steps": "cap, default 200",
                         "run_name": "optional"},
    },
    JobKind.LIBRARY_REFRESH.value: {
        "label": "Re-run the acquisition steps",
        "does": f"runs {' then '.join(LIBRARY_STEP_CODES)} for this project",
        "never": "screening re-decisions, deletion, or any paid provider call the budget blocks",
        "payload_keys": {"max_steps": "cap, default 200"},
    },
    JobKind.COST_REPORT.value: {
        "label": "Write the spend report",
        "does": "dumps cost.ledger.CostController.summary() as JSON in the export directory",
        "never": "records an expense — writing a cost entry needs a named human",
        "payload_keys": {},
    },
    JobKind.CFP_WATCH.value: {
        "label": "Re-check a call-for-papers watch",
        "does": ("fetches one stored watch through the polite HTTP gateway, extracts what the "
                 "official page states, and records new calls, deadline changes and closures"),
        "never": ("approves an opportunity, contacts an organiser, ignores robots.txt, or infers "
                  "legitimacy from a deadline"),
        "payload_keys": {"watch_id": "the stored cfp_watches row to check"},
    },
    JobKind.BACKUP.value: {
        "label": "Back up the database",
        "does": ("writes a verified SQLite online backup with a manifest, table counts and a "
                 "redacted configuration snapshot; applies the configured retention"),
        "never": "overwrites an existing backup, deletes research rows, or copies .env/credentials",
        "payload_keys": {"label": "optional label, default scheduled",
                         "include_uploads": "optional boolean; defaults to LRP_BACKUP_INCLUDE_UPLOADS"},
    },
    JobKind.CACHE_CLEANUP.value: {
        "label": "Clean the HTTP cache",
        "does": ("removes reusable cache files older than LRP_CACHE_CLEANUP_DAYS, then trims to "
                 "LRP_HTTP_CACHE_MAX_MB"),
        "never": "touches uploads, outputs, exports, backups, logs, the database or evidence rows",
        "payload_keys": {},
    },
    JobKind.DB_INTEGRITY.value: {
        "label": "Check database integrity",
        "does": "runs SQLite quick_check, integrity_check and foreign_key_check read-only",
        "never": "repairs, rewrites or deletes anything; a failure is recorded as a failed job",
        "payload_keys": {},
    },
    JobKind.LOG_ROTATION.value: {
        "label": "Roll the application log",
        "does": "rolls logs/lexresearch.log now, keeping the configured number of older files",
        "never": "deletes a log by hand or writes manuscript text into one",
        "payload_keys": {},
    },
}


def _when(value: Any) -> str:
    """ISO-seconds without the offset noise SQLite hands back and re-reads differently."""
    return "" if value is None else value.replace(tzinfo=None).isoformat(timespec="seconds")


# --------------------------------------------------------------------- scheduling maths


def parse_time(value: Any) -> datetime | None:
    """A datetime the way the scheduler compares them: UTC-aware, or None.

    SQLite hands back naive values and the payload may hold a string, so every time this module
    reads is normalised here. A naive row compared against ``utc_now()`` raises TypeError, which
    would stop the timer mid-schedule.
    """
    if isinstance(value, datetime):
        return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None
                else value.astimezone(timezone.utc))
    if not value:
        return None
    try:
        return parse_iso(str(value))
    except Exception:  # pragma: no cover - a malformed payload must not kill the timer
        return None


def next_run_at(job: models.ScheduledJob, *, now: datetime | None = None) -> datetime | None:
    """When this row would next fire, or None when it never will. Switch-state is not consulted.

    ``enabled`` is deliberately ignored: the UI shows the planned time beside a toggle that is
    still off, and :func:`due` filters on ``enabled`` itself. A one-shot job that already ran has
    no next time, and must not silently become a repeating one.
    """
    now = now or utc_now()
    schedule = (job.schedule_type or "interval").lower()
    if schedule == "once":
        planned = parse_time(job.run_at)
        last = parse_time(job.last_run_at)
        return None if (planned is None or (last is not None and last >= planned)) else planned
    if schedule == "cron":
        return next_cron_time(job.cron, now)
    minutes = int(job.interval_minutes or 0)
    if minutes <= 0:
        return None
    base = parse_time(job.last_run_at) or parse_time(job.created_at) or now
    candidate = base + timedelta(minutes=minutes)
    return candidate if candidate > now else now


#: Field bounds in crontab order, with the weekday field widened to accept the ``7`` that many
#: crontabs allow as a second spelling of Sunday.
CRON_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def parse_cron(expr: str) -> tuple[set[int], ...] | None:
    """The five value-sets a cron expression names, or ``None`` when it is not five fields.

    Raises ``ValueError`` for a field that cannot be read. :func:`next_cron_time` swallows both so a
    typo in one row can never stop the timer, and the API calls this directly to tell the two apart:
    an unreadable expression and an unreadable-but-well-formed expression that matches no time are
    different things to say back to the person who typed it.
    """
    fields = (expr or "").split()
    if len(fields) != 5:
        return None
    return tuple(_field_spec(f, lo, hi) for f, (lo, hi) in zip(fields, CRON_BOUNDS))


def next_cron_time(expr: str, now: datetime) -> datetime | None:
    """Next fire time for a 5-field cron expression. APScheduler-free, so the plan is readable
    even on a machine that has not installed the timer library."""
    try:
        specs = parse_cron(expr)
    except ValueError:
        return None
    if specs is None:
        return None
    # Crontab numbers weekdays from Sunday (0, and 7 for the same day); ``datetime.weekday()`` counts
    # from Monday. Without this translation "0 6 * * 1" means Tuesday on one side of the call and
    # Monday on the other — and the in-house calendar would disagree with APScheduler's own trigger.
    minutes, hours, days, months, weekdays = specs
    weekday_of_python = {(v - 1) % 7 for v in weekdays}
    ordered_hours, ordered_minutes = sorted(hours), sorted(minutes)
    start = now.replace(second=0, microsecond=0)
    # Whole days first, then the hours and minutes of a day that qualifies. Stepping minute by minute
    # through thirteen months costs half a million iterations for the one expression that needs them:
    # "0 0 29 2 *" asked on 1 March 2027.
    for offset in range(400):
        day = start + timedelta(days=offset)
        if not (day.day in days and day.month in months and day.weekday() in weekday_of_python):
            continue
        for hour in ordered_hours:
            for minute in ordered_minutes:
                candidate = day.replace(hour=hour, minute=minute)
                if candidate > start:
                    return candidate
    return None  # pragma: no cover - only an impossible expression reaches here


def _field_spec(token: str, low: int, high: int) -> set[int]:
    """One cron field: ``*``, ``5``, ``1-4``, ``*/15``, ``0-30/5`` and comma-separated mixtures."""
    out: set[int] = set()
    for raw in str(token).split(","):
        part = raw.strip()
        if not part:
            raise ValueError(f"empty cron field in: {token}")
        step = 1
        if "/" in part:
            part, _, raw_step = part.partition("/")
            part = part.strip()
            try:
                step = int(raw_step)
            except ValueError:
                raise ValueError(f"unreadable cron step: {token}") from None
            if step < 1:
                raise ValueError(f"a cron step has to be at least 1: {token}")
        if part in ("*", ""):
            values = range(low, high + 1)
        elif "-" in part:
            a, _, b = part.partition("-")
            try:
                first, last = int(a), int(b)
            except ValueError:
                raise ValueError(f"unreadable cron range: {token}") from None
            if last < first:
                raise ValueError(f"cron range counts backwards: {token}")
            values = range(first, last + 1)
        else:
            try:
                single = int(part)
            except ValueError:
                raise ValueError(f"unreadable cron field: {token}") from None
            values = range(single, single + 1)
        kept = {v for v in values if low <= v <= high and (v - low) % step == 0}
        if not kept:
            raise ValueError(f"cron field matches nothing between {low} and {high}: {token}")
        out.update(kept)
    return out


def describe(job: models.ScheduledJob) -> dict:
    """The UI's row for a job: what it is, when it next runs, what happened last time."""
    contract = KIND_CONTRACT.get(str(job.kind), {})
    history = list(job.history or [])[-10:]
    return {
        "id": job.id,
        "code": job.code,
        "name": job.name,
        "kind": str(job.kind),
        "label": contract.get("label", str(job.kind)),
        "project_id": job.project_id,
        "project": job.project.code if job.project_id and job.project else None,
        "enabled": bool(job.enabled),
        "schedule_type": job.schedule_type,
        "interval_minutes": job.interval_minutes,
        "cron": job.cron,
        "run_at": _when(job.run_at),
        # The planned time is shown while a job is disabled too: "when would this run if I switch
        # it on" is the question the toggle is asking, and next_run_at(job) answers it.
        "next_run_at": _when(job.next_run_at or next_run_at(job)),
        "runs_count": int(job.runs_count or 0),
        "max_runs": job.max_runs,
        "exhausted": bool(job.max_runs and int(job.runs_count or 0) >= int(job.max_runs)),
        "last_run_at": _when(job.last_run_at),
        "last_status": job.last_status,
        "last_error": job.last_error,
        "last_run_id": job.last_run_id,
        "payload": dict(job.payload or {}),
        "created_by": job.created_by,
        "created_by_kind": job.created_by_kind,
        "history": history,
        "does": contract.get("does", ""),
        "never": contract.get("never", ""),
        "payload_keys": contract.get("payload_keys", {}),
    }


# --------------------------------------------------------------------- the registry of handlers


def _project_required(job: models.ScheduledJob) -> int:
    if job.project_id is None:
        raise ValueError(f"{job.kind} needs a project; this job row has none")
    return int(job.project_id)


def _run_pipeline_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.orchestration.workflow import run_pipeline

    payload = dict(job.payload or {})
    summary = run_pipeline(
        session, _project_required(job), run_name=str(payload.get("run_name") or job.code)[:120],
        max_steps=int(payload.get("max_steps") or 200), only=str(payload.get("only") or ""),
        settings=settings, actor=f"{ACTOR_PREFIX}:{job.name}"[:120])
    rows = [r for r in (summary.get("steps") or []) if isinstance(r, dict)]
    return {"run_id": summary.get("run_id"), "run": summary.get("run"),
            "run_status": summary.get("run_status"),
            "steps_total": summary.get("steps_total"), "steps_done": summary.get("steps_done"),
            "stop_reason": summary.get("stop_reason"),
            "failed": [r.get("code") for r in rows if r.get("status") == "FAILED"][:20],
            "waiting_on_a_human": [r.get("code") for r in rows
                                   if r.get("status") == "WAITING_APPROVAL"][:20],
            "blocked": summary.get("blocked")}


def _run_library_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.orchestration.workflow import build_workflow, run_pipeline

    wanted = set(LIBRARY_STEP_CODES)
    steps = [s for s in build_workflow() if s.code in wanted]
    if not steps:  # pragma: no cover - the workflow changed its codes
        raise ValueError("the acquisition steps are no longer in the workflow; edit this job")
    summary = run_pipeline(session, _project_required(job), steps=steps,
                           run_name=str(job.code) + "-refresh",
                           max_steps=int(dict(job.payload or {}).get("max_steps") or 200),
                           settings=settings, actor=f"{ACTOR_PREFIX}:{job.name}"[:120])
    rows = [r for r in (summary.get("steps") or []) if isinstance(r, dict)]
    return {"run_id": summary.get("run_id"), "steps": [x.code for x in steps],
            "steps_total": summary.get("steps_total"), "steps_done": summary.get("steps_done"),
            "waiting_on_a_human": [r.get("code") for r in rows
                                   if r.get("status") == "WAITING_APPROVAL"][:20]}


def _run_cost_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.cost.ledger import CostController

    summary = CostController(session, _project_required(job)).summary().as_dict()
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    path = settings.export_dir / f"cost-report-{stamp}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Labelled before the write, so the file a researcher keeps says what it is even after this
    # process is gone: a spend report with no provenance reads like a statement about the money.
    summary["written_to"] = str(path)
    summary["note"] = "a report of recorded spend; it does not create or change any cost entry"
    summary["generated_by"] = f"{ACTOR_PREFIX}:{job.name}"
    path.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


def _run_backup_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.ops import backup

    payload = dict(job.payload or {})
    outcome = backup.create_backup(
        settings, label=str(payload.get("label") or job.code or "scheduled"),
        include_uploads=payload.get("include_uploads")
        if "include_uploads" in payload else None)
    return {"backup": outcome["backup"]["name"], "pruned": outcome.get("pruned", []),
            "bytes": outcome["backup"]["database"]["bytes"],
            "tables": len(outcome["backup"].get("tables") or {})}


def _run_cache_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.ops import storage

    return storage.cleanup_caches(settings, dry_run=False, confirm="CLEAN CACHE")


def _run_integrity_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.ops import storage

    result = storage.integrity_check(settings)
    if not result.get("ok"):
        raise RuntimeError(f"database integrity check failed: {result}")
    return result


def _run_log_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.ops import logsetup

    logsetup.configure_logging(settings)
    return logsetup.rotate_now()


def _run_cfp_job(session: Session, job: models.ScheduledJob, settings) -> dict:
    from legalresearch.cfp import service as cfp_service

    return cfp_service.run_watch_job(session, job, settings)


HANDLERS: dict[str, Callable[[Session, models.ScheduledJob, Any], dict]] = {
    JobKind.PIPELINE_RUN.value: _run_pipeline_job,
    JobKind.LIBRARY_REFRESH.value: _run_library_job,
    JobKind.COST_REPORT.value: _run_cost_job,
    JobKind.BACKUP.value: _run_backup_job,
    JobKind.CACHE_CLEANUP.value: _run_cache_job,
    JobKind.DB_INTEGRITY.value: _run_integrity_job,
    JobKind.LOG_ROTATION.value: _run_log_job,
    JobKind.CFP_WATCH.value: _run_cfp_job,
}


# --------------------------------------------------------------------- running what is due


def due(session: Session, *, now: datetime | None = None,
        project_id: int | None = None) -> list[models.ScheduledJob]:
    """Enabled rows whose ``next_run_at`` has arrived. No side effects."""
    now = now or utc_now()
    stmt = select(models.ScheduledJob).where(models.ScheduledJob.enabled.is_(True))
    if project_id:
        stmt = stmt.where(models.ScheduledJob.project_id == project_id)
    rows = list(session.scalars(stmt.order_by(models.ScheduledJob.id)).all())
    out = []
    for job in rows:
        if job.max_runs and int(job.runs_count or 0) >= int(job.max_runs):
            continue
        when = parse_time(job.next_run_at) or next_run_at(job, now=now)
        if when is None or when <= now:
            out.append(job)
    return out


def run_job(session: Session, job: models.ScheduledJob, *, settings=None,
            now: datetime | None = None) -> dict:
    """Attempt one job, record the outcome, and reschedule it. Returns a description, never raises.

    A handler that explodes is data: the row keeps ``last_status=FAILED`` and the message, and the
    schedule continues. That is the difference between a timer and a fragile process.
    """
    settings = settings or get_settings()
    now = now or utc_now()
    handler = HANDLERS.get(str(job.kind))
    record: dict[str, Any] = {"job": job.code, "name": job.name, "kind": str(job.kind),
                              "attempted_at": now.isoformat(),
                              "actor": f"{ACTOR_PREFIX}:{job.name}", "actor_kind": "SCHEDULER"}
    if handler is None:
        # Nothing knows how to run this kind. The attempt is still recorded: a row that fires on a
        # timer, does nothing, and leaves no trace turns one bad word into a week of mystery.
        record.update(status=JobRunStatus.SKIPPED.value,
                      detail=f"no handler for kind {job.kind}", outcome=None)
    else:
        try:
            outcome = handler(session, job, settings)
            session.flush()
            record.update(status=JobRunStatus.COMPLETED.value, detail="handler returned",
                          outcome=_jsonable(outcome))
        except PermissionError as exc:
            session.rollback()
            record.update(status=JobRunStatus.BLOCKED.value,
                          detail=f"refused by a gate: {str(exc)[:400]}", outcome=None)
        except Exception as exc:  # a bad night must not silence the schedule
            session.rollback()
            log.exception("scheduled job %s failed", job.code)
            record.update(status=JobRunStatus.FAILED.value,
                          detail=f"{type(exc).__name__}: {str(exc)[:400]}", outcome=None)
    job.runs_count = int(job.runs_count or 0) + 1
    job.last_run_at = now
    job.last_status = record["status"]
    job.last_error = "" if record["status"] == JobRunStatus.COMPLETED.value else record["detail"]
    if isinstance(record.get("outcome"), dict) and record["outcome"].get("run_id"):
        job.last_run_id = record["outcome"]["run_id"]
    history = list(job.history or [])
    history.append({k: record[k] for k in ("attempted_at", "status", "detail")})
    job.history = history[-HISTORY_LIMIT:]
    job.next_run_at = next_run_at(job, now=now)
    if (job.max_runs and job.runs_count >= job.max_runs) or job.next_run_at is None:
        # A row that reads ON but has no computable next time is a lie in the dashboard, and a
        # one-shot job is finished the moment it runs. Both end up disabled.
        job.enabled = False
    from legalresearch.services import projects as project_service

    project_service.audit(session, job.project_id, "scheduler.job_ran", "scheduled_job", job.code,
                          after={"status": record["status"], "detail": record["detail"][:400]},
                          actor=record["actor"], actor_kind="SCHEDULER")
    session.flush()
    return record


def run_due(session: Session, *, project_id: int | None = None, respect_switch: bool = True,
            settings=None, limit: int = 10) -> dict:
    """Run everything that is due, once. This is what the timer calls — and what a Windows
    scheduled task can call instead when ``LRP_ENABLE_SCHEDULER`` stays off.

    Each attempt is committed before the next one starts. A handler that fails rolls the session
    back to undo its half-written work, and in a batch that rollback would otherwise also erase the
    outcome the previous job had just recorded: the dashboard would show a schedule that never ran
    and never failed, which is the one state a timer must not be in.
    """
    settings = settings or get_settings()
    if respect_switch and not getattr(settings, "enable_scheduler", False):
        return {"status": "refused", "ran": [], "count": 0,
                "reason": ("LRP_ENABLE_SCHEDULER is off, which is the default. Set it true, or run "
                           "`legalresearch jobs run-due --allow` from a Windows scheduled task "
                           "you created yourself"),
                "guarantee": "no timed run can approve a gate, verify a claim, contact anyone or pay"}
    results = []
    for job in due(session, project_id=project_id, now=utc_now())[:max(1, min(limit, 50))]:
        results.append(run_job(session, job, settings=settings))
        session.commit()
    return {"status": "ok", "count": len(results), "ran": results,
            "still_due": len(due(session, project_id=project_id)),
            "actor_kind": "SCHEDULER",
            "guarantee": "approvals, verification, editor contact and payment are outside a job's reach"}


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str)) if isinstance(value, dict) else value


# --------------------------------------------------------------------- the optional timer


def timer_state(settings=None) -> dict:
    """Whether a timer can exist on this machine, and what stops it. Honest, never optimistic."""
    settings = settings or get_settings()
    try:
        import apscheduler  # noqa: F401
        available, version = True, getattr(apscheduler, "__version__", "unknown")
    except Exception as exc:
        available, version = False, f"{type(exc).__name__}: {exc}"
    return {
        "library_installed": available,
        "library_version": version,
        "switch": "LRP_ENABLE_SCHEDULER",
        "switch_value": bool(getattr(settings, "enable_scheduler", False)),
        "running": bool(_ACTIVE_SCHEDULERS),
        "enabled_jobs": None,
        "fallback": ("a Windows scheduled task running `legalresearch jobs run-due --allow`, or the "
                     "dashboard's Run-now button" if not available or not getattr(
                         settings, "enable_scheduler", False) else "not needed"),
        "note": ("the schedule lives in the database, not in this process; a restart does not lose "
                 "it and killing the app cancels no obligation"),
    }


#: Processes this module started, so a second ``start_timer`` in the same process does not double
#: up. Values are ``(BackgroundScheduler, job_codes)``.
_ACTIVE_SCHEDULERS: dict[str, Any] = {}


def start_timer(session: Session, *, settings=None, tick_minutes: int = 1) -> dict:
    """Hand every enabled job to an APScheduler background scheduler.

    Off unless ``LRP_ENABLE_SCHEDULER=true``. If the library is missing the schedule stays exactly
    as valid — the rows are the source of truth — and the caller is told which command to put in a
    Windows scheduled task instead.
    """
    settings = settings or get_settings()
    state = timer_state(settings)
    if not state["library_installed"]:
        return {"status": "unavailable", **state,
                "detail": "APScheduler is not installed; nothing was started"}
    if not state["switch_value"]:
        return {"status": "disabled", **state,
                "detail": "LRP_ENABLE_SCHEDULER is false; start_timer refuses to build a scheduler"}
    from apscheduler.schedulers.background import BackgroundScheduler

    key = "default"
    existing = _ACTIVE_SCHEDULERS.get(key)
    scheduler = existing[0] if existing else BackgroundScheduler(timezone="UTC")
    if not scheduler.running:
        scheduler.start()
    registered: list[str] = []
    for job in list(session.scalars(
            select(models.ScheduledJob).where(models.ScheduledJob.enabled.is_(True))
            .order_by(models.ScheduledJob.id)).all()):
        trigger = _trigger_for(job)
        if trigger is None:
            continue
        scheduler.add_job(_tick, trigger=trigger, id=f"lrp-{job.code}",
                          kwargs={"job_id": job.id}, replace_existing=True,
                          max_instances=1, coalesce=True,
                          misfire_grace_time=6 * 3600)
        registered.append(job.code)
    _ACTIVE_SCHEDULERS[key] = (scheduler, registered)
    # State is read after registration: ``state`` was taken before anything existed, so returning it
    # would tell the researcher the timer is not running in the same breath as saying it started.
    return {"status": "running", **timer_state(settings), "registered": registered,
            "detail": f"{len(registered)} job(s) on the timer; each tick opens its own session",
            "stop": "legalresearch jobs stop-timer, or just close the app"}


def _trigger_for(job: models.ScheduledJob):
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger

    schedule = (job.schedule_type or "interval").lower()
    if schedule == "once":
        run_at = parse_time(job.run_at)
        from apscheduler.triggers.date import DateTrigger

        return DateTrigger(run_date=run_at) if run_at else None
    if schedule == "cron" and (job.cron or "").strip():
        try:
            return CronTrigger.from_crontab(str(job.cron).strip(), timezone="UTC")
        except Exception:  # pragma: no cover - a typo in one row must not stop the timer
            return None
    minutes = int(job.interval_minutes or 0)
    return IntervalTrigger(minutes=minutes) if minutes > 0 else None


def _tick(job_id: int) -> None:
    """One APScheduler call. Its own session, because the timer thread outlives any request."""
    from legalresearch.db.base import get_session_factory

    session = get_session_factory()()
    try:
        job = session.get(models.ScheduledJob, int(job_id))
        if job is None or not job.enabled:
            return
        run_job(session, job)
        session.commit()
    except Exception:  # pragma: no cover - the timer thread must survive anything
        session.rollback()
        log.exception("scheduled job %s could not run", job_id)
    finally:
        session.close()


def stop_timer() -> dict:
    entry = _ACTIVE_SCHEDULERS.pop("default", None)
    if not entry:
        return {"status": "not_running", "detail": "this process never started a timer"}
    scheduler, codes = entry
    try:
        scheduler.shutdown(wait=False)
    except Exception as exc:  # pragma: no cover - already stopped
        return {"status": "stopping", "detail": f"{type(exc).__name__}: {exc}", "jobs": codes}
    return {"status": "stopped", "jobs": codes,
            "detail": "the rows remain; nothing was deleted and no job was unscheduled in the database"}
