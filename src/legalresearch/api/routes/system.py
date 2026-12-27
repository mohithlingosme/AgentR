"""System-level endpoints: health, redacted settings, provider status, statistics.

Read-only. Nothing here contacts a *provider*, so ``GET /health`` is safe to poll even with
``LRP_OFFLINE_MODE=1``. One route asks a question of the machine instead of the database:
``GET /system/model`` reads ``/api/tags`` from the local runtime named in ``LRP_OLLAMA_BASE_URL``,
which sends no prompt, spends nothing and never carries a credential to a hosted endpoint. A
connection you have not tested is reported as untested, not as working.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from legalresearch import __version__
from legalresearch.api import deps
from legalresearch.api.routes.environment import env_config_path
from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.db.base import db_stats, get_engine
from legalresearch.db.fts import has_fts
from legalresearch.domain.enums import ApprovalState
from legalresearch.providers import registry
from legalresearch.services import capabilities as capability_service
from legalresearch.services import confidentiality as _confidentiality
from legalresearch.services import ingest as ingest_service
from legalresearch.services import projects as project_service
from legalresearch.services.environment_config import EnvironmentConfigManager

router = APIRouter(tags=["system"])


@router.get("/health", summary="What the platform can actually reach right now")
def health(request: Request,
           settings: Settings = Depends(deps.settings_dep),
           session: Session = Depends(deps.db_session)) -> dict:
    """DB reachability, FTS availability, offline mode and whether network is allowed.

    ``fts`` reports the *real* capability: SQLite builds without FTS5 report ``false`` and
    the platform falls back to LIKE search, which is stated rather than hidden.
    """
    engine = get_engine()
    db_state = {"reachable": False, "dialect": getattr(engine.dialect, "name", ""),
                "error": ""}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_state["reachable"] = True
    except Exception as exc:  # pragma: no cover - only on a broken database
        db_state["error"] = f"{type(exc).__name__}: {exc}"[:300]
    try:
        fts = bool(has_fts(engine))
    except Exception as exc:  # pragma: no cover
        fts = False
        db_state["error"] = (db_state["error"] + f" | fts probe: {exc}")[:600]

    projects = int(session.scalar(select(func.count()).select_from(models.ResearchProject)) or 0)
    pending = int(session.scalar(
        select(func.count()).select_from(models.ApprovalRecord)
        .where(models.ApprovalRecord.state == ApprovalState.PENDING)
    ) or 0)

    return {
        "status": "ok" if db_state["reachable"] else "degraded",
        "service": "LexResearch AI",
        "version": __version__,
        "request_id": getattr(request.state, "request_id", ""),
        "database": db_state,
        "fts": {
            "available": fts,
            "fallback": "LIKE-based search is used when FTS5 is unavailable" if not fts else "",
        },
        "offline_mode": bool(settings.offline_mode),
        "network": {
            "allowed_globally": not bool(settings.offline_mode),
            "allow_paid_apis": bool(settings.allow_paid_apis),
            "reason_when_blocked": ("" if not settings.offline_mode
                                     else "LRP_OFFLINE_MODE is set"),
        },
        "counts": {"projects": int(projects), "pending_approvals": int(pending or 0)},
        "guarantees": deps.product_guarantees(),
    }


@router.get("/settings", summary="Effective settings, redacted")
def read_settings(settings: Settings = Depends(deps.settings_dep)) -> dict:
    """Flags and limits only.

    ``public_dict()`` masks anything named like an api key / token / secret / password, and
    no environment value is ever echoed. Raw ``env`` content is never read here.
    """
    public = dict(settings.public_dict())
    return {
        "status": "ok",
        "redaction": "credential-shaped values are masked as ***configured***; "
                     "the underlying environment is never returned",
        "budget": {
            "default_project_budget_inr": float(settings.default_project_budget_inr),
            "default_paid_api_budget_inr": float(settings.default_paid_api_budget_inr),
            "max_single_paid_call_inr": float(settings.max_single_paid_call_inr),
            "spend_warning_threshold": float(settings.spend_warning_threshold),
            "require_approval_for_any_paid_call":
                bool(settings.require_approval_for_any_paid_call),
        },
        "network": {
            "offline_mode": bool(settings.offline_mode),
            "allow_paid_apis": bool(settings.allow_paid_apis),
            "max_requests_per_run": int(settings.max_requests_per_run),
        },
        "text_to_llm": {
            "backend": str(settings.llm_backend),
            "model": str(settings.ollama_model if settings.llm_backend == "ollama"
                         else settings.openai_compatible_model),
            "base_url": str(settings.ollama_base_url if settings.llm_backend == "ollama"
                            else settings.openai_compatible_base_url),
            "timeout_seconds": int(settings.ollama_timeout_seconds),
            "max_output_tokens": int(settings.llm_max_output_tokens),
            "temperature": float(settings.llm_temperature),
            "auto_run_llm_tasks": bool(settings.auto_run_llm_tasks),
            "allow_manuscript_text_to_external_llm":
                bool(settings.allow_manuscript_text_to_external_llm),
            "allow_confidential_source_to_external_llm":
                bool(settings.allow_confidential_source_to_external_llm),
            "openai_compatible_free_tier": bool(settings.openai_compatible_free_tier),
        },
        "uploads": {
            "upload_max_mb": int(settings.upload_max_mb),
            "allow_upload_extensions": list(settings.allow_upload_extensions),
        },
        "security": {
            "api_require_key": bool(settings.api_require_key),
            "api_access_key": "***configured***" if settings.api_access_key else "",
            "database_path": str(settings.database_path),
            "export_dir": str(settings.export_dir),
        },
        "audit_retention_days": int(settings.audit_log_retention_days),
        "paid_providers_enabled": list(settings.paid_providers_enabled()),
        "flags": public,
    }


def _capability_manager(
    env_path: Path = Depends(env_config_path),
) -> EnvironmentConfigManager:
    return EnvironmentConfigManager(env_path=env_path)


@router.get("/system/data-transfer",
            summary="What an external model transfer would send, where, and under which approval")
def data_transfer(
    project: str = "",
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Disclosure shown before any external transfer (`LRAI-SEC-003`).

    Read-only: names the destination, data categories, purpose, what is known about retention and
    training terms, and the approval record version currently valid for that destination. With
    ``project`` it also reports the project's approval state and restricted document count.
    """
    project_id: int | None = None
    if project.strip():
        project_id = deps.project_by_ident(session, project.strip()).id
    return _confidentiality.disclosure(session, settings, project_id)


