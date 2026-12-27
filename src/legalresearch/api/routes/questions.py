"""Research questions and research gaps.

Questions are the spine of the ledger: a claim records the ``question_code`` it answers and
the ledger export carries it. Gaps are findings produced by the synthesis steps, so they are
listed, annotated, and — through ``competing-work`` — given the closest study the researcher
says survives them. A gap is never invented, closed or re-scored over HTTP; the fields that
decide a gap are human-only (see ``review_gap``).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.domain.enums import StageId
from legalresearch.services import projects as project_service

router = APIRouter(tags=["questions"])

#: ``ResearchQuestion.question_type`` is free text in the model; these are the values the
#: workflow and the synthesis prompts actually understand.
QUESTION_TYPES = ("doctrinal", "comparative", "empirical", "theoretical", "reform", "typology")


class QuestionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=8, max_length=2000)
    question_type: str = "doctrinal"
    rationale: str = ""
    jurisdiction: str = ""
    methodology_hint: str = ""
    priority: int = Field(default=3, ge=1, le=5)
    status: str = "OPEN"
    actor: str = "researcher"


class QuestionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str | None = Field(default=None, min_length=8, max_length=2000)
    question_type: str | None = None
    rationale: str | None = None
    jurisdiction: str | None = None
    methodology_hint: str | None = None
    priority: int | None = Field(default=None, ge=1, le=5)
    status: str | None = None
    answer_summary: str | None = None
    answer_state: str | None = None
    actor: str = "researcher"


class CompetingWorkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    citation: str = Field(min_length=3, max_length=500,
                          description="the study that comes closest to answering this gap")
    relation: str = Field(default="answers-same-question", max_length=48,
                          description="how it comes closest")
    why: str = Field(default="", max_length=1000,
                     description="what it still leaves missing, if anything")
    locator: str = Field(default="", max_length=512, description="section/page you read")
    source_code: str = Field(default="", max_length=32,
                             description="library source code, when it is one of ours")
    actor: str = "researcher"


def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def question_row(row: models.ResearchQuestion) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "question": row.question,
        "question_type": row.question_type,
        "rationale": row.rationale,
        "jurisdiction": row.jurisdiction,
        "methodology_hint": row.methodology_hint,
        "priority": int(row.priority or 0),
        "status": row.status,
        "answer_summary": row.answer_summary,
        "answer_state": str(row.answer_state or ""),
        "linked_authority_ids": list(row.linked_authority_ids or []),
        "linked_claim_ids": list(row.linked_claim_ids or []),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def gap_row(row: models.ResearchGap) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "title": row.title,
        "description": row.description,
        "gap_type": str(row.gap_type or ""),
        "evidence_basis": deps.redact(list(row.evidence_basis or [])),
        "supporting_claim_ids": list(row.supporting_claim_ids or []),
        "competing_work": deps.redact(list(row.competing_work or [])),
        "confidence": float(row.confidence or 0),
        "confidence_rationale": row.confidence_rationale,
        "addressed_by_question": row.addressed_by_question,
        "unresolved": bool(row.unresolved),
        "status": str(row.status or ""),
        "created_by": row.created_by,
        "requires_human_review": bool(row.requires_human_review),
        "notes": row.notes,
        "is_sample_data": bool(row.is_sample_data),
        "created_at": _iso(row.created_at),
    }


def _question_or_404(session: Session, ident: str) -> models.ResearchQuestion:
    row = session.get(models.ResearchQuestion, int(ident)) if str(ident).isdigit() else None
    if row is None:
        row = session.scalar(select(models.ResearchQuestion)
                             .where(models.ResearchQuestion.code == str(ident)))
    return deps.row_or_404(row, "research question", ident)


@router.get("/projects/{ident}/questions", summary="List research questions")
def list_questions(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    status: str | None = Query(default=None, max_length=32),
) -> dict:
    stmt = (select(models.ResearchQuestion)
            .where(models.ResearchQuestion.project_id == project.id)
            .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.id))
    if status:
        stmt = stmt.where(models.ResearchQuestion.status == status.upper())
    rows = list(session.scalars(stmt).all())
    return {"status": "ok", "project": project.code, "count": len(rows),
            "question_types_allowed": list(QUESTION_TYPES),
            "questions": [question_row(q) for q in rows]}


@router.post("/projects/{ident}/questions", status_code=201, summary="Add a research question")
def create_question(
    body: QuestionCreate,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    code = project_service.next_code(session, models.ResearchQuestion, project.id, "question")
    row = models.ResearchQuestion(
        project_id=project.id,
        code=code,
        question=body.question.strip(),
        question_type=(body.question_type or "doctrinal").strip().lower(),
        rationale=body.rationale.strip(),
        jurisdiction=body.jurisdiction or project.jurisdiction,
        methodology_hint=body.methodology_hint.strip(),
        priority=int(body.priority),
        status=(body.status or "OPEN").upper(),
    )
    session.add(row)
    session.flush()
    project_service.audit(session, project.id, "api.question_created", "research_question",
                          row.id, after={"code": row.code}, actor=actor, actor_kind=actor_kind)
    return {"status": "created", "question": question_row(row)}


@router.get("/questions/{qid}", summary="One research question")
def get_question(
    qid: str,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = _question_or_404(session, qid)
    claims = list(session.scalars(
        select(models.ExtractedClaim).where(models.ExtractedClaim.id.in_(row.linked_claim_ids or []))
    ).all()) if row.linked_claim_ids else []
    return {"status": "ok", "question": question_row(row),
            "linked_claims": [{"id": c.id, "code": c.code, "claim_text": c.claim_text,
                               "verification_status": str(c.verification_status)} for c in claims]}


@router.patch("/questions/{qid}", summary="Update a research question")
def patch_question(
    qid: str,
    body: QuestionPatch,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = _question_or_404(session, qid)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    data = body.model_dump(exclude_unset=True, exclude={"actor"})
    before: dict[str, Any] = {}
    for field, value in data.items():
        if value is None or not hasattr(row, field):
            continue
        before[field] = str(getattr(row, field))
        setattr(row, field, value)
    session.flush()
    project_service.audit(session, row.project_id, "api.question_updated", "research_question",
                          row.id, before=before, after=deps.redact(data),
                          actor=actor, actor_kind=actor_kind)
    return {"status": "updated", "changed": sorted(before), "question": question_row(row)}


@router.delete("/questions/{qid}", summary="Remove a research question")
def delete_question(
    qid: str,
    body: dict | None = None,
    session: Session = Depends(deps.db_session),
) -> dict:
    """Deletion needs the question's own ``RQ-`` code as ``confirm_code``."""
    row = _question_or_404(session, qid)
    confirm = str((body or {}).get("confirm_code") or "").strip()
    actor, actor_kind = deps.human_signature((body or {}).get("actor"))
    if confirm != row.code:
        return deps.refuse(409, "confirm_code_mismatch",
                           f"pass confirm_code={row.code!r} to delete this question",
                           expected=row.code, got=confirm)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           f"deleting a question needs a named human actor; got {actor!r}")
    project = session.get(models.ResearchProject, row.project_id)
    project_service.audit(session, row.project_id, "api.question_deleted", "research_question",
                          row.id, before={"code": row.code, "question": row.question[:200]},
                          actor=actor, actor_kind="USER")
    session.delete(row)
    session.flush()
    return {"status": "deleted", "code": row.code,
            "project": project.code if project else "",
            "note": "linked claims were left in place; only the question was removed"}


