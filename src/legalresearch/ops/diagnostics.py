"""One central, read-only picture of the machine the app is running on.

``collect`` assembles what the workbench needs in a single round trip: database state, schema
ledger, the local model the runtime actually holds, provider switches, queue and workflow state,
redacted exception summaries, gates waiting on a person, spend, storage, backups, and the redacted
log tail. Each section is gathered defensively: a broken model probe becomes ``unreachable`` in
that section, not a 500 for the whole page.

``preview_report`` describes the exact report and its confirmation digest without writing
anything. ``export_report`` writes the same picture as a JSON file with credentials, embedded-URL
secrets, user-profile paths and manuscript/source bodies omitted, so it can be attached to a bug
report without leaking any of them. HTTP and CLI callers must preview first and pass the preview
digest before a file is written.
"""
from __future__ import annotations

import hashlib
import json
import platform
import re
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
from legalresearch.db.models_queue import (
    BUDGET_HALTED,
    CANCELLED,
    CLAIMED,
    DONE,
    FAILED,
    QUEUED,
    RUNNING,
    WAITING_APPROVAL,
)
from legalresearch.domain.enums import ApprovalState, JobKind
from legalresearch.ops import logsetup
from legalresearch.providers import registry
from legalresearch.scheduler import runner

REPORT_FORMAT = "lexresearch.diagnostic/1"
SCHEMA_VERSION = 1
EVIDENCE_TYPES = ("mock", "fixture", "local_model", "real_provider", "human_reviewed")
REPORT_SECTIONS = (
    "format", "generated_at", "app", "host", "settings", "database", "schema", "versions",
    "model", "providers", "queue", "runs", "approvals", "exceptions", "spend", "scheduler",
    "storage", "backups", "logs", "evidence", "alerts", "health",
)
EXCLUDES = [
    "manuscript bodies",
    "prompt text",
    "credentials and secret values",
    ".env contents",
    "raw provider payloads",
    "source document bodies",
    "user-profile paths",
]
REDACTION_STATEMENT = (
    "credential-shaped keys and values, literal configured secrets, embedded-URL credentials, "
    "user-profile paths and email addresses are masked; log lines are redacted by the formatter "
    "before being read; manuscript and source bodies are never selected into the report"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SECRET_KEY_PARTS = (
    "secret", "token", "password", "passwd", "api_key", "apikey", "access_key",
    "private_key", "authorization", "credential", "connection_string",
)
_QUEUE_ACTIVE = (QUEUED, CLAIMED, RUNNING, WAITING_APPROVAL)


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
                           "evidence_type": "local_model",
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
    from legalresearch.providers.http import UnsafeURLError, safe_request

    url = str(settings.ollama_base_url).rstrip("/") + "/api/tags"
    try:
        # Through the shared outbound policy, not a raw `urlopen`: the base URL can arrive from
        # `LRP_OLLAMA_BASE_URL`, which never passes the settings validator, and `urlopen` follows
        # redirects -- one hop from an accepted host is any host.
        response = safe_request("get", url, timeout=max(0.5, float(timeout)),
                                field="the local Ollama runtime")
        if response.status_code >= 400:
            out.update(tested=True, status="unreachable",
                       error=f"HTTP {response.status_code} from /api/tags")
            return out
        payload = json.loads(response.body.decode("utf-8", "replace"))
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
    except UnsafeURLError as exc:
        out.update(tested=False, status="refused",
                   error=f"the configured base URL was refused by the local-service policy: {exc}"[:200])
    except Exception as exc:  # noqa: BLE001 - a diagnostic section must never fail the report
        out.update(tested=True, status="unreachable",
                   error=f"{type(exc).__name__}: {exc}"[:200])
    return out


def _providers_section(settings: Settings) -> dict[str, Any]:
    try:
        rows = registry.provider_status(settings)
        enabled = [str(r.get("id")) for r in rows if r.get("enabled")]
        return {"count": len(rows), "enabled": enabled, "enabled_count": len(enabled),
                "paid_providers_enabled": list(settings.paid_providers_enabled()),
                "evidence_type": "real_provider" if enabled else "fixture",
                "assertion": "every adapter is FREE / FREE_KEY_REQUIRED / LOCAL / HUMAN",
                "rows": [{"id": r.get("id"), "enabled": bool(r.get("enabled")),
                          "cost_class": str(r.get("cost_class")),
                          "key_configured": bool(r.get("key_configured")),
                          "evidence_type": ("real_provider" if r.get("enabled") else "fixture")}
                         for r in rows]}
    except Exception as exc:  # pragma: no cover
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _runs_section(session: Session, settings: Settings | None = None) -> dict[str, Any]:
    try:
        evidence_type = ("fixture" if settings is not None and bool(settings.offline_mode)
                         else "real_provider")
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
                           "error": row.error or "",
                           "evidence_type": evidence_type})
            if len(recent) >= 15:
                break
        return {"scanned": len(rows), "by_status": counts, "recent": recent,
                "active": counts.get("RUNNING", 0), "failed": counts.get("FAILED", 0),
                "evidence_type": evidence_type}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "active": None, "failed": None}


