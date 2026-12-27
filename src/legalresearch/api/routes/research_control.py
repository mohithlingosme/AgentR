"""ARCS: Research Charter versions, iterations, change requests and stale-output marks.

A material charter change needs a named human's approval and never deletes earlier work — it
marks affected outputs stale. Iterations run only against an approved charter.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes._growth import not_found, refusal
from legalresearch.db import models
from legalresearch.research_control import service as control

router = APIRouter(tags=["research-control"])


class CharterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    fields: dict[str, Any]
    reason: str = ""
    affected_outputs: list[dict[str, Any]] | None = None


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    note: str = ""
    affected_outputs: list[dict[str, Any]] | None = None


class IterationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    objective: str = ""
    research_question_ref: str = ""
    methods: list[str] = Field(default_factory=list)


class CompleteIterationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    outcome: str
    outcome_reason: str = ""
    findings: list[Any] = Field(default_factory=list)
    open_issues: list[Any] = Field(default_factory=list)
    evidence_count: int = Field(default=0, ge=0)
    affected_outputs: list[dict[str, Any]] = Field(default_factory=list)


class ChangeRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    description: str = Field(min_length=1)
    change_type: str = "scope_change"
    material: bool = True
    affected_outputs: list[dict[str, Any]] = Field(default_factory=list)
    charter_version_id: int | None = None
    iteration_id: int | None = None


class DecideChangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    decision: str
    note: str = ""
    affected_outputs: list[dict[str, Any]] | None = None
    new_charter_fields: dict[str, Any] | None = None


class ClearStaleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    note: str = ""


@router.get("/research-control/projects/{ident}/overview",
            summary="Charter, iterations, change requests and stale outputs for a project")
def project_overview(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    charters = session.scalars(select(models.ResearchCharterVersion).where(
        models.ResearchCharterVersion.project_id == project.id)
        .order_by(models.ResearchCharterVersion.version.desc())).all()
    iterations = session.scalars(select(models.ResearchIteration).where(
        models.ResearchIteration.project_id == project.id)
        .order_by(models.ResearchIteration.iteration_no.desc())).all()
    changes = session.scalars(select(models.ResearchChangeRequest).where(
        models.ResearchChangeRequest.project_id == project.id)
        .order_by(models.ResearchChangeRequest.id.desc())).all()
    stale = session.scalars(select(models.StaleOutputMark).where(
        models.StaleOutputMark.project_id == project.id)
        .order_by(models.StaleOutputMark.id.desc())).all()
    approved = control.approved_charter(session, project.id)
    return {
        "project": {"id": project.id, "code": project.code, "title": project.title},
        "approved_charter": control.charter_view(approved) if approved else None,
        "charter_versions": [control.charter_view(c) for c in charters],
        "iterations": [control.iteration_view(i) for i in iterations],
        "change_requests": [control.change_request_view(c) for c in changes],
        "stale_outputs": [control.stale_view(s) for s in stale],
        "active_stale_count": sum(1 for s in stale if s.cleared_at is None),
    }


@router.get("/research-control/projects/{ident}/charter",
        summary="Latest Research Charter version for a project")
def latest_charter(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.ResearchCharterVersion).where(
        models.ResearchCharterVersion.project_id == project.id)
        .order_by(models.ResearchCharterVersion.version.desc())).all()
    approved = control.approved_charter(session, project.id)
    return {"project_id": project.id,
            "latest": control.charter_view(rows[0]) if rows else None,
            "approved": control.charter_view(approved) if approved else None,
            "versions": [control.charter_view(c) for c in rows],
            "material_fields": list(control.MATERIAL_FIELDS),
            "available_fields": sorted(control.DEFAULT_CHARTER_FIELDS)}


@router.post("/research-control/projects/{ident}/charter",
             summary="Propose a new charter version (material changes stay pending human approval)")
def propose_charter(
    body: CharterBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        out = control.propose_charter_version(
            session, project.id, body.fields, actor=actor, actor_kind=actor_kind,
            reason=body.reason, affected_outputs=body.affected_outputs)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    out["project_id"] = project.id
    return out


@router.get("/research-control/charter-versions/{version_id}", summary="One charter version")
def get_charter_version(version_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.ResearchCharterVersion, version_id)
    if row is None:
        not_found("charter version", version_id)
    return control.charter_view(row)


@router.post("/research-control/charter-versions/{version_id}/approve",
             summary="Human approval of a charter version (marks affected outputs stale)")
def approve_charter_version(
    version_id: int, body: ApproveBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    row = session.get(models.ResearchCharterVersion, version_id)
    if row is None:
        not_found("charter version", version_id)
    deps.stamp_project(request, row.project_id)
    try:
        return control.approve_charter(
            session, version_id, actor=actor, actor_kind=actor_kind, note=body.note,
            affected_outputs=body.affected_outputs)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)


@router.get("/research-control/projects/{ident}/iterations", summary="Research iterations")
def list_iterations(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.ResearchIteration).where(
        models.ResearchIteration.project_id == project.id)
        .order_by(models.ResearchIteration.iteration_no.desc())).all()
    return {"iterations": [control.iteration_view(i) for i in rows], "count": len(rows)}


@router.post("/research-control/projects/{ident}/iterations",
             summary="Start a research iteration against the approved charter")
def start_iteration(
    body: IterationBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, _ = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        row = control.start_iteration(
            session, project.id, body.model_dump(exclude={"actor"}), actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"iteration": control.iteration_view(row), "outcomes": list(control.ITERATION_OUTCOMES)}


@router.get("/research-control/iterations/{iteration_id}", summary="One research iteration")
def get_iteration(iteration_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.ResearchIteration, iteration_id)
    if row is None:
        not_found("research iteration", iteration_id)
    return control.iteration_view(row)


@router.post("/research-control/iterations/{iteration_id}/complete",
             summary="Complete an iteration with one of the ARCS outcomes")
def complete_iteration(
    iteration_id: int, body: CompleteIterationBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    if session.get(models.ResearchIteration, iteration_id) is None:
        not_found("research iteration", iteration_id)
    actor, _ = deps.actor_identity(body.actor, request)
    try:
        out = control.complete_iteration(
            session, iteration_id, body.model_dump(exclude={"actor"}), actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    out["outcomes"] = list(control.ITERATION_OUTCOMES)
    return out


@router.get("/research-control/projects/{ident}/change-requests",
        summary="Change requests for a project")
def list_change_requests(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.ResearchChangeRequest).where(
        models.ResearchChangeRequest.project_id == project.id)
        .order_by(models.ResearchChangeRequest.id.desc())).all()
    return {"change_requests": [control.change_request_view(r) for r in rows],
            "count": len(rows)}


@router.post("/research-control/projects/{ident}/change-requests",
             summary="Create a change request (never deletes prior work)")
def create_change_request(
    body: ChangeRequestBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        out = control.create_change_request(
            session, project.id, body.model_dump(exclude={"actor"}), actor=actor,
            actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"change_request": out}


@router.post("/research-control/change-requests/{request_id}/decide",
             summary="Human decision on a change request; approval marks outputs stale")
def decide_change_request(
    request_id: int, body: DecideChangeBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    row = session.get(models.ResearchChangeRequest, request_id)
    if row is None:
        not_found("change request", request_id)
    try:
        return control.decide_change_request(
            session, request_id, body.model_dump(exclude={"actor"}), actor=actor,
            actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)


@router.get("/research-control/projects/{ident}/stale-outputs",
        summary="Stale output marks for a project")
def list_stale_outputs(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.StaleOutputMark).where(
        models.StaleOutputMark.project_id == project.id)
        .order_by(models.StaleOutputMark.id.desc())).all()
    return {"stale_outputs": [control.stale_view(r) for r in rows],
            "active": [control.stale_view(r) for r in rows if r.cleared_at is None],
            "note": "a stale mark flags an output for review; the output itself is never deleted"}


@router.post("/research-control/stale-outputs/{mark_id}/clear",
             summary="Human clears a stale mark after reviewing the output")
def clear_stale_output(
    mark_id: int, body: ClearStaleBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if session.get(models.StaleOutputMark, mark_id) is None:
        not_found("stale mark", mark_id)
    try:
        return {"stale_output": control.clear_stale(
            session, mark_id, actor=actor, actor_kind=actor_kind, note=body.note)}
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
