"""Project lifecycle helpers and sequential record codes."""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.config import get_settings
from legalresearch.db import models
from legalresearch.db.models_queue import CLAIMED, QUEUED, RUNNING, WAITING_APPROVAL
from legalresearch.domain import identity as actor_rules
from legalresearch.domain import stages as stage_rules
from legalresearch.domain.enums import ApprovalGate, ApprovalState, StageId
from legalresearch.domain.timeutils import iso, utc_now
from legalresearch.services import queue as queue_service
from legalresearch.services import versioning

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


def set_stage(session: Session, project_id: int, stage: StageId | str, actor: str = "orchestrator",
              *, expected_stage: str = "", reason: str = "",
              actor_kind: str = "") -> dict:
    """Move a project to a named stage and return what that move means.

    Three things are enforced here rather than in a screen:

    * the target has to be one of the 16 documented stages, and a stage the platform does not know
      is an error rather than a value to store;
    * **the writer may name the stage it saw.** ``expected_stage`` is the version precondition that
      ``POST /projects/{ident}/stage`` carries from its body or its ``If-Match`` header. A researcher
      dragging a project forward while a pipeline step parks it elsewhere would otherwise have one of
      the two writes disappear without trace; now the loser gets ``StalePrecondition`` (409).
    * the move is **recorded as what it was**. ``stage_rules.classify_move`` names the stages a forward
      jump passed over, and that goes into the audit row, so a project sitting at case-law analysis
      with no screening step in its history is visible as a jump rather than reading as progress.

    Direction itself is not a gate: going back is routine research work and skipping ahead is what a
    single-step run against an existing corpus does. Both are allowed and both are described.
    """
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        return {}
    member = StageId.coerce(stage, None)
    if member is None:
        raise ValueError(f"unknown stage: {stage}")
    before = str(project.current_stage or "")
    versioning.check_state(before, expected_stage, resource="stage",
                           identity=str(project.code or project_id))
    move = stage_rules.classify_move(before, str(member))
    project.current_stage = member
    audit(session, project_id, "project.stage_set", "research_project", project_id,
          before={"stage": before},
          after={"stage": member.value, "move": move["kind"], "skipped_stages": move["skipped"],
                 "distance": move["distance"], "reason": reason[:500],
                 "expected_stage": str(expected_stage or "")},
          actor=actor, actor_kind=actor_kind or "SYSTEM")
    return move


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


#: The one canonical transition table for every approval gate: only a PENDING record moves, and
#: only to a final decision or EXPIRED. The terminal states never transition again.
APPROVAL_TRANSITIONS: dict[str, frozenset[str]] = {
    ApprovalState.NOT_REQUIRED.value: frozenset(),
    ApprovalState.PENDING.value: frozenset({
        ApprovalState.APPROVED.value, ApprovalState.REJECTED.value, ApprovalState.EXPIRED.value,
    }),
    ApprovalState.APPROVED.value: frozenset(),
    ApprovalState.REJECTED.value: frozenset(),
    ApprovalState.EXPIRED.value: frozenset(),
}


def approval_transitions(state: ApprovalState | str) -> frozenset[str]:
    """The states ``state`` may legally move to; empty for a terminal approval."""
    return APPROVAL_TRANSITIONS.get(str(getattr(state, "value", state) or "").upper(), frozenset())