@router.get("/system/capabilities",
            summary="Read-only capability, budget, config and backup snapshot")
def capabilities(
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
    manager: EnvironmentConfigManager = Depends(_capability_manager),
) -> dict:
    """Compose existing read-only views; nothing is contacted, written or spent."""
    return capability_service.snapshot(session, settings, manager)


@router.get("/system/model", summary="Ask the local runtime what it can actually run")
def model_status(
    request: Request,
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Configured model vs installed models, from the runtime itself rather than from ``.env``.

    The workbench must not print "local AI ready" because a setting says ``ollama``. This answers
    three separate questions — is the backend configured, is the runtime answering, is *that* model
    installed — and keeps them apart, because they have three different fixes. No prompt is sent
    and no credential is echoed.
    """
    from legalresearch.llm.gateway import LLMGateway

    gateway = LLMGateway(settings=settings)
    described = gateway.describe()
    listing = gateway.installed_models()
    if listing.get("tested"):
        status = ("reachable" if listing.get("reachable") else "unreachable")
        if listing.get("reachable") and listing.get("configured_present") is False:
            status = "model_missing"
    else:
        status = "not_tested"
    # `describe()` answers "would the gateway try" — reachability, budget, switches. A runtime that
    # is up but does not hold the configured name still fails every call with NO_MODEL, so the
    # readiness flag the workbench prints has to subtract that case rather than inherit it.
    inference_possible = bool(described.get("available")) and listing.get("configured_present") is not False
    return {
        "status": status,
        "configured": described,
        "listing": listing,
        "inference_possible": inference_possible,
        "request_tested": bool(listing.get("tested")),
        "fix": "" if status == "reachable" else (
            listing.get("pull_command", "") if status == "model_missing"
            else described.get("how_to_enable", "")),
        "note": ("the model name is never substituted: an uninstalled model is reported as missing "
                 "and the step that needed it is recorded as failed or deterministic"),
        "deeper_check": "python scripts\\check_local_ai.py — runs one inert prompt end to end",
    }


@router.get("/providers", summary="Provider registry — free sources only")
def providers(settings: Settings = Depends(deps.settings_dep)) -> dict:
    """``registry.provider_status``: enabled, cost class, key configured (never the key).

    The registry asserts at import time that no adapter is chargeable; ``cost_class`` is
    shown per provider so a client can see it rather than trust a claim.
    """
    rows = [deps.redact(row) for row in registry.provider_status(settings)]
    return {
        "status": "ok",
        "offline_mode": bool(settings.offline_mode),
        "paid_apis_allowed": bool(settings.allow_paid_apis),
        "assertion": "every adapter in this registry is FREE / FREE_KEY_REQUIRED / LOCAL / HUMAN",
        "providers": rows,
        "enabled": [r.get("id") for r in rows if r.get("enabled")],
    }


@router.get("/stats", summary="Database statistics plus library statistics per project")
def stats(session: Session = Depends(deps.db_session),
          settings: Settings = Depends(deps.settings_dep)) -> dict:
    """Sizes/tables from ``db_stats`` and a per-project library breakdown."""
    db = dict(db_stats())
    tables = [str(t) for t in (db.get("tables") or [])]
    projects = list(session.scalars(
        select(models.ResearchProject).order_by(models.ResearchProject.id)
    ).all())

    per_project: list[dict] = []
    for project in projects[:50]:
        library = ingest_service.library_stats(session, project.id)
        pending = project_service.pending_approvals(session, project.id)
        per_project.append({
            "project_id": project.id,
            "code": project.code,
            "title": project.title,
            "current_stage": str(project.current_stage),
            "thesis_state": str(project.thesis_state),
            "publication_readiness": str(project.publication_readiness),
            "budget": {
                "max_inr": float(project.budget_max_inr or 0),
                "spent_inr": float(project.budget_spent_inr or 0),
                "remaining_inr": float(project.budget_remaining_inr or 0),
                "paid_api_budget_inr": float(project.paid_api_budget_inr or 0),
                "paid_api_approved": bool(project.paid_api_approved),
            },
            "library": library,
            "pending_approvals": len(pending),
        })

    return {
        "status": "ok",
        "database": {"tables": tables, "table_count": len(tables),
                     "size_bytes": int(db.get("size_bytes") or 0),
                     "size_mb": round(int(db.get("size_bytes") or 0) / 1_048_576.0, 3)},
        "offline_mode": bool(settings.offline_mode),
        "project_count": len(projects),
        "projects": per_project,
    }


@router.get("/schema", summary="The migration ledger, plus any schema drift")
def schema_state(session: Session = Depends(deps.db_session)) -> dict:
    """Read-only. Applying steps is ``legalresearch migrate``; startup only repairs additive drift."""
    from legalresearch.db import migrations as mig

    plan = mig.plan()
    tables = sorted(inspect(get_engine()).get_table_names())
    return {"status": "ok", **plan, "table_count": len(tables),
            "tables": tables,
            "how_to_apply": "python -m legalresearch.cli migrate  (add --dry-run to see it first)",
            "startup_behaviour": ("create_app runs init_schema and the additive repair only; the "
                                 "version ledger is written by the CLI, never by a GET"),
            "note": ("a missing column or table is reported here rather than guessed at; nothing "
                     "is dropped, renamed or truncated by any path in this platform")}
