"""Approval gates: read them, decide them, and never mistake a decision for an action.

The whole module rests on one product guarantee, stated in every response:

**Approving a gate records a human decision. It does not perform the gated act.**

* ``SUBMIT_PAPER`` approved → nothing is submitted. Every submission endpoint in this API is
  hard-wired to ``submit=False, transmit=False`` and ``/api/v1/journals/.../submit`` answers 409.
* ``MAKE_PAYMENT`` / ``PAID_API_SPEND`` approved → nothing is paid. Approval lifts the
  *budget precheck* only; the chargeable write still has to be declared by a human through
  ``POST /api/v1/costs/manual`` and is audited.
* ``CONTACT_EDITOR`` approved → no endpoint sends mail, so there is nothing to send.
* ``FINAL_THESIS`` approved → the thesis row moves to APPROVED; claims keep their own
  ``verification_status`` and still need ``/evidence`` verification by a named human.

``services.projects.decide_approval`` refuses an ``actor_kind`` other than ``USER``, so this
route derives the kind from the actor name: a machine-shaped signer is sent on as ``AGENT``
and the service rejects it with 403.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, StageId
from legalresearch.domain.gates import GATE_EFFECTS
from legalresearch.services import projects as project_service

router = APIRouter(tags=["approvals"])

#: Gates a caller should expect to find already parked on a typical project.
NON_AUTOMATIC = (
    "an approval is a recorded decision, not an instruction the platform carries out"
)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(min_length=1, description="APPROVED or REJECTED")
    actor: str = Field(default="", description="the named human who decided; missing or blank "
                                               "is refused as an unnamed, automated caller")
    note: str = ""
    actor_kind: str | None = Field(
        default=None,
        description="informational only; a machine-shaped actor name is overridden to AGENT "
                    "and the service then refuses the signature")
    expected_state: str = Field(
        default="",
        description="optional precondition: the state the caller believes the gate is in "
                    "(usually PENDING). A mismatch answers 409 stale_version instead of being "
                    "ignored. The If-Match header carries the same value for clients that "
                    "would rather not put it in the body.")
    expected_subject_version: str = Field(
        default="",
        description="optional object-version precondition: the version of the subject the "
                    "signer reviewed. A mismatch answers 409 stale_version instead of applying "
                    "the decision to a changed object.")
    expected_scope: dict[str, Any] | None = Field(
        default=None,
        description="optional scope precondition: key/value pairs the approval's recorded "
                    "scope must cover. A mismatch answers 409 stale_version.")


def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def approval_row(a: models.ApprovalRecord, project_code: str = "") -> dict:
    gate = str(a.gate or "")
    effect = GATE_EFFECTS.get(gate, {})
    return {
        "id": a.id,
        "project_id": a.project_id,
        "project": project_code,
        "gate": gate,
        "title": a.title,
        "detail": a.detail,
        "subject_type": a.subject_type,
        "subject_id": a.subject_id,
        "state": str(a.state or ""),
        # The value a later decision can name as its precondition. A gate has three meaningful
        # states, so the state itself is the version: no extra column, and it reads correctly to a
        # human ("I expected this to still be pending").
        "state_version": str(a.state or ""),
        "subject_version": project_service.approval_subject_version(a),
        "scope": deps.redact(dict(a.scope_json or {})),
        "consumed_at": _iso(a.consumed_at),
        "etag": f'"{a.state}"',
        "requested_by": a.requested_by,
        "decided_by_user_id": a.decided_by_user_id,
        "decided_at": _iso(a.decided_at),
        "decision_note": a.decision_note,
        "estimated_cost_inr": float(a.estimated_cost_inr or 0),
        "expires_at": _iso(a.expires_at),
        "task_id": a.task_id,
        "created_at": _iso(a.created_at),
        "payload": deps.redact(dict(a.payload or {})),
        "performs_gated_action": False,
        "effect_of_approving": effect.get("unlocks", "records a human decision only"),
        "does_not_do": effect.get(
            "does_not", "it does not carry out the gated act; nothing is submitted, paid or sent"),
    }


def _approval_or_404(session: Session, approval_id: int) -> models.ApprovalRecord:
    row = session.get(models.ApprovalRecord, approval_id)
    return deps.row_or_404(row, "approval record", approval_id)


def _project_code(session: Session, project_id: int | None) -> str:
    if not project_id:
        return ""
    project = session.get(models.ResearchProject, project_id)
    return project.code if project else ""


@router.get("/approvals", summary="Pending gates across all projects")
def list_pending(
    session: Session = Depends(deps.db_session),
    project: str | None = Query(default=None, description="project code or id"),
    include_resolved: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict:
    project_id = None
    if project:
        project_id = deps.project_by_ident(session, project).id
    if include_resolved:
        stmt = select(models.ApprovalRecord).order_by(models.ApprovalRecord.id.desc())
    else:
        stmt = (select(models.ApprovalRecord)
                .where(models.ApprovalRecord.state == ApprovalState.PENDING)
                .order_by(models.ApprovalRecord.created_at, models.ApprovalRecord.id))
    if project_id:
        stmt = stmt.where(models.ApprovalRecord.project_id == project_id)
    rows = list(session.scalars(stmt.limit(limit)).all())
    return {
        "status": "ok",
        "count": len(rows),
        "decidable_by": "a named human only",
        "note": NON_AUTOMATIC,
        "approvals": [approval_row(a, _project_code(session, a.project_id)) for a in rows],
    }


@router.get("/projects/{ident}/approvals", summary="Gates for one project")
def project_approvals(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    state: str | None = Query(default=None, max_length=24),
) -> dict:
    stmt = (select(models.ApprovalRecord)
            .where(models.ApprovalRecord.project_id == project.id)
            .order_by(models.ApprovalRecord.id.desc()))
    rows = list(session.scalars(stmt).all())
    if state:
        member = deps.coerce_or_400(state, ApprovalState, "state")
        rows = [r for r in rows if str(r.state) == str(member)]
    pending = project_service.pending_approvals(session, project.id)
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "pending_count": len(pending),
        "workflow_stages": StageId.values(),
        "approvals": [approval_row(r, project.code) for r in rows],
    }


@router.get("/approvals/gates", summary="The gate vocabulary")
def gates() -> dict:
    return {
        "status": "ok",
        "gates": [{"gate": g.value, **GATE_EFFECTS.get(g.value, {})} for g in ApprovalGate],
        "note": "automated code may create a PENDING record and nothing else; resolving one "
                "requires a named human through POST /approvals/{id}/decision",
    }


@router.get("/approvals/{approval_id}", summary="One gate in full")
def get_approval(
    approval_id: int,
    session: Session = Depends(deps.db_session),
) -> dict:
    row = _approval_or_404(session, approval_id)
    payload = approval_row(row, _project_code(session, row.project_id))
    blocked_steps: list[str] = []
    if row.task_id:
        task = session.get(models.ResearchTask, row.task_id)
        if task:
            blocked_steps = [task.code]
    payload["blocking_step_codes"] = blocked_steps
    return {"status": "ok", "approval": payload}


@router.post("/approvals/{approval_id}/decision", summary="Record a human APPROVED/REJECTED")
def decide(
    approval_id: int,
    body: DecisionBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """Delegates to ``services.projects.decide_approval``. Performs no gated action itself.

    Concurrency: the service claims the gate with a conditional write, so two researchers signing
    the same PENDING record cannot both land. A caller that also names ``expected_state`` (or
    ``If-Match``) is refused with 409 ``stale_version`` if the gate moved after it was read.
    """
    row = _approval_or_404(session, approval_id)
    decision = deps.coerce_or_400(body.decision, ApprovalState, "decision")
    if str(decision) not in (ApprovalState.APPROVED.value, ApprovalState.REJECTED.value):
        return deps.refuse(
            400, "decision_must_be_final",
            f"decision must be {ApprovalState.APPROVED.value} or {ApprovalState.REJECTED.value}, "
            f"got {body.decision!r}")
    precondition = str(body.expected_state or "").strip() or deps.if_match(request)
    if precondition:
        # Validated before the signature check so a stale write with a garbage version says
        # "bad version" rather than something the caller cannot act on.
        precondition = str(deps.coerce_or_400(precondition, ApprovalState, "expected_state"))
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        # Named here rather than left to the service's PermissionError so the client gets the
        # code that explains the rule instead of the generic policy-refusal envelope.
        return deps.refuse(403, "human_actor_required",
                           f"only a named human may decide a gate; {actor!r} is treated as an "
                           f"automated signer",
                           gate=str(row.gate or ""), state=str(row.state))
    header_actor = str(request.headers.get("x-actor") or "").strip()
    if header_actor and not deps.same_actor(body.actor, header_actor):
        # The name in the body is the signature; a header naming a different person means the
        # request was assembled by something other than the signer's own session.
        return deps.refuse(403, "actor_mismatch",
                           "the signed actor in the body does not match the X-Actor header; "
                           "a decision must carry the same person in both places",
                           header_actor=header_actor, body_actor=str(body.actor or "")[:120],
                           gate=str(row.gate or ""), state=str(row.state))
    if ApprovalGate.coerce(row.gate, None) is None:
        return deps.refuse(409, "unknown_gate",
                           f"approval {approval_id} names an unrecognised gate {str(row.gate)!r}; "
                           "an unlisted gate cannot be approved or rejected (deny by default)",
                           gate=str(row.gate or ""), state=str(row.state))

    before = {"state": str(row.state), "decision_note": row.decision_note}
    # The service is the authority: it raises PermissionError for a non-human signer and is
    # idempotent for a gate that is already resolved.
    resolved = project_service.decide_approval(
        session, approval_id,
        approve=str(decision) == ApprovalState.APPROVED.value,
        decided_by=actor, note=body.note.strip(), actor_kind=actor_kind,
        expected_state=precondition,
        expected_subject_version=body.expected_subject_version,
        expected_scope=body.expected_scope)

    # The decision, any scope consumption and the successor queue row were written by the
    # service in this one transaction; the commit below is the atomic hand-off.
    session.commit()
    gate = str(resolved.gate or "")
    effect = GATE_EFFECTS.get(gate, {})
    wake: dict = {}
    if str(resolved.state) == ApprovalState.APPROVED.value:
        from legalresearch.orchestration import flow_runner

        wake = flow_runner.resume_after_decision(resolved.project_id)
    return {
        "status": "recorded",
        "performed_action": False,
        "approval": approval_row(resolved, _project_code(session, resolved.project_id)),
        "changed": str(before["state"]) != str(resolved.state),
        "decision": str(resolved.state),
        # The name on the record, not the name that asked: for a replay of a decision someone else
        # made, saying "you decided this" would be a lie the audit trail contradicts.
        "decided_by": str((resolved.payload or {}).get("decided_by_name") or actor),
        "actor_kind": "USER" if actor_kind == "USER" else "AGENT",
        "gate_effect": effect.get("unlocks", "a recorded human decision"),
        "gate_limit": effect.get("does_not", "the gated act is not performed by this API"),
        "run": wake,
        "guarantees": deps.product_guarantees(),
    }


@router.post("/approvals", status_code=201, summary="Open a gate for a human to decide")
def request_gate(
    body: dict,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """Asking for an approval is allowed programmatically; granting one is not."""
    ident = str(body.get("project") or "").strip()
    project = deps.project_by_ident(session, ident) if ident else None
    if project is None:
        return deps.refuse(400, "project_required", "body.project must name an existing project")
    deps.stamp_project(request, project.id)
    gate = deps.coerce_or_400(body.get("gate"), ApprovalGate, "gate")
    if gate is None:
        return deps.refuse(400, "gate_required",
                           f"gate must be one of {ApprovalGate.values()}")
    actor, actor_kind = deps.actor_identity(body.get("requested_by") or request.headers.get("x-actor"),
                                           request)
    row = project_service.request_approval(
        session, project.id, gate,
        title=str(body.get("title") or "")[:256],
        detail=str(body.get("detail") or ""),
        subject_type=str(body.get("subject_type") or "")[:48],
        subject_id=body.get("subject_id") or "",
        payload=deps.redact(body.get("payload") if isinstance(body.get("payload"), dict) else {}),
        requested_by=actor,
        estimated_cost_inr=float(body.get("estimated_cost_inr") or 0),
    )
    return {
        "status": "requested", "approval": approval_row(row, project.code),
        "requested_by_kind": actor_kind,
        "note": "the record is PENDING. This call cannot, and did not, approve it.",
    }
