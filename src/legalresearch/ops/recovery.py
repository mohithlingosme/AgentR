"""What happened, what is still safe, and what a person should do next.

This module reads. Its one write, :func:`reconcile_stale_runs`, marks a workflow run that is still
``RUNNING`` long after the process that owned it disappeared as ``FAILED`` with an explanatory
error — it never deletes a checkpoint, a task row, an approval or an evidence record, and it is
refused without an explicit confirmation string. Resume remains a human action:
``legalresearch resume <project>`` (or the workspace button) picks up from the recorded checkpoints.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.config import Settings, get_settings
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalState, JobRunStatus, TaskStatus
from legalresearch.ops import backup as backup_ops
from legalresearch.ops import diagnostics, storage


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(
        timezone.utc)


def report(session: Session, settings: Settings | None = None, *,
           stale_minutes: int = 30) -> dict[str, Any]:
    settings = settings or get_settings()
    now = datetime.now(timezone.utc)
    runs = list(session.scalars(
        select(models.WorkflowRun).order_by(models.WorkflowRun.id.desc()).limit(100)).all())
    project_ids = {run.project_id for run in runs if run.project_id}
    project_codes = dict(session.execute(
        select(models.ResearchProject.id, models.ResearchProject.code)
        .where(models.ResearchProject.id.in_(project_ids))).all()) if project_ids else {}
    stale_after = now - timedelta(minutes=max(1, int(stale_minutes)))
    stale = []
    failed = []
    running = []
    for run in runs:
        started = _aware(run.started_at)
        entry = {"id": run.id, "project_id": run.project_id,
                 "project": project_codes.get(run.project_id, ""),
                 "run": run.name, "status": str(run.status),
                 "current_stage": str(run.current_stage or ""),
                 "started_at": started.isoformat(timespec="seconds") if started else "",
                 "finished_at": str(run.finished_at or ""), "error": (run.error or "")[:300]}
        if str(run.status) == TaskStatus.RUNNING.value:
            running.append(entry)
            if started is None or started < stale_after:
                stale.append(entry)
        elif str(run.status) == TaskStatus.FAILED.value:
            failed.append(entry)

    checkpoints = list(session.scalars(
        select(models.CheckpointRecord)
        .where(models.CheckpointRecord.is_current.is_(True))
        .order_by(models.CheckpointRecord.id.desc()).limit(20)).all())
    pending = list(session.scalars(
        select(models.ApprovalRecord)
        .where(models.ApprovalRecord.state == ApprovalState.PENDING)
        .order_by(models.ApprovalRecord.id).limit(20)).all())
    job_errors = list(session.scalars(
        select(models.ScheduledJob)
        .where(models.ScheduledJob.last_status.in_([JobRunStatus.FAILED.value,
                                                     JobRunStatus.BLOCKED.value]))
        .order_by(models.ScheduledJob.id).limit(20)).all())
    db_check = storage.integrity_check(settings)
    backups = backup_ops.backup_status(settings)
    schema = diagnostics._schema_section()
    model = diagnostics.probe_model(settings)

    actions: list[dict[str, str]] = []
    if stale:
        actions.append({"priority": "high", "action": "reconcile or resume",
                        "detail": ("runs listed as possibly interrupted are still RUNNING; the "
                                   "workspace can resume one from its checkpoints. Only mark them "
                                   "interrupted after confirming no process is still writing.")})
    if failed:
        actions.append({"priority": "high", "action": "inspect failed runs",
                        "detail": "a failed run keeps its completed tasks; resume instead of "
                                  "re-running from the first step"})
    if not backups.get("count"):
        actions.append({"priority": "high", "action": "create a backup",
                        "detail": "no verified backup exists; Operations can create one now"})
    if schema.get("up_to_date") is False:
        actions.append({"priority": "medium", "action": "apply additive migrations",
                        "detail": "run `legalresearch migrate` after a backup; the ledger is "
                                  "additive and never drops or truncates"})
    if model.get("status") in ("unreachable", "model_missing"):
        actions.append({"priority": "medium", "action": "restore local inference",
                        "detail": model.get("pull_command") or model.get("error")
                                  or "start the configured local runtime"})
    if pending:
        actions.append({"priority": "medium", "action": "decide pending gates",
                        "detail": "a machine cannot approve; open the approval centre"})
    if job_errors:
        actions.append({"priority": "low", "action": "read failed scheduled jobs",
                        "detail": "their rows keep the last error; fixing one does not run it"})
    if not db_check.get("ok"):
        actions.append({"priority": "high", "action": "restore a verified backup",
                        "detail": "the live database failed its integrity check; do not keep "
                                  "writing to it"})

    return {
        "status": "needs_attention" if stale or failed or not db_check.get("ok") else "ok",
        "generated_at": now.isoformat(timespec="seconds"),
        "stale_after_minutes": int(stale_minutes),
        "runs": {"scanned": len(runs), "running": running, "possibly_interrupted": stale,
                 "failed": failed[:20]},
        "checkpoints": {"count": len(checkpoints),
                        "rows": [{"id": c.id, "project_id": c.project_id, "scope": c.scope,
                                  "key": c.key, "version": c.version,
                                  "created_at": str(c.created_at or "")} for c in checkpoints]},
        "pending_approvals": {"count": len(pending),
                              "rows": [{"id": a.id, "project_id": a.project_id,
                                        "gate": str(a.gate)} for a in pending]},
        "scheduled_jobs_with_errors": [{"id": j.id, "code": j.code, "kind": str(j.kind),
                                        "status": j.last_status, "error": (j.last_error or "")[:300]}
                                       for j in job_errors],
        "database": db_check,
        "schema": {"up_to_date": schema.get("up_to_date"), "pending": schema.get("pending", []),
                   "drift": schema.get("drift", {})},
        "backup": {"count": backups.get("count"), "latest": backups.get("latest"),
                   "age_hours": backups.get("age_hours")},
        "model": {"status": model.get("status"), "configured_model": model.get("configured_model"),
                  "error": model.get("error"), "pull_command": model.get("pull_command")},
        "actions": actions,
        "recovery_guarantees": [
            "no checkpoint is deleted by this report or by reconciling a stale run",
            "a resume starts from recorded task state; completed tasks are not duplicated",
            "no approval, verification or payment is made during recovery",
            "restoring a backup takes a pre-restore safety backup first"],
        "how_to_resume": "legalresearch resume <project-code>   (or the workspace's Resume button)",
        "how_to_backup": "legalresearch ops backup create --label before-recovery",
        "how_to_restore": ("legalresearch ops backup restore <name> --confirm RESTORE  "
                           "then restart the application"),
    }


def reconcile_stale_runs(session: Session, settings: Settings | None = None, *,
                         confirm: str = "", stale_minutes: int = 30,
                         dry_run: bool = True) -> dict[str, Any]:
    """Mark long-running rows as FAILED so the dashboard stops implying work is in progress.

    The confirmation string prevents an accidental write from a scheduled task. Task rows,
    checkpoints, evidence and approvals are not touched; the run's error field records who did this
    and why.
    """
    if not dry_run and str(confirm).strip().upper() != "RECONCILE":
        raise PermissionError('reconciling runs needs the literal confirmation string "RECONCILE"')
    settings = settings or get_settings()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=max(1, int(stale_minutes)))
    rows = list(session.scalars(
        select(models.WorkflowRun)
        .where(models.WorkflowRun.status == TaskStatus.RUNNING)).all())
    targets = []
    for run in rows:
        started = _aware(run.started_at)
        if started is None or started < cutoff:
            targets.append(run)
    if dry_run:
        return {"status": "would_reconcile", "dry_run": True, "count": len(targets),
                "runs": [{"id": r.id, "project_id": r.project_id, "name": r.name,
                          "started_at": str(r.started_at or "")} for r in targets],
                "note": "nothing was changed; RECONCILE is required to write"}
    for run in targets:
        run.status = TaskStatus.FAILED
        run.finished_at = now
        run.error = (f"marked interrupted at {now.isoformat(timespec='seconds')} by a human "
                     "recovery reconciliation: the process that owned this run did not finish. "
                     "Completed tasks and checkpoints are unchanged; resume to continue.")
    session.flush()
    return {"status": "reconciled" if targets else "nothing_to_do", "dry_run": False,
            "count": len(targets),
            "runs": [{"id": r.id, "project_id": r.project_id} for r in targets],
            "note": ("run rows were corrected; no checkpoint, task, evidence or approval row was "
                     "deleted or re-decided")}
