"""One central, read-only picture of the machine the app is running on.

``collect`` assembles what the workbench needs in a single round trip: database state, schema
ledger, the local model the runtime actually holds, provider switches, scheduler rows, runs that are
active or failed, gates waiting on a person, spend, storage, backups, and the redacted log tail.
Each section is gathered defensively: a broken model probe becomes ``unreachable`` in that section,
not a 500 for the whole page.

``export_report`` writes the same picture as a JSON file with credentials masked and manuscript
bodies omitted, so it can be attached to a bug report without leaking either.
"""
from __future__ import annotations

import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from legalresearch import __version__
from legalresearch.config import Settings, get_settings
from legalresearch.db import models
from legalresearch.db.base import get_engine
from legalresearch.db.fts import has_fts
from legalresearch.domain.enums import ApprovalState, JobKind
from legalresearch.providers import registry
from legalresearch.scheduler import runner

REPORT_FORMAT = "lexresearch.diagnostic/1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_url(value: str) -> str:
    """A URL without userinfo, so a partially configured endpoint cannot leak a password."""
    try:
        parts = urlsplit(str(value))
        if parts.scheme:
            host = parts.hostname or ""
            port = f":{parts.port}" if parts.port else ""
            return f"{parts.scheme}://{host}{port}{parts.path}"
    except Exception:
        pass
    return str(value or "")


