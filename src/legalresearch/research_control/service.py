"""ARCS persistence: versioned Research Charter, iterations, change requests and stale marks."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.db.models_growth import (
    ITERATION_OUTCOMES,
)
from legalresearch.domain.timeutils import utc_now
from legalresearch.opportunities.service import _event

#: Fields whose change alters the research promise, so a person must approve the new version.
MATERIAL_FIELDS: tuple[str, ...] = (
    "research_question", "scope", "jurisdictions", "comparators", "methods", "data_plan",
    "population_or_corpus", "ethics", "deliverables", "budget_inr", "timeline",
    "target_venue", "stop_rules", "authorship", "funding", "conflicts",
)
DEFAULT_CHARTER_FIELDS: dict[str, Any] = {
    "research_question": "", "scope": "", "jurisdictions": [], "comparators": [],
    "methods": [], "data_plan": "", "population_or_corpus": "", "ethics": "",
    "deliverables": [], "budget_inr": 0.0, "timeline": "", "target_venue": "",
    "stop_rules": [], "authorship": "", "funding": "", "conflicts": "", "notes": "",
}


class ControlRefused(PermissionError):
    """A machine-shaped actor attempted a human-only charter or change decision."""


class ControlError(ValueError):
    pass


def _require_human(actor: str, actor_kind: str) -> None:
    if not str(actor or "").strip() or str(actor_kind).upper() != "USER":
        raise ControlRefused("this action needs a named human actor; machines cannot approve a charter")


def material_changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    return sorted(k for k in MATERIAL_FIELDS if (old or {}).get(k) != (new or {}).get(k))


def changed_fields(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    return sorted(k for k in (set(old or {}) | set(new or {}))
                  if (old or {}).get(k) != (new or {}).get(k))


def _latest(session: Session, project_id: int) -> models.ResearchCharterVersion | None:
    return session.scalar(
        select(models.ResearchCharterVersion)
        .where(models.ResearchCharterVersion.project_id == project_id)
        .order_by(models.ResearchCharterVersion.version.desc()))


def charter_view(row: models.ResearchCharterVersion) -> dict[str, Any]:
    return {"id": row.id, "project_id": row.project_id, "version": row.version,
            "fields": row.fields, "material_changes": row.material_changes,
            "change_reason": row.change_reason, "state": row.state,
            "approved_by": row.approved_by, "approved_by_kind": row.approved_by_kind,
            "approved_at": row.approved_at, "approval_note": row.approval_note,
            "created_by": row.created_by, "created_at": row.created_at}


def ensure_charter(
    session: Session,
    project_id: int,
    *,
    candidate: models.ResearchCandidate | None = None,
    actor: str = "",
    actor_kind: str = "USER",
) -> models.ResearchCharterVersion:
    existing = _latest(session, project_id)
    if existing is not None:
        return existing
    fields = dict(DEFAULT_CHARTER_FIELDS)
    if candidate is not None:
        fields.update({
            "research_question": candidate.research_question or candidate.title,
            "scope": candidate.problem_statement,
            "jurisdictions": [candidate.jurisdiction] if candidate.jurisdiction else [],
            "methods": [candidate.methodology_hint] if candidate.methodology_hint else [],
        })
    row = models.ResearchCharterVersion(
        project_id=project_id, version=1, fields=fields, material_changes=[],
        change_reason="initial charter draft created when the candidate was committed",
        state="DRAFT", created_by=actor[:120],
        created_by_kind=actor_kind if actor_kind in ("USER", "AGENT", "SYSTEM") else "USER",
    )
    session.add(row)
    session.flush()
    return row


def propose_charter_version(
    session: Session,
    project_id: int,
    fields: dict[str, Any],
    *,
    actor: str,
    actor_kind: str,
    reason: str = "",
    affected_outputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write a new charter version. Material changes stay PENDING_APPROVAL until a human signs."""
    project = session.get(models.ResearchProject, project_id)
    if project is None:
        raise ControlError(f"project {project_id} does not exist")
    latest = _latest(session, project_id)
    base = dict(DEFAULT_CHARTER_FIELDS)
    if latest is not None:
        base.update(latest.fields or {})
    unknown = sorted(set(fields) - set(DEFAULT_CHARTER_FIELDS))
    if unknown:
        raise ControlError(f"unknown charter field(s): {', '.join(unknown)}")
    merged = {**base, **fields}
    material = material_changes(latest.fields if latest else DEFAULT_CHARTER_FIELDS, merged)
    changed = changed_fields(latest.fields if latest else DEFAULT_CHARTER_FIELDS, merged)
    version = (latest.version if latest else 0) + 1
    is_human = bool(str(actor or "").strip()) and str(actor_kind).upper() == "USER"
    # Material changes always need an explicit approval call; non-material edits by a human apply.
    state = "PENDING_APPROVAL" if (material or not is_human) else "APPROVED"
    row = models.ResearchCharterVersion(
        project_id=project_id, version=version, fields=merged, material_changes=material,
        change_reason=reason[:2000], state=state,
        approved_by=actor[:120] if state == "APPROVED" else "",
        approved_by_kind="USER" if state == "APPROVED" else "",
        approved_at=utc_now() if state == "APPROVED" else None,
        created_by=actor[:120], created_by_kind=str(actor_kind).upper() or "USER",
    )
    session.add(row)
    session.flush()
    if state == "APPROVED":
        _supersede_other_versions(session, project_id, row.id)
    session.flush()
    _event(session, project_id=project_id, event_type="CHARTER_VERSION_PROPOSED",
           from_state=latest.state if latest else "", to_state=state, actor=actor,
           actor_kind=str(actor_kind).upper(),
           detail={"version": version, "material_changes": material,
                   "changed_fields": changed, "reason": reason[:300]})
    stale: list[dict[str, Any]] = []
    if state == "APPROVED" and material and affected_outputs:
        stale = mark_stale(session, project_id, affected_outputs=affected_outputs,
                           reason=f"charter v{version} changed {', '.join(material)}",
                           actor=actor, actor_kind="USER", change_request_id=None)
    return {"charter": charter_view(row), "material_changes": material,
            "changed_fields": changed, "requires_human_approval": state == "PENDING_APPROVAL",
            "stale_outputs": stale}


