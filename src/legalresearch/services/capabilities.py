"""Read-only capability, budget, configuration and backup snapshot.

One GET answers what this workstation can reach and what it may spend, by composing the
existing read-only views rather than contacting anything:

* provider rows come from the provider registry and carry only the same non-secret fields
  ``GET /providers`` exposes (a credential's state is a boolean, never its value);
* budget rows come from the cost ledger's summary for each project, so a zero budget is shown
  as zero rather than hidden behind an optimistic label;
* environment configuration contributes counts, group ids and setting *names* awaiting a
  restart, never values or ``.env`` contents;
* backup status comes from the backup module's listing (counts and health, never file bodies).

Nothing here writes a row, sends a provider request, validates or saves configuration, or
creates/restores a backup. The backup verify and configuration validate endpoints remain the
explicit, separately audited actions.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.config import Settings
from legalresearch.cost.ledger import CostController
from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now
from legalresearch.ops import backup as backup_ops
from legalresearch.providers import registry
from legalresearch.services.environment_config import ConfigError, EnvironmentConfigManager

MAX_PROJECTS = 50
_PROVIDER_KEYS = ("id", "label", "enabled", "cost_class", "capabilities", "requires_key",
                  "key_configured", "note", "homepage", "docs_url", "terms_url",
                  "min_interval_ms", "offline_mode")


def _provider_snapshot(settings: Settings) -> dict[str, Any]:
    rows = []
    for row in registry.provider_status(settings):
        rows.append({key: row.get(key) for key in _PROVIDER_KEYS if key in row})
    return {
        "count": len(rows),
        "enabled": [row.get("id") for row in rows if row.get("enabled")],
        "assertion": "every adapter in this registry is FREE / FREE_KEY_REQUIRED / LOCAL / HUMAN",
        "credential_values_included": False,
        "providers": rows,
    }


def _budget_snapshot(session: Session, settings: Settings) -> dict[str, Any]:
    projects = list(session.scalars(
        select(models.ResearchProject).order_by(models.ResearchProject.id)
    ).all())
    rows = []
    for project in projects[:MAX_PROJECTS]:
        summary = CostController(session, project.id).summary().as_dict()
        summary["code"] = project.code
        summary["title"] = project.title
        summary["zero_budget"] = (
            float(summary.get("budget_max_inr") or 0.0) <= 0.0
            or float(summary.get("paid_api_budget_inr") or 0.0) <= 0.0
        )
        rows.append(summary)
    return {
        "defaults": {
            "project_budget_inr": float(settings.default_project_budget_inr),
            "paid_api_budget_inr": float(settings.default_paid_api_budget_inr),
            "max_single_paid_call_inr": float(settings.max_single_paid_call_inr),
            "spend_warning_threshold": float(settings.spend_warning_threshold),
            "require_approval_for_any_paid_call":
                bool(settings.require_approval_for_any_paid_call),
        },
        "network": {
            "offline_mode": bool(settings.offline_mode),
            "allow_paid_apis": bool(settings.allow_paid_apis),
        },
        "project_count": len(projects),
        "truncated": len(projects) > MAX_PROJECTS,
        "zero_budget_projects": sum(1 for row in rows if row["zero_budget"]),
        "projects": rows,
        "note": ("budgets are shown as recorded; a zero budget is displayed as zero and never "
                 "rounded up or treated as unlimited"),
    }


def _environment_snapshot(settings: Settings,
                          manager: EnvironmentConfigManager) -> dict[str, Any]:
    try:
        schema = manager.schema_metadata()
        restart = manager.restart_status(settings)
    except ConfigError as exc:
        return {
            "status": exc.code,
            "message": exc.message,
            "values_included": False,
            "secrets_exposed": False,
        }
    return {
        "status": "ok",
        "config_file": schema.get("config_file", ".env"),
        "config_exists": bool(schema.get("config_exists")),
        "setting_count": int(schema.get("count") or 0),
        "group_count": len(schema.get("groups") or []),
        "groups": [group.get("id") for group in schema.get("groups") or []],
        "restart_required": bool(restart.get("restart_required")),
        "pending": list(restart.get("pending") or []),
        "invalid": list(restart.get("invalid") or []),
        "message": restart.get("message", ""),
        "values_included": False,
        "secrets_exposed": False,
        "note": ("only setting names and status labels are included; values and .env contents "
                 "are never returned by this snapshot"),
    }


def _backup_snapshot(settings: Settings) -> dict[str, Any]:
    status = backup_ops.backup_status(settings)
    latest = status.get("latest")
    return {
        "count": int(status.get("count") or 0),
        "healthy": bool(status.get("healthy")),
        "age_hours": status.get("age_hours"),
        "retention": status.get("retention"),
        "latest": latest.get("name") if isinstance(latest, dict) else None,
        "how": status.get("how", ""),
        "note": ("listing only; verifying a backup is POST /ops/backups/{name}/verify and "
                 "restoring one needs a named human plus confirm RESTORE"),
    }


def snapshot(session: Session, settings: Settings,
             manager: EnvironmentConfigManager) -> dict[str, Any]:
    return {
        "status": "ok",
        "read_only": True,
        "generated_at": utc_now().isoformat(),
        "network": {
            "offline_mode": bool(settings.offline_mode),
            "allow_paid_apis": bool(settings.allow_paid_apis),
        },
        "providers": _provider_snapshot(settings),
        "budget": _budget_snapshot(session, settings),
        "environment": _environment_snapshot(settings, manager),
        "backups": _backup_snapshot(settings),
        "note": ("read-only snapshot: querying it sends no provider requests, spends nothing, "
                 "writes no configuration or backup, and never returns credential values or "
                 ".env contents"),
    }


__all__ = ["snapshot"]