def _db_section(session: Session, settings: Settings) -> dict[str, Any]:
    engine = get_engine()
    out: dict[str, Any] = {"path": str(settings.database_path), "reachable": False,
                           "dialect": getattr(engine.dialect, "name", ""), "error": "", "fts": None,
                           "journal_mode": "", "table_count": 0,
                           "bytes": Path(settings.database_path).stat().st_size
                           if Path(settings.database_path).is_file() else 0}
    try:
        with engine.connect() as conn:
            out["journal_mode"] = str(conn.execute(text("PRAGMA journal_mode")).scalar() or "")
            out["table_count"] = int(conn.execute(text(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'")).scalar() or 0)
            conn.execute(text("SELECT 1"))
        out["reachable"] = True
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:300]
    try:
        out["fts"] = bool(has_fts(engine))
    except Exception as exc:  # pragma: no cover
        out["fts"] = False
        out["error"] = (out["error"] + f" | fts: {exc}")[:500]
    try:
        out["counts"] = {
            "projects": int(session.scalar(select(func.count()).select_from(
                models.ResearchProject)) or 0),
            "sources": int(session.scalar(select(func.count()).select_from(
                models.ResearchSource)) or 0),
            "claims": int(session.scalar(select(func.count()).select_from(
                models.ExtractedClaim)) or 0),
            "approvals_pending": int(session.scalar(
                select(func.count()).select_from(models.ApprovalRecord)
                .where(models.ApprovalRecord.state == ApprovalState.PENDING)) or 0),
            "audit_rows": int(session.scalar(select(func.count()).select_from(
                models.AuditLog)) or 0),
        }
    except Exception as exc:
        out["counts_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return out


def _schema_section() -> dict[str, Any]:
    try:
        from legalresearch.db import migrations as mig
        plan = mig.plan()
        return {"current_version": plan["current_version"],
                "head_version": plan["head_version"],
                "pending": plan["pending"], "up_to_date": plan["up_to_date"],
                "drift": plan["drift"], "modified_steps": plan["modified_steps"]}
    except Exception as exc:  # pragma: no cover
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "up_to_date": None}


def probe_model(settings: Settings, *, timeout: float = 2.5) -> dict[str, Any]:
    """Ask the configured local runtime for the model list, with a short bounded wait.

    This is deliberately not the gateway's own timeout (which is minutes): diagnostics is a page a
    person opens, so an unanswered runtime is reported as unreachable now, not waited on.
    """
    backend = str(settings.llm_backend)
    configured = (settings.ollama_model if backend == "ollama"
                  else settings.openai_compatible_model if backend == "openai_compatible" else "")
    out: dict[str, Any] = {"backend": backend, "configured_model": configured,
                           "base_url": _safe_url(settings.ollama_base_url if backend == "ollama"
                                                 else settings.openai_compatible_base_url),
                           "tested": False, "reachable": False, "configured_present": None,
                           "models": [], "error": "", "inference_possible": False}
    if backend == "none":
        out.update(error="LRP_LLM_BACKEND=none; deterministic steps run, model steps are skipped",
                   status="not_configured")
        return out
    if bool(settings.offline_mode) or backend != "ollama":
        out["status"] = "not_probed"
        out["error"] = ("offline mode is on" if settings.offline_mode
                        else "only a local Ollama runtime is probed from diagnostics")
        return out
    import urllib.error
    import urllib.request

    url = str(settings.ollama_base_url).rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=max(0.5, float(timeout))) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        names = sorted({str(m.get("name") or m.get("model") or "")
                        for m in (payload.get("models") or []) if isinstance(m, dict)})
        out.update(tested=True, reachable=True, models=names,
                   configured_present=(configured in names) if configured else None)
        if out["configured_present"] is False:
            out["status"] = "model_missing"
            out["pull_command"] = f"ollama pull {configured}"
        else:
            out["status"] = "reachable"
        out["inference_possible"] = bool(out["configured_present"] is not False)
    except urllib.error.HTTPError as exc:
        out.update(tested=True, status="unreachable", error=f"HTTP {exc.code} from /api/tags")
    except Exception as exc:
        out.update(tested=True, status="unreachable",
                   error=f"{type(exc).__name__}: {exc}"[:200])
    return out


def _providers_section(settings: Settings) -> dict[str, Any]:
    try:
        rows = registry.provider_status(settings)
        enabled = [str(r.get("id")) for r in rows if r.get("enabled")]
        return {"count": len(rows), "enabled": enabled, "enabled_count": len(enabled),
                "paid_providers_enabled": list(settings.paid_providers_enabled()),
                "assertion": "every adapter is FREE / FREE_KEY_REQUIRED / LOCAL / HUMAN",
                "rows": [{"id": r.get("id"), "enabled": bool(r.get("enabled")),
                          "cost_class": str(r.get("cost_class")),
                          "key_configured": bool(r.get("key_configured"))} for r in rows]}
    except Exception as exc:  # pragma: no cover
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _runs_section(session: Session) -> dict[str, Any]:
    try:
        rows = list(session.scalars(
            select(models.WorkflowRun).order_by(models.WorkflowRun.id.desc()).limit(200)).all())
        counts: dict[str, int] = {}
        for row in rows:
            key = str(row.status)
            counts[key] = counts.get(key, 0) + 1
        recent = []
        for row in rows:
            status = str(row.status)
            if status not in ("RUNNING", "FAILED") and len(recent) >= 10:
                continue
            recent.append({"id": row.id, "project_id": row.project_id,
                           "project": row.project.code if row.project else "",
                           "name": row.name, "status": status,
                           "current_stage": str(row.current_stage or ""),
                           "started_at": str(row.started_at or ""),
                           "finished_at": str(row.finished_at or ""),
                           "error": (row.error or "")[:300]})
            if len(recent) >= 15:
                break
        return {"scanned": len(rows), "by_status": counts, "recent": recent,
                "active": counts.get("RUNNING", 0), "failed": counts.get("FAILED", 0)}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "active": None, "failed": None}


def _approvals_section(session: Session) -> dict[str, Any]:
    try:
        pending = list(session.scalars(
            select(models.ApprovalRecord)
            .where(models.ApprovalRecord.state == ApprovalState.PENDING)
            .order_by(models.ApprovalRecord.id).limit(20)).all())
        return {"pending": len(pending),
                "rows": [{"id": row.id, "project_id": row.project_id,
                          "project": row.project.code if row.project else "",
                          "gate": str(row.gate), "requested_at": str(row.created_at or ""),
                          "task_id": row.task_id} for row in pending]}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "pending": None}


