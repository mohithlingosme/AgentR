"""Legal intelligence growth endpoints: statutory as-of snapshots, text versions, contrary authority.

In-force state is derived from commencement, amendment, repeal and savings dates against the as-of
date. Commencement is never inferred from the enactment date; when commencement is unknown the state
stays UNKNOWN and says so.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes._growth import not_found, refusal
from legalresearch.db import models
from legalresearch.legal import asof

router = APIRouter(tags=["legal"])


class SnapshotBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    instrument_title: str = Field(min_length=1, max_length=500)
    provision_ref: str = ""
    jurisdiction: str = "India"
    as_of_date: str
    enactment_date: str | None = None
    commencement_date: str | None = None
    commencement_source: str = ""
    amendments: list[dict[str, Any]] = Field(default_factory=list)
    repeal: dict[str, Any] = Field(default_factory=dict)
    savings: list[dict[str, Any]] = Field(default_factory=list)
    official_source_url: str = ""
    notes: str = ""
    verified_by_human: bool = False


class TextVersionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    provision_ref: str = ""
    version_label: str = ""
    effective_from: str | None = None
    effective_to: str | None = None
    official_source_url: str = ""
    text_hash: str = ""
    capture_status: str = "NOT_CAPTURED"
    note: str = ""


class ContraryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    proposition: str = Field(min_length=1, max_length=2000)
    authorities: list[dict[str, Any]] = Field(default_factory=list)
    search_scope: dict[str, Any] = Field(default_factory=dict)
    limitations: str = ""


@router.get("/legal/as-of/states", summary="In-force states, treatment labels and derivation rules")
def states() -> dict:
    return {
        "in_force_states": list(asof.IN_FORCE_STATES),
        "treatment_labels": list(asof.TREATMENT_LABELS),
        "stance_labels": list(asof.STANCE_LABELS),
        "rules": [
            "the as-of date is required; nothing is derived without it",
            "commencement is never inferred from enactment date",
            "no commencement date on record yields UNKNOWN",
            "a repeal effective on or before the as-of date yields REPEALED with any savings noted",
            "PARTIALLY_IN_FORCE is preserved when declared with commencement evidence",
        ],
    }


@router.get("/legal/as-of/snapshots", summary="Statutory as-of snapshots")
def list_snapshots(
    project: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(deps.db_session),
) -> dict:
    q = select(models.LegalSnapshot).order_by(models.LegalSnapshot.id.desc()).limit(limit)
    if project:
        proj = deps.project_by_ident(session, project)
        q = q.where(models.LegalSnapshot.project_id == proj.id)
    rows = session.scalars(q).all()
    return {"snapshots": [asof.snapshot_view(session, r) for r in rows], "count": len(rows)}


@router.post("/legal/as-of/snapshots", summary="Record a statutory as-of snapshot")
def create_snapshot(
    body: SnapshotBody, request: Request,
    project: str | None = Query(default=None),
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        pid = deps.project_by_ident(session, project).id if project else None
        row = asof.create_snapshot(
            session, body.model_dump(exclude={"actor"}), project_id=pid, actor=actor,
            actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return asof.snapshot_view(session, row)


@router.get("/legal/as-of/snapshots/{snapshot_id}", summary="One statutory as-of snapshot")
def get_snapshot(snapshot_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.LegalSnapshot, snapshot_id)
    if row is None:
        not_found("legal snapshot", snapshot_id)
    return asof.snapshot_view(session, row)


@router.post("/legal/as-of/snapshots/{snapshot_id}/texts",
             summary="Add an authoritative text version reference to a snapshot")
def add_text(snapshot_id: int, body: TextVersionBody, request: Request,
             session: Session = Depends(deps.db_session)):
    actor, _ = deps.actor_identity(body.actor, request)
    if session.get(models.LegalSnapshot, snapshot_id) is None:
        not_found("legal snapshot", snapshot_id)
    try:
        row = asof.add_text_version(
            session, snapshot_id, body.model_dump(exclude={"actor"}), actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"text_version": asof.text_view(row),
            "snapshot": asof.snapshot_view(session, session.get(models.LegalSnapshot, snapshot_id))}


@router.get("/legal/projects/{ident}/contrary-reports",
        summary="Contrary-authority reports for a project")
def list_contrary_reports(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.ContraryAuthorityReport).where(
        models.ContraryAuthorityReport.project_id == project.id)
        .order_by(models.ContraryAuthorityReport.id.desc())).all()
    return {"reports": [asof.contrary_view(r) for r in rows], "count": len(rows)}


@router.post("/legal/projects/{ident}/contrary-reports",
             summary="Record a contrary-authority report for a central proposition")
def create_contrary_report(
    body: ContraryBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, _ = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        out = asof.create_contrary_report(
            session, project.id, body.model_dump(exclude={"actor"}), actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    out["treatments"] = list(asof.TREATMENT_LABELS)
    out["stances"] = list(asof.STANCE_LABELS)
    return out


@router.get("/legal/contrary-reports/{report_id}", summary="One contrary-authority report")
def get_contrary_report(report_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.ContraryAuthorityReport, report_id)
    if row is None:
        not_found("contrary-authority report", report_id)
    return asof.contrary_view(row)