@router.get("/projects/{ident}/gaps", summary="Research gaps found by the pipeline")
def list_gaps(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    unresolved_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """Gaps are *findings*, so each row keeps its ``created_by``, ``confidence`` and
    ``requires_human_review`` flags — an unaddressed gap is never presented as settled."""
    stmt = (select(models.ResearchGap)
            .where(models.ResearchGap.project_id == project.id)
            .order_by(models.ResearchGap.confidence.desc(), models.ResearchGap.id))
    if unresolved_only:
        stmt = stmt.where(models.ResearchGap.unresolved.is_(True))
    rows = list(session.scalars(stmt.limit(limit)).all())
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "note": "confidence is a calibrated judgement, not a probability; "
                "rows with requires_human_review are unconfirmed findings",
        "gaps": [gap_row(g) for g in rows],
    }


@router.post("/projects/{ident}/gaps/{gap_id}/review", summary="Record a human view of a gap")
def review_gap(
    gap_id: int,
    body: dict,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Annotation only: it never rewrites the gap's evidence, it records who reviewed it."""
    row = session.get(models.ResearchGap, gap_id)
    if row is None or row.project_id != project.id:
        raise deps.HTTPException(status_code=404, detail=f"gap {gap_id} not found in {project.code}")
    actor, actor_kind = deps.human_signature(body.get("actor"), request)
    status = str(body.get("status") or "").strip().upper()
    note = str(body.get("note") or "").strip()
    if not note:
        return deps.refuse(400, "note_required", "a review needs a note explaining the decision")
    if (status or "unresolved" in body) and actor_kind != "USER":
        # Closing a gap is the originality judgement, not an annotation. `client.ts` already labels
        # this call human-only and `GapsTab.tsx` sends it behind a humanOnly button, but the fields
        # themselves were written for any actor kind — so an automated caller could set
        # `unresolved: false` and turn "the provider did not answer" into a decided gap
        # (LRAI-PRD-007 TASK-05). A machine may still record an observation, which is what the
        # appended note is for.
        return deps.refuse(403, "human_actor_required",
                           f"{actor_kind} may annotate a gap but not decide it: status and "
                           "unresolved need a named human reviewer")
    before = {"status": str(row.status), "requires_human_review": bool(row.requires_human_review)}
    if status:
        row.status = status
    if "unresolved" in body:
        row.unresolved = bool(body["unresolved"])
    if actor_kind == "USER":
        row.requires_human_review = bool(body.get("requires_human_review", False))
    row.notes = (str(row.notes or "") + ("\n" if row.notes else "") + f"[{actor}] {note}")[:4000]
    session.flush()
    project_service.audit(session, project.id, "api.gap_reviewed", "research_gap", row.id,
                          before=before, after={"status": str(row.status),
                                                "unresolved": bool(row.unresolved)},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "recorded", "gap": gap_row(row),
            "note": "the review is an opinion attached to the finding; the finding's evidence "
                    "and confidence are unchanged"}


@router.post("/projects/{ident}/gaps/{gap_id}/competing-work",
             summary="Record the closest work against a gap")
def add_competing_work(
    gap_id: int,
    body: CompetingWorkBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """LRAI-PRD-007 TASK-03/04: the closest-work comparison has to be *on record*, not remembered.

    The engine can measure overlap against the corpus it holds, but the charter's gap definition
    also asks the researcher to name the study that came closest and say what it still leaves
    missing. Until now that could only be typed into the Streamlit gap tab, so a project driven
    over HTTP could never satisfy the closest-work leg and its novelty claim was capped forever
    below ``SUPPORTED`` — an honest cap, but one nobody could lift on purpose.

    Any actor kind may record an observation, stamped with who made it: this is a statement about
    the literature, in the same class as a contrary-authority report. What it cannot do is settle
    the gap — ``status`` and ``unresolved`` remain human-only (DISC-021).
    """
    row = session.get(models.ResearchGap, gap_id)
    if row is None or row.project_id != project.id:
        raise deps.HTTPException(status_code=404, detail=f"gap {gap_id} not found in {project.code}")
    actor, actor_kind = deps.actor_identity(body.actor, request)
    citation = " ".join(body.citation.split())[:500]
    listed = [str(c.get("citation") if isinstance(c, dict) else c).strip().lower()
              for c in (row.competing_work or [])]
    if citation.lower() in listed:
        return deps.refuse(409, "already_recorded",
                           f"{citation[:80]} is already listed against this gap",
                           note="edit the gap through the UI to restate it rather than duplicating the entry")
    entry = {
        "citation": citation,
        "relation": body.relation.strip()[:48] or "answers-same-question",
        "why": body.why.strip()[:1000],
        "locator": body.locator.strip()[:512],
        "source_code": body.source_code.strip()[:32],
        "recorded_by": actor,
        "actor_kind": actor_kind,
    }
    before = {"competing_work_entries": len(row.competing_work or [])}
    row.competing_work = list(row.competing_work or []) + [entry]
    session.flush()
    project_service.audit(session, project.id, "api.gap_competing_work_recorded", "research_gap",
                          row.id, before=before,
                          after={"competing_work_entries": len(row.competing_work),
                                 "citation": citation[:200], "actor_kind": actor_kind},
                          actor=actor, actor_kind=actor_kind)
    return {
        "status": "recorded", "gap": gap_row(row), "entry": entry,
        "note": "the gap now carries a named closest study; re-run POST /originality/assess to see "
                "whether that lifts the novelty class, and remember this records an observation — "
                "it does not close the gap",
    }


@router.get("/projects/{ident}/stages", summary="The 16 stage identifiers")
def stages(ident: str, project: models.ResearchProject = Depends(deps.get_project)) -> dict:
    return {"status": "ok", "current": str(project.current_stage or ""),
            "stages": StageId.values()}
