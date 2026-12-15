"""Topic discovery and the research protocol — the two tabs a project starts at.

Both areas exist because the brief asks for them (≥10 scored topics, a protocol a researcher can
approve or edit), and both are **planning** surfaces: they propose, they never conclude.

* ``GET  /projects/{ident}/topics`` — stored candidates, ranked, each with the record codes its
  score came from.
* ``POST /projects/{ident}/topics/generate`` — derive candidates from this project's own rows.
  Deterministic; no model call, no network, no spend. Re-running keeps a row a human decided.
* ``POST /projects/{ident}/topics/{code}/decision`` — approve or reject. **Named human only**; a
  machine-shaped actor is refused 403, and the decision also writes a ``TOPIC_SELECTION`` approval
  record so the gate list and the topic list cannot drift apart.
* ``POST /projects/{ident}/topics/{code}/promote`` — turn an approved topic into a research
  question. Human only, and it needs the approval first.
* ``GET/POST/PATCH /projects/{ident}/protocol`` — 15 fields, each either carrying the rows it was
  derived from or saying ``needs_input``. Every change is a new version; nothing is edited in place.
* ``POST /projects/{ident}/protocol/{code}/approve`` — a human marking the plan of record. It
  starts no run and spends nothing.

A generated protocol records who asked for it: with no ``X-Actor-Kind`` the caller is a machine,
so the row says ``generated_by: name:AGENT``.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.domain.enums import TopicStatus
from legalresearch.planning import protocol as protocol_service
from legalresearch.planning import topics as topic_service

router = APIRouter(tags=["planning"])

#: What a caller may say about a candidate, and what each word actually unlocks.
DECISION_EFFECT = {
    "approved": ("the candidate may be promoted to a research question by a named human; it is "
                 "still not a finding that the topic is unexamined"),
    "rejected": ("the candidate stays on the record with the reason; nothing is deleted"),
}


class TopicGenerateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    persist: bool = Field(default=True, description="store the candidates, not just score them")
    note: str = Field(default="", max_length=500)
    actor: Any = Field(default=None, description="who asked; recorded, never required")
    candidates: list[dict] = Field(
        default_factory=list, max_length=25,
        description="optional researcher-supplied topics; each keeps origin=researcher_input and "
                    "carries no evidence score of its own")


class TopicDecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    actor: str = Field(min_length=1, max_length=120,
                       description="the named human making the authorial decision")
    note: str = Field(default="", max_length=2000)


class TopicPromoteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(min_length=1, max_length=120)


class ProtocolGenerateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: Any = Field(default=None, description="recorded on the row as the requester")
    note: str = Field(default="", max_length=2000)


class ProtocolEditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: dict[str, Any] = Field(
        min_length=1,
        description="field key → new text. Only the 15 protocol keys are accepted; the rest are "
                    "listed back as rejected_keys rather than dropped silently")
    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


class ProtocolApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    actor: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=2000)


# --------------------------------------------------------------------- topics


@router.get("/projects/{ident}/topics", summary="Candidate research topics, with their scores")
def list_topics(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    status: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=60, ge=1, le=200),
) -> dict:
    rows = topic_service.list_topics(session, project.id,
                                     status=(status or "").upper() or None, limit=limit)
    return {"status": "ok", "project": project.code, "count": len(rows),
            "statuses_allowed": [s.value for s in TopicStatus],
            "rubric": topic_service.TOPIC_RUBRIC, "rubric_note": topic_service.RUBRIC_NOTE,
            "floor": topic_service.MIN_CANDIDATES,
            "tally": topic_service.summary(session, project.id),
            "topics": rows,
            "note": ("a composite score orders the list for a human; it is not a claim about the "
                     "literature, and no candidate here is marked original by this API")}


@router.post("/projects/{ident}/topics/generate", summary="Derive candidate topics from project records")
def generate_topics(
    body: TopicGenerateBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    out = topic_service.generate(
        session, project.id, persist=body.persist,
        extra=[dict(c) for c in body.candidates] or None,
        model_used=f"api:deterministic:{actor or 'unnamed'}/{actor_kind}"[:96],
        note=body.note)
    return {"status": "generated", "project": project.code, **out,
            "stored": (topic_service.list_topics(session, project.id,
                                                 limit=out["candidate_count"])
                       if body.persist else []),
            "signals_used": out["signals"],
            "next": ("a researcher chooses: POST /projects/%s/topics/{code}/decision with a named "
                     "actor" % project.code)}


@router.get("/projects/{ident}/topics/{code}", summary="One candidate topic in full")
def get_topic(
    ident: str, code: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    row = topic_service.get_topic(session, project.id, code)
    deps.row_or_404(row, "topic candidate", code)
    return {"status": "ok", "project": project.code,
            "topic": topic_service.candidate_row(row),
            "rubric": topic_service.TOPIC_RUBRIC,
            "decision_effects": DECISION_EFFECT}


@router.post("/projects/{ident}/topics/{code}/decision", summary="Approve or reject a candidate (human only)")
def decide_topic(
    ident: str,
    code: str,
    body: TopicDecisionBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    row = topic_service.decide(session, project.id, code, approve=body.approve,
                               actor=actor, actor_kind=actor_kind, note=body.note)
    wake = {}
    if body.approve:
        from legalresearch.orchestration import flow_runner

        session.commit()
        wake = flow_runner.resume_after_decision(project.id)
    return {"status": "decided", "project": project.code, "topic": row,
            "gate": "TOPIC_SELECTION",
            "effect": DECISION_EFFECT["approved" if body.approve else "rejected"],
            "run": wake,
            "signer": {"actor": actor, "kind": actor_kind}}


@router.post("/projects/{ident}/topics/{code}/promote", summary="Promote an approved topic to a research question")
def promote_topic(
    ident: str, code: str,
    body: TopicPromoteBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    out = topic_service.promote(session, project.id, code, actor=actor, actor_kind=actor_kind)
    return {"status": "promoted", "project": project.code, **out,
            "signer": {"actor": actor, "kind": actor_kind},
            "note": "the question is now on the record as something this project undertakes to answer"}



# --------------------------------------------------------------------- protocol


@router.get("/projects/{ident}/protocol", summary="The current research protocol, field by field")
def get_protocol(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    row = protocol_service.current(session, project.id)
    if row is None:
        return {"status": "none", "project": project.code,
                "field_order": protocol_service.FIELD_NAMES,
                "field_labels": protocol_service.FIELD_LABELS,
                "protocol": None,
                "how_to_start": f"POST /projects/{project.code}/protocol/generate",
                "note": "no protocol has been written; nothing in this project is planned yet"}
    return {"status": "ok", "project": project.code,
            "protocol": protocol_service.protocol_dict(row),
            "versions": protocol_service.history(session, project.id, limit=10)}


@router.post("/projects/{ident}/protocol/generate", summary="Write a protocol version from recorded rows")
def generate_protocol(
    body: ProtocolGenerateBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings=Depends(deps.settings_dep),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    row = protocol_service.generate(session, project.id, actor=actor or "api",
                                    actor_kind=actor_kind, settings=settings, note=body.note)
    return {"status": "generated", "project": project.code, "protocol": row,
            "gate": "RESEARCH_PROTOCOL", "signer": {"actor": actor, "kind": actor_kind},
            "next": "a named human approves it, or edits it into a new version first"}


@router.get("/projects/{ident}/protocol/history", summary="Every protocol version, newest first")
def protocol_history(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    return {"status": "ok", "project": project.code,
            "versions": protocol_service.history(session, project.id, limit=limit)}


@router.get("/projects/{ident}/protocol/markdown", summary="The current protocol as markdown")
def protocol_markdown(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    row = protocol_service.current(session, project.id)
    deps.row_or_404(row, "research protocol", "current")
    body = protocol_service.markdown(row)
    return {"status": "ok", "project": project.code, "code": row.code,
            "version": int(row.version or 0), "chars": len(body), "markdown": body}


@router.patch("/projects/{ident}/protocol/{code}", summary="Apply a researcher's edits as a new version")
def edit_protocol(
    ident: str,
    code: str,
    body: ProtocolEditBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.actor_identity(body.actor, request)
    row = protocol_service.edit(session, project.id, code, changes=body.fields,
                                actor=actor, actor_kind=actor_kind, note=body.note)
    return {"status": "edited", "project": project.code, "protocol": row,
            "supersedes": row["supersedes"], "rejected_keys": row["rejected_keys"],
            "signer": {"actor": actor, "kind": actor_kind}}


@router.post("/projects/{ident}/protocol/{code}/approve", summary="Approve or reject a protocol (human only)")
def approve_protocol(
    ident: str,
    code: str,
    body: ProtocolApproveBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    actor, actor_kind = deps.human_signature(body.actor, request)
    row = protocol_service.approve(session, project.id, code, approve=body.approve,
                                   actor=actor, actor_kind=actor_kind, note=body.note)
    wake = {}
    if body.approve:
        from legalresearch.orchestration import flow_runner

        session.commit()
        wake = flow_runner.resume_after_decision(project.id)
    return {"status": "approved" if body.approve else "rejected", "project": project.code,
            "protocol": row, "gate": "RESEARCH_PROTOCOL", "run": wake,
            "signer": {"actor": actor, "kind": actor_kind}}



@router.get("/projects/{ident}/planning/summary", summary="Topic and protocol state for one tab header")
def planning_summary(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    tally = dict(session.execute(
        select(models.TopicCandidate.status, func.count(models.TopicCandidate.id))
        .where(models.TopicCandidate.project_id == project.id)
        .group_by(models.TopicCandidate.status)).all())
    row = protocol_service.current(session, project.id)
    return {"status": "ok", "project": project.code,
            "topics": {"count": sum(tally.values()), "by_status": tally,
                       "floor": topic_service.MIN_CANDIDATES,
                       "floor_met": sum(tally.values()) >= topic_service.MIN_CANDIDATES},
            "protocol": (None if row is None else {
                "code": row.code, "version": int(row.version or 0), "state": str(row.state),
                "missing_fields": list(row.missing_fields or []),
                "fields_total": len(protocol_service.FIELD_NAMES)}),
            "questions": session.scalar(select(func.count(models.ResearchQuestion.id)).where(
                models.ResearchQuestion.project_id == project.id)) or 0}
