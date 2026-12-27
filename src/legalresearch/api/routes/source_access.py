"""SARRE: source access cases, six-dimension rights profiles, waterfall attempts and enforcement.

Rights are per dimension and per version kind; an UNKNOWN dimension blocks the action it governs.
No endpoint here fetches a paywalled or login-protected resource: attempts record what happened
(including policy refusals for forbidden bypass techniques) and rights are recorded, not guessed.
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
from legalresearch.manuscript import rights_refresh
from legalresearch.source_access import sarrie
from legalresearch.source_access import service as access_service

router = APIRouter(tags=["source-access"])


def _refresh_packages(session: Session, project_id: int | None) -> None:
    if project_id is not None:
        rights_refresh.refresh_project_packages(session, project_id)


class CaseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    title: str = Field(min_length=1, max_length=500)
    identifier: str = ""
    importance: str = "CONTEXTUAL"
    needed_for: str = ""
    notes: str = ""
    version_kind: str | None = None
    license_name: str | None = None
    license_url: str | None = None
    terms_url: str | None = None
    rights: dict[str, str] | None = None
    rights_basis: dict[str, str] | None = None
    quotation_policy: dict[str, Any] | None = None
    rights_notes: str = ""


class RightsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    version_kind: str = "VERSION_OF_RECORD"
    rights: dict[str, str] = Field(default_factory=dict)
    rights_basis: dict[str, str] = Field(default_factory=dict)
    quotation_policy: dict[str, Any] = Field(default_factory=dict)
    license_name: str = ""
    license_url: str = ""
    terms_url: str = ""
    notes: str = ""


class AttemptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    step: int | None = Field(default=None, ge=1, le=10)
    method: str = ""
    target_host: str = ""
    outcome: str = "NOT_AVAILABLE"
    http_status: int | None = None
    techniques: list[str] = Field(default_factory=list)
    note: str = ""


class EnforceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    version_kind: str | None = None


@router.get("/source-access/waterfall", summary="The 10-step lawful access waterfall and policy")
def access_waterfall() -> dict:
    return {
        "waterfall": sarrie.WATERFALL,
        "rights_dimensions": list(sarrie.RIGHTS_DIMENSIONS),
        "rights_states": list(sarrie.RIGHTS_STATES),
        "source_statuses": list(sarrie.SOURCE_STATUSES),
        "version_kinds": list(sarrie.SOURCE_VERSION_KINDS),
        "importance_levels": list(sarrie.IMPORTANCE_LEVELS),
        "forbidden_bypass_techniques": sorted(sarrie.FORBIDDEN_BYPASS_TECHNIQUES),
        "enforcement_matrix": sarrie.enforcement_matrix(),
        "policy": ("no paywall, login, CAPTCHA, WAF, robots or rate-limit bypass; an unknown "
                   "right stays UNKNOWN and blocks the action it governs"),
    }


@router.get("/source-access/cases", summary="Source access cases")
def list_cases(
    project: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    session: Session = Depends(deps.db_session),
) -> dict:
    q = select(models.SourceAccessCase).order_by(models.SourceAccessCase.id.desc()).limit(limit)
    if project:
        proj = deps.project_by_ident(session, project)
        q = q.where(models.SourceAccessCase.project_id == proj.id)
    if status:
        q = q.where(models.SourceAccessCase.status == status.upper())
    rows = session.scalars(q).all()
    return {"cases": [access_service.case_view(session, c) for c in rows], "count": len(rows)}


@router.post("/source-access/cases", summary="Open a source access case (rights start UNKNOWN)")
def create_case(
    body: CaseBody, request: Request,
    project: str | None = Query(default=None),
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        pid = deps.project_by_ident(session, project).id if project else None
        payload = body.model_dump(exclude={"actor"}, exclude_none=True)
        case = access_service.create_case(session, payload, project_id=pid, actor=actor,
                                          actor_kind=actor_kind)
        _refresh_packages(session, pid)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return access_service.case_view(session, case)


@router.get("/source-access/cases/{case_id}", summary="One source access case with rights and attempts")
def get_case(case_id: int, session: Session = Depends(deps.db_session)) -> dict:
    case = session.get(models.SourceAccessCase, case_id)
    if case is None:
        not_found("source access case", case_id)
    return access_service.case_view(session, case)


@router.post("/source-access/cases/{case_id}/rights", summary="Record a version-kind rights profile")
def record_rights(
    case_id: int, body: RightsBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if session.get(models.SourceAccessCase, case_id) is None:
        not_found("source access case", case_id)
    try:
        row = access_service.record_rights(
            session, case_id, body.model_dump(exclude={"actor"}),
            actor=actor, actor_kind=actor_kind)
        case = session.get(models.SourceAccessCase, case_id)
        _refresh_packages(session, case.project_id if case else None)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"rights_profile": access_service.rights_view(row),
            "case": access_service.case_view(
                session, session.get(models.SourceAccessCase, case_id))}


@router.post("/source-access/cases/{case_id}/attempts", summary="Record one lawful access waterfall step")
def record_attempt(
    case_id: int, body: AttemptBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, _ = deps.actor_identity(body.actor, request)
    if session.get(models.SourceAccessCase, case_id) is None:
        not_found("source access case", case_id)
    try:
        out = access_service.record_attempt(
            session, case_id, body.model_dump(exclude={"actor"}, exclude_none=True), actor=actor)
        case = session.get(models.SourceAccessCase, case_id)
        _refresh_packages(session, case.project_id if case else None)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return out


@router.post("/source-access/cases/{case_id}/enforce",
             summary="Check whether an action is permitted by the recorded rights")
def enforce_action(
    case_id: int, body: EnforceBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    if session.get(models.SourceAccessCase, case_id) is None:
        not_found("source access case", case_id)
    try:
        out = access_service.enforce_case_action(
            session, case_id, body.action, version_kind=body.version_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"allowed": True, **out}
