"""Four-state publication-readiness machine with mandatory, evidence-backed checks.

States: NOT_READY -> MAJOR_REVISIONS -> MINOR_REVISIONS -> SUBMISSION_READY.

Rules implemented here:

* every check reports one of PASS / FAIL / UNKNOWN / NOT_RUN with the evidence it looked at;
  a missing artifact or missing report is never a pass;
* the machine may propose at most MINOR_REVISIONS. It can never set SUBMISSION_READY;
* SUBMISSION_READY requires (a) all mandatory checks PASS on a *fresh* evaluation and (b) an
  APPROVED ``FINAL_MANUSCRIPT`` gate. ``approve`` re-evaluates instead of trusting an old row,
  requires ``actor_kind == "USER"`` and stores a new immutable assessment row naming the human;
* the advisory score is a weighted percentage shown for orientation only. It cannot lift the
  state above what the mandatory checks allow;
* publication readiness is not an acceptance prediction, and no number here is a probability of
  acceptance, indexing, review time or impact factor.
"""
from __future__ import annotations


from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, VerificationStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.services import projects as project_service
from legalresearch.services.projects import audit

STATES = ("NOT_READY", "MAJOR_REVISIONS", "MINOR_REVISIONS", "SUBMISSION_READY")
CHECK_STATUSES = ("PASS", "FAIL", "UNKNOWN", "NOT_RUN")
SEVERITIES = ("CRITICAL", "BLOCKING", "ADVISORY")
RUBRIC_VERSION = "readiness-1"
#: Checks whose failure means the manuscript is not yet a draft that can be assessed.
CRITICAL_CHECKS = frozenset({
    "manuscript_present", "manuscript_body", "citation_integrity", "claims_have_evidence",
})

LIMITATIONS = (
    "readiness reflects recorded rows in this local database only; no network lookup was made",
    "passing checks do not verify the law, confirm indexing or predict acceptance",
    "the machine may reach at most MINOR_REVISIONS; SUBMISSION_READY needs a named human",
    "unresolved claims and unverified sources are shown as recorded, not re-judged here",
)

NEVER_CLAIMED = (
    "acceptance probability or acceptance rate",
    "impact factor or any citation metric",
    "review time",
    "indexing membership unless separately verified with a dated source",
    "guaranteed publication",
    "editorial interest",
)


def _severity(check_id: str, required: bool) -> str:
    if not required:
        return "ADVISORY"
    return "CRITICAL" if check_id in CRITICAL_CHECKS else "BLOCKING"


def _check(check_id: str, label: str, status: str, evidence: str, *, required: bool = True,
           weight: int = 5, source: str = "") -> dict:
    if status not in CHECK_STATUSES:
        status = "UNKNOWN"
    return {
        "id": check_id,
        "label": label,
        "status": status,
        "severity": _severity(check_id, bool(required)),
        "required": bool(required),
        "weight": int(weight),
        "evidence": evidence,
        "source": source,
    }


def _pipeline_step_status(project: models.ResearchProject, code: str) -> str:
    overrides = dict(getattr(project, "settings_overrides", None) or {})
    steps = ((overrides.get("pipeline") or {}).get("steps") or {})
    value = steps.get(code)
    if isinstance(value, dict):
        return str(value.get("status") or "")
    return str(value or "")


def disclosure_snapshot(session: Session, project: models.ResearchProject) -> dict:
    """Authorship and AI-use disclosure assembled from stored rows, never invented."""
    llm_calls = list(session.scalars(
        select(models.LlmCall).where(models.LlmCall.project_id == project.id)).all())
    models_used = sorted({f"{c.backend}:{c.model}" for c in llm_calls if c.model})
    fallbacks = sum(1 for c in llm_calls if c.fallback_used)
    external = sum(1 for c in llm_calls if c.external_upload)
    manuscript_calls = sum(1 for c in llm_calls if c.includes_manuscript_text)
    text = (
        "AI-use disclosure (generated from local call records): "
        f"{len(llm_calls)} model call(s) recorded; backends/models: "
        f"{', '.join(models_used) if models_used else 'none recorded'}; "
        f"deterministic fallbacks: {fallbacks}; calls to external backends: {external}; "
        f"calls including manuscript text: {manuscript_calls}. "
        "The named author remains responsible for every claim, citation and argument; "
        "machine-drafted text is a working draft, not verified scholarship."
    )
    return {
        "disclosure_text": text,
        "calls": len(llm_calls),
        "models_used": models_used,
        "fallbacks": fallbacks,
        "external_uploads": external,
        "calls_with_manuscript_text": manuscript_calls,
        "authorship_note": "the author is the named human on the FINAL_MANUSCRIPT gate",
        "generated_from": ["llm_calls", "approval_records"],
    }