def approval_subject_version(record: models.ApprovalRecord) -> str:
    """The object version this gate was raised against, if the request named one."""
    payload = dict(record.payload or {})
    for key in ("subject_version", "version"):
        value = payload.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def _validate_decision_binding(approval: models.ApprovalRecord, *,
                               expected_subject_version: str = "",
                               expected_scope: dict | None = None) -> None:
    """Refuse a decision that was formed against a different object version or scope."""
    want_version = str(expected_subject_version or "").strip()
    if want_version:
        actual_version = approval_subject_version(approval)
        if actual_version != want_version:
            raise versioning.StalePrecondition(
                resource="approval_subject", identity=approval.id,
                expected=want_version, actual=actual_version,
                detail=(f"approval {approval.id} was raised for object version "
                        f"{actual_version or 'unspecified'}, not {want_version}"))
    if expected_scope:
        scope = dict(approval.scope_json or {})
        mismatched = sorted(key for key, value in dict(expected_scope).items()
                            if scope.get(key) != value)
        if mismatched:
            raise versioning.StalePrecondition(
                resource="approval_scope", identity=approval.id,
                expected=json.dumps(dict(expected_scope), sort_keys=True, default=str),
                actual=json.dumps(scope, sort_keys=True, default=str),
                detail=(f"approval {approval.id} scope does not cover the decision's expected "
                        f"scope (mismatched: {', '.join(mismatched)})"),
                mismatched_keys=mismatched)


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
    expires_at: datetime | None = None,
    scope_json: dict | None = None,
) -> models.ApprovalRecord:
    """Open a human gate. Automated code can only ever create PENDING records.

    ``expires_at`` and ``scope_json`` let a caller bind the decision to one destination and one
    data category (LRAI-SEC-003); the decision still belongs to a named human. A pending request
    is reused only when the scope and task it was raised for are unchanged: silently returning a
    stale scope would let a decision meant for one object cover another.
    """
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
        if (existing.scope_json or {}) != (scope_json or {}):
            raise ValueError(
                f"a PENDING approval for {member.value} on {subject_type}:{subject_id} already "
                "exists with a different scope; decide or expire it before asking again")
        if existing.task_id is not None and task_id is not None and existing.task_id != task_id:
            raise ValueError(
                f"a PENDING approval for {member.value} on {subject_type}:{subject_id} already "
                "exists for a different task; decide or expire it before asking again")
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
        expires_at=expires_at,
        scope_json=scope_json,
    )
    session.add(approval)
    session.flush()
    audit(session, project_id, "approval.requested", "approval_record", approval.id,
          after={"gate": member.value, "subject": f"{subject_type}:{subject_id}",
                 "scope": scope_json or {},
                 "expires_at": expires_at.isoformat() if expires_at else None},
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
    expected_state: str = "",
    expected_subject_version: str = "",
    expected_scope: dict | None = None,
) -> models.ApprovalRecord:
    """Resolve a gate. Restricted to a named human actor by design.

    ``expected_state`` is an optional precondition for a caller that read the gate and wants to
    know its write applied to what it saw; a mismatch is a ``StalePrecondition`` (409), not a
    silent no-op. ``expected_subject_version`` and ``expected_scope`` bind the decision to the
    object version and scope the signer reviewed. Without a precondition, a gate that is already
    final keeps its first decision and returns it unchanged, which is what makes a retried click
    idempotent. A gate whose expiry passed is moved to EXPIRED and refused: it can never be
    approved late.

    The claim below is what makes that guarantee hold when two people sign at the same moment.
    Before it, both read ``PENDING``, both wrote, and the last commit replaced the first
    researcher's name while both audit rows survived.
    """
    approval = session.get(models.ApprovalRecord, approval_id)
    if approval is None:
        raise ValueError(f"approval {approval_id} not found")
    if actor_kind.upper() != "USER":
        raise PermissionError(
            "approval gates may only be resolved by a human actor; automated callers are refused"
        )
    if ApprovalGate.coerce(approval.gate, None) is None:
        raise ValueError(
            f"approval {approval_id} names an unrecognised gate {approval.gate!r}; refusing to "
            "resolve it (deny by default)")
    operator = str(getattr(get_settings(), "operator_name", "") or "")
    if not actor_rules.is_human_actor_name(decided_by, operator_name=operator):
        raise PermissionError(
            "approval gates may only be resolved by a named human actor; "
            f"{str(decided_by or '')!r} is not an accepted human signature")
    decided_by = actor_rules.canonical_actor_name(decided_by)
    versioning.check_state(approval.state, expected_state, resource="approval", identity=approval_id)
    _validate_decision_binding(approval, expected_subject_version=expected_subject_version,
                               expected_scope=expected_scope)
    current = str(getattr(approval.state, "value", approval.state) or "")
    target = ApprovalState.APPROVED if approve else ApprovalState.REJECTED
    if current in (ApprovalState.APPROVED.value, ApprovalState.REJECTED.value):
        return approval
    if current == ApprovalState.EXPIRED.value:
        raise versioning.ApprovalExpired(approval_id=approval.id,
                                         expired_at=iso(approval.expires_at) or "")
    if target.value not in approval_transitions(current):
        raise versioning.StalePrecondition(
            resource="approval", identity=approval_id,
            expected=str(expected_state or ApprovalState.PENDING.value), actual=current,
            detail=f"approval {approval_id} is {current}; {target.value} is not a legal transition")
    now = utc_now()
    expires = _as_utc(approval.expires_at)
    if expires is not None and expires <= now:
        expired_ok = versioning.claim_state(
            session, approval, field="state", from_states=(ApprovalState.PENDING,),
            values={"state": ApprovalState.EXPIRED, "decided_at": now,
                    "decision_note": "expired before a human decision"})
        if not expired_ok:
            refresh = str(approval.state or "")
            if refresh == ApprovalState.EXPIRED.value:
                raise versioning.ApprovalExpired(approval_id=approval.id,
                                                 expired_at=iso(approval.expires_at) or "")
            winner = dict(approval.payload or {})
            raise versioning.StalePrecondition(
                resource="approval", identity=approval_id,
                expected=ApprovalState.PENDING.value, actual=refresh,
                detail=f"the gate was decided as {refresh} by "
                       f"{winner.get('decided_by_name') or 'another signer'} while this decision was in flight",
                decided_by=str(winner.get("decided_by_name") or ""),
                decided_at=(approval.decided_at.isoformat() if approval.decided_at else ""))
        audit(session, approval.project_id, "approval.expired", "approval_record", approval.id,
              after={"gate": str(approval.gate), "expired_at": iso(approval.expires_at),
                     "attempted_by": str(decided_by or "")[:200], "decision": target.value},
              actor="system", actor_kind="SYSTEM")
        session.flush()
        # A refusal is raised as an exception, which makes the request dependency roll back its
        # transaction. The EXPIRED transition and its audit row are therefore committed on their
        # own first, so the recorded expiry (and the block it proves) cannot be rolled away.
        session.commit()
        raise versioning.ApprovalExpired(approval_id=approval.id,
                                         expired_at=iso(approval.expires_at) or "")
    if not versioning.claim_state(session, approval, field="state",
                                  from_states=(ApprovalState.PENDING,),
                                  values={"state": target, "decided_at": now}):
        # The gate was PENDING when this caller looked and was final by the time it wrote. That is
        # not a replay of a settled decision (200, nothing changed) — it is a lost race, and saying
        # so is the only way this signer learns their name never reached the record.
        winner = dict(approval.payload or {})
        raise versioning.StalePrecondition(
            resource="approval", identity=approval_id, expected=ApprovalState.PENDING.value,
            actual=str(approval.state),
            detail=f"the gate was decided as {approval.state} by "
                   f"{winner.get('decided_by_name') or 'another signer'} while this decision was in flight",
            decided_by=str(winner.get("decided_by_name") or ""),
            decided_at=(approval.decided_at.isoformat() if approval.decided_at else ""))
    approval.state = target
    approval.decided_at = now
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
    if approval.consumed_at is not None:
        return None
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
        .order_by(models.RunQueue.id.desc()).limit(1))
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

    active = session.scalar(
        select(models.RunQueue)
        .where(models.RunQueue.project_id == approval.project_id,
               models.RunQueue.step_code == step_code,
               models.RunQueue.state.in_((QUEUED, CLAIMED, RUNNING)))
        .order_by(models.RunQueue.id.desc()).limit(1))
    if active is not None:
        # The successor is already scheduled (for example a queued retry). Consume the approval
        # and record the decision on that row rather than scheduling duplicate work.
        session.add(models.RunEvent(run_queue_id=active.id,
                                    project_id=approval.project_id,
                                    kind="gate_decided",
                                    detail_json={**detail, "reused_active": True}))
        approval.consumed_at = now
        session.flush()
        return int(active.id)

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
    """Resolve the other PENDING requests that ask for the *same* gate. Returns how many this call moved.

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
    moved = 0
    for row in siblings:
        if not versioning.claim_state(session, row, field="state",
                                      from_states=(ApprovalState.PENDING,),
                                      values={"state": ApprovalState.APPROVED if approve
                                              else ApprovalState.REJECTED, "decided_at": utc_now()}):
            continue  # this sibling was decided on its own; the audit row below is not ours to write
        moved += 1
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
        if approve:
            handoff_approved_step(session, row, decided_by=decided_by)
    return moved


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
    now = utc_now()
    stmt = select(models.ApprovalRecord.id, models.ApprovalRecord.expires_at).where(
        models.ApprovalRecord.project_id == project_id,
        models.ApprovalRecord.gate == member,
        models.ApprovalRecord.state == ApprovalState.APPROVED,
    )
    if subject_type:
        stmt = stmt.where(models.ApprovalRecord.subject_type == subject_type)
    if subject_id != "":
        stmt = stmt.where(models.ApprovalRecord.subject_id == str(subject_id))
    for row_id, expires_at in session.execute(stmt):
        expires = _as_utc(expires_at)
        if expires is not None and expires <= now:
            continue
        return row_id is not None
    return False


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def approval_version(record: models.ApprovalRecord) -> str:
    """A stable version string for the record's current state; changes when it is updated."""
    stamp = _as_utc(record.updated_at) or _as_utc(record.decided_at) or utc_now()
    return f"APR-{record.id}-R{int(stamp.timestamp())}"


