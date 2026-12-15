"""Project lifecycle helpers and sequential record codes."""
from __future__ import annotations

import re
import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.config import get_settings
from legalresearch.db import models
from legalresearch.db.models_queue import QUEUED, WAITING_APPROVAL
from legalresearch.domain.enums import ApprovalGate, ApprovalState, StageId
from legalresearch.domain.timeutils import utc_now
from legalresearch.services import queue as queue_service

CODE_PREFIXES = {
    "source": "SRC",
    "claim": "CLM",
    "authority": "AUTH",
    "gap": "GAP",
    "theme": "THM",
    "journal": "JR",
    "submission": "SUB",
    "review": "REV",
    "originality": "ORG",
    "comparative": "CMP",
    "question": "RQ",
    "task": "TSK",
    "cost": "COST",
    "approval": "APR",
    "topic": "TOP",
    "protocol": "PRO",
    "job": "JOB",
}


def next_code(session: Session, model, project_id: int, kind: str, field: str = "code") -> str:
    """Sequential, human-readable per-project codes (SRC-0001) for citation stability."""
    prefix = CODE_PREFIXES.get(kind, kind.upper()[:4])
    stmt = select(func.max(model.id)).where(model.project_id == project_id)
    highest = int(session.execute(stmt).scalar() or 0)
    for _ in range(10000):
        highest += 1
        candidate = f"{prefix}-{highest:04d}"
        clash = session.execute(
            select(model.id).where(model.project_id == project_id, getattr(model, field) == candidate)
        ).scalar()
        if not clash:
            return candidate
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def slugify(text: str, limit: int = 60) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:limit] or uuid.uuid4().hex[:8]


def create_project(
    session: Session,
    *,
    title: str,
    code: str = "",
    research_problem: str = "",
    jurisdiction: str = "India",
    comparators: list[str] | None = None,
    budget_inr: float | None = None,
    owner_id: int | None = None,
    keywords: list[str] | None = None,
    cut_off_date: date | None = None,
    is_sample_data: bool = False,
) -> models.ResearchProject:
    settings = get_settings()
    project = models.ResearchProject(
        code=code or f"PRJ-{uuid.uuid4().hex[:6].upper()}",
        title=title.strip(),
        short_title=title.strip()[:240],
        owner_id=owner_id,
        jurisdiction=jurisdiction,
        comparator_jurisdictions=comparators or [],
        research_problem=research_problem.strip(),
        keywords=keywords or [],
        status="ACTIVE",
        current_stage=StageId.TOPIC_DISCOVERY,
        currency=settings.currency,
        budget_max_inr=float(settings.default_project_budget_inr if budget_inr is None else budget_inr),
        paid_api_budget_inr=float(settings.default_paid_api_budget_inr),
        paid_api_approved=settings.allow_paid_apis and settings.default_paid_api_budget_inr > 0,
        cut_off_date=cut_off_date,
        settings_overrides={"is_sample_data": is_sample_data},
    )
    session.add(project)
    session.flush()
    audit(session, project.id, "project.created", "research_project", project.id,
          after={"code": project.code, "budget_inr": project.budget_max_inr,
                 "paid_api_budget_inr": project.paid_api_budget_inr},
          actor="system")
    return project


def get_project(session: Session, ident: str | int) -> models.ResearchProject | None:
    if isinstance(ident, int) or (isinstance(ident, str) and ident.isdigit()):
        project = session.get(models.ResearchProject, int(ident))
        if project:
            return project
    return session.scalar(
        select(models.ResearchProject).where(models.ResearchProject.code == str(ident))
    )


def list_projects(session: Session, status: str | None = None, limit: int = 100) -> list[models.ResearchProject]:
    stmt = select(models.ResearchProject).order_by(models.ResearchProject.updated_at.desc()).limit(limit)
    if status:
        stmt = stmt.where(models.ResearchProject.status == status)
    return list(session.scalars(stmt).all())


def set_stage(session: Session, project_id: int, stage: StageId | str, actor: str = "orchestrator") -> None:
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        return
    member = StageId.coerce(stage, None)
    if member is None:
        raise ValueError(f"unknown stage: {stage}")
    before = str(project.current_stage)
    project.current_stage = member
    audit(session, project_id, "project.stage_set", "research_project", project_id,
          before={"stage": before}, after={"stage": member.value}, actor=actor)


def audit(session: Session, project_id: int | None, action: str, entity_type: str = "",
          entity_id: object = "", before: dict | None = None, after: dict | None = None,
          note: str = "", actor: str = "system", actor_kind: str = "SYSTEM") -> models.AuditLog:
    row = models.AuditLog(
        project_id=project_id,
        actor=actor,
        actor_kind=actor_kind,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id or ""),
        before=before or {},
        after=after or {},
        note=note,
    )
    session.add(row)
    session.flush()
    return row