def _evaluate(session: Session, project: models.ResearchProject) -> dict:
    from legalresearch.legal import statutes as statute_service
    from legalresearch.services import feedback as feedback_service

    pid = project.id
    checks: list[dict] = []
    manuscript = session.scalar(
        select(models.ManuscriptVersion)
        .where(models.ManuscriptVersion.project_id == pid)
        .order_by(models.ManuscriptVersion.version.desc(), models.ManuscriptVersion.id.desc())
    )
    sections = []
    if manuscript is not None:
        sections = list(session.scalars(
            select(models.ManuscriptSection)
            .where(models.ManuscriptSection.manuscript_id == manuscript.id)
            .order_by(models.ManuscriptSection.ordinal)).all())
    body = (manuscript.body_markdown or "") if manuscript is not None else ""
    words = len(body.split())

    if manuscript is None:
        checks.append(_check("manuscript_present", "A manuscript version exists", "FAIL",
                             "no manuscript version is recorded for this project", weight=15,
                             source="manuscript_versions"))
        checks.append(_check("manuscript_body", "The manuscript body has been assembled", "NOT_RUN",
                             "no manuscript exists, so there is no assembled body", weight=10,
                             source="manuscript_versions"))
        checks.append(_check("citation_integrity", "Citation integrity has no blocking issues",
                             "NOT_RUN", "no manuscript exists, so integrity has not run", weight=10,
                             source="manuscript_versions.integrity_report"))
    else:
        checks.append(_check(
            "manuscript_present", "A manuscript version exists", "PASS",
            f"version {manuscript.version} ({manuscript.status}), {len(sections)} section(s)",
            weight=15, source=f"manuscript_versions:{manuscript.id}"))
        ok_body = bool(body.strip()) and words > 0 and len(sections) > 0
        checks.append(_check(
            "manuscript_body", "The manuscript body has been assembled",
            "PASS" if ok_body else "FAIL",
            f"{len(sections)} section(s), {words} word(s) in body_markdown",
            weight=10, source=f"manuscript_versions:{manuscript.id}"))
        report = manuscript.integrity_report if isinstance(manuscript.integrity_report, dict) else {}
        counts = report.get("counts") if isinstance(report.get("counts"), dict) else {}
        if not report or not counts:
            checks.append(_check(
                "citation_integrity", "Citation integrity has no blocking issues", "NOT_RUN",
                "no citation-integrity report is stored on the latest manuscript",
                weight=10, source="manuscript_versions.integrity_report"))
        else:
            issues = report.get("issues") if isinstance(report.get("issues"), list) else []
            blocking = int(counts.get("blocking") or 0)
            if not blocking:
                blocking = sum(1 for i in issues if isinstance(i, dict)
                               and str(i.get("severity") or "").lower() in ("critical", "high"))
            checks.append(_check(
                "citation_integrity", "Citation integrity has no blocking issues",
                "PASS" if blocking == 0 else "FAIL",
                f"integrity report at {report.get('checked_at', 'unknown time')}: "
                f"{counts.get('total', 0)} issue(s), {blocking} blocking",
                weight=10, source="manuscript_versions.integrity_report"))

    claims = list(session.scalars(
        select(models.ExtractedClaim)
        .where(models.ExtractedClaim.project_id == pid)
        .order_by(models.ExtractedClaim.code)).all())
    from legalresearch.evidence import ledger as ledger_service

    without_support: list[str] = []
    for claim in claims:
        if ledger_service.support_summary(session, claim.id).supporting == 0:
            without_support.append(claim.code)
    if not claims:
        checks.append(_check("claims_have_evidence", "Every claim has supporting evidence",
                             "FAIL", "no claims are recorded; an empty ledger supports nothing",
                             weight=15, source="extracted_claims, claim_evidence"))
    else:
        checks.append(_check(
            "claims_have_evidence", "Every claim has supporting evidence",
            "PASS" if not without_support else "FAIL",
            f"{len(claims)} claim(s); {len(without_support)} without supporting evidence"
            + (f" ({', '.join(without_support[:10])})" if without_support else ""),
            weight=15, source="extracted_claims, claim_evidence"))

    verified_states = {VerificationStatus.VERIFIED.value, VerificationStatus.PARTIALLY_VERIFIED.value}
    unverified = [c.code for c in claims if str(c.verification_status) not in verified_states]
    if not claims:
        checks.append(_check("claims_human_verified", "Every claim was verified by a named human",
                             "NOT_RUN", "no claims are recorded", weight=12,
                             source="extracted_claims.verification_status"))
    else:
        checks.append(_check(
            "claims_human_verified", "Every claim was verified by a named human",
            "PASS" if not unverified else "FAIL",
            f"{len(claims) - len(unverified)}/{len(claims)} claim(s) VERIFIED or "
            "PARTIALLY_VERIFIED by a named human"
            + (f"; outstanding: {', '.join(unverified[:10])}" if unverified else ""),
            weight=12, source="extracted_claims.verification_status"))

    try:
        unconfirmed = statute_service.unconfirmed_authorities(session, pid)
    except Exception as exc:
        checks.append(_check("authorities_confirmed",
                             "No unconfirmed legal authority is relied on as binding",
                             "UNKNOWN", f"could not inspect authorities: {exc}", weight=10,
                             source="legal_authorities"))
    else:
        authority_count = int(session.query(models.LegalAuthority).filter(
            models.LegalAuthority.project_id == pid).count())
        if not unconfirmed:
            checks.append(_check(
                "authorities_confirmed", "No unconfirmed legal authority is relied on as binding",
                "PASS", f"{authority_count} authority record(s), none awaiting status confirmation",
                weight=10, source="legal_authorities"))
        else:
            checks.append(_check(
                "authorities_confirmed", "No unconfirmed legal authority is relied on as binding",
                "FAIL", f"{len(unconfirmed)} authorit(ies) still unconfirmed: "
                        + ", ".join(str(a.get("code") or "") for a in unconfirmed[:10]),
                weight=10, source="legal_authorities"))

    reviews = int(session.query(models.ResearchReview).filter(
        models.ResearchReview.project_id == pid).count())
    checks.append(_check(
        "peer_review_on_file", "A simulated peer review is on file",
        "PASS" if reviews > 0 else "NOT_RUN",
        f"{reviews} research review row(s) recorded", weight=6,
        source="research_reviews"))
    package_missing = []
    if reviews == 0:
        package_missing.append("peer_review_on_file")

    journal = session.scalar(
        select(models.Journal)
        .where(models.Journal.project_id == pid,
               models.Journal.selected_for_submission.is_(True))
        .order_by(models.Journal.id.desc()))
    selection_approved = project_service.is_approved(session, pid, ApprovalGate.JOURNAL_SELECTION)
    if journal is None:
        checks.append(_check("journal_selected", "A publication target was chosen by a human",
                             "FAIL", "no journal row is marked selected_for_submission",
                             weight=8, source="journals"))
    else:
        checks.append(_check(
            "journal_selected", "A publication target was chosen by a human",
            "PASS" if selection_approved else "FAIL",
            f"{journal.code} — {journal.title}; JOURNAL_SELECTION approval: "
            f"{'APPROVED' if selection_approved else 'not approved'}",
            weight=8, source=f"journals:{journal.id}, approval_records"))

    if journal is None:
        checks.append(_check("journal_legitimacy",
                             "Selected venue has a dated, provenance-backed legitimacy record",
                             "NOT_RUN", "no selected journal to check", weight=10,
                             source="journals"))
    else:
        state = str(journal.legitimacy_state or "UNCHECKED")
        checked_at = journal.last_checked_at.isoformat() if journal.last_checked_at else ""
        checks_raw = list(journal.indexing_checks or [])
        provenance = [
            {"index": str(r.get("index") or ""), "status": str(r.get("status") or ""),
             "basis": str(r.get("basis") or ""), "checked_at": str(r.get("checked_at") or ""),
             "evidence_url": str(r.get("evidence_url") or "")}
            for r in checks_raw if isinstance(r, dict)
        ]
        ok_legit = state == "VERIFIED_LEGITIMATE" and bool(checked_at)
        checks.append(_check(
            "journal_legitimacy", "Selected venue has a dated, provenance-backed legitimacy record",
            "PASS" if ok_legit else ("NOT_RUN" if state in ("UNCHECKED", "DISCOVERED") else "FAIL"),
            f"{journal.code} legitimacy_state={state}, last_checked_at={checked_at or 'never'}, "
            f"indexing provenance rows={len(provenance)} (Scopus/WoS/SSCI/UGC-CARE remain "
            "NOT_CHECKED unless a named human recorded a verdict)",
            weight=10, source="journals.indexing_checks"))

    requirement = None
    if journal is not None:
        requirement = session.scalar(
            select(models.JournalRequirement)
            .where(models.JournalRequirement.journal_id == journal.id)
            .order_by(models.JournalRequirement.version.desc()).limit(1))
    checks.append(_check(
        "venue_requirements", "Venue requirements were captured as a versioned snapshot",
        "PASS" if requirement is not None else "NOT_RUN",
        (f"snapshot v{requirement.version}, captured_from={requirement.captured_from}, "
         f"hash={(requirement.content_hash or '')[:12]}") if requirement is not None
        else "no JournalRequirement snapshot exists for the selected venue",
        weight=6, source="journal_requirements"))

    submission = session.scalar(
        select(models.PublicationSubmission)
        .where(models.PublicationSubmission.project_id == pid)
        .order_by(models.PublicationSubmission.id.desc()))
    package_ok = bool(submission is not None and (submission.package_path or "").strip())
    checks.append(_check(
        "submission_package", "A submission package was written locally (not transmitted)",
        "PASS" if package_ok else "NOT_RUN",
        (f"{submission.code} at {submission.package_path}; status={submission.status}; "
         "submitted_manually_on=" + (submission.submitted_manually_on.isoformat()
                                     if submission.submitted_manually_on else "unset"))
        if submission is not None else "no PublicationSubmission row exists",
        weight=8, source="publication_submissions"))

    # Only a row that names a file is evidence an export was delivered. A manifest task's contract body
    # is stored in ``checkpoints`` and its provenance row deliberately has no path, so counting every
    # row would let an internal record certify an export the author cannot open.
    artifact_rows = session.execute(
        select(models.ExportArtifact.storage, models.ExportArtifact.path)
        .where(models.ExportArtifact.project_id == pid)).all()
    artifact_count = sum(1 for storage, path in artifact_rows
                         if str(storage or "") == "file" or str(path or "").strip())
    body_count = len(artifact_rows) - artifact_count
    export_step = _pipeline_step_status(project, "S37-exports")
    exports_ok = artifact_count > 0 or export_step == "COMPLETED"
    checks.append(_check(
        "exports_delivered", "Export artefacts were produced",
        "PASS" if exports_ok else "NOT_RUN",
        f"{artifact_count} file-backed ExportArtifact row(s), {body_count} task-body row(s) not "
        f"counted; S37-exports status={export_step or 'not run'}",
        weight=5, source="export_artifacts, settings_overrides.pipeline"))

    disclosure = disclosure_snapshot(session, project)
    checks.append(_check(
        "ai_disclosure_snapshot", "An AI-use and authorship disclosure can be generated",
        "PASS" if manuscript is not None and disclosure["disclosure_text"] else "NOT_RUN",
        f"{disclosure['calls']} model call(s), models={disclosure['models_used'] or ['none']}",
        weight=4, source="llm_calls, approval_records"))

    final_approved = project_service.is_approved(session, pid, ApprovalGate.FINAL_MANUSCRIPT)
    checks.append(_check(
        "final_manuscript_gate", "A named human approved the final manuscript",
        "PASS" if final_approved else "NOT_RUN",
        "FINAL_MANUSCRIPT approval is APPROVED" if final_approved
        else "no APPROVED FINAL_MANUSCRIPT gate exists",
        weight=10, source="approval_records"))

    # Non-blocking observations (feedback volume is useful context, never a gate).
    fb = feedback_service.summary(session)
    checks.append(_check(
        "feedback_recorded", "Researcher feedback recorded (advisory)", "PASS", 
        f"{fb['events']} explicit feedback event(s); {fb['applied']} proposal(s) applied",
        required=False, weight=0, source="feedback_events, preference_changes"))

    blocking = [c for c in checks if c["required"] and c["status"] != "PASS"]
    critical_blocked = [c for c in blocking if c["id"] in CRITICAL_CHECKS]
    if critical_blocked:
        state = "NOT_READY"
    elif len(blocking) >= 2:
        state = "MAJOR_REVISIONS"
    elif len(blocking) == 1:
        state = "MINOR_REVISIONS"
    else:
        # Every mandatory check passes, but the machine may not cross into SUBMISSION_READY.
        state = "MINOR_REVISIONS"
    total_weight = sum(c["weight"] for c in checks if c["required"]) or 1
    passed_weight = sum(c["weight"] for c in checks if c["required"] and c["status"] == "PASS")
    advisory = round(100.0 * passed_weight / total_weight, 1)
    verified_values = {s.value for s in (VerificationStatus.VERIFIED,
                                         VerificationStatus.PARTIALLY_VERIFIED)}
    sources = list(session.scalars(
        select(models.ResearchSource)
        .where(models.ResearchSource.project_id == pid)
        .order_by(models.ResearchSource.code)).all())
    unresolved_claims = [
        {"code": c.code, "verification_status": str(c.verification_status)}
        for c in claims if str(c.verification_status) not in verified_values
    ]
    unverified_sources = [
        {"code": s.code, "title": s.title, "verification_status": str(s.verification_status)}
        for s in sources if str(s.verification_status) not in verified_values
    ]
    return {
        "state": state,
        "checks": checks,
        "blockers": [{"id": c["id"], "label": c["label"], "status": c["status"],
                      "severity": c["severity"], "evidence": c["evidence"]} for c in blocking],
        "advisory_score": advisory,
        "advisory_note": ("advisory percentage of mandatory check weight passing; it is not a "
                          "probability of acceptance and cannot override a failed mandatory check"),
        "manuscript_id": manuscript.id if manuscript is not None else None,
        "disclosure": disclosure,
        "unresolved_claims": unresolved_claims,
        "unverified_sources": unverified_sources,
        "limitations": list(LIMITATIONS),
        "never_claimed": list(NEVER_CLAIMED),
        "is_acceptance_prediction": False,
        "all_mandatory_pass": not blocking,
        "final_manuscript_approved": final_approved,
        "machine_max_state": "MINOR_REVISIONS",
    }