def find_approved(session: Session, project_id: int, gate: ApprovalGate | str, *,
                  subject_type: str = "", subject_id: object = "",
                  destination: str = "", category: str = "",
                  require_scope: bool = False) -> models.ApprovalRecord | None:
    """Return the newest *valid* APPROVED record for the request, or ``None``.

    Unlike :func:`is_approved`, this enforces expiry, destination binding and data category when
    asked, which is what an external transfer needs: a stale or differently-scoped approval is not
    a valid consent for this transfer.
    """
    member = ApprovalGate.coerce(gate, None)
    if member is None:
        return None
    stmt = select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == project_id,
        models.ApprovalRecord.gate == member,
        models.ApprovalRecord.state == ApprovalState.APPROVED,
    )
    if subject_type:
        stmt = stmt.where(models.ApprovalRecord.subject_type == subject_type)
    if subject_id != "":
        stmt = stmt.where(models.ApprovalRecord.subject_id == str(subject_id))
    stmt = stmt.order_by(models.ApprovalRecord.decided_at.desc(), models.ApprovalRecord.id.desc())
    now = utc_now()
    for row in session.scalars(stmt):
        expires = _as_utc(row.expires_at)
        if expires is not None and expires <= now:
            continue
        if row.consumed_at is not None:
            continue
        if require_scope:
            scope = dict(row.scope_json or {})
            if destination and scope.get("destination") != destination:
                continue
            if category and category not in (scope.get("categories") or []):
                continue
        return row
    return None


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