def _queue_section(session: Session) -> dict[str, Any]:
    try:
        rows = list(session.scalars(
            select(models.RunQueue).order_by(models.RunQueue.id.desc()).limit(500)).all())
        counts: dict[str, int] = {
            QUEUED: 0, CLAIMED: 0, RUNNING: 0, WAITING_APPROVAL: 0,
            DONE: 0, FAILED: 0, CANCELLED: 0, BUDGET_HALTED: 0,
        }
        for row in rows:
            key = str(row.state)
            counts[key] = counts.get(key, 0) + 1
        recent = []
        for row in rows:
            if str(row.state) not in _QUEUE_ACTIVE and not str(row.last_error or "").strip():
                continue
            recent.append({
                "id": row.id,
                "project_id": row.project_id,
                "step_code": row.step_code,
                "state": str(row.state),
                "outcome": row.outcome or "",
                "attempt": int(row.attempt or 0),
                "max_attempts": int(row.max_attempts or 0),
                "owner": row.owner or "",
                "idempotency_key": row.idempotency_key or "",
                "updated_at": str(row.updated_at or ""),
                "last_error": row.last_error or "",
            })
            if len(recent) >= 20:
                break
        return {"scanned": len(rows), "by_state": counts,
                "queued": counts.get(QUEUED, 0), "claimed": counts.get(CLAIMED, 0),
                "running": counts.get(RUNNING, 0),
                "waiting_approval": counts.get(WAITING_APPROVAL, 0),
                "failed": counts.get(FAILED, 0), "recent": recent,
                "never_includes": "queue payloads, which may carry research content"}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "by_state": {}}


def _exceptions_section(session: Session) -> dict[str, Any]:
    """Recent failure summaries, deliberately truncated and sanitized before leaving the process."""
    summaries: list[dict[str, Any]] = []
    try:
        runs = list(session.scalars(
            select(models.WorkflowRun)
            .where(models.WorkflowRun.error != "")
            .order_by(models.WorkflowRun.id.desc()).limit(10)).all())
        for row in runs:
            summaries.append({"source": "workflow_run", "id": row.id,
                              "project_id": row.project_id,
                              "status": str(row.status),
                              "summary": row.error or ""})
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "count": None, "summaries": []}
    try:
        queued = list(session.scalars(
            select(models.RunQueue)
            .where(models.RunQueue.last_error != "")
            .order_by(models.RunQueue.id.desc()).limit(10)).all())
        for row in queued:
            summaries.append({"source": "run_queue", "id": row.id,
                              "project_id": row.project_id, "step_code": row.step_code,
                              "state": str(row.state), "summary": row.last_error or ""})
    except Exception:
        pass
    try:
        jobs = list(session.scalars(
            select(models.ScheduledJob)
            .where(models.ScheduledJob.last_error != "")
            .order_by(models.ScheduledJob.id.desc()).limit(10)).all())
        for row in jobs:
            summaries.append({"source": "scheduled_job", "id": row.id,
                              "kind": str(row.kind), "status": str(row.last_status or ""),
                              "summary": row.last_error or ""})
    except Exception:
        pass
    return {"count": len(summaries), "summaries": summaries,
            "redacted": True, "limit": 240,
            "note": "exception summaries are truncated and sanitized; stack traces are not exported"}


def _approvals_section(session: Session) -> dict[str, Any]:
    try:
        pending = list(session.scalars(
            select(models.ApprovalRecord)
            .where(models.ApprovalRecord.state == ApprovalState.PENDING)
            .order_by(models.ApprovalRecord.id).limit(20)).all())
        return {"pending": len(pending),
                "evidence_type": "human_reviewed",
                "rows": [{"id": row.id, "project_id": row.project_id,
                          "project": row.project.code if row.project else "",
                          "gate": str(row.gate), "requested_at": str(row.created_at or ""),
                          "task_id": row.task_id, "evidence_type": "human_reviewed"}
                         for row in pending]}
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
    queue = diag.get("queue") or {}
    if queue.get("failed"):
        add("warning", "queue_failed", f"{queue.get('failed')} queue item(s) are FAILED",
            "open the run or queue item; the last redacted exception summary is in diagnostics")
    return alerts


