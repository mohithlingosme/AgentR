"""Unified gate packets and first-class evidence-review records.

One gate decision should need one read. ``build_packet`` assembles, from stored rows only, what a
named human is being asked to decide: the gate and its effect, the versions of every artefact the
decision touches, the evidence ledger with a content hash, the unknowns that remain, any recorded
evidence review (with a stale flag when the ledger changed after it), and the history of earlier
decisions on the same gate.

``record_evidence_review`` writes an immutable ``EvidenceReviewRecord`` tied to the ledger hash.
It records that a person read the ledger; it verifies no claim, approves no gate and edits nothing.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, VerificationStatus
from legalresearch.domain.gates import GATE_EFFECTS
from legalresearch.domain.timeutils import utc_now
from legalresearch.services.projects import audit

PACKET_VERSION = "gate-packet-1"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def ledger_snapshot(session: Session, project_id: int) -> dict:
    """Canonical evidence state used for hashing, export and stale-review detection."""
    from legalresearch.evidence import ledger as ledger_service
    from legalresearch.legal import statutes as statute_service

    claims = list(session.scalars(
        select(models.ExtractedClaim)
        .where(models.ExtractedClaim.project_id == project_id)
        .order_by(models.ExtractedClaim.code)).all())
    claim_rows = []
    verified_states = {VerificationStatus.VERIFIED.value,
                       VerificationStatus.PARTIALLY_VERIFIED.value}
    missing_evidence: list[str] = []
    for claim in claims:
        summary = ledger_service.support_summary(session, claim.id)
        if summary.supporting == 0:
            missing_evidence.append(claim.code)
        claim_rows.append({
            "code": claim.code,
            "claim_text": claim.claim_text,
            "verification_status": str(claim.verification_status),
            "reviewer_status": str(claim.reviewer_status),
            "needs_pinpoint": bool(claim.needs_pinpoint),
            "supporting": summary.supporting,
            "contradicting": summary.contradicting,
            "contextual": summary.contextual,
        })
    try:
        unconfirmed = statute_service.unconfirmed_authorities(session, project_id)
    except Exception as exc:
        unconfirmed = [{"code": "", "error": str(exc)}]
    authorities = list(session.scalars(
        select(models.LegalAuthority)
        .where(models.LegalAuthority.project_id == project_id)
        .order_by(models.LegalAuthority.code)).all())
    authority_rows = [{
        "code": a.code,
        "full_citation": a.full_citation,
        "legal_status": str(getattr(a, "legal_status", "") or ""),
        "verification_status": str(getattr(a, "verification_status", "") or ""),
        "official_url": getattr(a, "official_url", "") or "",
        "verified_at": str(getattr(a, "verified_at", "") or ""),
    } for a in authorities]
    rows = ledger_service.ledger_rows(session, project_id)
    link_rows = [{
        "claim_id": r.get("claim_id", ""),
        "source_code": r.get("source_code", ""),
        "relation": r.get("relation", ""),
        "pinpoint": r.get("pinpoint", ""),
        "quote_provenance": r.get("quote_provenance", ""),
        "published_or_notified_on": r.get("published_or_notified_on", ""),
        "legal_status": r.get("legal_status", ""),
        "claim_verification_status": r.get("claim_verification_status", ""),
        "evidence_verification_status": r.get("evidence_verification_status", ""),
    } for r in rows]
    payload = {
        "claims": claim_rows,
        "links": link_rows,
        "authorities": authority_rows,
        "unconfirmed_authorities": sorted(str(u.get("code") or "") for u in unconfirmed),
    }
    return {
        "hash": _hash(payload),
        "claims_count": len(claims),
        "claims_verified": sum(1 for c in claims
                               if str(c.verification_status) in verified_states),
        "claims_missing_evidence": missing_evidence,
        "unconfirmed_authorities": unconfirmed,
        "authorities_count": len(authorities),
        "links_count": len(link_rows),
        "payload": payload,
    }


def _ledger_hash(session: Session, project_id: int) -> str:
    return ledger_snapshot(session, project_id)["hash"]


def record_evidence_review(
    session: Session,
    project: models.ResearchProject,
    *,
    actor: str,
    actor_kind: str = "AGENT",
    note: str = "",
) -> models.EvidenceReviewRecord:
    if str(actor_kind).upper() != "USER" or not str(actor or "").strip():
        raise PermissionError("recording an evidence review requires a named human actor")
    snap = ledger_snapshot(session, project.id)
    row = models.EvidenceReviewRecord(
        project_id=project.id,
        actor=str(actor)[:120],
        actor_kind="USER",
        note=str(note or "")[:2000],
        ledger_hash=snap["hash"],
        ledger_snapshot={
            "hash": snap["hash"],
            "claims_count": snap["claims_count"],
            "claims_verified": snap["claims_verified"],
            "claims_without_evidence": snap["claims_missing_evidence"],
            "authorities_count": snap["authorities_count"],
            "unconfirmed_authorities": snap["unconfirmed_authorities"],
            "links_count": snap["links_count"],
        },
    )
    session.add(row)
    session.flush()
    audit(session, project.id, "evidence.review_recorded", "evidence_review", row.id,
          after={"decided_by": actor, "ledger_hash": row.ledger_hash,
                 "note": str(note or "")[:400]},
          actor=str(actor), actor_kind="USER")
    return row


def review_row(row: models.EvidenceReviewRecord | None, current_hash: str = "") -> dict:
    if row is None:
        return {"recorded": False, "latest": None, "stale": None,
                "note": "no evidence review has been recorded for this project"}
    return {
        "recorded": True,
        "latest": {
            "id": row.id,
            "actor": row.actor,
            "note": row.note,
            "ledger_hash": row.ledger_hash,
            "snapshot": dict(row.ledger_snapshot or {}),
            "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else "",
        },
        "current_ledger_hash": current_hash,
        "stale": bool(current_hash and row.ledger_hash != current_hash),
        "stale_note": ("the ledger changed after this review; the review covers an earlier state"
                       if current_hash and row.ledger_hash != current_hash else ""),
    }


def latest_review(session: Session, project_id: int) -> models.EvidenceReviewRecord | None:
    return session.scalar(
        select(models.EvidenceReviewRecord)
        .where(models.EvidenceReviewRecord.project_id == project_id)
        .order_by(models.EvidenceReviewRecord.id.desc()).limit(1))


def evidence_review_status(session: Session, project: models.ResearchProject) -> dict:
    snap = ledger_snapshot(session, project.id)
    return review_row(latest_review(session, project.id), snap["hash"])


def _iso(value: Any) -> str:
    if value is None:
        return ""
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _history(session: Session, project_id: int, gate: str, limit: int = 12) -> list[dict]:
    rows = session.scalars(
        select(models.ApprovalRecord)
        .where(models.ApprovalRecord.project_id == project_id,
               models.ApprovalRecord.gate == gate)
        .order_by(models.ApprovalRecord.id.desc()).limit(limit)).all()
    out = []
    for r in rows:
        payload = dict(r.payload or {})
        out.append({
            "id": r.id,
            "state": str(r.state),
            "title": r.title,
            "decided_by": payload.get("decided_by_name") or payload.get("decided_by") or "",
            "decided_by_kind": payload.get("decided_by_kind") or "",
            "decided_at": _iso(r.decided_at),
            "requested_by": r.requested_by,
            "decision_note": r.decision_note,
            "created_at": _iso(r.created_at),
        })
    return out


def _artifact_versions(session: Session, project: models.ResearchProject) -> dict:
    pid = project.id
    overrides = dict(project.settings_overrides or {})
    questions = list(session.scalars(
        select(models.ResearchQuestion)
        .where(models.ResearchQuestion.project_id == pid)
        .order_by(models.ResearchQuestion.id)).all())
    topics = list(session.scalars(
        select(models.TopicCandidate)
        .where(models.TopicCandidate.project_id == pid)
        .order_by(models.TopicCandidate.composite.desc(), models.TopicCandidate.id)).all())
    protocol = session.scalar(
        select(models.ResearchProtocol)
        .where(models.ResearchProtocol.project_id == pid)
        .order_by(models.ResearchProtocol.id.desc()).limit(1))
    manuscript = session.scalar(
        select(models.ManuscriptVersion)
        .where(models.ManuscriptVersion.project_id == pid)
        .order_by(models.ManuscriptVersion.version.desc(),
                  models.ManuscriptVersion.id.desc()).limit(1))
    journal = session.scalar(
        select(models.Journal)
        .where(models.Journal.project_id == pid,
               models.Journal.selected_for_submission.is_(True))
        .order_by(models.Journal.id.desc()).limit(1))
    readiness = session.scalar(
        select(models.ReadinessAssessment)
        .where(models.ReadinessAssessment.project_id == pid)
        .order_by(models.ReadinessAssessment.version.desc()).limit(1))
    submission = session.scalar(
        select(models.PublicationSubmission)
        .where(models.PublicationSubmission.project_id == pid)
        .order_by(models.PublicationSubmission.id.desc()).limit(1))
    return {
        "topics": {
            "count": len(topics),
            "approved": [t.code for t in topics if str(t.status) == "APPROVED"],
            "rejected": sum(1 for t in topics if str(t.status) == "REJECTED"),
        },
        "questions": [q.code for q in questions],
        "thesis_state": str(project.thesis_state or ""),
        "protocol": None if protocol is None else {
            "id": protocol.id, "code": protocol.code, "version": int(protocol.version or 0),
            "state": str(protocol.state),
            "missing_fields": list(protocol.missing_fields or []),
        },
        "manuscript": None if manuscript is None else {
            "id": manuscript.id, "version": int(manuscript.version or 0),
            "title": manuscript.title, "status": str(manuscript.status),
            "approval_state": str(manuscript.approval_state or ""),
            "word_count": int(manuscript.word_count or 0),
            "has_integrity_report": bool(manuscript.integrity_report),
        },
        "journal": None if journal is None else {
            "id": journal.id, "code": journal.code, "title": journal.title,
            "legitimacy_state": str(journal.legitimacy_state or ""),
            "last_checked_at": _iso(journal.last_checked_at),
        },
        "readiness": None if readiness is None else {
            "id": readiness.id, "version": int(readiness.version or 0),
            "state": readiness.state, "human_approved": bool(readiness.human_approved),
            "advisory_score": float(readiness.advisory_score or 0.0),
        },
        "submission_package": None if submission is None else {
            "id": submission.id, "code": submission.code,
            "package_path": submission.package_path, "status": str(submission.status),
        },
        "directed_flow": {
            "current_phase": (overrides.get("directed_flow") or {}).get("phase")
            or ((overrides.get("directed_flow") or {}).get("current_phase")),
            "evidence_reviewed_by": (overrides.get("directed_flow") or {}).get(
                "evidence_reviewed_by", ""),
        },
    }


def build_packet(
    session: Session,
    project: models.ResearchProject,
    *,
    approval: models.ApprovalRecord | None = None,
    gate: str | None = None,
) -> dict:
    """Assemble one gate's evidence packet. Reads only; writes nothing."""

    gate_value = str(gate or (approval.gate if approval is not None else "") or "").upper()
    if approval is None and gate_value:
        approval = session.scalar(
            select(models.ApprovalRecord)
            .where(models.ApprovalRecord.project_id == project.id,
                   models.ApprovalRecord.gate == gate_value)
            .order_by(models.ApprovalRecord.id.desc()).limit(1))
    if approval is not None:
        gate_value = str(approval.gate or gate_value)
    effect = GATE_EFFECTS.get(gate_value, {})
    snap = ledger_snapshot(session, project.id)
    review = evidence_review_status(session, project)
    artifacts = _artifact_versions(session, project)
    unknowns: list[str] = []
    if snap["claims_count"] == 0:
        unknowns.append("no claims are recorded yet")
    if snap["claims_verified"] < snap["claims_count"]:
        unknowns.append(f"{snap['claims_count'] - snap['claims_verified']} claim(s) are not yet "
                        "VERIFIED or PARTIALLY_VERIFIED by a named human")
    if snap["claims_missing_evidence"]:
        unknowns.append("claims without supporting evidence: "
                        + ", ".join(snap["claims_missing_evidence"][:12]))
    if snap["unconfirmed_authorities"]:
        unknowns.append(f"{len(snap['unconfirmed_authorities'])} legal authorit(ies) have not "
                        "had their status confirmed")
    if artifacts["journal"] is None:
        unknowns.append("no publication target is selected yet")
    elif artifacts["journal"]["legitimacy_state"] != "VERIFIED_LEGITIMATE":
        unknowns.append("selected venue legitimacy is "
                        f"{artifacts['journal']['legitimacy_state'] or 'UNCHECKED'}; "
                        "indexing claims stay NOT_CHECKED unless a named human records a verdict")
    if artifacts["manuscript"] is None:
        unknowns.append("no manuscript version exists yet")
    elif not artifacts["manuscript"]["has_integrity_report"]:
        unknowns.append("latest manuscript has no stored citation-integrity report")
    if review.get("stale"):
        unknowns.append("the last evidence review is stale: the ledger changed after it")
    elif not review.get("recorded"):
        unknowns.append("no human evidence review has been recorded")
    if artifacts["readiness"] is None:
        unknowns.append("no readiness assessment has been recorded yet")
    elif artifacts["readiness"]["state"] != "SUBMISSION_READY":
        unknowns.append(f"readiness is {artifacts['readiness']['state']}, not SUBMISSION_READY")

    links: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for row in ledger_snapshot(session, project.id)["payload"]["links"]:
        if not row.get("source_code"):
            continue
        key = (row.get("claim_id", ""), row["source_code"], row.get("pinpoint", ""))
        if key in seen:
            continue
        seen.add(key)
        links.append(row)
    evidence_links = []
    if links:
        sources = {s.code: s for s in session.scalars(
            select(models.ResearchSource)
            .where(models.ResearchSource.project_id == project.id)).all()}
        for row in links[:120]:
            src = sources.get(row["source_code"])
            evidence_links.append({
                "claim_id": row.get("claim_id", ""),
                "source_code": row["source_code"],
                "title": ((src.title or "")[:200] if src else ""),
                "url": ((src.landing_url or src.url or "") if src else ""),
                "relation": row.get("relation", ""),
                "pinpoint": row.get("pinpoint", ""),
                "quote_provenance": row.get("quote_provenance", ""),
                "claim_verification_status": row.get("claim_verification_status", ""),
                "evidence_verification_status": row.get("evidence_verification_status", ""),
            })

    approval_dict = None
    if approval is not None:
        payload = dict(approval.payload or {})
        approval_dict = {
            "id": approval.id,
            "gate": gate_value,
            "state": str(approval.state),
            "title": approval.title,
            "detail": approval.detail,
            "subject_type": approval.subject_type,
            "subject_id": approval.subject_id,
            "requested_by": approval.requested_by,
            "created_at": _iso(approval.created_at),
            "expires_at": _iso(approval.expires_at),
            "decided_by": payload.get("decided_by_name") or payload.get("decided_by") or "",
            "decided_by_kind": payload.get("decided_by_kind") or "",
            "decided_at": _iso(approval.decided_at),
            "decision_note": approval.decision_note,
            "estimated_cost_inr": float(approval.estimated_cost_inr or 0),
            "payload": payload,
        }
    summary = {
        "headline": (approval.title if approval is not None else
                     (f"Gate {gate_value}" if gate_value else "Project overview")),
        "project": f"{project.code} — {project.title}",
        "gate_state": str(approval.state) if approval is not None else "NO_GATE_RECORD",
        "claims": snap["claims_count"],
        "claims_verified": snap["claims_verified"],
        "claims_missing_evidence": len(snap["claims_missing_evidence"]),
        "unconfirmed_authorities": len(snap["unconfirmed_authorities"]),
        "unknowns": len(unknowns),
    }
    return {
        "packet_version": PACKET_VERSION,
        "generated_at": utc_now().isoformat(),
        "project": {"id": project.id, "code": project.code, "title": project.title,
                    "status": str(project.status), "stage": str(project.current_stage or "")},
        "gate": {
            "gate": gate_value,
            "is_human_gate": gate_value in {g.value for g in ApprovalGate},
            "decidable_by": "a named human only (actor_kind must be USER)",
            "effect_of_approving": effect.get(
                "unlocks", "records a human decision only"),
            "does_not_do": effect.get(
                "does_not",
                "it does not carry out the gated act; nothing is submitted, paid or sent"),
            "approval": approval_dict,
        },
        "summary": summary,
        "artifact_versions": artifacts,
        "evidence": {
            "ledger_hash": snap["hash"],
            "claims": snap["claims_count"],
            "claims_verified": snap["claims_verified"],
            "claims_missing_evidence": snap["claims_missing_evidence"],
            "authorities": snap["authorities_count"],
            "unconfirmed_authorities": snap["unconfirmed_authorities"],
            "links": evidence_links,
            "links_total": len(links),
            "links_truncated": len(links) > len(evidence_links),
            "verification_legend": {
                "VERIFIED": "named human verified the claim against the source",
                "PARTIALLY_VERIFIED": "named human verified part of the claim",
                "NOT_VERIFIED": "no human verification recorded",
                "INACCESSIBLE": "source could not be accessed",
                "CONTRADICTED": "evidence contradicts the claim",
            },
        },
        "evidence_review": review,
        "unknowns": unknowns,
        "history": _history(session, project.id, gate_value) if gate_value else [],
        "provisional": True,
        "is_approval": False,
        "performs_action": False,
        "note": (
            "This packet is a reading aid assembled from stored rows at the time shown. It is "
            "provisional, it records no decision, and approving a gate never submits, emails, "
            "publishes or pays anything."
        ),
    }


__all__ = [
    "PACKET_VERSION", "build_packet", "evidence_review_status", "latest_review",
    "ledger_snapshot", "record_evidence_review", "review_row",
]