def request_approval(
    session: Session,
    project_id: int,
    gate: ApprovalGate | str,
    *,
    title: str = "",
    detail: str = "",
    subject_type: str = "",
    subject_id: object = "",
    payload: dict | None = None,
    requested_by: str = "orchestrator",
    estimated_cost_inr: float = 0.0,
    task_id: int | None = None,
) -> models.ApprovalRecord:
    """Open a human gate. Automated code can only ever create PENDING records."""
    member = ApprovalGate.coerce(gate, None)
    if member is None:
        raise ValueError(f"unknown approval gate: {gate}")
    existing = session.scalar(
        select(models.ApprovalRecord).where(
            models.ApprovalRecord.project_id == project_id,
            models.ApprovalRecord.gate == member,
            models.ApprovalRecord.subject_type == subject_type,
            models.ApprovalRecord.subject_id == str(subject_id or ""),
            models.ApprovalRecord.state == ApprovalState.PENDING,
        )
    )
    if existing:
        return existing
    approval = models.ApprovalRecord(
        project_id=project_id,
        gate=member,
        subject_type=subject_type,
        subject_id=str(subject_id or ""),
        title=title or member.value,
        detail=detail,
        payload=payload or {},
        state=ApprovalState.PENDING,
        requested_by=requested_by,
        estimated_cost_inr=estimated_cost_inr,
        task_id=task_id,
    )
    session.add(approval)
    session.flush()
    audit(session, project_id, "approval.requested", "approval_record", approval.id,
          after={"gate": member.value, "subject": f"{subject_type}:{subject_id}"},
          actor=requested_by)
    return approval


def decide_approval(
    session: Session,
    approval_id: int,
    *,
    approve: bool,
    decided_by: str,
    note: str = "",
    actor_kind: str = "USER",
) -> models.ApprovalRecord:
    """Resolve a gate. Restricted to a named human actor by design."""
    approval = session.get(models.ApprovalRecord, approval_id)
    if approval is None:
        raise ValueError(f"approval {approval_id} not found")
    if actor_kind.upper() != "USER":
        raise PermissionError(
            "approval gates may only be resolved by a human actor; automated callers are refused"
        )
    if approval.state in (ApprovalState.APPROVED, ApprovalState.REJECTED):
        return approval
    approval.state = ApprovalState.APPROVED if approve else ApprovalState.REJECTED
    approval.decided_at = utc_now()
    approval.decision_note = note
    approval.decided_by_user_id = None
    if decided_by.isdigit():
        # `decided_by` is free text: a name, an email local part, or a staff number that happens
        # to be all digits. decided_by_user_id is a real FK, so linking it to a user row that
        # does not exist would abort the whole decision on flush. Link it only when it resolves.
        approval.decided_by_user_id = session.scalar(
            select(models.User.id).where(models.User.id == int(decided_by)))
    # The person's name belongs on the decision itself, not only in the audit trail, because the
    # FK column above is empty for the common case of a researcher who is not a `users` row.
    payload = dict(approval.payload or {})
    payload["decided_by_name"] = decided_by[:200]
    payload["decided_by_kind"] = "USER"
    approval.payload = payload
    session.flush()
    audit(session, approval.project_id,
          "approval.approved" if approve else "approval.rejected",
          "approval_record", approval.id,
          after={"gate": str(approval.gate), "decided_by": decided_by, "note": note[:500]},
          actor=decided_by, actor_kind="USER")
    cascade_gate_siblings(session, approval, approve=approve, decided_by=decided_by, note=note)
    if approve:
        handoff_approved_step(session, approval, decided_by=decided_by)
    return approval