def _looks_secret_key(name: Any) -> bool:
    token = re.sub(r"[^a-z0-9]", "", str(name or "").lower())
    if not token:
        return False
    if token in {"author", "authority", "authenticity"}:
        return False
    return any(part in token for part in _SECRET_KEY_PARTS)


def _sanitize(value: Any, secrets: tuple[str, ...], homes: tuple[str, ...]) -> Any:
    if isinstance(value, dict):
        return {
            key: ("***redacted***" if _looks_secret_key(key)
                  else _sanitize(item, secrets, homes))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_sanitize(item, secrets, homes) for item in value]
    if isinstance(value, str):
        cleaned = logsetup.redact_text(value, secrets, homes)
        return _EMAIL_RE.sub("***redacted***", cleaned)
    return value


def _digest(value: Any) -> str:
    blob = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _attach_integrity(diag: dict[str, Any]) -> None:
    content = {key: value for key, value in diag.items() if key != "integrity"}
    diag["integrity"] = {
        "algorithm": "sha256",
        "digest_scope": "every report field except integrity",
        "payload_sha256": _digest(content),
        "schema_version": SCHEMA_VERSION,
        "report_format": REPORT_FORMAT,
    }


def preview_fingerprint() -> str:
    """Stable digest of the report contract a human previews before an export is accepted."""
    descriptor = {
        "report_format": REPORT_FORMAT,
        "schema_version": SCHEMA_VERSION,
        "app_version": __version__,
        "sections": list(REPORT_SECTIONS),
        "excludes": list(EXCLUDES),
        "redaction": REDACTION_STATEMENT,
        "evidence_labels": list(EVIDENCE_TYPES),
        "export_requires": "preview_sha256",
    }
    return _digest(descriptor)


def _versions_section(diag: dict[str, Any]) -> dict[str, Any]:
    from legalresearch.ops import backup as backup_ops
    from legalresearch.ops import export_project as bundle_ops
    from legalresearch.services import versions

    schema = diag.get("schema") or {}
    return {
        "app": __version__,
        "report_format": REPORT_FORMAT,
        "report_schema": SCHEMA_VERSION,
        "schema_current": schema.get("current_version"),
        "schema_head": schema.get("head_version"),
        "schema_up_to_date": schema.get("up_to_date"),
        "backup_format": getattr(backup_ops, "FORMAT", ""),
        "project_format": getattr(bundle_ops, "FORMAT", ""),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        # LRAI-PRD-006: the digests of the instructions that produce text and scores. A report can
        # be compared against a run only if both name the same prompt library, rubric and rules.
        "instructions": versions.snapshot(),
    }


def _evidence_section(diag: dict[str, Any], settings: Settings) -> dict[str, Any]:
    model = diag.get("model") or {}
    providers = diag.get("providers") or {}
    runs = diag.get("runs") or {}
    run_label = str(runs.get("evidence_type") or ("fixture" if settings.offline_mode
                                                  else "real_provider"))
    return {
        "labels": list(EVIDENCE_TYPES),
        "applied": {
            "model": str(model.get("evidence_type") or "local_model"),
            "providers": str(providers.get("evidence_type")
                             or ("real_provider" if providers.get("enabled_count") else "fixture")),
            "queue": "fixture" if settings.offline_mode else "real_provider",
            "runs": run_label,
            "approvals": "human_reviewed",
            "exceptions": run_label,
        },
        "statement": (
            "mock = synthetic or test probe; fixture = offline, sample or disabled-provider "
            "metadata; local_model = configured local model backend/probe; real_provider = "
            "enabled provider configuration or non-offline execution evidence; human_reviewed = "
            "gate records owned by a named human"
        ),
    }


def _health(diag: dict[str, Any]) -> dict[str, Any]:
    alerts = diag.get("alerts") or []
    errors = sum(1 for alert in alerts if alert.get("level") == "error")
    warnings = sum(1 for alert in alerts if alert.get("level") == "warning")
    database = diag.get("database") or {}
    schema = diag.get("schema") or {}
    queue = diag.get("queue") or {}
    status = ("error" if errors or not database.get("reachable")
              else "degraded" if warnings else "ok")
    return {
        "status": status,
        "database_reachable": bool(database.get("reachable")),
        "schema_up_to_date": schema.get("up_to_date"),
        "queue_active": sum(int(queue.get(key) or 0) for key in ("queued", "claimed", "running",
                                                                  "waiting_approval")),
        "queue_failed": int(queue.get("failed") or 0),
        "errors": errors,
        "warnings": warnings,
        "alerts": len(alerts),
    }


