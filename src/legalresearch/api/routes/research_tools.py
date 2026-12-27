"""External research tool registry: honest connection status, capability snapshots and run logs.

The registry reports what each tool *is* — Sider Scholar has no verified standalone API and cannot
be marked CONNECTED; Consensus/Elicit/Scite need a key or plan the platform does not ship; Zotero's
local API is probed on loopback only and its SQLite file is never touched. Unsupported methods are
refused by name, never simulated.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes._growth import not_found, refusal
from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.research_tools import registry

router = APIRouter(tags=["research-tools"])


class StatusBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    actor: str = Field(default="", max_length=120)
    note: str = ""


class HealthCheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = "http://127.0.0.1:23119"
    timeout: float = Field(default=2.0, ge=0.1, le=10.0)


class MethodCheckBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: str


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    operation: str
    status: str = "RECORDED"
    request_meta: dict[str, Any] = Field(default_factory=dict)
    result_meta: dict[str, Any] = Field(default_factory=dict)
    items_imported: int = Field(default=0, ge=0)
    error: str = ""


@router.get("/research-tools", summary="The external research tool registry with honest statuses")
def list_tools(
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    tools = registry.list_tools(session, settings)
    scholarly = [
        {"tool_id": key, "tool_name": name}
        for key, name in sorted(registry.SCHOLARLY_TOOLS.items())
    ]
    return {
        "tools": tools, "count": len(tools),
        "statuses": list(registry.TOOL_STATUSES),
        "common_methods": list(registry.COMMON_METHODS),
        "scholarly_providers": scholarly,
        "import_formats": list(registry.IMPORT_FORMATS),
        "note": ("statuses describe verified capability, not aspiration. External AI reports are "
                 "advisory only; several tools returning the same paper is provenance, not "
                 "independent corroboration."),
    }


@router.get("/research-tools/runs", summary="Recorded external tool runs (imports/exports)")
def list_runs(
    limit: int = 50,
    session: Session = Depends(deps.db_session),
) -> dict:
    limit = max(1, min(int(limit), 200))
    rows = session.scalars(select(models.ExternalToolRun).order_by(
        models.ExternalToolRun.id.desc()).limit(limit)).all()
    return {"runs": [registry.run_view(r) for r in rows], "count": len(rows)}


@router.get("/research-tools/capability-snapshot", summary="Latest stored provider/tool capability snapshot")
def latest_snapshot(session: Session = Depends(deps.db_session)) -> dict:
    row = session.scalar(select(models.ProviderCapabilitySnapshot).order_by(
        models.ProviderCapabilitySnapshot.id.desc()))
    if row is None:
        return {"snapshot": None, "note": "no capability snapshot has been captured yet"}
    return {"id": row.id, "captured_at": row.created_at,
            "provider_count": row.provider_count, "tool_count": row.tool_count,
            "snapshot": row.snapshot}


@router.post("/research-tools/capability-snapshot",
             summary="Capture and store a snapshot of tools and scholarly providers")
def capture_snapshot(
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
):
    try:
        return registry.capability_snapshot(session, settings)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, None, session)  # type: ignore[arg-type]


@router.post("/research-tools/zotero/health-check",
             summary="Probe the Zotero local API on loopback (read-only) and record the result")
def zotero_health_check(
    body: HealthCheckBody | None = None,
    session: Session = Depends(deps.db_session),
):
    body = body or HealthCheckBody()
    try:
        health = registry.check_zotero_local(body.base_url, timeout=body.timeout)
        record = registry.record_health(session, "zotero", health, ok=bool(health.get("ok")))
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, None, session)  # type: ignore[arg-type]
    return {"health": health, "tool": record}


@router.get("/research-tools/{tool_id}", summary="One research tool and its configured status")
def get_tool(
    tool_id: str,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    view = registry.get_tool(session, tool_id, settings)
    if view is None:
        not_found("research tool", tool_id)
    return view


@router.post("/research-tools/{tool_id}/status", summary="Set a tool's connection status")
def set_tool_status(
    tool_id: str, body: StatusBody, request: Request,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
):
    actor, _ = deps.actor_identity(body.actor, request)
    if registry.SPECS.get(tool_id) is None:
        not_found("research tool", tool_id)
    try:
        registry.set_status(session, tool_id, body.status, actor=actor, note=body.note)
        return registry.get_tool(session, tool_id, settings)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)


@router.post("/research-tools/{tool_id}/health-check",
             summary="Run an implemented health probe (only tools with a real probe respond)")
def health_check(
    tool_id: str, request: Request,
    session: Session = Depends(deps.db_session),
):
    if registry.SPECS.get(tool_id) is None:
        not_found("research tool", tool_id)
    if tool_id != "zotero":
        return deps.refuse(
            409, "probe_not_available",
            f"no health probe is implemented for {tool_id}; reporting fabricated health would "
            "misstate capability. Use a manual status or an import/export fallback.",
            request=request)
    health = registry.check_zotero_local()
    record = registry.record_health(session, "zotero", health, ok=bool(health.get("ok")))
    return {"health": health, "tool": record}


@router.post("/research-tools/{tool_id}/method-check",
             summary="Check whether a tool supports a common adapter method")
def method_check(
    tool_id: str, body: MethodCheckBody, request: Request,
):
    try:
        spec = registry.require_method(tool_id, body.method)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, None)
    return {"tool_id": spec.id, "method": body.method, "supported": True}


@router.post("/research-tools/{tool_id}/runs", summary="Record an external tool run or import/export")
def record_run(
    tool_id: str, body: RunBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if registry.SPECS.get(tool_id) is None:
        not_found("research tool", tool_id)
    if body.operation in registry.COMMON_METHODS:
        try:
            registry.require_method(tool_id, body.operation)
        except Exception as exc:  # noqa: BLE001
            return refusal(exc, request, session)
    row = registry.record_external_run(
        session, tool_id, body.operation, status=body.status,
        request_meta=body.request_meta, result_meta=body.result_meta,
        items_imported=body.items_imported, error=body.error, actor=actor, actor_kind=actor_kind,
    )
    return {"run": row}
