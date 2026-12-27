"""Manuscript publication growth endpoints: readiness, venue adaptations, reviewer responses,
OOXML footnote maps and the 16-artifact submission package.

Readiness is computed by deterministic rules; ``HUMAN_APPROVED_FINAL`` is only ever set by the
human approval endpoint, which requires the package code as confirmation. Nothing here submits a
manuscript, emails an editor or pays a fee.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes._growth import not_found, refusal
from legalresearch.db import models
from legalresearch.manuscript import publication as pub

router = APIRouter(tags=["manuscript"])


class ReadinessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_passes: list[dict[str, Any]] = Field(default_factory=list)


class AdaptationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    source_version_id: int | None = None
    journal_id: int | None = None
    venue_name: str = ""
    stage: str = "FINAL_VENUE"
    changes: list[Any] = Field(default_factory=list)
    format_notes: str = ""
    body: str = ""


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    note: str = ""


class ReviewerResponseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    manuscript_version_id: int | None = None
    reviewer_source: str = ""
    reviewer_comment: str = Field(min_length=1)
    response_text: str = ""
    linked_changes: list[Any] = Field(default_factory=list)
    status: str = "DRAFT"


class FootnoteMapBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    manuscript_version_id: int | None = None
    notes: list[dict[str, Any]] = Field(default_factory=list)


class PackageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    package_id: int | None = None
    manuscript_version_id: int | None = None
    journal_id: int | None = None
    contents: dict[str, Any] = Field(default_factory=dict)
    rights_blocked_tokens: list[str] = Field(default_factory=list)
    review_passes: list[dict[str, Any]] = Field(default_factory=list)
    readiness_state: str | None = None


class PackageApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="", max_length=120)
    confirm_code: str
    note: str = ""


@router.get("/publication/spec", summary="Review passes, readiness rules and the 16-artifact manifest")
def publication_spec() -> dict:
    return {
        "review_passes": [{"key": k, "label": label} for k, label in pub.REVIEW_PASSES],
        "pass_severities": list(pub.PASS_SEVERITIES),
        "readiness_states": list(pub.READINESS_STATES),
        "manuscript_stages": list(pub.MANUSCRIPT_STAGES),
        "artifact_count": len(pub.ARTIFACT_MANIFEST),
        "artifacts": pub.ARTIFACT_MANIFEST,
        "note": ("package approval records a human decision only; the platform never submits, "
                 "emails or pays. Restricted text is excluded and listed as REFUSED_RIGHTS."),
    }


@router.post("/manuscript/readiness", summary="Compute readiness from the 10 review passes")
def readiness(body: ReadinessBody, request: Request):
    try:
        return pub.compute_readiness(body.review_passes)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, None)


@router.get("/manuscript/projects/{ident}/adaptations", summary="Venue adaptations for a project")
def list_adaptations(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.ManuscriptAdaptation).where(
        models.ManuscriptAdaptation.project_id == project.id)
        .order_by(models.ManuscriptAdaptation.id.desc())).all()
    return {"adaptations": [pub.adaptation_view(r) for r in rows], "count": len(rows)}


@router.post("/manuscript/projects/{ident}/adaptations",
             summary="Create a venue adaptation (derivative of the neutral master)")
def create_adaptation(
    body: AdaptationBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, _ = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        row = pub.create_adaptation(session, project.id, body.model_dump(exclude={"actor"}),
                                    actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"adaptation": pub.adaptation_view(row)}


@router.get("/manuscript/adaptations/{adaptation_id}", summary="One venue adaptation")
def get_adaptation(adaptation_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.ManuscriptAdaptation, adaptation_id)
    if row is None:
        not_found("manuscript adaptation", adaptation_id)
    return pub.adaptation_view(row)


@router.post("/manuscript/adaptations/{adaptation_id}/approve",
             summary="Human approval of a venue adaptation")
def approve_adaptation(
    adaptation_id: int, body: ApproveBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if session.get(models.ManuscriptAdaptation, adaptation_id) is None:
        not_found("manuscript adaptation", adaptation_id)
    try:
        row = pub.approve_adaptation(session, adaptation_id, actor=actor, actor_kind=actor_kind)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"adaptation": pub.adaptation_view(row)}


@router.get("/manuscript/projects/{ident}/reviewer-responses",
        summary="Reviewer responses for a project")
def list_reviewer_responses(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.ReviewerResponse).where(
        models.ReviewerResponse.project_id == project.id)
        .order_by(models.ReviewerResponse.id.desc())).all()
    return {"reviewer_responses": [pub.reviewer_response_view(r) for r in rows],
            "count": len(rows)}


@router.post("/manuscript/projects/{ident}/reviewer-responses",
             summary="Record a reviewer response")
def create_reviewer_response(
    body: ReviewerResponseBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, _ = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        row = pub.create_reviewer_response(
            session, project.id, body.model_dump(exclude={"actor"}), actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"reviewer_response": pub.reviewer_response_view(row)}


@router.get("/manuscript/projects/{ident}/footnote-maps",
        summary="Footnote maps for a project")
def list_footnote_maps(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.FootnoteMap).where(
        models.FootnoteMap.project_id == project.id)
        .order_by(models.FootnoteMap.id.desc())).all()
    return {"footnote_maps": [pub.footnote_view(r) for r in rows], "count": len(rows)}


@router.post("/manuscript/projects/{ident}/footnote-maps",
             summary="Build and store an OOXML footnote map")
def create_footnote_map(
    body: FootnoteMapBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, _ = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        row = pub.build_footnote_map(
            session, project.id, body.notes, actor=actor,
            manuscript_version_id=body.manuscript_version_id)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    out = pub.footnote_view(row)
    out["footnotes_xml"] = pub.footnotes_xml(row.notes)
    return {"footnote_map": out}


@router.get("/manuscript/footnote-maps/{map_id}/footnotes.xml",
            summary="The word/footnotes.xml part for a stored footnote map")
def footnote_xml(map_id: int, session: Session = Depends(deps.db_session)):
    row = session.get(models.FootnoteMap, map_id)
    if row is None:
        not_found("footnote map", map_id)
    return Response(content=pub.footnotes_xml(row.notes),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml")


@router.get("/manuscript/projects/{ident}/packages", summary="Submission packages for a project")
def list_packages(
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    rows = session.scalars(select(models.SubmissionPackage).where(
        models.SubmissionPackage.project_id == project.id)
        .order_by(models.SubmissionPackage.id.desc())).all()
    return {"packages": [pub.package_view(r) for r in rows], "count": len(rows)}


@router.post("/manuscript/projects/{ident}/packages",
             summary="Assemble or refresh a submission package with its versioned manifest")
def assemble_package(
    body: PackageBody, request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
):
    actor, _ = deps.actor_identity(body.actor, request)
    deps.stamp_project(request, project.id)
    try:
        row = pub.assemble_package(session, project.id, body.model_dump(exclude={"actor"}),
                                   actor=actor)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"package": pub.package_view(row)}


@router.get("/manuscript/packages/{package_id}", summary="One submission package")
def get_package(package_id: int, session: Session = Depends(deps.db_session)) -> dict:
    row = session.get(models.SubmissionPackage, package_id)
    if row is None:
        not_found("submission package", package_id)
    return pub.package_view(row)


@router.post("/manuscript/packages/{package_id}/approve",
             summary="Human final approval of a complete submission package")
def approve_package(
    package_id: int, body: PackageApproveBody, request: Request,
    session: Session = Depends(deps.db_session),
):
    actor, actor_kind = deps.actor_identity(body.actor, request)
    if session.get(models.SubmissionPackage, package_id) is None:
        not_found("submission package", package_id)
    try:
        row = pub.approve_package(
            session, package_id, actor=actor, actor_kind=actor_kind,
            confirm_code=body.confirm_code, note=body.note)
    except Exception as exc:  # noqa: BLE001
        return refusal(exc, request, session)
    return {"package": pub.package_view(row)}