def _clip_text_fields(value: Any) -> Any:
    """Truncate free-text error fields only after redaction so a cut secret cannot survive."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if isinstance(item, str) and key in {"error", "last_error", "summary"}:
                limit = 240 if key in {"last_error", "summary"} else 300
                out[key] = item[:limit]
            else:
                out[key] = _clip_text_fields(item)
        return out
    if isinstance(value, list):
        return [_clip_text_fields(item) for item in value]
    return value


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
        "queue": _queue_section(session),
        "runs": _runs_section(session, settings),
        "approvals": _approvals_section(session),
        "exceptions": _exceptions_section(session),
        "spend": _spend_section(session),
        "scheduler": _scheduler_section(session, settings),
        "storage": _storage_section(settings),
        "backups": _backup_section(settings),
        "logs": _logs_section(settings),
    }
    diag["versions"] = _versions_section(diag)
    diag["evidence"] = _evidence_section(diag, settings)
    diag["alerts"] = _alerts(diag)
    diag["health"] = _health(diag)
    diag = _sanitize(diag, logsetup.literal_secrets(settings), logsetup.home_directories())
    diag = _clip_text_fields(diag)
    _attach_integrity(diag)
    return diag


def preview_report(session: Session, settings: Settings | None = None,
                   request: Request | None = None) -> dict[str, Any]:
    """Render the export preview without writing any file.

    The preview names the sections, versions, health, evidence labels, exclusions and the
    ``preview_sha256`` token that the HTTP export endpoint and CLI require before writing.
    """
    settings = settings or get_settings()
    diag = collect(session, settings, request)
    payload = json.dumps(diag, indent=2, default=str)
    return {
        "status": "preview",
        "report_format": REPORT_FORMAT,
        "schema_version": SCHEMA_VERSION,
        "app_version": __version__,
        "generated_at": diag["generated_at"],
        "preview_sha256": preview_fingerprint(),
        "payload_sha256": diag["integrity"]["payload_sha256"],
        "bytes": len(payload.encode("utf-8")),
        "sections": [key for key in diag if key != "integrity"],
        "versions": diag["versions"],
        "health": diag["health"],
        "alerts": diag["alerts"],
        "evidence": diag["evidence"],
        "excludes": list(EXCLUDES),
        "redaction": {
            "statement": REDACTION_STATEMENT,
            "secrets_configured": len(logsetup.literal_secrets(settings)),
            "home_paths_masked": True,
        },
        "writes_file": False,
        "confirm_hint": (
            "review this preview, then POST /ops/diagnostics/export with preview_sha256 "
            "(CLI: ops diagnose --export --confirm-sha256 <preview_sha256>)"
        ),
    }


def export_report(session: Session, settings: Settings | None = None,
                  request: Request | None = None, *, preview_sha256: str | None = None,
                  require_preview: bool = False) -> dict[str, Any]:
    """Write the diagnostic picture to ``logs/diagnostics`` and return its path plus checksums.

    HTTP and CLI callers pass ``require_preview=True`` and the ``preview_sha256`` they were shown;
    a missing or mismatched digest is refused before any file is created. Direct service callers
    that pass a digest are also verified against the same contract.
    """
    from legalresearch.ops.backup import _sha256

    settings = settings or get_settings()
    expected_preview = preview_fingerprint()
    if require_preview or preview_sha256 is not None:
        if not preview_sha256:
            raise ValueError("preview required before export: call preview_report and confirm "
                             "its preview_sha256")
        if str(preview_sha256) != expected_preview:
            raise ValueError("preview_sha256 does not match this diagnostic build; preview again")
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
        "schema_version": SCHEMA_VERSION,
        "evidence_types": list(EVIDENCE_TYPES),
        "excludes": list(EXCLUDES),
        "redaction": REDACTION_STATEMENT,
        "preview_sha256": expected_preview,
        "restore_hint": "this file is evidence for support; it cannot restore anything",
    }
    _attach_integrity(diag)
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
            "sha256": _sha256(path), "integrity": diag["integrity"],
            "preview_sha256": expected_preview, "pruned": removed, "alerts": diag["alerts"]}


def verify_report(path: str | Path) -> dict[str, Any]:
    """Recompute the embedded integrity digest and file checksum of an exported report."""
    target = Path(path)
    data = json.loads(target.read_text(encoding="utf-8"))
    integrity = data.get("integrity") or {}
    computed = _digest({key: value for key, value in data.items() if key != "integrity"})
    expected = str(integrity.get("payload_sha256") or "")
    return {
        "ok": bool(integrity.get("algorithm") == "sha256" and expected == computed),
        "path": str(target),
        "expected_sha256": expected,
        "computed_sha256": computed,
        "file_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "schema_version": integrity.get("schema_version"),
    }
