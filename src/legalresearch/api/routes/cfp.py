"""Calls for papers: discover, inspect, score and monitor.

Discovery and monitoring are machine-runnable and free. Nothing here approves an opportunity,
contacts an organiser, bypasses a paywall/CAPTCHA or asserts legitimacy. Every extracted field
carries the quoted source line that produced it, and every missing field stays in
``unknown_fields``.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.cfp import service as cfp_service
from legalresearch.config import Settings
from legalresearch.db import models

router = APIRouter(tags=["cfp"])

POLICY = ("discovery is free and read-only. A stored call is never auto-approved, and an open "
          "deadline says nothing about the venue's legitimacy or indexing")


class DiscoverBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    urls: list[str] = Field(default_factory=list, max_length=10,
                            description="official CFP pages or RSS/Atom feeds")
    source_name: str = Field(default="", max_length=128)
    opportunity_type: str = Field(default="", max_length=32)
    actor: str = Field(default="cfp-discovery", max_length=120)


class WatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=8, max_length=2000)
    source_name: str = Field(default="", max_length=128)
    feed_type: str = Field(default="AUTO", max_length=12)
    opportunity_type: str = Field(default="UNKNOWN", max_length=32)
    actor: str = Field(default="", max_length=120)


class ScheduleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interval_minutes: int = Field(default=1440, ge=60, le=43200)
    actor: str = Field(default="", max_length=120)


def _project(session: Session, ident: str) -> models.ResearchProject:
    return deps.project_by_ident(session, ident)


def _watch(session: Session, project_id: int, watch_id: int) -> models.CFPWatch:
    row = session.scalar(select(models.CFPWatch).where(
        models.CFPWatch.id == watch_id, models.CFPWatch.project_id == project_id))
    deps.row_or_404(row, "cfp watch", str(watch_id))
    return row


@router.get("/projects/{ident}/cfp", summary="Stored calls for papers for this project")
def list_cfp(
    ident: str,
    status: str = Query(default="", max_length=16),
    opportunity_type: str = Query(default="", max_length=32),
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(deps.db_session),
) -> dict:
    project = _project(session, ident)
    return {"status": "ok", "project": project.code,
            "opportunities": cfp_service.list_opportunities(
                session, project.id, status=status, opportunity_type=opportunity_type,
                limit=limit),
            "policy": POLICY}


@router.get("/projects/{ident}/cfp/alerts", summary="Deadlines inside the alert window")
def cfp_alerts(ident: str, session: Session = Depends(deps.db_session)) -> dict:
    project = _project(session, ident)
    return {"project": project.code, **cfp_service.alert_report(session, project.id)}


@router.get("/projects/{ident}/cfp/recommendations",
            summary="Deterministic fit ranking of stored calls")
def cfp_recommendations(
    ident: str,
    limit: int = Query(default=5, ge=1, le=20),
    include_closed: bool = False,
    session: Session = Depends(deps.db_session),
) -> dict:
    project = _project(session, ident)
    return cfp_service.recommend(session, project, limit=limit, include_closed=include_closed)


@router.post("/projects/{ident}/cfp/discover",
             summary="Fetch supplied official pages/feeds and extract what they state")
def cfp_discover(
    body: DiscoverBody,
    request: Request,
    ident: str,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    project = _project(session, ident)
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    bad = [url for url in body.urls if not url.strip().startswith(("http://", "https://"))]
    if bad:
        return deps.refuse(400, "invalid_url",
                           f"only http(s) URLs are fetched; rejected {bad[:3]}")
    report = cfp_service.discover(
        session, project, settings, urls=body.urls, source_name=body.source_name,
        opportunity_type=body.opportunity_type, actor=actor or "cfp-discovery",
        actor_kind=actor_kind or "SYSTEM")
    return {"status": "discovered" if report.get("attempted") else "not_attempted",
            "project": project.code, "report": report,
            "actor_kind": actor_kind, "policy": POLICY}


@router.get("/projects/{ident}/cfp/watches", summary="Stored CFP watches")
def list_watches(ident: str, session: Session = Depends(deps.db_session)) -> dict:
    project = _project(session, ident)
    rows = session.scalars(select(models.CFPWatch).where(
        models.CFPWatch.project_id == project.id).order_by(models.CFPWatch.id)).all()
    return {"status": "ok", "project": project.code,
            "watches": [cfp_service.watch_view(row) for row in rows]}


@router.post("/projects/{ident}/cfp/watches", status_code=201,
             summary="Add a feed or official page to check")
def add_watch(
    body: WatchBody,
    request: Request,
    ident: str,
    session: Session = Depends(deps.db_session),
) -> dict:
    project = _project(session, ident)
    deps.stamp_project(request, project.id)
    if not body.url.strip().startswith(("http://", "https://")):
        return deps.refuse(400, "invalid_url", "watch.url must start with http:// or https://")
    actor, actor_kind = deps.actor_identity(body.actor, request)
    watch = cfp_service.add_watch(
        session, project.id, name=body.name, url=body.url.strip(),
        source_name=body.source_name, feed_type=body.feed_type,
        opportunity_type=body.opportunity_type, actor=actor or "")
    return {"status": "stored", "project": project.code,
            "watch": cfp_service.watch_view(watch), "actor_kind": actor_kind,
            "note": "adding a watch does not fetch it; call check, or enable a scheduled job"}


@router.post("/projects/{ident}/cfp/watches/{watch_id}/check",
             summary="Fetch one watch now")
def check_watch_route(
    ident: str,
    watch_id: int,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    project = _project(session, ident)
    deps.stamp_project(request, project.id)
    watch = _watch(session, project.id, watch_id)
    actor, actor_kind = deps.actor_identity(request.headers.get("x-actor"), request)
    report = cfp_service.check_watch(session, watch, settings, actor=actor or "cfp-check",
                                     actor_kind=actor_kind or "SYSTEM")
    return {"status": "checked" if report.get("ok") else "failed", "project": project.code,
            "report": report, "watch": cfp_service.watch_view(watch), "policy": POLICY}


@router.post("/projects/{ident}/cfp/watches/{watch_id}/schedule", status_code=201,
             summary="Create a disabled scheduled check for this watch")
def schedule_watch_route(
    ident: str,
    watch_id: int,
    body: ScheduleBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    project = _project(session, ident)
    deps.stamp_project(request, project.id)
    watch = _watch(session, project.id, watch_id)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    job = cfp_service.schedule_watch(session, watch, interval_minutes=body.interval_minutes,
                                     actor=actor or "")
    return {"status": "scheduled", "project": project.code,
            "job": {"id": job.id, "code": job.code, "kind": str(job.kind),
                    "enabled": bool(job.enabled), "interval_minutes": job.interval_minutes},
            "actor_kind": actor_kind,
            "note": ("the job is created disabled; a named human enables it through the jobs API "
                     "because a timer then runs with nobody watching")}


@router.get("/projects/{ident}/cfp/{code}", summary="One stored call, with its evidence")
def get_cfp(ident: str, code: str, session: Session = Depends(deps.db_session)) -> dict:
    project = _project(session, ident)
    row = cfp_service.get(session, project.id, code)
    deps.row_or_404(row, "cfp opportunity", code)
    return {"status": "ok", "project": project.code,
            "opportunity": cfp_service.row_view(row), "policy": POLICY}


@router.get("/projects/{ident}/cfp/{code}/history",
            summary="The versions of one call that later checks superseded, oldest first")
def cfp_history(ident: str, code: str, session: Session = Depends(deps.db_session)) -> dict:
    project = _project(session, ident)
    row = cfp_service.get(session, project.id, code)
    deps.row_or_404(row, "cfp opportunity", code)
    return {"status": "ok", "project": project.code, "code": code,
            "current": cfp_service.row_view(row),
            "versions": cfp_service.history(session, project.id, code),
            "note": ("each version is a state a later check replaced, with the fit that was scored "
                     "from it; `current` is what the page says now. No archived version is rewritten"),
            "policy": POLICY}


@router.post("/projects/{ident}/cfp/{code}/score",
             summary="Recompute the deterministic fit score for one call")
def score_cfp(ident: str, code: str, session: Session = Depends(deps.db_session)) -> dict:
    project = _project(session, ident)
    row = cfp_service.get(session, project.id, code)
    deps.row_or_404(row, "cfp opportunity", code)
    cfp_service.rescore(session, project, [row])
    return {"status": "scored", "project": project.code,
            "opportunity": cfp_service.row_view(row)}