def _normalised_checks(checks: list) -> list[dict]:
    out = []
    for raw in checks or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        required = item.get("required") is not False
        item.setdefault("severity", _severity(str(item.get("id") or ""), required))
        out.append(item)
    return out


def assessment_row(row: models.ReadinessAssessment) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "manuscript_id": row.manuscript_id,
        "version": int(row.version or 0),
        "state": row.state,
        "checks": _normalised_checks(list(row.checks or [])),
        "blockers": _normalised_checks(list(row.blockers or [])),
        "advisory_score": float(row.advisory_score or 0.0),
        "rubric_version": row.rubric_version,
        "human_approved": bool(row.human_approved),
        "approved_by": row.approved_by,
        "approved_at": row.approved_at.isoformat() if row.approved_at else "",
        "approval_note": row.approval_note,
        "final_manuscript_approval_id": row.final_manuscript_approval_id,
        "note": row.note,
        "limitations": list(LIMITATIONS),
        "created_at": row.created_at.isoformat() if row.created_at else "",
        "is_acceptance_prediction": False,
    }


def _next_version(session: Session, project_id: int) -> int:
    latest = session.scalar(
        select(models.ReadinessAssessment.version)
        .where(models.ReadinessAssessment.project_id == project_id)
        .order_by(models.ReadinessAssessment.version.desc()).limit(1))
    return int(latest or 0) + 1