def _spend_section(session: Session) -> dict[str, Any]:
    try:
        spent = float(session.scalar(
            select(func.coalesce(func.sum(models.CostEntry.amount_inr), 0.0))
            .where(models.CostEntry.direction == "SPEND")) or 0.0)
        budget = float(session.scalar(
            select(func.coalesce(func.sum(models.ResearchProject.budget_max_inr), 0.0))) or 0.0)
        paid_budget = float(session.scalar(
            select(func.coalesce(func.sum(models.ResearchProject.paid_api_budget_inr), 0.0))) or 0.0)
        return {"spent_inr": round(spent, 2), "project_budgets_inr": round(budget, 2),
                "paid_api_budgets_inr": round(paid_budget, 2)}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _scheduler_section(session: Session, settings: Settings) -> dict[str, Any]:
    try:
        rows = list(session.scalars(
            select(models.ScheduledJob).order_by(models.ScheduledJob.id)).all())
        return {"timer": runner.timer_state(settings),
                "count": len(rows),
                "enabled": sum(1 for r in rows if r.enabled),
                "jobs": [runner.describe(row) for row in rows[:50]],
                "kinds": {k.value: runner.KIND_CONTRACT.get(k.value, {}) for k in JobKind}}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "jobs": []}


def _storage_section(settings: Settings) -> dict[str, Any]:
    try:
        from legalresearch.ops import storage
        return storage.scan(settings)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _backup_section(settings: Settings) -> dict[str, Any]:
    try:
        from legalresearch.ops import backup
        return backup.backup_status(settings)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _logs_section(settings: Settings) -> dict[str, Any]:
    try:
        from legalresearch.ops import logsetup
        tail = logsetup.tail(settings, lines=120)
        return {"path": tail.get("path"), "files": logsetup.log_files(settings),
                "lines": tail.get("lines", [])}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "lines": []}


def _alerts(diag: dict[str, Any]) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []

    def add(level: str, code: str, message: str, fix: str) -> None:
        alerts.append({"level": level, "code": code, "message": message, "fix": fix})

    db = diag.get("database") or {}
    if not db.get("reachable"):
        add("error", "database_unreachable", f"the database is not answering: {db.get('error')}",
            "check the path and permissions; restore the latest verified backup if the file is gone")
    if db.get("fts") is False:
        add("warning", "fts_unavailable", "SQLite FTS5 is unavailable; search uses LIKE",
            "this is a capability of the SQLite build, not a setting; results are slower and ranked differently")
    model = diag.get("model") or {}
    if model.get("status") == "unreachable":
        add("warning", "model_unreachable",
            f"the configured model runtime is not answering: {model.get('error')}",
            "start Ollama, or set LRP_LLM_BACKEND=none to run deterministic steps only")
    if model.get("status") == "model_missing":
        add("warning", "model_missing",
            f"{model.get('configured_model')} is not installed in the local runtime",
            str(model.get("pull_command") or "pull the configured model; the name is never substituted"))
    schema = diag.get("schema") or {}
    if schema.get("up_to_date") is False:
        add("warning", "schema_pending", "the schema ledger has unapplied or drifted steps",
            "run `legalresearch migrate` after taking a backup; it is additive only")
    runs = diag.get("runs") or {}
    if runs.get("failed"):
        add("warning", "runs_failed", f"{runs.get('failed')} workflow run(s) failed",
            "open the run in the workspace; checkpoints make completed steps resumable")
    if runs.get("active"):
        add("info", "runs_active", f"{runs.get('active')} workflow run(s) still marked RUNNING",
            "if the process was killed, run the recovery report before starting another")
    approvals = diag.get("approvals") or {}
    if approvals.get("pending"):
        add("info", "approvals_pending", f"{approvals.get('pending')} gate(s) wait on a named human",
            "open the approval centre; no job can decide one")
    backups = diag.get("backups") or {}
    if not backups.get("count"):
        add("warning", "no_backup", "no backup exists yet",
            "create one from Operations, or enable a BACKUP maintenance job")
    elif backups.get("age_hours") is not None and backups["age_hours"] > 48:
        add("warning", "backup_stale", f"the newest backup is {backups['age_hours']} hours old",
            "create a backup, or schedule one")
    storage = diag.get("storage") or {}
    free = (storage.get("disk") or {}).get("free_bytes") or 0
    if free and free < 2 * 1024 ** 3:
        add("warning", "disk_low", f"only {round(free / 1024 ** 3, 2)} GB free",
            "clean the HTTP cache and move old exports; research records are never deleted automatically")
    sched = diag.get("scheduler") or {}
    if sched.get("enabled") and not (sched.get("timer") or {}).get("switch_value"):
        add("info", "scheduler_off", "jobs are enabled but the in-process timer switch is off",
            "run `legalresearch jobs run-due --allow` from Task Scheduler, or set LRP_ENABLE_SCHEDULER=true")
    if (diag.get("settings") or {}).get("offline_mode"):
        add("info", "offline_mode", "offline mode is on; no provider request will be made",
            "unset LRP_OFFLINE_MODE when live discovery is intended")
    return alerts


