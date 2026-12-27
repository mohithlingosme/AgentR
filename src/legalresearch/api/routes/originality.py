"""Originality: a bounded overlap assessment, never a certificate.

The engine compares the project's own recorded fields against the records already in the
library and returns a *calibrated finding* plus the limitations of the search it could
actually perform. This module adds nothing to that and subtracts nothing from it:

* ``certificate`` is a fixed statement that no absolute originality certificate is issued.
  There is no endpoint that produces one, because similarity searching cannot prove an
  absence of unpublished prior work, and a corpus of a few dozen free-provider hits is not
  the literature.
* The generated report opens an ``ORIGINALITY_CONCLUSION`` **approval gate in PENDING state**.
  Assessing is not approving; the gate is for a human to disagree with or accept the finding.
* ``search_limitations``, ``method_notes`` and ``model_used`` are returned verbatim so a
  reader can see what was and was not looked at.
* ``novelty_class`` is the charter's outcome word for the *claim* — supported, probable,
  uncertain, pre-empted, no-gap — and ``novelty_basis`` names which of the five things a gap needs
  (answered coverage, closest-work comparison, citation expansion, contrary literature, stated
  limitations) the platform could actually find. It is derived from rows, never from the overlap
  number alone, and even ``SUPPORTED`` is provisional until a person settles the gate.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, NoveltyClass, OriginalityFinding,
)
from legalresearch.originality import engine as originality_engine
from legalresearch.services import projects as project_service

router = APIRouter(tags=["originality"])

#: The permanent answer to "give me a certificate".
CERTIFICATE_STATEMENT = (
    "No originality certificate is issued by this platform. Originality is reported as a "
    "calibrated finding over a stated corpus, with its search limitations attached; an absolute "
    "certificate would claim knowledge of every unpublished work, which no search can support."
)


class AssessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persist: bool = Field(default=True, description="store the finding as a versioned report")
    top_n: int = Field(default=12, ge=1, le=50, description="closest studies to keep")
    model_note: str = Field(default="deterministic", max_length=96,
                           description="how the comparison was produced")
    actor: str = "api-client"


def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def report_row(row: models.OriginalityReport) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "version": int(row.version or 0),
        "finding": str(row.finding or ""),
        "findings_possible": OriginalityFinding.values(),
        "novelty_class": str(row.novelty_class or ""),
        "novelty_classes": NoveltyClass.values(),
        "novelty_basis": deps.redact(dict(row.novelty_basis or {})),
        "dimensions": deps.redact(dict(row.dimensions or {})),
        "existing_landscape": row.existing_landscape,
        "closest_studies": deps.redact(list(row.closest_studies or [])),
        "similar_arguments": deps.redact(list(row.similar_arguments or [])),
        "underexamined_authorities": deps.redact(list(row.underexamined_authorities or [])),
        "disputed_questions": deps.redact(list(row.disputed_questions or [])),
        "potential_contribution": row.potential_contribution,
        "alternative_formulations": deps.redact(list(row.alternative_formulations or [])),
        "search_limitations": list(row.search_limitations or []),
        "method_notes": row.method_notes,
        "disclaimer": row.disclaimer,
        "approval_state": str(row.approval_state or ""),
        "approved_by": row.approved_by,
        "approved_at": _iso(row.approved_at),
        "model_used": row.model_used,
        "is_sample_data": bool(row.is_sample_data),
        "generated_at": _iso(row.generated_at),
        "certificate": CERTIFICATE_STATEMENT,
    }


@router.post("/projects/{ident}/originality/assess", summary="Run the overlap assessment")
def assess(
    body: AssessBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """``originality.engine.assess`` — deterministic comparison of recorded fields only.

    Persisting a report also opens the ``ORIGINALITY_CONCLUSION`` gate as PENDING, which is a
    request for a human verdict, not a verdict.
    """
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        report = originality_engine.assess(session, project.id, persist=body.persist,
                                          top_n=body.top_n, model_note=body.model_note)
    except ValueError as exc:
        return deps.refuse(400, "assessment_impossible", str(exc),
                          note="the engine needs recorded material to compare against")
    if bool(getattr(project, "is_sample_data", False)) or report.get("is_sample_data"):
        report["sample_data_warning"] = "some compared records are sample fixtures, not discovered literature"
    stored = None
    if body.persist:
        stored = session.scalar(
            select(models.OriginalityReport)
            .where(models.OriginalityReport.project_id == project.id)
            .order_by(models.OriginalityReport.version.desc()))
    project_service.audit(session, project.id, "api.originality_assessed", "originality_report",
                         getattr(stored, "id", "") or "", after={
                             "finding": report.get("finding"),
                             "novelty_class": report.get("novelty_class"),
                             "records_compared": report.get("records_compared"),
                             "persisted": bool(body.persist)},
                         actor=actor, actor_kind=actor_kind)
    gate_open = bool(stored is not None and str(stored.approval_state) == ApprovalState.PENDING.value)
    return {
        "status": "ok", "project": project.code, "report": deps.redact(report),
        "stored": None if stored is None else report_row(stored),
        "certificate": CERTIFICATE_STATEMENT,
        "novelty_classes": NoveltyClass.values(),
        "approval_gate": {
            "gate": ApprovalGate.ORIGINALITY_CONCLUSION.value,
            "state": ApprovalState.PENDING.value if gate_open else "",
            "meaning": "the finding awaits a human verdict; the platform will not treat it as settled",
        } if gate_open else None,
        "minimum_records_for_a_finding": originality_engine.MIN_EVIDENCE_RECORDS,
        "minimum_answering_providers_for_a_supported_claim":
            originality_engine.MIN_ANSWERING_PROVIDERS,
    }


@router.get("/projects/{ident}/originality", summary="Stored findings, latest first")
def list_reports(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict:
    rows = list(session.scalars(
        select(models.OriginalityReport)
        .where(models.OriginalityReport.project_id == project.id)
        .order_by(models.OriginalityReport.version.desc()).limit(limit)
    ).all())
    latest = rows[0] if rows else None
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "certificate": CERTIFICATE_STATEMENT,
        "latest": None if latest is None else report_row(latest),
        "reports": [report_row(r) for r in rows],
        "note": "each version keeps its own search_limitations, so a later, wider search is "
                "comparable to the earlier one rather than replacing it",
    }


@router.get("/projects/{ident}/originality/markdown", summary="A report as reviewable markdown")
def report_markdown(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    version: int | None = Query(default=None, ge=1),
) -> dict:
    stmt = (select(models.OriginalityReport)
            .where(models.OriginalityReport.project_id == project.id)
            .order_by(models.OriginalityReport.version.desc()))
    rows = list(session.scalars(stmt).all())
    if not rows:
        return deps.refuse(404, "no_report", "run POST /originality/assess first")
    row = rows[0] if version is None else next((r for r in rows if int(r.version) == version), None)
    if row is None:
        return deps.refuse(404, "no_version", f"no originality report at version {version}")
    return {"status": "ok", "project": project.code, "code": row.code,
            "version": int(row.version or 0),
            "markdown": originality_engine.report_markdown(row),
            "certificate": CERTIFICATE_STATEMENT}


@router.get("/projects/{ident}/originality/overlap", summary="Per-record overlap signal")
def overlap(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=40, ge=1, le=200),
    min_degree: float = Query(default=0.34, ge=0.0, le=1.0),
) -> dict:
    rows = originality_engine.overlap_with_library(session, project.id, limit=limit,
                                                  min_degree=min_degree)
    return {"status": "ok", "project": project.code, "count": len(rows), "overlaps": rows,
            "note": "lexical overlap on the fields this project recorded. It is a reading "
                    "prioritisation signal, not a plagiarism measure"}


@router.post("/projects/{ident}/originality/{report_id}/review",
            summary="Record a human verdict on a finding")
def review_report(
    report_id: int,
    body: dict,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """The report's own ``approval_state`` moves only on a named human signature, and only to
    record *their* verdict — the underlying finding, dimensions and limitations are untouched."""
    row = session.get(models.OriginalityReport, report_id)
    if row is None or row.project_id != project.id:
        raise deps.HTTPException(status_code=404, detail=f"originality report {report_id} not found")
    actor, actor_kind = deps.human_signature(body.get("actor"))
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           f"accepting an originality conclusion needs a named human; got {actor!r}")
    verdict = deps.coerce_or_400(body.get("verdict") or "APPROVED", ApprovalState, "verdict")
    if str(verdict) not in (ApprovalState.APPROVED.value, ApprovalState.REJECTED.value):
        return deps.refuse(400, "bad_verdict", "verdict must be APPROVED or REJECTED")
    note = str(body.get("note") or "").strip()
    if len(note) < 5:
        return deps.refuse(400, "note_required",
                           "a verdict on originality needs a stated reason (it goes in the methods)")
    from legalresearch.domain.timeutils import utc_now

    before = {"approval_state": str(row.approval_state), "approved_by": row.approved_by}
    row.approval_state = verdict
    row.approved_by = actor
    row.approved_at = utc_now()
    session.flush()
    # The matching gate is resolved too, so the pipeline and the report cannot disagree.
    gate = session.scalar(select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == project.id,
        models.ApprovalRecord.gate == ApprovalGate.ORIGINALITY_CONCLUSION,
        models.ApprovalRecord.subject_type == "originality_report",
        models.ApprovalRecord.subject_id == str(row.id),
        models.ApprovalRecord.state == ApprovalState.PENDING))
    if gate is not None:
        project_service.decide_approval(session, gate.id,
                                       approve=str(verdict) == ApprovalState.APPROVED.value,
                                       decided_by=actor, note=note, actor_kind="USER")
    project_service.audit(session, project.id, "api.originality_reviewed", "originality_report",
                         row.id, before=before,
                         after={"approval_state": str(verdict), "note": note[:500]},
                         actor=actor, actor_kind="USER")
    return {"status": "recorded", "report": report_row(row), "gate_resolved": gate is not None,
            "certificate": CERTIFICATE_STATEMENT,
            "note": "a human accepted or rejected the finding; no certificate was created and "
                    "the finding's evidence base is unchanged"}