def _persist(session: Session, project: models.ResearchProject, result: dict, *,
             human_approved: bool = False, approved_by: str = "", approval_note: str = "",
             final_approval_id: int | None = None, state: str | None = None) -> models.ReadinessAssessment:
    row = models.ReadinessAssessment(
        project_id=project.id,
        manuscript_id=result.get("manuscript_id"),
        version=_next_version(session, project.id),
        state=state or result["state"],
        checks=result["checks"],
        blockers=result["blockers"],
        advisory_score=float(result["advisory_score"]),
        rubric_version=RUBRIC_VERSION,
        human_approved=human_approved,
        approved_by=approved_by,
        approved_at=utc_now() if human_approved else None,
        approval_note=approval_note,
        final_manuscript_approval_id=final_approval_id,
        note=("machine assessment; SUBMISSION_READY is never set by the machine"
              if not human_approved else "SUBMISSION_READY approved by the named human below"),
    )
    session.add(row)
    # The stored float is advisory orientation only; mandatory checks and the immutable row above
    # are the authority for whether the manuscript is ready.
    project.publication_readiness = float(result["advisory_score"])
    session.flush()
    return row


def assess(session: Session, project: models.ResearchProject, *,
           persist: bool = True) -> dict:
    result = _evaluate(session, project)
    if persist:
        row = _persist(session, project, result)
        audit(session, project.id, "readiness.assessed", "readiness_assessment", row.id,
              after={"state": row.state, "version": row.version,
                     "advisory_score": row.advisory_score,
                     "blockers": [b["id"] for b in result["blockers"]]},
              actor="readiness_machine", actor_kind="SYSTEM")
        result["assessment"] = assessment_row(row)
        result["version"] = row.version
    result["disclaimer"] = (
        "Publication readiness measures whether this project's own recorded checks pass. It is "
        "not a prediction of acceptance, indexing, review time or impact."
    )
    return result


