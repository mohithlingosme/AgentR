"""Governed continuous improvement: frozen policy snapshots and human-decided change proposals.

Deterministic scoring weights are frozen inputs, not configuration. This module can **describe**
the active policy and record a proposed change with its evaluation evidence, and a named human
can approve or reject that proposal. Approval records a decision for a later code change; it does
not mutate a weight, a prompt or a verification rule at runtime.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.timeutils import utc_now
from legalresearch.services.projects import audit

CHANGE_KINDS = (
    "rubric_weight", "venue_weight", "verification_rule", "prompt", "model", "process",
)
#: Kinds that would alter a deterministic score if applied in code and therefore require a
#: completed evaluation run with zero regressions before a human may approve them.
EVALUATION_REQUIRED = frozenset({"rubric_weight", "venue_weight", "verification_rule"})


def policy_snapshot() -> dict:
    """The active deterministic policy, read from the live constants (never mutated here)."""
    from legalresearch.journals import discovery as journal_discovery
    from legalresearch.planning import topics as topic_service
    from legalresearch.services import readiness as readiness_service

    return {
        "topic_rubric": dict(topic_service.TOPIC_RUBRIC),
        "venue_weights": dict(journal_discovery.MATCH_WEIGHTS),
        "readiness_states": list(readiness_service.STATES),
        "readiness_checks_version": readiness_service.RUBRIC_VERSION,
        "never_claimed_by_venues": [
            "acceptance_rate", "impact_factor", "review_time",
            "indexing_membership", "guaranteed_publication", "editorial_interest",
        ],
        "change_rule": ("proposals are recorded and may be approved only by a named human; "
                        "approval never mutates scoring at runtime"),
    }


def policy_version() -> str:
    blob = json.dumps(policy_snapshot(), sort_keys=True, ensure_ascii=False)
    return "frozen-" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def _next_code(session: Session) -> str:
    count = int(session.query(models.ChangeProposal).count()) + 1
    return f"CHG-{count:04d}"


def propose_change(
    session: Session,
    *,
    kind: str,
    title: str,
    rationale: str = "",
    current_version: str = "",
    proposed_version: str = "",
    diff: dict | None = None,
    evaluation_run_id: int | None = None,
    proposed_by: str = "simplification_agent",
) -> models.ChangeProposal:
    """Record a proposal. Never changes policy; requires evaluation evidence for scoring kinds."""
    kind = str(kind or "").strip().lower()
    if kind not in CHANGE_KINDS:
        raise ValueError(f"kind must be one of {', '.join(CHANGE_KINDS)}")
    if not str(title or "").strip():
        raise ValueError("title is required")
    if not str(proposed_version or "").strip():
        raise ValueError("proposed_version is required (use semantic versioning, e.g. rubric-2)")
    run = None
    comparison: dict = {}
    if evaluation_run_id is not None:
        run = session.get(models.EvaluationRun, int(evaluation_run_id))
    if kind in EVALUATION_REQUIRED:
        if run is None or run.status != "COMPLETED":
            raise ValueError("this change kind requires a COMPLETED evaluation run")
        if run.failed:
            raise ValueError("the evaluation run has failures; a proposal cannot be approved on it")
        baseline = session.scalar(
            select(models.EvaluationRun)
            .where(models.EvaluationRun.id != run.id,
                   models.EvaluationRun.suite == run.suite,
                   models.EvaluationRun.status == "COMPLETED")
            .order_by(models.EvaluationRun.id.desc())
        )
        comparison = {
            "candidate_run": run.code, "candidate_score": float(run.score or 0.0),
            "candidate_failed": int(run.failed or 0),
            "baseline_run": baseline.code if baseline else None,
            "baseline_score": float(baseline.score or 0.0) if baseline else None,
            "delta_score": (round(float(run.score or 0.0) - float(baseline.score or 0.0), 4)
                            if baseline else None),
            "regressions": int(run.failed or 0),
        }
        if baseline is not None and float(run.score or 0.0) < float(baseline.score or 0.0):
            raise ValueError("candidate evaluation scored below its baseline; proposal refused")
    row = models.ChangeProposal(
        code=_next_code(session),
        kind=kind,
        title=" ".join(str(title).split())[:256],
        rationale=str(rationale or "")[:4000],
        current_version=str(current_version or policy_version())[:64],
        proposed_version=str(proposed_version).strip()[:64],
        diff=dict(diff or {}),
        evaluation_run_id=run.id if run is not None else None,
        evaluation_comparison=comparison,
        status="PROPOSED",
        proposed_by=str(proposed_by or "system")[:120],
    )
    session.add(row)
    session.flush()
    audit(session, None, "governance.change_proposed", "change_proposal", row.id,
          after={"code": row.code, "kind": kind, "proposed_version": row.proposed_version},
          actor=row.proposed_by, actor_kind="AGENT")
    return row


def change_row(row: models.ChangeProposal) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "kind": row.kind,
        "title": row.title,
        "rationale": row.rationale,
        "current_version": row.current_version,
        "proposed_version": row.proposed_version,
        "diff": dict(row.diff or {}),
        "evaluation_run_id": row.evaluation_run_id,
        "evaluation_comparison": dict(row.evaluation_comparison or {}),
        "status": row.status,
        "proposed_by": row.proposed_by,
        "approved_by": row.approved_by,
        "decided_at": row.decided_at.isoformat() if row.decided_at else "",
        "decision_note": row.decision_note,
        "applied_at_runtime": False,
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


def decide_change(
    session: Session,
    ident: str,
    *,
    approve: bool,
    actor: str,
    actor_kind: str = "AGENT",
    note: str = "",
) -> models.ChangeProposal:
    """Approve or reject a recorded proposal. Named humans only; never applies the diff."""
    if str(actor_kind).upper() != "USER" or not str(actor or "").strip():
        raise PermissionError("only a named human may approve or reject a change proposal")
    key = str(ident or "").strip()
    row = session.get(models.ChangeProposal, int(key)) if key.isdigit() else None
    if row is None:
        row = session.scalar(select(models.ChangeProposal).where(
            models.ChangeProposal.code == key))
    if row is None:
        raise LookupError(f"change proposal {ident} not found")
    if row.status != "PROPOSED":
        return row
    row.status = "APPROVED" if approve else "REJECTED"
    row.approved_by = str(actor)[:120]
    row.decided_at = utc_now()
    row.decision_note = str(note or "")[:2000]
    session.flush()
    audit(session, None, "governance.change_approved" if approve else "governance.change_rejected",
          "change_proposal", row.id,
          after={"code": row.code, "decided_by": row.approved_by,
                 "proposed_version": row.proposed_version},
          actor=row.approved_by, actor_kind="USER")
    return row


__all__ = [
    "CHANGE_KINDS", "EVALUATION_REQUIRED", "change_row", "decide_change",
    "policy_snapshot", "policy_version", "propose_change",
]
