"""Operations endpoints: backups, diagnostics, storage, recovery and project portability.

Everything here is local. Restores, reconciliation, cleanup and import are the four actions that
change something important; each needs a named human and a literal confirmation string. Backup,
diagnostic export, verification and integrity checks are safe to repeat and are recorded in the
audit trail with whoever asked for them.

The response bodies deliberately carry paths and counts, not file contents: a backup verifier
reports the table counts of the copy, never the rows.
"""
from __future__ import annotations

import shutil
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch import __version__
from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.db import migrations as mig
from legalresearch.domain.enums import JobKind
from legalresearch.domain.timeutils import utc_now
from legalresearch.ops import backup as backup_ops
from legalresearch.ops import diagnostics as diag_ops
from legalresearch.ops import export_project as bundle_ops
from legalresearch.ops import logsetup
from legalresearch.ops import recovery as recovery_ops
from legalresearch.ops import storage as storage_ops
from legalresearch.scheduler import runner
from legalresearch.services import projects as project_service
from legalresearch.source_access.sarrie import RightsRefused

router = APIRouter(tags=["operations"])

MAINTENANCE_KINDS = {JobKind.BACKUP.value, JobKind.CACHE_CLEANUP.value,
                     JobKind.DB_INTEGRITY.value, JobKind.LOG_ROTATION.value}


class BackupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(default="manual", max_length=40)
    include_uploads: bool | None = None
    actor: str = Field(default="", max_length=120)


class RestoreBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=160)
    actor: str = Field(min_length=1, max_length=120)
    confirm: str = Field(default="", max_length=32)
    restore_uploads: bool = False


class CleanupBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = True
    confirm: str = Field(default="", max_length=32)
    actor: str = Field(default="", max_length=120)
    older_than_days: int | None = Field(default=None, ge=0, le=3650)
    max_mb: int | None = Field(default=None, ge=0, le=1_048_576)


class ReconcileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = True
    confirm: str = Field(default="", max_length=32)
    actor: str = Field(default="", max_length=120)
    stale_minutes: int = Field(default=30, ge=1, le=60 * 24 * 30)


class ImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=200)
    actor: str = Field(min_length=1, max_length=120)
    confirm: str = Field(default="", max_length=32)


class PlatformJobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=160)
    kind: str = Field(description="|".join(sorted(MAINTENANCE_KINDS)))
    schedule_type: str = Field(default="cron", pattern="^(interval|cron|once)$")
    interval_minutes: int = Field(default=0, ge=0, le=60 * 24 * 365)
    cron: str = Field(default="", max_length=64)
    run_at: str = Field(default="", max_length=40)
    max_runs: int | None = Field(default=None, ge=1, le=10000)
    payload: dict[str, Any] = Field(default_factory=dict)
    actor: str = Field(default="", max_length=120)


def _guard(fn, request: Request, **kwargs) -> Any:
    try:
        return fn(**kwargs)
    except RightsRefused as exc:
        return deps.refuse(403, "rights_refused", str(exc), action=exc.action,
                           dimension=exc.dimension, state=exc.state, request=request)
    except PermissionError as exc:
        return deps.refuse(403, "confirmation_required", str(exc), request=request)
    except (backup_ops.BackupError, bundle_ops.ImportError_,
            storage_ops.StorageError) as exc:
        return deps.refuse(409, "ops_refused", str(exc), request=request)
    except OSError as exc:
        return deps.refuse(500, "ops_io_error", f"{type(exc).__name__}: {exc}", request=request)