def current(session: Session, project_id: int) -> models.ReadinessAssessment | None:
    return session.scalar(
        select(models.ReadinessAssessment)
        .where(models.ReadinessAssessment.project_id == project_id)
        .order_by(models.ReadinessAssessment.version.desc()).limit(1))


def history(session: Session, project_id: int, limit: int = 20) -> list[dict]:
    rows = session.scalars(
        select(models.ReadinessAssessment)
        .where(models.ReadinessAssessment.project_id == project_id)
        .order_by(models.ReadinessAssessment.version.desc())
        .limit(max(1, int(limit)))).all()
    return [assessment_row(r) for r in rows]


def approve(
    session: Session,
    project: models.ResearchProject,
    *,
    actor: str,
    actor_kind: str = "AGENT",
    note: str = "",
) -> models.ReadinessAssessment:
    """Record human approval of SUBMISSION_READY. Requires fresh all-PASS + FINAL_MANUSCRIPT."""
    if str(actor_kind).upper() != "USER" or not str(actor or "").strip():
        raise PermissionError("only a named human may approve SUBMISSION_READY")
    final = session.scalar(
        select(models.ApprovalRecord)
        .where(models.ApprovalRecord.project_id == project.id,
               models.ApprovalRecord.gate == ApprovalGate.FINAL_MANUSCRIPT,
               models.ApprovalRecord.state == ApprovalState.APPROVED)
        .order_by(models.ApprovalRecord.decided_at.desc(), models.ApprovalRecord.id.desc()))
    if final is None:
        raise ValueError("FINAL_MANUSCRIPT must be APPROVED by a named human before readiness "
                         "can be marked SUBMISSION_READY")
    fresh = _evaluate(session, project)
    if not fresh["all_mandatory_pass"]:
        names = ", ".join(f"{b['id']} ({b['status']})" for b in fresh["blockers"])
        raise ValueError(f"mandatory readiness checks are not all PASS: {names}")
    row = _persist(session, project, fresh, human_approved=True, approved_by=str(actor)[:120],
                   approval_note=str(note or "")[:2000], final_approval_id=final.id,
                   state="SUBMISSION_READY")
    audit(session, project.id, "readiness.approved", "readiness_assessment", row.id,
          before={"state": fresh["state"]},
          after={"state": "SUBMISSION_READY", "approved_by": actor,
                 "final_manuscript_approval_id": final.id, "version": row.version},
          actor=str(actor), actor_kind="USER")
    out = assessment_row(row)
    out["status"] = "approved"
    out["performed_action"] = False
    out["note"] = (
        "SUBMISSION_READY records that this project's mandatory checks passed and a named human "
        "approved the final manuscript and readiness. Nothing was submitted, emailed or paid."
    )
    return out


__all__ = [
    "CHECK_STATUSES", "CRITICAL_CHECKS", "LIMITATIONS", "NEVER_CLAIMED", "RUBRIC_VERSION",
    "SEVERITIES", "STATES", "approve", "assess", "assessment_row", "current",
    "disclosure_snapshot", "history",
]