def _supersede_other_versions(session: Session, project_id: int, keep_id: int) -> None:
    rows = session.scalars(select(models.ResearchCharterVersion).where(
        models.ResearchCharterVersion.project_id == project_id,
        models.ResearchCharterVersion.id != keep_id,
        models.ResearchCharterVersion.state == "APPROVED")).all()
    for row in rows:
        row.state = "SUPERSEDED"


def approve_charter(
    session: Session,
    version_id: int,
    *,
    actor: str,
    actor_kind: str,
    note: str = "",
    affected_outputs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    _require_human(actor, actor_kind)
    row = session.get(models.ResearchCharterVersion, version_id)
    if row is None:
        raise ControlError(f"charter version {version_id} does not exist")
    if row.state == "APPROVED":
        return {"charter": charter_view(row), "stale_outputs": [], "already_approved": True}
    if row.state not in ("DRAFT", "PENDING_APPROVAL"):
        raise ControlError(f"charter version in state {row.state} cannot be approved")
    previous_state = row.state
    row.state = "APPROVED"
    row.approved_by = actor[:120]
    row.approved_by_kind = "USER"
    row.approved_at = utc_now()
    row.approval_note = note[:2000]
    _supersede_other_versions(session, row.project_id, row.id)
    session.flush()
    _event(session, project_id=row.project_id, event_type="CHARTER_APPROVED",
           from_state=previous_state, to_state="APPROVED", actor=actor, actor_kind="USER",
           detail={"version": row.version, "material_changes": row.material_changes,
                   "note": note[:300]})
    stale: list[dict[str, Any]] = []
    if row.material_changes and affected_outputs:
        stale = mark_stale(
            session, row.project_id, affected_outputs=affected_outputs,
            reason=f"approved charter v{row.version} changed {', '.join(row.material_changes)}",
            actor=actor, actor_kind="USER", change_request_id=None)
    else:
        # Any output already listed as affected on a material change is marked stale by type.
        stale = mark_stale(
            session, row.project_id,
            affected_outputs=[{"output_type": t, "output_ref": "all"}
                              for t in ("manuscript_section", "synthesis", "export_artifact")]
            if row.material_changes else [],
            reason=f"approved charter v{row.version} changed {', '.join(row.material_changes)}",
            actor=actor, actor_kind="USER", change_request_id=None)
    return {"charter": charter_view(row), "stale_outputs": stale, "already_approved": False}


def approved_charter(session: Session, project_id: int) -> models.ResearchCharterVersion | None:
    return session.scalar(
        select(models.ResearchCharterVersion).where(
            models.ResearchCharterVersion.project_id == project_id,
            models.ResearchCharterVersion.state == "APPROVED")
        .order_by(models.ResearchCharterVersion.version.desc()))


# --------------------------------------------------------------------------- iterations


def iteration_view(row: models.ResearchIteration) -> dict[str, Any]:
    return {"id": row.id, "project_id": row.project_id,
            "charter_version_id": row.charter_version_id, "iteration_no": row.iteration_no,
            "objective": row.objective, "research_question_ref": row.research_question_ref,
            "methods": row.methods, "status": row.status, "outcome": row.outcome,
            "outcome_reason": row.outcome_reason, "findings": row.findings,
            "open_issues": row.open_issues, "evidence_count": row.evidence_count,
            "started_at": row.started_at, "completed_at": row.completed_at,
            "created_by": row.created_by, "created_at": row.created_at}


def start_iteration(
    session: Session, project_id: int, payload: dict[str, Any], *, actor: str = ""
) -> models.ResearchIteration:
    if session.get(models.ResearchProject, project_id) is None:
        raise ControlError(f"project {project_id} does not exist")
    charter = approved_charter(session, project_id)
    if charter is None:
        raise ControlError("no approved charter exists; the protocol gate must be approved by a "
                           "named human before a research iteration can start")
    latest = session.scalar(
        select(models.ResearchIteration)
        .where(models.ResearchIteration.project_id == project_id)
        .order_by(models.ResearchIteration.iteration_no.desc()))
    row = models.ResearchIteration(
        project_id=project_id, charter_version_id=charter.id,
        iteration_no=(latest.iteration_no if latest else 0) + 1,
        objective=str(payload.get("objective") or ""),
        research_question_ref=str(payload.get("research_question_ref") or ""),
        methods=list(payload.get("methods") or []),
        status="RUNNING", started_at=utc_now(), created_by=actor[:120],
    )
    session.add(row)
    session.flush()
    _event(session, project_id=project_id, event_type="ITERATION_STARTED", to_state="RUNNING",
           actor=actor, detail={"iteration_no": row.iteration_no, "charter_version": charter.version})
    return row


def complete_iteration(
    session: Session, iteration_id: int, payload: dict[str, Any], *, actor: str = ""
) -> dict[str, Any]:
    row = session.get(models.ResearchIteration, iteration_id)
    if row is None:
        raise ControlError(f"iteration {iteration_id} does not exist")
    if row.status == "COMPLETE":
        raise ControlError("iteration is already complete")
    outcome = str(payload.get("outcome") or "").upper()
    if outcome not in ITERATION_OUTCOMES:
        raise ControlError(f"outcome must be one of {', '.join(ITERATION_OUTCOMES)}")
    row.outcome = outcome
    row.outcome_reason = str(payload.get("outcome_reason") or "")[:2000]
    row.findings = list(payload.get("findings") or [])
    row.open_issues = list(payload.get("open_issues") or [])
    row.evidence_count = int(payload.get("evidence_count") or 0)
    row.status = "COMPLETE"
    row.completed_at = utc_now()
    session.flush()
    follow_up: dict[str, Any] | None = None
    if outcome in ("CHANGE_REVIEW_REQUIRED", "REFRAME_MINOR"):
        follow_up = create_change_request(
            session, row.project_id,
            {
                "change_type": outcome,
                "description": row.outcome_reason or f"iteration {row.iteration_no} outcome {outcome}",
                "material": outcome == "CHANGE_REVIEW_REQUIRED",
                "affected_outputs": payload.get("affected_outputs") or [],
                "charter_version_id": row.charter_version_id,
                "iteration_id": row.id,
            },
            actor=actor, actor_kind="AGENT" if not actor else "USER",
        )
    _event(session, project_id=row.project_id, event_type="ITERATION_COMPLETED",
           from_state="RUNNING", to_state="COMPLETE", actor=actor,
           detail={"iteration_no": row.iteration_no, "outcome": outcome})
    return {"iteration": iteration_view(row), "change_request": follow_up}


# --------------------------------------------------------------------------- change requests


def change_request_view(row: models.ResearchChangeRequest) -> dict[str, Any]:
    return {"id": row.id, "project_id": row.project_id,
            "charter_version_id": row.charter_version_id, "iteration_id": row.iteration_id,
            "change_type": row.change_type, "description": row.description,
            "material": row.material, "affected_outputs": row.affected_outputs,
            "status": row.status, "requested_by": row.requested_by,
            "requested_by_kind": row.requested_by_kind, "decided_by": row.decided_by,
            "decided_by_kind": row.decided_by_kind, "decided_at": row.decided_at,
            "decision_note": row.decision_note, "created_at": row.created_at}


def create_change_request(
    session: Session, project_id: int, payload: dict[str, Any], *, actor: str = "",
    actor_kind: str = "USER",
) -> dict[str, Any]:
    if session.get(models.ResearchProject, project_id) is None:
        raise ControlError(f"project {project_id} does not exist")
    description = str(payload.get("description") or "").strip()
    if not description:
        raise ControlError("a change request needs a description")
    row = models.ResearchChangeRequest(
        project_id=project_id,
        charter_version_id=payload.get("charter_version_id"),
        iteration_id=payload.get("iteration_id"),
        change_type=str(payload.get("change_type") or "scope_change")[:48],
        description=description[:4000],
        material=bool(payload.get("material", True)),
        affected_outputs=list(payload.get("affected_outputs") or []),
        status="PENDING", requested_by=actor[:120],
        requested_by_kind=str(actor_kind or "USER").upper(),
    )
    session.add(row)
    session.flush()
    _event(session, project_id=project_id, event_type="CHANGE_REQUESTED", to_state="PENDING",
           actor=actor, actor_kind=row.requested_by_kind,
           detail={"change_request_id": row.id, "material": row.material})
    return change_request_view(row)


def decide_change_request(
    session: Session, request_id: int, payload: dict[str, Any], *, actor: str, actor_kind: str
) -> dict[str, Any]:
    """A human approves or rejects a change. Approval never deletes work; it marks it stale."""
    _require_human(actor, actor_kind)
    row = session.get(models.ResearchChangeRequest, request_id)
    if row is None:
        raise ControlError(f"change request {request_id} does not exist")
    if row.status != "PENDING":
        raise ControlError(f"change request is already {row.status}")
    decision = str(payload.get("decision") or "").upper()
    if decision not in ("APPROVED", "REJECTED", "WITHDRAWN"):
        raise ControlError("decision must be APPROVED, REJECTED or WITHDRAWN")
    row.status = decision
    row.decided_by = actor[:120]
    row.decided_by_kind = "USER"
    row.decided_at = utc_now()
    row.decision_note = str(payload.get("note") or "")[:2000]
    stale: list[dict[str, Any]] = []
    charter: dict[str, Any] | None = None
    if decision == "APPROVED":
        affected = list(payload.get("affected_outputs") or row.affected_outputs or [])
        if row.material and not affected:
            affected = [{"output_type": t, "output_ref": "all"}
                        for t in ("manuscript_section", "synthesis", "export_artifact")]
        if affected:
            stale = mark_stale(session, row.project_id, affected_outputs=affected,
                               reason=f"approved change request #{row.id}: {row.description[:200]}",
                               actor=actor, actor_kind="USER", change_request_id=row.id)
        new_fields = payload.get("new_charter_fields")
        if isinstance(new_fields, dict) and new_fields:
            proposal = propose_charter_version(
                session, row.project_id, new_fields, actor=actor, actor_kind="USER",
                reason=f"approved change request #{row.id}: {row.description[:200]}",
                affected_outputs=None,
            )
            approved = approve_charter(
                session, proposal["charter"]["id"], actor=actor, actor_kind="USER",
                note=f"change request #{row.id}", affected_outputs=affected or None)
            charter = approved["charter"]
    session.flush()
    _event(session, project_id=row.project_id, event_type="CHANGE_DECIDED",
           from_state="PENDING", to_state=decision, actor=actor, actor_kind="USER",
           detail={"change_request_id": row.id, "stale_count": len(stale)})
    return {"change_request": change_request_view(row), "stale_outputs": stale,
            "charter": charter}


def mark_stale(
    session: Session,
    project_id: int,
    *,
    affected_outputs: list[dict[str, Any]],
    reason: str,
    actor: str,
    actor_kind: str,
    change_request_id: int | None,
) -> list[dict[str, Any]]:
    """Mark outputs stale without touching the outputs themselves. Re-marking an already stale
    output is a no-op so the record stays readable."""
    out: list[dict[str, Any]] = []
    for item in affected_outputs:
        output_type = str(item.get("output_type") or item.get("type") or "output")[:48]
        output_ref = str(item.get("output_ref") or item.get("ref") or "all")[:256]
        output_id = item.get("output_id")
        existing = session.scalar(select(models.StaleOutputMark).where(
            models.StaleOutputMark.project_id == project_id,
            models.StaleOutputMark.output_type == output_type,
            models.StaleOutputMark.output_ref == output_ref,
            models.StaleOutputMark.output_id == output_id if output_id is not None
            else models.StaleOutputMark.output_id.is_(None),
            models.StaleOutputMark.cleared_at.is_(None),
        ))
        if existing is not None:
            out.append(stale_view(existing))
            continue
        mark = models.StaleOutputMark(
            project_id=project_id, change_request_id=change_request_id,
            output_type=output_type, output_id=output_id, output_ref=output_ref,
            reason=reason[:1000], marked_by=actor[:120], marked_at=utc_now(),
        )
        session.add(mark)
        session.flush()
        out.append(stale_view(mark))
    return out


def stale_view(row: models.StaleOutputMark) -> dict[str, Any]:
    return {"id": row.id, "project_id": row.project_id,
            "change_request_id": row.change_request_id, "output_type": row.output_type,
            "output_id": row.output_id, "output_ref": row.output_ref, "reason": row.reason,
            "marked_by": row.marked_by, "marked_at": row.marked_at,
            "cleared_by": row.cleared_by, "cleared_at": row.cleared_at,
            "active": row.cleared_at is None}


def clear_stale(session: Session, mark_id: int, *, actor: str, actor_kind: str, note: str = ""
                ) -> dict[str, Any]:
    _require_human(actor, actor_kind)
    row = session.get(models.StaleOutputMark, mark_id)
    if row is None:
        raise ControlError(f"stale mark {mark_id} does not exist")
    row.cleared_by = actor[:120]
    row.cleared_at = utc_now()
    row.note = note[:1000]
    session.flush()
    return stale_view(row)


def active_stale_marks(session: Session, project_id: int) -> list[dict[str, Any]]:
    rows = session.scalars(select(models.StaleOutputMark).where(
        models.StaleOutputMark.project_id == project_id,
        models.StaleOutputMark.cleared_at.is_(None))).all()
    return [stale_view(r) for r in rows]