def collect(session: Session, settings: Settings | None = None,
            request: Request | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    diag: dict[str, Any] = {
        "format": REPORT_FORMAT,
        "generated_at": _now(),
        "app": {"name": settings.app_name, "version": __version__,
                "environment": str(settings.environment), "request_id":
                str(getattr(getattr(request, "state", None), "request_id", "") or "")},
        "host": {"platform": platform.platform(), "python": sys.version.split()[0],
                 "machine": platform.machine(), "executable": sys.executable},
        "settings": {"offline_mode": bool(settings.offline_mode),
                     "allow_paid_apis": bool(settings.allow_paid_apis),
                     "api_require_key": bool(settings.api_require_key),
                     "llm_backend": str(settings.llm_backend),
                     "database_path": str(settings.database_path),
                     "web_dir": str(settings.web_dir),
                     "log_dir": str(settings.log_dir),
                     "backup_dir": str(settings.backup_dir)},
        "database": _db_section(session, settings),
        "schema": _schema_section(),
        "model": probe_model(settings),
        "providers": _providers_section(settings),
        "runs": _runs_section(session),
        "approvals": _approvals_section(session),
        "spend": _spend_section(session),
        "scheduler": _scheduler_section(session, settings),
        "storage": _storage_section(settings),
        "backups": _backup_section(settings),
        "logs": _logs_section(settings),
    }
    diag["alerts"] = _alerts(diag)
    return diag


def export_report(session: Session, settings: Settings | None = None,
                  request: Request | None = None) -> dict[str, Any]:
    """Write the diagnostic picture to ``logs/diagnostics`` and return its path plus checksum."""
    from legalresearch.ops.backup import _sha256

    settings = settings or get_settings()
    diag = collect(session, settings, request)
    directory = Path(settings.log_dir) / "diagnostics"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"diagnostic-{stamp}.json"
    suffix = 1
    while path.exists():
        suffix += 1
        path = directory / f"diagnostic-{stamp}-{suffix}.json"
    diag["report"] = {
        "excludes": ["manuscript bodies", "prompt text", "credentials", ".env contents",
                     "raw provider payloads"],
        "redaction": ("credential-shaped keys are masked; the log tail is already redacted by the "
                      "formatter before it is read"),
        "restore_hint": "this file is evidence for support; it cannot restore anything",
    }
    payload = json.dumps(diag, indent=2, default=str)
    path.write_text(payload, encoding="utf-8")
    keep = max(1, int(settings.diagnostics_keep_reports))
    reports = sorted(directory.glob("diagnostic-*.json"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for old in reports[keep:]:
        try:
            old.unlink()
            removed.append(old.name)
        except OSError:
            pass
    return {"status": "written", "path": str(path), "bytes": path.stat().st_size,
            "sha256": _sha256(path), "pruned": removed, "alerts": diag["alerts"]}
