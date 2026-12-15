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
from legalresearch.services import projects as project_service

router = APIRouter(tags=["approvals"])

#: What a gate unblocks, and what it explicitly does *not* do. Kept in the payload so a
#: client cannot infer permission to act from the existence of an approval.
GATE_EFFECTS: dict[str, dict[str, str]] = {
    ApprovalGate.FINAL_THESIS.value: {
        "unlocks": "the thesis statement is recorded as human-approved",
        "does_not": "it does not verify any claim; claims still need a named human in /evidence",
    },
    ApprovalGate.RESEARCH_PROTOCOL.value: {
        "unlocks": "the protocol version becomes the plan the project states it is working to",
        "does_not": "it does not start a run, contact anyone, or spend anything",
    },
    ApprovalGate.TOPIC_SELECTION.value: {
        "unlocks": "a candidate topic may be promoted to a research question by a named human",
        "does_not": "it does not mark the topic original; originality is a separate assessment",
    },
    ApprovalGate.ORIGINALITY_CONCLUSION.value: {
        "unlocks": "the originality finding may be treated as reviewed by a human",
        "does_not": "it does not issue an originality certificate; none exists in this API",
    },
    ApprovalGate.DISPUTED_INTERPRETATION_SETTLED.value: {
        "unlocks": "the chosen reading of a disputed authority may be relied on in the draft",
        "does_not": "it does not delete the competing reading from the conflict report",
    },
    ApprovalGate.HUMAN_SUBJECTS.value: {
        "unlocks": "a protocol note that human participants were cleared",
        "does_not": "it is not an ethics clearance document and no data is collected here",
    },
    ApprovalGate.FINAL_MANUSCRIPT.value: {
        "unlocks": "the manuscript version may be marked approved for the researcher's records",
        "does_not": "it does not submit, upload or email the manuscript anywhere",
    },
    ApprovalGate.JOURNAL_SELECTION.value: {
        "unlocks": "a venue may be marked selected for the researcher's own workflow",
        "does_not": "it does not contact the journal and does not reserve anything",
    },
    ApprovalGate.CONTACT_EDITOR.value: {
        "unlocks": "nothing automatically: this API has no email capability",
        "does_not": "no message is composed or sent by the platform",
    },
    ApprovalGate.SUBMIT_PAPER.value: {
        "unlocks": "nothing automatically: submission stays a human act outside this API",
        "does_not": "POST /journals/submissions/{id}/submit answers 409 even when approved",
    },
    ApprovalGate.MAKE_PAYMENT.value: {
        "unlocks": "a human may then declare an amount already paid, for the record",
        "does_not": "no payment, purchase or subscription is made by any endpoint",
    },
    ApprovalGate.PAID_API_SPEND.value: {
        "unlocks": "the cost controller may allow a paid call inside the approved ceiling",
        "does_not": "it does not raise LRP_ALLOW_PAID_APIS and does not bill anything by itself",
    },
    ApprovalGate.SHARE_CONFIDENTIAL.value: {
        "unlocks": "a labelled document may be marked shareable by the researcher",
        "does_not": "nothing is transmitted anywhere by this platform",
    },
    ApprovalGate.EXTERNAL_MODEL_UPLOAD.value: {
        "unlocks": "the pipeline may send text to an external model it is configured with",
        "does_not": "it does not widen the paid-API switch and logs every such step",
    },
}

#: Gates a caller should expect to find already parked on a typical project.
NON_AUTOMATIC = (
    "an approval is a recorded decision, not an instruction the platform carries out"
)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(min_length=1, description="APPROVED or REJECTED")
    actor: str = Field(min_length=2, description="the named human who decided")
    note: str = ""
    actor_kind: str | None = Field(
        default=None,
        description="informational only; a machine-shaped actor name is overridden to AGENT "
                    "and the service then refuses the signature")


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
    """Delegates to ``services.projects.decide_approval``. Performs no gated action itself."""
    row = _approval_or_404(session, approval_id)
    decision = deps.coerce_or_400(body.decision, ApprovalState, "decision")
    if str(decision) not in (ApprovalState.APPROVED.value, ApprovalState.REJECTED.value):
        return deps.refuse(
            400, "decision_must_be_final",
            f"decision must be {ApprovalState.APPROVED.value} or {ApprovalState.REJECTED.value}, "
            f"got {body.decision!r}")
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        # Named here rather than left to the service's PermissionError so the client gets the
        # code that explains the rule instead of the generic policy-refusal envelope.
        return deps.refuse(403, "human_actor_required",
                           f"only a named human may decide a gate; {actor!r} is treated as an "
                           f"automated signer",
                           gate=str(row.gate or ""), state=str(row.state))

    before = {"state": str(row.state), "decision_note": row.decision_note}
    # The service is the authority: it raises PermissionError for a non-human signer and is
    # idempotent for a gate that is already resolved.
    resolved = project_service.decide_approval(
        session, approval_id,
        approve=str(decision) == ApprovalState.APPROVED.value,
        decided_by=actor, note=body.note.strip(), actor_kind=actor_kind)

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
        "decided_by": actor,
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