@router.get("/ops/diagnostics", summary="One read-only picture of the whole workstation")
def diagnostics(
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    return diag_ops.collect(session, settings, request)


@router.get("/ops/diagnostics/preview",
            summary="Preview the diagnostic report without writing any file")
def diagnostics_preview(
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    return diag_ops.preview_report(session, settings, request)


@router.post("/ops/diagnostics/export",
             summary="Write a secret-free diagnostic report after an explicit preview")
def diagnostics_export(
    request: Request,
    body: dict | None = None,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> Any:
    payload = body or {}
    actor, actor_kind = deps.actor_identity(payload.get("actor"), request)
    token = str(payload.get("preview_sha256") or "").strip()
    expected = diag_ops.preview_fingerprint()
    if not token:
        return deps.refuse(400, "preview_required",
                           "preview the diagnostic report first and send its preview_sha256",
                           request=request, preview_sha256=expected)
    if token != expected:
        return deps.refuse(400, "preview_mismatch",
                           "preview_sha256 does not match this diagnostic build; preview again",
                           request=request, preview_sha256=expected)
    try:
        result = diag_ops.export_report(session, settings, request, preview_sha256=token,
                                        require_preview=True)
    except ValueError as exc:
        return deps.refuse(400, "preview_mismatch", str(exc), request=request,
                           preview_sha256=expected)
    project_service.audit(session, None, "ops.diagnostic_exported", "diagnostic",
                          str(result.get("path")),
                          after={"sha256": result.get("sha256"),
                                 "preview_sha256": token},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "written", **result}


@router.get("/ops/logs", summary="The redacted tail of the rotating application log")
def logs(settings=Depends(deps.settings_dep), lines: int = Query(default=200, ge=1, le=2000)) -> dict:
    tail = logsetup.tail(settings, lines=lines)
    return {"status": "ok", **tail, "files": logsetup.log_files(settings),
            "never": "manuscript bodies are not written to the application log"}


@router.get("/ops/storage", summary="Sizes on disk, and what is never deleted automatically")
def storage(settings=Depends(deps.settings_dep)) -> dict:
    return storage_ops.scan(settings)


@router.post("/ops/cache-cleanup", summary="Remove reusable cache files (dry run by default)")
def cache_cleanup(
    body: CleanupBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> Any:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if not body.dry_run:
        actor, actor_kind = deps.human_signature(body.actor, request)
        if actor_kind != "USER":
            return deps.refuse(403, "human_actor_required",
                               "removing files needs a named human, even from the cache",
                               request=request)
    result = _guard(storage_ops.cleanup_caches, request, settings=settings,
                    dry_run=body.dry_run, confirm=body.confirm,
                    older_than_days=body.older_than_days, max_mb=body.max_mb)
    if isinstance(result, JSONResponse):
        return result
    project_service.audit(session, None, "ops.cache_cleanup", "cache",
                          "" if body.dry_run else "applied",
                          after={"dry_run": body.dry_run, "mb": result.get("mb"),
                                 "candidates": result.get("candidates")},
                          actor=actor, actor_kind=actor_kind)
    return {**result, "requested_by": actor}


@router.post("/ops/integrity-check", summary="SQLite integrity and foreign-key checks")
def integrity_check(request: Request,
                    settings=Depends(deps.settings_dep)) -> Any:
    return _guard(storage_ops.integrity_check, request, settings=settings)


@router.get("/ops/backups", summary="Backups on disk, newest first")
def backups(settings=Depends(deps.settings_dep)) -> dict:
    return backup_ops.backup_status(settings)


@router.post("/ops/backups", status_code=201, summary="Create a verified online backup")
def create_backup(
    body: BackupCreate,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> Any:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    result = _guard(backup_ops.create_backup, request, settings=settings, label=body.label,
                    include_uploads=body.include_uploads)
    if isinstance(result, JSONResponse):
        return result
    project_service.audit(session, None, "ops.backup_created", "backup",
                          str(result["backup"].get("name")),
                          after={"bytes": result["backup"]["database"]["bytes"],
                                 "sha256": result["backup"]["database"]["sha256"]},
                          actor=actor or "operator", actor_kind=actor_kind)
    return result


@router.post("/ops/backups/{name}/verify", summary="Verify a backup without changing anything")
def verify_backup(name: str, request: Request,
                  settings=Depends(deps.settings_dep)) -> Any:
    path = _guard(backup_ops.resolve_backup, request, name=name, settings=settings)
    if isinstance(path, JSONResponse):
        return path
    return _guard(backup_ops.verify_backup, request, path_or_name=path, settings=settings)


@router.post("/ops/backups/restore", summary="Restore a verified backup (human, confirm RESTORE)")
def restore_backup(
    body: RestoreBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> Any:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "restoring the database replaces the live corpus; a named human must "
                           "ask for it", request=request)
    if str(body.confirm).strip().upper() != "RESTORE":
        return deps.refuse(409, "confirmation_required",
                           'pass confirm="RESTORE" to replace the live database', request=request)
    result = _guard(backup_ops.restore_backup, request, name=body.name, settings=settings,
                    confirm=body.confirm, restore_uploads=body.restore_uploads)
    if isinstance(result, JSONResponse):
        return result
    project_service.audit(session, None, "ops.backup_restored", "backup", body.name,
                          after={"safety_backup": result.get("safety_backup"),
                                 "restart_required": True},
                          actor=actor, actor_kind="USER")
    return {**result, "requested_by": actor}


@router.get("/ops/recovery", summary="What was interrupted, what is resumable, what to do next")
def recovery(session: Session = Depends(deps.db_session),
             settings=Depends(deps.settings_dep),
             stale_minutes: int = Query(default=30, ge=1, le=60 * 24 * 30)) -> dict:
    return recovery_ops.report(session, settings, stale_minutes=stale_minutes)


@router.post("/ops/recovery/reconcile", summary="Mark possibly interrupted runs FAILED (human)")
def reconcile(
    body: ReconcileBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> Any:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if not body.dry_run and actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "marking a run interrupted is a human judgement", request=request)
    result = _guard(recovery_ops.reconcile_stale_runs, request, session=session,
                    settings=settings, confirm=body.confirm, dry_run=body.dry_run,
                    stale_minutes=body.stale_minutes)
    if isinstance(result, JSONResponse):
        return result
    if not body.dry_run and result.get("count"):
        project_service.audit(session, None, "ops.runs_reconciled", "workflow_run",
                              ",".join(str(r["id"]) for r in result["runs"])[:64],
                              after={"count": result["count"]},
                              actor=actor, actor_kind=actor_kind)
    return {**result, "requested_by": actor or "unnamed"}


@router.get("/ops/projects/{ident}/export", summary="Export one project as a checksummed bundle")
def export_project(
    ident: str,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
    include_uploads: bool = Query(default=False),
    label: str = Query(default="", max_length=24),
    actor: str = Query(default=""),
) -> Any:
    name, kind = deps.actor_identity(actor, request)
    result = _guard(bundle_ops.export_project, request, session=session, project=project,
                    settings=settings, include_uploads=include_uploads, label=label)
    if isinstance(result, JSONResponse):
        return result
    project_service.audit(session, project.id, "ops.project_exported", "research_project",
                          project.code, after={"bundle": result["name"],
                                              "counts": result["counts"]},
                          actor=name or "operator", actor_kind=kind)
    return result


@router.post("/ops/projects/import", status_code=201, summary="Import a verified bundle as a new project")
def import_project(
    body: ImportBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> Any:
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           "importing creates a project; a named human must ask for it",
                           request=request)
    if str(body.confirm).strip().upper() != "IMPORT":
        return deps.refuse(409, "confirmation_required",
                           'pass confirm="IMPORT" to create the imported project', request=request)
    path = _guard(bundle_ops.resolve_bundle, request, name=body.name, settings=settings)
    if isinstance(path, JSONResponse):
        return path
    result = _guard(bundle_ops.import_project, request, session=session, bundle=path,
                    settings=settings, actor=actor, confirm=body.confirm)
    return result


@router.get("/ops/maintenance/jobs", summary="Platform-level maintenance schedules")
def maintenance_jobs(session: Session = Depends(deps.db_session),
                     settings=Depends(deps.settings_dep)) -> dict:
    rows = list(session.scalars(
        select(models.ScheduledJob).where(models.ScheduledJob.project_id.is_(None))
        .order_by(models.ScheduledJob.id)).all())
    return {"status": "ok", "count": len(rows),
            "jobs": [runner.describe(row) for row in rows],
            "kinds": {k: runner.KIND_CONTRACT[k] for k in sorted(MAINTENANCE_KINDS)},
            "scheduler": runner.timer_state(settings),
            "note": ("enabling is POST /jobs/{id}/enable with a named human; creation leaves the "
                     "job disabled")}


@router.post("/ops/maintenance/jobs", status_code=201,
             summary="Define a platform maintenance job (starts disabled)")
def create_maintenance_job(
    body: PlatformJobCreate,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> Any:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    kind = (body.kind or "").strip().upper()
    if kind not in MAINTENANCE_KINDS:
        return deps.refuse(422, "unknown_job_kind",
                           f"maintenance kinds are {sorted(MAINTENANCE_KINDS)}",
                           request=request, got=body.kind)
    if body.schedule_type == "interval" and body.interval_minutes <= 0:
        return deps.refuse(422, "schedule_incomplete",
                           "an interval job needs interval_minutes >= 1", request=request)
    if body.schedule_type == "once" and runner.parse_time(body.run_at) is None:
        return deps.refuse(422, "schedule_unreadable",
                           "a one-shot job needs run_at as an ISO timestamp", request=request)
    if body.schedule_type == "cron":
        try:
            if len((body.cron or "").split()) != 5 or runner.parse_cron(body.cron) is None:
                raise ValueError("five fields required")
            if runner.next_cron_time(body.cron, utc_now()) is None:
                raise ValueError("matches no time in the next 13 months")
        except ValueError as exc:
            return deps.refuse(422, "schedule_unreadable", str(exc), request=request,
                               got=body.cron)
    base = f"platform-{kind.lower().replace('_', '-')}"
    code = base
    suffix = 1
    existing = {r.code for r in session.scalars(select(models.ScheduledJob)
                                                .where(models.ScheduledJob.project_id.is_(None)))}
    while code in existing:
        suffix += 1
        code = f"{base}-{suffix}"[:32]
    row = models.ScheduledJob(
        project_id=None, code=code, name=body.name.strip(), kind=kind,
        schedule_type=body.schedule_type, interval_minutes=int(body.interval_minutes),
        cron=(body.cron or "").strip(), run_at=runner.parse_time(body.run_at),
        payload=dict(body.payload or {}), enabled=False, max_runs=body.max_runs,
        runs_count=0, next_run_at=None, history=[], created_by=actor or "unnamed",
        created_by_kind=actor_kind)
    session.add(row)
    session.flush()
    project_service.audit(session, None, "ops.maintenance_job_created", "scheduled_job", row.code,
                          after={"kind": kind, "schedule": row.schedule_type},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "created", "job": runner.describe(row), "enabled": False,
            "next": f"POST /jobs/{row.id}/enable with a named actor to put it on the timer",
            "guarantee": ("maintenance kinds touch only the database copy, the HTTP cache, the "
                          "integrity check and the log; none approves, verifies or pays")}


@router.get("/ops/version", summary="Application, database and bundle format versions")
def version(settings=Depends(deps.settings_dep)) -> dict:
    plan = mig.plan()
    return {"status": "ok", "app_version": __version__,
            "backup_format": backup_ops.FORMAT,
            "project_format": bundle_ops.FORMAT,
            "schema": {"current": plan["current_version"], "head": plan["head_version"],
                       "pending": len(plan["pending"]), "up_to_date": plan["up_to_date"],
                       "modified_steps": plan["modified_steps"]},
            "data_version_note": ("updating the app never rewrites the database in place; "
                                  "migrations are additive and run from the CLI after a backup"),
            "free_disk_gb": round(shutil.disk_usage(settings.data_dir).free / 1_073_741_824.0, 2)}