def handoff_approved_step(session: Session, approval: models.ApprovalRecord, *,
                          decided_by: str) -> int | None:
    """Wake the step this approval governs, inside the caller's transaction.

    The decision and the hand-off commit together: a crash rolls back both, so an APPROVED
    record never exists without the queue row that continues the work. A scope naming a
    different step is respected — the decision stands, but it starts nothing it does not cover.
    Returns the woken/enqueued queue id, or None when no step is governed.
    """
    if not approval.task_id:
        # Cost approvals carry a scope but no step: their consumption happens when the spend
        # is actually made, not when the gate is decided.
        return None
    task = session.get(models.ResearchTask, approval.task_id)
    step_code = str(task.code or "") if task else ""
    scope = dict(approval.scope_json or {})
    scoped_step = str(scope.get("step") or "")
    if scoped_step and scoped_step != step_code:
        return None
    if not step_code:
        return None

    now = utc_now()
    detail = {"gate": str(approval.gate), "approval_id": approval.id,
              "decided_by": decided_by, "step": step_code}
    parked = session.scalar(
        select(models.RunQueue)
        .where(models.RunQueue.project_id == approval.project_id,
               models.RunQueue.step_code == step_code,
               models.RunQueue.state == WAITING_APPROVAL)
        .order_by(models.RunQueue.id.desc()))
    if parked is not None:
        parked.state = QUEUED
        parked.available_at = now
        parked.heartbeat_at = now
        session.add(models.RunEvent(run_queue_id=parked.id,
                                    project_id=approval.project_id,
                                    kind="gate_decided", detail_json=detail))
        approval.consumed_at = now
        session.flush()
        return int(parked.id)

    attempt = int(session.scalar(
        select(func.max(models.RunQueue.attempt))
        .where(models.RunQueue.project_id == approval.project_id,
               models.RunQueue.step_code == step_code)) or 0) + 1
    queue_id = queue_service.enqueue(
        session, project_id=approval.project_id, step_code=step_code,
        idempotency_key=f"run:{step_code}:{attempt}",
        payload={"approval_id": approval.id, "gate": str(approval.gate)},
    )
    session.add(models.RunEvent(run_queue_id=queue_id, project_id=approval.project_id,
                                kind="gate_decided", detail_json=detail))
    approval.consumed_at = now
    session.flush()
    return int(queue_id)


def cascade_gate_siblings(session: Session, approval: models.ApprovalRecord, *,
                          approve: bool, decided_by: str, note: str = "") -> int:
    """Resolve the other PENDING requests that ask for the *same* gate. Returns how many.

    A gate is one human decision, but two subsystems can ask for it: the pipeline opens it
    against the step (``subject_type="task"``) and, say, the originality engine opens it against
    the report it produced. Leaving the sibling PENDING would ask a researcher who has already
    answered the question to answer it again, and let the report and the pipeline disagree about
    what was decided. Each sibling is written with its own audit row naming the approval that
    carried the decision, so the cascade is on the record rather than silent.
    """
    siblings = list(session.scalars(select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == approval.project_id,
        models.ApprovalRecord.gate == approval.gate,
        models.ApprovalRecord.state == ApprovalState.PENDING,
        models.ApprovalRecord.id != approval.id,
    )).all())
    for row in siblings:
        row.state = ApprovalState.APPROVED if approve else ApprovalState.REJECTED
        row.decided_at = utc_now()
        row.decided_by_user_id = approval.decided_by_user_id
        row.decision_note = f"decision recorded on approval {approval.id}: {note}".strip()[:2000]
        sibling_payload = dict(row.payload or {})
        sibling_payload["decided_by_name"] = decided_by[:200]
        sibling_payload["decided_by_kind"] = "USER"
        sibling_payload["cascaded_from"] = approval.id
        row.payload = sibling_payload
        session.flush()
        audit(session, approval.project_id,
              "approval.approved" if approve else "approval.rejected",
              "approval_record", row.id,
              before={"state": "PENDING"},
              after={"gate": str(approval.gate), "decided_by": decided_by,
                     "cascaded_from": approval.id},
              actor=decided_by, actor_kind="USER")
    return len(siblings)


def pending_approvals(session: Session, project_id: int | None = None) -> list[models.ApprovalRecord]:
    stmt = select(models.ApprovalRecord).where(models.ApprovalRecord.state == ApprovalState.PENDING)
    if project_id:
        stmt = stmt.where(models.ApprovalRecord.project_id == project_id)
    return list(session.scalars(stmt.order_by(models.ApprovalRecord.created_at)).all())


def is_approved(session: Session, project_id: int, gate: ApprovalGate | str,
                subject_type: str = "", subject_id: object = "") -> bool:
    member = ApprovalGate.coerce(gate, None)
    if member is None:
        return False
    stmt = select(models.ApprovalRecord.id).where(
        models.ApprovalRecord.project_id == project_id,
        models.ApprovalRecord.gate == member,
        models.ApprovalRecord.state == ApprovalState.APPROVED,
    )
    if subject_type:
        stmt = stmt.where(models.ApprovalRecord.subject_type == subject_type)
    if subject_id != "":
        stmt = stmt.where(models.ApprovalRecord.subject_id == str(subject_id))
    return session.scalar(stmt) is not None


def delete_project(session: Session, project_id: int, *, confirm_code: str) -> dict:
    """Destructive and deliberately awkward: requires the project's own code twice.

    Cascades are left to the DB; the caller must pass the exact code so a UI cannot
    wipe a project by accident.
    """
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        raise ValueError("project not found")
    if confirm_code != project.code:
        raise PermissionError(
            f"confirmation code mismatch: expected the project code {project.code!r}"
        )
    audit(session, project_id, "project.deleted", "research_project", project_id,
          before={"code": project.code, "title": project.title}, actor="user", actor_kind="USER")
    session.delete(project)
    session.flush()
    return {"deleted": True, "code": project.code}
