"""Candidate venues: record them, check what software can check, shortlist, package. Submit nothing.

This area carries the platform's hardest honesty burden, because a predatory journal costs a
researcher far more than a bad API call does.

* **A venue a researcher typed in is a record, not a finding.** ``POST /projects/{ident}/journals``
  stores what the person saw, marks the row ``legitimacy_state="UNVERIFIED"`` /
  ``verification_status=NOT_VERIFIED``, and reports the ISSN's checksum state. An ISSN that fails
  mod-11 is still stored — flagged, not silently dropped.
* **Discovery is free-source only, and says when it did not run.** ``GET .../journals/discover``
  checks ``deps.network_state`` first and returns the same ``OFFLINE`` shape ``/library/search``
  uses. It never returns an empty list dressed up as "nothing published in your field".
* **Four indexes cannot be checked from here, and are recorded as NOT_CHECKED.** Scopus, Web of
  Science (ESCI), SSCI and UGC-CARE sit behind login or institutional access. Absence of a check
  is never written as ``NOT_INDEXED``, and a journal's own claim of indexing is stored as a claim.
  UGC-CARE is a look-up list for academic assessment, **not** an approval, accreditation or
  quality certification — that wording is carried in the payload from ``legitimacy.CARE_WORDING``.
* **A verdict belongs to a person.** ``PATCH .../journals/{id}/verdict`` refuses a machine signer
  with 403 and refuses ``VERIFIED_LEGITIMATE`` while any index the researcher says they rely on is
  still unrecorded. ``POST .../journals/{id}/submit`` answers **409**, always, naming the human
  steps; ``journals.shortlist.refuse_auto_submission`` is invoked so the payload carries the
  service's own refusal text. Packaging writes files locally and transmits nothing.
"""
from __future__ import annotations

from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.api.routes.manuscript import resolve_export_directory
from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, VerificationStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.journals import discovery as journal_discovery
from legalresearch.journals import legitimacy as journal_legitimacy
from legalresearch.journals import recommendation as journal_recommendation
from legalresearch.journals import requirements as venue_requirements
from legalresearch.journals import shortlist as journal_shortlist
from legalresearch.journals.issn import (
    is_valid_issn, issn_portal_url, manual_check_instructions, normalise_issn,
)
from legalresearch.manuscript import assembly
from legalresearch.services import projects as project_service
from legalresearch.services import versioning

router = APIRouter(tags=["journals"])

#: Machine states ``assess_legitimacy`` may reach on its own.
AUTOMATED_STATES = tuple(journal_legitimacy.AUTOMATED_STATES)
#: States only a named human may record.
HUMAN_ONLY_STATES = tuple(journal_legitimacy.HUMAN_ONLY_STATES)
VERDICT_STATES = AUTOMATED_STATES + HUMAN_ONLY_STATES

#: States a row may already be in when someone writes a verdict, on top of the verdicts themselves.
#: ``UNCHECKED`` is the column default (``models_output.Journal.legitimacy_state``) and ``""`` what
#: a row created before it carried a state holds. Neither is something a caller may record, but both
#: are things a researcher can truthfully say they read — and a precondition is a claim about the
#: past, so refusing the spelling of it would turn an honest stale write into a bogus 400.
PRECONDITION_STATES = VERDICT_STATES + ("UNCHECKED",)

#: Mirrors ``legitimacy._STATE_TO_STATUS`` so the guarded enum matches the recorded verdict.
VERDICT_STATUS = {
    "VERIFIED_LEGITIMATE": VerificationStatus.VERIFIED,
    "PARTIALLY_VERIFIED": VerificationStatus.PARTIALLY_VERIFIED,
    "QUESTIONABLE": VerificationStatus.CONTRADICTED,
    "REJECTED": VerificationStatus.CONTRADICTED,
    "UNVERIFIED": VerificationStatus.NOT_VERIFIED,
    "DISCOVERED": VerificationStatus.NOT_VERIFIED,
}

#: The free, openly queryable registers discovery is allowed to contact.
FREE_SOURCES = (
    {"name": "openalex", "endpoint": journal_legitimacy.OPENALEX_SOURCES,
     "what": "source records for the topic, with the venue's own ISSN and OA flags",
     "cost": "free", "chargeable": False},
    {"name": "doaj", "endpoint": journal_legitimacy.DOAJ_JOURNALS_SEARCH + "<query>",
     "what": "DOAJ v3 journal records — an openly queryable inclusion list",
     "cost": "free", "chargeable": False},
)

NO_SUBMISSION_TEXT = (
    "This platform does not submit manuscripts, upload files to a journal portal, email an "
    "editor or pay a fee. It prepares a package, opens the human gates and stops."
)

NO_INDEXING_CLAIM_TEXT = (
    "Nothing in this payload states that this journal is indexed in Scopus, Web of Science "
    "(ESCI), SSCI or UGC-CARE, and nothing states that it is not. Those content lists sit "
    "behind login or institutional access, so the platform records them as NOT_CHECKED and a "
    "researcher must open the official list. A journal's own claim of indexing is stored as a "
    "claim, never upgraded to a verification."
)

CARE_LIST_TEXT = (
    journal_legitimacy.CARE_WORDING
    + " The list must be looked up by the researcher: "
    + journal_legitimacy.MANUAL_CHECK_TARGETS["UGC-CARE"]["url"]
    + " answers with a login page, so it is not machine-queryable, and the PDF snapshot on "
      "ugc.gov.in is captioned 'as on February 10, 2025' and described as discontinued, so the "
      "current status of the list itself has to be confirmed with the UGC."
)


class JournalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=3, max_length=400)
    url: str = Field(default="", max_length=600, description="the venue's own homepage")
    issn: str = Field(default="", max_length=40)
    eissn: str = Field(default="", max_length=40)
    publisher: str = Field(default="", max_length=240)
    notes: str = Field(default="", max_length=2000)
    author_guidelines_url: str = Field(default="", max_length=600)
    editorial_board_url: str = Field(default="", max_length=600)
    submission_url: str = Field(default="", max_length=600)
    ethics_policy_url: str = Field(default="", max_length=600)
    scope: str = Field(default="", max_length=4000)
    subjects: list[str] = Field(default_factory=list, max_length=24)
    jurisdiction_focus: list[str] = Field(default_factory=list, max_length=12)
    frequency: str = Field(default="", max_length=64)
    apc_amount: str = Field(default="", max_length=160,
                           description="the fee as the venue states it, e.g. 'INR 15000'")
    peer_review_policy: str = Field(default="", max_length=2000)
    is_open_access: bool | None = None
    indexing_claims: list[str] = Field(
        default_factory=list, max_length=12,
        description="what the venue says about its own indexing — recorded as a claim, never "
                    "verified by this route")
    actor: str = Field(default="api-client", max_length=120)
    # Accepted so the caller gets a reason instead of a validation error; never applied.
    legitimacy_state: str | None = None
    verification_status: str | None = None
    selected_for_submission: bool | None = None


class VerdictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: str = Field(min_length=1, description=" | ".join(VERDICT_STATES))
    actor: str = Field(min_length=1,
                       description="the named researcher who looked at the lists — required")
    note: str = Field(default="", max_length=2000,
                      description="why; required for VERIFIED_LEGITIMATE and REJECTED")
    checked_indexes: list[str] = Field(
        default_factory=list, max_length=12,
        description="indexes whose current content list this person actually opened")
    recorded_checks: list[dict[str, Any]] = Field(
        default_factory=list, max_length=12,
        description="per-index findings the person recorded: index, verified, status, "
                    "evidence_url, checked_on, note")
    expected_verdict: str = Field(
        default="",
        description="optional precondition: the legitimacy state the caller believes the row "
                    "still carries. A mismatch answers 409 stale_version rather than replacing a "
                    "verdict the caller never saw. ``If-Match`` carries the same value.")


class AssessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actor: str = Field(default="legitimacy-agent", max_length=120)
    run_checks: bool = Field(default=True,
                             description="hit the free registers; ignored when offline")


class RequirementBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirements: dict[str, Any] = Field(
        description="word limits, abstract limit, citation style, keywords, AI policy, "
                    "formatting, procedure, fees and deadline as actually read")
    source_url: str = Field(default="", max_length=1000)
    captured_from: str = Field(default="MANUAL", pattern="^(MANUAL|MACHINE)$")
    notes: str = Field(default="", max_length=2000)
    actor: str = Field(default="researcher", max_length=120)


class PackageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manuscript_id: int | None = None
    directory: str = Field(default="", max_length=300,
                           description="sub-path under settings.export_dir")
    author_identity: list[str] = Field(
        default_factory=list, max_length=24,
        description="strings to strip from the anonymised body (name, ORCID, email, affiliation)")
    actor: str = Field(default="api-client", max_length=120)
    submit: bool | None = Field(default=None,
                                description="only false is accepted; true is refused with 409")
    transmit: bool | None = Field(default=None, description="only false is accepted")


class SubmissionRecordBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submitted: bool = Field(description="must be true: a person recording that they submitted it")
    submitted_on: str = Field(default="", max_length=40,
                              description="ISO date the portal accepted it — required")
    reference: str = Field(default="", max_length=128,
                           description="the confirmation/reference the venue gave")
    status: str = Field(default="SUBMITTED_BY_AUTHOR", max_length=48)
    note: str = Field(default="", max_length=1000)
    actor: str = Field(min_length=1, description="the named human who did it — required")


# --------------------------------------------------------------------- serialisation

def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def issn_report(journal: models.Journal) -> dict:
    """The identifiers on the row and what a checksum can and cannot say about them."""
    values = [v for v in (journal.issn_print, journal.issn_electronic, journal.oissn)
              if str(v or "").strip()]
    return {
        "recorded": values,
        "checksum_valid": [v for v in values if is_valid_issn(v)],
        "checksum_invalid": [v for v in values if not is_valid_issn(v)],
        "portal_url": issn_portal_url(journal.issn_print or journal.issn_electronic),
        "authoritative_lookup": "ISSN International Centre — a human look-up, no free "
                                "machine-readable endpoint",
        "what_a_checksum_proves": "the identifier is arithmetically possible. It does not prove "
                                  "the ISSN was assigned to this journal, nor that the journal is "
                                  "legitimate",
        "manual_instructions": manual_check_instructions(
            journal.issn_print or journal.issn_electronic, journal.title),
    }


def indexing_check_row(row: dict) -> dict:
    """One stored check, with the machine's authority over it stated in the row itself."""
    status = str(row.get("status") or journal_legitimacy.NOT_CHECKED)
    verified = bool(row.get("verified"))
    human_recorded = str(row.get("basis") or "") in {"human_check", "manual_recorded"}
    return {
        "index": str(row.get("index") or ""),
        "status": status,
        "verification_status": (VerificationStatus.VERIFIED.value if verified
                                else VerificationStatus.NOT_VERIFIED.value),
        "machine_checked": verified and not human_recorded,
        "recorded_by_a_human": human_recorded,
        "recorded_by": str(row.get("recorded_by") or ""),
        "asserts_indexed": bool(verified),
        "asserts_not_indexed": False,
        "claimed_by_the_journal": row.get("claimed"),
        "authoritative_list": str(row.get("authoritative_list") or row.get("index") or ""),
        "basis": str(row.get("basis") or ""),
        "evidence_url": str(row.get("evidence_url") or ""),
        "checked_at": str(row.get("checked_at") or ""),
        "how_a_human_checks": str(row.get("manual_instructions") or ""),
        "note": str(row.get("note") or ""),
    }


def journal_row(journal: models.Journal, *, include_checks: bool = True) -> dict:
    checks = [c for c in (journal.indexing_checks or []) if isinstance(c, dict)]
    row = {
        "id": journal.id,
        "code": journal.code,
        "title": journal.title,
        "publisher": journal.publisher,
        "homepage": journal.homepage,
        "submission_url": journal.submission_url,
        "author_guidelines_url": journal.author_guidelines_url,
        "editorial_board_url": journal.editorial_board_url,
        "jurisdiction_focus": list(journal.jurisdiction_focus or []),
        "subjects": list(journal.subjects or []),
        "frequency": journal.frequency,
        "is_open_access": journal.is_open_access,
        "scope": (journal.scope or "")[:1200],
        "apc": {
            "amount_as_stated": journal.APC_amount,
            "verified_from_the_venues_own_page": bool(journal.APC_verified),
            "notes": journal.APC_notes,
            "estimate": journal_discovery.apc_inr_estimate(journal),
            "paid_by_this_platform": False,
        },
        "peer_review_policy": journal.peer_review_policy,
        "peer_review_basis": journal.peer_review_basis,
        "editorial_board_notes": journal.editorial_board_notes,
        "indexing_claims_as_stated_by_the_venue": list(journal.indexing_claims or []),
        "legitimacy_state": str(journal.legitimacy_state or ""),
        # The state a verdict write may name as its precondition. Same convention as the gates and
        # the project stage: the value a human read *is* the version, so no column is needed.
        "state_version": str(journal.legitimacy_state or ""),
        "etag": f'"{journal.legitimacy_state}"',
        "legitimacy_states_a_machine_may_reach": list(AUTOMATED_STATES),
        "legitimacy_states_only_a_human_may_record": list(HUMAN_ONLY_STATES),
        "verification_status": str(journal.verification_status or ""),
        "red_flags": list(journal.red_flags or []),
        "flag_meanings": {f: journal_legitimacy.FLAG_MEANING.get(f, "")
                          for f in (journal.red_flags or [])},
        "weaknesses": list(journal.weaknesses or []),
        "ugc_care_note": journal.ugc_care_note,
        "match_score": journal.match_score,
        "match_rationale": journal.match_rationale,
        "shortlisted_rank": journal.shortlisted_rank,
        "selected_for_submission": bool(journal.selected_for_submission),
        "approval_state": str(journal.approval_state or ""),
        "source_provider": journal.source_provider,
        "is_sample_data": bool(journal.is_sample_data),
        "last_checked_at": _iso(journal.last_checked_at),
        "notes": journal.notes,
        "issns": issn_report(journal),
    }
    if include_checks:
        row["indexing_checks"] = [indexing_check_row(c) for c in checks]
        row["indexes_a_machine_cannot_check"] = [
            i for i in journal_legitimacy.CANDIDATE_INDEXES
            if not any(str(c.get("index")) == i and c.get("verified") for c in checks)]
    return row


def submission_row(submission: models.PublicationSubmission, session: Session | None = None) -> dict:
    """A package, plus the platform's own consistency answer about its submitted state."""
    verdict: dict[str, Any]
    try:
        if session is None:
            raise ValueError("no session")
        verdict = journal_shortlist.assert_not_submitted(session, submission.id, action="verify")
        consistency = {"consistent": True, "detail": verdict.get("note", "")}
    except PermissionError as exc:
        verdict = {"submitted": False, "code": submission.code,
                   "status": str(submission.status or "")}
        consistency = {"consistent": False, "detail": str(exc)}
    except ValueError as exc:  # pragma: no cover - the row exists by construction
        verdict = {"submitted": False, "code": submission.code}
        consistency = {"consistent": False, "detail": str(exc)}
    return {
        "id": submission.id,
        "code": submission.code,
        "project_id": submission.project_id,
        "journal_id": submission.journal_id,
        "journal_code": submission.journal.code if submission.journal else "",
        "journal_title": submission.journal.title if submission.journal else "",
        "manuscript_id": submission.manuscript_id,
        "manuscript_version": (submission.manuscript.version
                               if submission.manuscript else None),
        "package_path": submission.package_path,
        "status": str(submission.status or ""),
        "submitted": bool(verdict.get("submitted")),
        "submitted_manually_on": _iso(submission.submitted_manually_on),
        "submitted_by": submission.approved_by,
        "submission_reference": submission.submission_reference,
        "submission_approval_state": str(submission.submission_approval_state or ""),
        "approved_at": _iso(submission.approved_at),
        "gates": {
            "JOURNAL_SELECTION": ApprovalGate.JOURNAL_SELECTION.value,
            "SUBMIT_PAPER": ApprovalGate.SUBMIT_PAPER.value,
            "MAKE_PAYMENT": ApprovalGate.MAKE_PAYMENT.value,
        },
        "fees_expected_inr": float(submission.fees_expected_inr or 0),
        "word_limit": submission.word_limit,
        "compliance_gaps": list(submission.compliance_gaps or []),
        "checklist_items": len(list(submission.checklist or [])),
        "formatting_notes": submission.formatting_notes,
        "transmitted_by_this_platform": False,
        "state_consistency": consistency,
        "notes": submission.notes,
        "created_at": _iso(getattr(submission, "created_at", None)),
    }


def human_submission_steps(project: models.ResearchProject, journal: models.Journal,
                           submission: Any = None) -> list[str]:
    """What the researcher actually has to do, in order, because the platform will not."""
    where = journal.submission_url or journal.homepage or "(no URL recorded for this venue)"
    return [
        f"Read {journal.title}'s own author guidelines"
        + (f" at {journal.author_guidelines_url}" if journal.author_guidelines_url else
           " — none is recorded on this row, so find them on the venue's site")
        + " and format the manuscript to them; this platform matched no house style.",
        "Open the current content lists yourself and record what you saw: the ISSN International "
        "Centre"
        + (f" at {issn_portal_url(journal.issn_print or journal.issn_electronic)}"
           if (journal.issn_print or journal.issn_electronic) else "")
        + ", then Scopus, Web of Science Master Journal List, SSCI and UGC-CARE. They are "
          "NOT_CHECKED here because no free machine-readable route reaches them.",
        f"Confirm the APC from the venue's own charge page (recorded as "
        f"{journal.APC_amount or 'nothing'}, verified={bool(journal.APC_verified)}). If money is "
        "involved, decide the MAKE_PAYMENT gate yourself and pay the venue directly — this "
        "platform never pays.",
        "Resolve the JOURNAL_SELECTION gate as a named person: "
        f"POST /api/v1/approvals/{{gate_id}}/decision with actor set to your own name (gates for "
        f"{project.code} are listed by GET /api/v1/projects/{project.code}/approvals).",
        "Resolve the SUBMIT_PAPER gate the same way. Approving it records your decision; it "
        "does not submit anything.",
        f"Log in to the venue's own submission system at {where}, paste or upload the files from "
        "the package directory yourself, read every checkbox there, and complete it.",
        "Then record what you did: PATCH /api/v1/journals/submissions/"
        f"{getattr(submission, 'code', '<SUBmission-code>')} with submitted=true, the date and "
        "the reference the venue gave you. Only a named human can write that.",
    ]


# ------------------------------------------------------------------------------- routes

@router.get("/journals", summary="Candidate venues stored for one project")
def list_journals(
    request: Request,
    session: Session = Depends(deps.db_session),
    project: str = Query(min_length=1, description="project code or id"),
    state: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict:
    """Stored rows only. ``is_sample_data`` and ``source_provider`` say where each row came from."""
    resolved = deps.project_by_ident(session, project)
    deps.stamp_project(request, resolved.id)
    stmt = (select(models.Journal).where(models.Journal.project_id == resolved.id)
            .order_by(models.Journal.shortlisted_rank.is_(None), models.Journal.shortlisted_rank,
                      models.Journal.id))
    if state and state.strip():
        stmt = stmt.where(models.Journal.legitimacy_state == state.strip().upper())
    rows = list(session.scalars(stmt.limit(limit)).all())
    tally: dict[str, int] = {}
    for value, count in session.execute(
        select(models.Journal.legitimacy_state, func.count(models.Journal.id))
        .where(models.Journal.project_id == resolved.id)
        .group_by(models.Journal.legitimacy_state)
    ).all():
        tally[str(value or "UNSET")] = int(count)
    return {
        "status": "ok", "project": resolved.code, "count": len(rows),
        "journals": [journal_row(j) for j in rows],
        "by_legitimacy_state": tally,
        "verdicts_only_a_human_may_record": list(HUMAN_ONLY_STATES),
        "no_indexing_claim": NO_INDEXING_CLAIM_TEXT,
        "note": "a row here is a candidate, not an endorsement; selected_for_submission is a "
                "human column and is never set by any read or write in this module",
    }


@router.post("/projects/{ident}/journals", status_code=201,
             summary="Record a venue the researcher found by hand")
def record_journal(
    body: JournalCreate,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Store what a person saw. The row starts unverified, whatever the caller believes.

    ``legitimacy_state``, ``verification_status`` and ``selected_for_submission`` are refused
    with 409 rather than ignored, because a venue status written by an API call would look like
    a finding in every later report.
    """
    deps.stamp_project(request, project.id)
    claimed = [f for f, v in (("legitimacy_state", body.legitimacy_state),
                              ("verification_status", body.verification_status),
                              ("selected_for_submission", body.selected_for_submission))
               if v not in (None, False, "")]
    if claimed:
        return deps.refuse(
            409, "verdict_not_writable_here",
            "a new venue record cannot carry a legitimacy verdict, a verification status or a "
            f"submission selection: {claimed}. Record the venue first, then have a named human "
            "record the verdict through PATCH /projects/{ident}/journals/{journal_id}/verdict.",
            fields=claimed)

    actor, actor_kind = deps.actor_identity(body.actor, request)
    title = body.title.strip()
    homepage = body.url.strip()
    issn = normalise_issn(body.issn)
    eissn = normalise_issn(body.eissn)
    issn_status = ("absent" if not (body.issn.strip() or body.eissn.strip())
                   else "not_issn_shaped" if not (issn or eissn)
                   else "checksum_valid" if is_valid_issn(issn or eissn)
                   else "checksum_invalid")

    journal = models.Journal(
        project_id=project.id,
        code=project_service.next_code(session, models.Journal, project.id, "journal"),
        title=title[:400],
        publisher=body.publisher.strip()[:240],
        issn_print=issn,
        issn_electronic=eissn,
        homepage=homepage[:600],
        submission_url=body.submission_url.strip()[:600],
        author_guidelines_url=body.author_guidelines_url.strip()[:600],
        editorial_board_url=body.editorial_board_url.strip()[:600],
        scope=body.scope.strip()[:4000],
        jurisdiction_focus=[j.strip() for j in body.jurisdiction_focus if j.strip()][:12],
        subjects=[s.strip() for s in body.subjects if s.strip()][:24],
        frequency=body.frequency.strip()[:64],
        is_open_access=body.is_open_access,
        APC_amount=body.apc_amount.strip()[:160],
        APC_verified=False,
        APC_notes=("amount as stated by the researcher who recorded the row; this platform did "
                   "not read the venue's charge page" if body.apc_amount.strip() else ""),
        peer_review_policy=body.peer_review_policy.strip()[:2000],
        peer_review_basis=f"stated by {actor or 'the recording researcher'} at record time"
                          if body.peer_review_policy.strip() else "",
        indexing_claims=[str(c).strip()[:120] for c in body.indexing_claims if str(c).strip()][:12],
        editorial_board_notes="",
        legitimacy_state="UNVERIFIED",
        verification_status=VerificationStatus.NOT_VERIFIED,
        selected_for_submission=False,
        shortlisted_rank=None,
        source_provider="manual_record",
        is_sample_data=False,
        notes=(f"recorded by hand by {actor or 'unnamed caller'}"
               + (f"; ethics policy at {body.ethics_policy_url.strip()[:400]}"
                  if body.ethics_policy_url.strip() else "")
               + (f"; {body.notes.strip()[:1800]}" if body.notes.strip() else ""))[:4000],
    )
    journal.ugc_care_note = (
        "UGC-CARE membership has not been checked. " + CARE_LIST_TEXT)
    session.add(journal)
    session.flush()
    journal.red_flags = journal_legitimacy.red_flags(journal)
    session.flush()
    project_service.audit(
        session, project.id, "api.journal_recorded", "journal", journal.id,
        after={"code": journal.code, "title": journal.title, "issn": journal.issn_print,
               "issn_status": issn_status, "legitimacy_state": journal.legitimacy_state,
               "verification_status": str(journal.verification_status),
               "red_flags": list(journal.red_flags or [])},
        actor=actor, actor_kind=actor_kind)
    return {
        "status": "recorded", "project": project.code,
        "journal": journal_row(journal),
        "recorded_by": {"actor": actor, "actor_kind": actor_kind},
        "issn_status": issn_status,
        "machine_derived_flags": list(journal.red_flags or []),
        "next_step": f"GET /api/v1/projects/{project.code}/journals/{journal.id}/legitimacy "
                     "to read the checks, then POST .../assess to run the free registers, then "
                     "PATCH .../verdict as a named human",
        "verdict": None,
        "who_can_decide": "a named human researcher; a machine may only reach "
                          + ", ".join(AUTOMATED_STATES),
        "no_indexing_claim": NO_INDEXING_CLAIM_TEXT,
        "note": "the row stores what the researcher reported. Nothing here was fetched, checked "
                "or believed by the platform, and no index membership is asserted",
    }


@router.get("/projects/{ident}/journals/discover",
            summary="Free-source venue discovery, or an honest OFFLINE answer")
def discover_venues(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
    topics: list[str] = Query(default=[], max_length=8),
    jurisdiction_focus: str = Query(default="India", max_length=64),
    limit: int = Query(default=40, ge=1, le=100),
) -> dict:
    """``journals.discovery.discover_journals`` — OpenAlex ``sources`` and DOAJ v3 only.

    The network switch is consulted **before** anything is built, so offline mode returns the
    OFFLINE shape instead of an empty list that would read as "this field has no venues".
    Discovered rows come back ``DISCOVERED`` / ``NOT_VERIFIED``: discovery fills identifiers a
    register actually returned and verifies nothing.
    """
    deps.stamp_project(request, project.id)
    stored = int(session.scalar(
        select(func.count(models.Journal.id)).where(models.Journal.project_id == project.id)
    ) or 0)
    derived = not any(str(t).strip() for t in topics)
    chosen = [str(t).strip()[:160] for t in topics if str(t).strip()][:8]
    if derived:
        chosen = [project.title[:160]] + [str(k)[:80] for k in (project.keywords or [])[:3]]
        chosen = [c for c in chosen if c.strip()]

    allowed, reason = deps.network_state(settings, project)
    if not allowed:
        return {
            "status": "OFFLINE", "project": project.code, "searched": False,
            "reason": reason,
            "providers_enabled": [s["name"] for s in FREE_SOURCES],
            "journals": {"stored": stored, "created": 0},
            "topics_considered": chosen,
            "free_sources_not_contacted": FREE_SOURCES,
            "note": "no outbound request was attempted",
        }

    from legalresearch.providers.http import BlockedByBudget, HttpGateway, ProviderUnavailable

    gateway = HttpGateway(session, project.id, settings)
    try:
        touched = journal_discovery.discover_journals(
            gateway, session, project.id, topics=chosen,
            jurisdiction_focus=jurisdiction_focus, limit=limit)
    except (ProviderUnavailable, BlockedByBudget) as exc:
        return deps.refuse(502, "discovery_refused", str(exc), kind="provider_refusal",
                           providers=[s["name"] for s in FREE_SOURCES],
                           stored=stored,
                           note="the refusal is the provider's or the budget gate's own; no "
                                "partial list is being presented as a result")
    except Exception as exc:  # pragma: no cover - a provider fault must not read as "no venues"
        return deps.refuse(
            502, "discovery_failed", f"{type(exc).__name__}: {exc}"[:400], kind="provider_error",
            stored=stored,
            note="the fetch path itself failed, so no candidate list should be trusted. This is "
                 "not evidence that no journal exists for the topic")

    last_audit = session.scalar(
        select(models.AuditLog).where(
            models.AuditLog.project_id == project.id,
            models.AuditLog.action == "journals.discovered").order_by(models.AuditLog.id.desc()))
    reports = list(((getattr(last_audit, "after", None) or {}).get("provider_reports") or []))
    rows = [journal_row(j, include_checks=False) for j in touched]
    return {
        "status": "ok", "project": project.code, "searched": True,
        "topics_used": chosen, "topics_derived_from_project": derived,
        "jurisdiction_focus": jurisdiction_focus,
        "free_sources_only": True, "chargeable_sources_used": [],
        "providers": FREE_SOURCES,
        "count": len(rows), "journals": rows,
        "stored_total": int(session.scalar(
            select(func.count(models.Journal.id)).where(models.Journal.project_id == project.id)
        ) or 0),
        "provider_reports": reports,
        "sample_data": False,
        "legitimacy_state_of_rows": "DISCOVERED",
        "no_indexing_claim": NO_INDEXING_CLAIM_TEXT,
        "note": "every row arrived as identifiers and metadata a free register returned. "
                "APC figures and review processes taken from DOAJ or OpenAlex are the register's "
                "word, not the venue's, and stay unverified until legitimacy.py reads the "
                "venue's own page",
    }


@router.get("/projects/{ident}/journals/shortlist", summary="Ranked reading order for the stored venues")
def get_shortlist(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    top_n: int = Query(default=8, ge=1, le=50),
    manuscript_id: int | None = Query(default=None),
    subjects: list[str] = Query(default=[], max_length=12),
    jurisdictions: list[str] = Query(default=[], max_length=8),
    style_hint: str = Query(default="", max_length=120),
    assign_ranks: bool = Query(default=True,
                              description="false scores without assigning shortlisted_rank"),
) -> dict:
    """``rank_shortlist`` (ranks 1..n) or, with ``assign_ranks=false``, ``match_to_manuscript``.

    Both paths write bookkeeping columns on the journal rows — ``match_score`` and
    ``match_rationale`` always, ``shortlisted_rank`` when ranks are assigned. A rank is a reading
    order computed from the eight transparent fit factors (scope, topic/contribution,
    method/type, audience, jurisdiction, recent comparables, compliance and preferences) with
    APC affordability reported as a supporting constraint. It is not an endorsement, and
    ``REJECTED`` venues are dropped rather than ranked. ``weight_sensitivity`` re-ranks the same
    readings with each factor's weight nudged by 0.05, so a shortlist that only holds at the exact
    weights in ``MATCH_WEIGHTS`` reports that about itself.
    """
    deps.stamp_project(request, project.id)
    if assign_ranks:
        ranked = journal_shortlist.rank_shortlist(
            session, project.id, top_n, manuscript_id=manuscript_id,
            subjects=[s for s in subjects if s.strip()] or None,
            jurisdictions=[j for j in jurisdictions if j.strip()] or None,
            style_hint=style_hint)
    else:
        ms = assembly.latest(session, project.id, manuscript_id)
        ranked = journal_discovery.match_to_manuscript(
            session, project.id, ms or "", [s for s in subjects if s.strip()] or None,
            [j for j in jurisdictions if j.strip()] or None, style_hint)
        for position, row in enumerate(ranked[:top_n], start=1):
            row["provisional_position"] = position
    for row in ranked:
        journal = session.get(models.Journal, row.get("journal_id"))
        row["apc_estimate"] = (journal_discovery.apc_inr_estimate(journal)
                              if journal is not None else {})
        row["verification_status"] = str(journal.verification_status) if journal else ""
        row["issn"] = journal.issn_print or journal.issn_electronic if journal else ""
        row["selected_for_submission"] = bool(journal.selected_for_submission) if journal else False
    ms = assembly.latest(session, project.id, manuscript_id)
    return {
        "status": "ok", "project": project.code,
        "count": len(ranked), "shortlist": ranked,
        "ranked_by": "scope 0.25, topic/contribution 0.20, method/type 0.15, audience 0.10, "
                     "jurisdiction 0.10, recent comparables 0.10, compliance 0.05, "
                     "preferences 0.05",
        "manuscript": None if ms is None else {"id": ms.id, "version": int(ms.version or 0),
                                               "title": (ms.title or "")[:200],
                                               "words": int(ms.word_count or 0)},
        "remaining_budget_inr": journal_discovery.remaining_budget_inr(session, project.id),
        "weight_sensitivity": journal_discovery.weight_sensitivity(ranked),
        "auto_submission": journal_shortlist.NO_AUTO_SUBMISSION,
        "columns_written": (["shortlisted_rank", "match_score", "match_rationale"]
                            if assign_ranks else ["match_score", "match_rationale"]),
        "rejected_venues_dropped": True,
        "guarantee": NO_SUBMISSION_TEXT,
        "note": "a shortlist position is a reading order, not a decision; choosing the venue, "
                "paying and submitting are human acts behind named gates",
    }


@router.get("/projects/{ident}/journals/{journal_id}/requirements",
            summary="Versioned venue requirements and compliance against the latest manuscript")
def get_requirements(
    journal_id: int,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project")
    snapshot = venue_requirements.latest_snapshot(session, journal.id)
    manuscript = assembly.latest(session, project.id)
    compliance = (venue_requirements.compliance_report(session, journal, manuscript)
                  if manuscript is not None else None)
    return {
        "status": "ok", "project": project.code, "journal": journal_row(journal),
        "requirement_snapshot": None if snapshot is None else {
            "id": snapshot.id, "version": snapshot.version,
            "requirements": snapshot.requirements, "source_url": snapshot.source_url,
            "captured_from": snapshot.captured_from, "captured_by": snapshot.captured_by,
            "content_hash": snapshot.content_hash, "created_at": snapshot.created_at,
        },
        "compliance": compliance,
        "note": ("requirements are immutable snapshots; a missing snapshot means compliance "
                 "is measured against the journal row, which is not the venue's own page"),
    }


@router.get("/projects/{ident}/journals/{journal_id}/assessments",
            summary="Every fit assessment recorded for one venue, oldest first")
def get_assessments(
    journal_id: int,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """The readings behind the live ``match_score``/``match_rationale``, kept as they were scored.

    Runs no scoring and writes nothing: an operator asking how a venue got its rank must not change the
    rank by asking. Each archived row carries the eight component scores, the weights in force and the
    scorer version that produced it, so a ranking made under an earlier weighting is visible as one.
    """
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project")
    versions = journal_discovery.assessment_history(session, project.id, journal.code)
    return {
        "status": "ok", "project": project.code,
        "journal": journal_row(journal), "journal_code": journal.code,
        "count": len(versions),
        "scorer_version_now": journal_discovery.scorer_version(),
        "weights_now": dict(journal_discovery.MATCH_WEIGHTS),
        "assessments": versions,
        "note": ("each row is one write to the live columns, kept after the next one replaced it; "
                 "`position` is a reading order, not an endorsement, and a row whose scorer_version "
                 "differs from `scorer_version_now` was scored under different weights"),
        "guarantee": NO_SUBMISSION_TEXT,
    }


@router.post("/projects/{ident}/journals/{journal_id}/requirements", status_code=201,
             summary="Capture a new immutable requirement snapshot")
def capture_requirements(
    journal_id: int,
    body: RequirementBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project")
    actor, _ = deps.actor_identity(body.actor, request)
    row = venue_requirements.capture_snapshot(
        session, project.id, journal.id, body.requirements,
        source_url=body.source_url, captured_from=body.captured_from,
        actor=actor or "researcher", notes=body.notes)
    return {
        "status": "created", "project": project.code,
        "requirement_snapshot": {
            "id": row.id, "version": row.version, "requirements": row.requirements,
            "source_url": row.source_url, "captured_from": row.captured_from,
            "captured_by": row.captured_by, "content_hash": row.content_hash,
            "created_at": row.created_at,
        },
        "note": ("a snapshot records what was read; it does not claim the venue page was "
                 "machine-verified unless captured_from is MACHINE and the source URL is kept"),
    }


@router.get("/projects/{ident}/publication-recommendation",
            summary="Best/second/third venue with evidence, integrity blocks and active CFPs")
def get_publication_recommendation(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    manuscript_id: int | None = Query(default=None),
    cfp_limit: int = Query(default=5, ge=1, le=20),
) -> dict:
    """Deterministic 8-factor recommendation, never a model's opinion.

    Picks exclude any venue carrying a blocking integrity warning. Every venue is shown
    across twelve due-diligence dimensions, with the stored evidence and the state
    ``VERIFIED``/``PARTIAL``/``UNVERIFIED``/``INSUFFICIENT``/``DISCONTINUED``/``NO_RECORD``.
    Active CFPs are returned separately: availability is not legitimacy.
    """
    deps.stamp_project(request, project.id)
    try:
        return journal_recommendation.recommend_targets(
            session, project.id, manuscript_id=manuscript_id, cfp_limit=cfp_limit)
    except ValueError as exc:
        return deps.refuse(404, "recommendation_input_missing", str(exc), project=project.code)


@router.get("/projects/{ident}/journals/{journal_id}/legitimacy",
            summary="Machine findings for one venue, with the human look-ups named")
def venue_legitimacy(
    journal_id: int,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """The stored checks only — this route runs no check and writes no row.

    Each check row carries its own ``verification_status`` and says whether a machine or a human
    recorded it. The gated indexes appear as NOT_CHECKED with the exact official page to open.
    ``verdict`` is always ``null`` here: a legitimacy verdict is a person's decision, recorded on
    the PATCH route with their name.
    """
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project",
                           project=project.code)
    checks = [indexing_check_row(c) for c in (journal.indexing_checks or [])
              if isinstance(c, dict)]
    not_checked = [c for c in checks if str(c.get("status")) == journal_legitimacy.NOT_CHECKED]
    human_only_targets = [
        {"index": index, "official_list": spec.get("list", index),
         "url": spec.get("url", ""), "secondary_url": spec.get("secondary_url", ""),
         "list_document": spec.get("list_document", ""),
         "reachable_as_recorded": spec.get("reachable", ""),
         "how_to_check": spec.get("how", "")}
        for index, spec in journal_legitimacy.MANUAL_CHECK_TARGETS.items()]
    return {
        "status": "ok", "project": project.code,
        "journal": journal_row(journal, include_checks=False),
        "checks": checks,
        "checks_run_by_machine": [c["index"] for c in checks if c["machine_checked"]],
        "not_checked": [c["index"] for c in not_checked],
        "candidate_indexes": list(journal_legitimacy.CANDIDATE_INDEXES),
        "verdict": None,
        "who_can_decide": (
            "a named human researcher. A machine may only conclude "
            + ", ".join(AUTOMATED_STATES)
            + "; " + " and ".join(HUMAN_ONLY_STATES) + " are human verdicts, and "
            "journals.legitimacy.assess_legitimacy raises PermissionError for an automated "
            "signer whose evidence would otherwise support VERIFIED_LEGITIMATE"),
        "record_verdict_via": f"PATCH /api/v1/projects/{project.code}/journals/{journal.id}/verdict",
        "ugc_care": {
            "is_a_look_up_list_not_an_approval_system": True,
            "wording": journal_legitimacy.CARE_WORDING,
            "list_url": journal_legitimacy.MANUAL_CHECK_TARGETS["UGC-CARE"]["url"],
            "stored_note": journal.ugc_care_note,
        },
        "no_indexing_claim": NO_INDEXING_CLAIM_TEXT,
        "human_lookups_required": human_only_targets,
        "issn_authority": issn_report(journal),
        "red_flags": list(journal.red_flags or []),
        "weaknesses": list(journal.weaknesses or []),
        "apc": {"as_stated": journal.APC_amount,
                "verified_from_the_venues_own_page": bool(journal.APC_verified),
                "estimate": journal_discovery.apc_inr_estimate(journal),
                "paid_by_this_platform": False},
        "derived_by": "machine",
        "note": "flags and weaknesses are recorded absences and stated claims worth suspicion, "
                "not findings of misconduct; a check that could not be run is written as "
                "NOT_CHECKED, never as NOT_INDEXED",
    }


@router.post("/projects/{ident}/journals/{journal_id}/assess",
             summary="Run the free legitimacy checks (a machine may never reach a human verdict)")
def assess_venue(
    journal_id: int,
    body: AssessBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``assess_legitimacy`` with the caller's actor kind passed through unchanged.

    The HTTP gateway is only built when the network switches allow it; otherwise the stored rows
    are re-aggregated and the payload says no register was contacted. If the evidence would
    support ``VERIFIED_LEGITIMATE`` and the signer is not a person, the service raises
    ``PermissionError`` before writing — this route turns that into a 403 carrying its text, and
    the row keeps its previous state.
    """
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project")
    actor, actor_kind = deps.actor_identity(body.actor, request)
    allowed, reason = deps.network_state(settings, project)
    http = None
    if allowed and body.run_checks:
        from legalresearch.providers.http import HttpGateway

        http = HttpGateway(session, project.id, settings)
    before = {"legitimacy_state": str(journal.legitimacy_state or ""),
              "verification_status": str(journal.verification_status or "")}
    try:
        updated = journal_legitimacy.assess_legitimacy(
            session, journal.id, http=http, actor=actor or "legitimacy_agent",
            actor_kind=actor_kind, run_checks=body.run_checks)
    except PermissionError as exc:
        session.rollback()
        return deps.refuse(
            403, "human_verdict_required", str(exc),
            legitimacy_state_before=before["legitimacy_state"],
            note="the refusal happens before the row is written, so nothing was upgraded",
            record_verdict_via=f"PATCH /api/v1/projects/{project.code}/journals/{journal.id}/verdict")
    return {
        "status": "ok", "project": project.code,
        "journal": journal_row(updated),
        "before": before,
        "after": {"legitimacy_state": str(updated.legitimacy_state or ""),
                  "verification_status": str(updated.verification_status or "")},
        "signed_by": {"actor": actor, "actor_kind": actor_kind},
        "registers_contacted": bool(http is not None),
        "network_note": (reason or "free registers were contacted through the budget-gated gateway")
                        if not allowed or http is None else
                        "OpenAlex, DOAJ and Crossref only; the gated indexes remain NOT_CHECKED",
        "verdict": None,
        "who_can_decide": "a named human for " + " / ".join(HUMAN_ONLY_STATES),
        "no_indexing_claim": NO_INDEXING_CLAIM_TEXT,
        "guarantee": NO_SUBMISSION_TEXT,
    }


@router.patch("/projects/{ident}/journals/{journal_id}/verdict",
              summary="Record a human legitimacy verdict, and what they checked")
def record_verdict(
    journal_id: int,
    body: VerdictBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """A person's decision, stored with their name, their reason and the lists they opened.

    Machine signers get 403. ``VERIFIED_LEGITIMATE`` additionally requires a reason and a
    recorded finding for every index that is still NOT_CHECKED, because a verdict that says
    "legitimate" while resting on no content-list look-up is exactly the claim this platform
    refuses to make.
    """
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project")
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            f"a legitimacy verdict may only be recorded by a named human actor; got {actor!r} "
            f"(kind {actor_kind}). A machine may reach only {', '.join(AUTOMATED_STATES)} — "
            "run POST .../assess for the automated findings instead.",
            control="journal legitimacy verdict",
            machine_may_not_set=list(HUMAN_ONLY_STATES))
    wanted = str(body.verdict or "").strip().upper().replace(" ", "_")
    if wanted not in VERDICT_STATES:
        return deps.refuse(400, "unknown_verdict",
                           f"verdict must be one of: {', '.join(VERDICT_STATES)}; got "
                           f"{body.verdict!r}", allowed=list(VERDICT_STATES))
    # Validated with the other payload errors: a precondition outside the states a row can hold
    # could never have matched anything, so it is a typo to fix, not a conflict to re-read for.
    # The union with the row's current state keeps a write honest after the column gains a value
    # this module has never heard of.
    want = deps.version_precondition(
        request, body.expected_verdict,
        allowed=list(dict.fromkeys(list(PRECONDITION_STATES) + [str(journal.legitimacy_state or "")])),
        field="expected_verdict")
    note = body.note.strip()
    if wanted in HUMAN_ONLY_STATES and len(note) < 10:
        return deps.refuse(400, "note_required",
                           f"{wanted} is a verdict about a real venue: say why in `note` (which "
                           "lists you opened, on what date, and what they showed). The note is "
                           "stored on the row and in the audit trail.")

    checks = [dict(c) for c in (journal.indexing_checks or []) if isinstance(c, dict)]
    by_index = {str(c.get("index")): c for c in checks}
    recorded = []
    for item in body.recorded_checks:
        if not isinstance(item, dict):
            continue
        index = str(item.get("index") or "").strip()
        if not index:
            continue
        row = dict(by_index.get(index) or {"index": index})
        row.update({
            "status": str(item.get("status") or "HUMAN_RECORDED"),
            "verified": bool(item.get("verified")),
            "basis": "human_check",
            "recorded_by": actor,
            "recorded_by_kind": "USER",
            "recorded_on": str(item.get("checked_on") or "")[:40] or _iso(utc_now()),
            "evidence_url": str(item.get("evidence_url") or "")[:600],
            "manual_instructions": row.get("manual_instructions") or "",
            "note": (str(item.get("note") or "")[:900] or
                     "recorded by the named researcher; this platform did not reach the list"),
        })
        by_index[index] = row
        recorded.append(index)
    merged = list(by_index.values())
    still_open = [
        str(c.get("index")) for c in merged
        if str(c.get("index")) in journal_legitimacy.CANDIDATE_INDEXES
        and not c.get("verified")
        and str(c.get("index")).lower() not in {s.lower() for s in body.checked_indexes}
        and str(c.get("index")) not in recorded]
    if wanted == "VERIFIED_LEGITIMATE" and still_open:
        return deps.refuse(
            409, "indexes_unrecorded",
            f"VERIFIED_LEGITIMATE cannot be recorded while these indexes are unverified: "
            f"{', '.join(still_open)}. Add them to `recorded_checks` with what you saw on the "
            "official list, or record a lower state (PARTIALLY_VERIFIED says exactly that).",
            still_open=still_open,
            official_pages=[journal_legitimacy.MANUAL_CHECK_TARGETS.get(i, {}).get("url", "")
                            for i in still_open])

    before = {"legitimacy_state": str(journal.legitimacy_state or ""),
              "verification_status": str(journal.verification_status or ""),
              "indexing_checks": len(checks)}
    # The last gate before the overwrite. A legitimacy verdict is a person's finding about a real
    # venue; two tabs open on the same journal must not silently disagree, so the caller names the
    # state it read and a mismatch raises 409 stale_version instead of replacing it.
    versioning.check_state(journal.legitimacy_state, want, resource="journal", identity=journal.code)
    journal.legitimacy_state = wanted
    journal.verification_status = VERDICT_STATUS[wanted]
    journal.indexing_checks = merged
    journal.last_checked_at = utc_now()
    stamp = (f"verdict {wanted} recorded by {actor} on {_iso(utc_now())}"
             + (f": {note}" if note else "")
             + (f"; human findings for {', '.join(recorded)}" if recorded else "")
             + (f"; still unrecorded: {', '.join(still_open)}" if still_open else ""))
    journal.notes = (f"{journal.notes} | {stamp}" if journal.notes else stamp)[:4000]
    if wanted == "VERIFIED_LEGITIMATE":
        journal.ugc_care_note = CARE_LIST_TEXT
    session.flush()
    project_service.audit(
        session, project.id, "api.journal_verdict_recorded", "journal", journal.id,
        before=before,
        after={"legitimacy_state": wanted, "verification_status": str(journal.verification_status),
               "note": note[:1500], "checked_indexes": body.checked_indexes[:12],
               "recorded_checks": recorded[:12], "still_unrecorded": still_open[:12],
               "recorded_by": actor, "recorded_by_kind": "USER"},
        actor=actor, actor_kind="USER")
    return {
        "status": "recorded", "project": project.code,
        "journal": journal_row(journal),
        "verdict": {"state": wanted, "recorded_by": actor, "recorded_by_kind": "USER",
                    "recorded_at": _iso(journal.last_checked_at), "note": note,
                    "checked_indexes": body.checked_indexes, "recorded_checks": recorded,
                    "still_unrecorded": still_open},
        "before": before,
        "expected_verdict": want,
        "machine_may_not_record": list(HUMAN_ONLY_STATES),
        "note": "the verdict, the reason and the name are on the row and in the audit trail. "
                "Rows whose basis is human_check are what this person says they saw on an "
                "official list; the platform never reached those lists itself",
        "guarantee": NO_SUBMISSION_TEXT,
    }


@router.post("/projects/{ident}/journals/{journal_id}/package",
             summary="Build the submission package locally. Nothing is transmitted")
def package_submission(
    journal_id: int,
    body: PackageBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``prepare_submission_package`` into ``settings.export_dir`` only.

    It writes ``manuscript_anonymised.md``, a cover-letter draft, highlights, an unchecked
    checklist, the styled bibliography and ``README_DO_NOT_SUBMIT_AUTOMATICALLY.txt``, opens the
    ``JOURNAL_SELECTION`` gate as PENDING and creates a ``PublicationSubmission`` row in state
    ``PREPARED``. Asking for ``submit`` or ``transmit`` is refused before the filesystem is
    touched.
    """
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project")
    if body.submit or body.transmit:
        try:
            journal_shortlist.refuse_auto_submission("package request submit/transmit=True")
        except PermissionError as exc:
            return deps.refuse(409, "submission_not_automated", str(exc),
                              no_submission_performed=True,
                              human_steps=human_submission_steps(project, journal))
    ms = assembly.latest(session, project.id, body.manuscript_id)
    if ms is None:
        return deps.refuse(404, "manuscript_not_found",
                           f"project {project.code} has no manuscript to package")
    target, refusal = resolve_export_directory(settings, body.directory)
    if target is None:
        return deps.refuse(400, "path_outside_export_dir", refusal,
                           export_root=str(Settings().export_dir), requested=body.directory)
    actor, actor_kind = deps.actor_identity(body.actor, request)
    try:
        result = journal_shortlist.prepare_submission_package(
            session, project.id, journal.id, ms.id, target,
            author_identity=[str(a)[:120] for a in body.author_identity][:24],
            submit=False, transmit=False)
    except PermissionError as exc:
        return deps.refuse(409, "submission_not_automated", str(exc),
                           no_submission_performed=True)
    except ValueError as exc:
        return deps.refuse(400, "package_failed", str(exc),
                           note="the venue and the manuscript must both belong to this project")
    submission = session.get(models.PublicationSubmission, result.get("submission_id") or 0)
    project_service.audit(session, project.id, "api.submission_packaged",
                          "publication_submission", result.get("submission_id") or "",
                          after={"code": result.get("code"), "journal": journal.code,
                                 "files": len(result.get("files") or []), "transmitted": False},
                          actor=actor, actor_kind=actor_kind)
    return {
        "status": "prepared", "project": project.code,
        "package": result,
        "submission": None if submission is None else submission_row(submission, session),
        "written_under": str(target),
        "transmitted": False,
        "submitted": False,
        "apc_estimate": journal_discovery.apc_inr_estimate(journal),
        "remaining_budget_inr": journal_discovery.remaining_budget_inr(session, project.id),
        "gates_opened": [result.get("approval_gate")],
        "human_steps": human_submission_steps(project, journal, submission),
        "guarantee": NO_SUBMISSION_TEXT,
        "note": "anonymisation is a best-effort machine pass over the body — an author must read "
                "the file before submitting; every checklist box starts unchecked because this "
                "software cannot know whether a step was done",
    }


@router.post("/projects/{ident}/journals/{journal_id}/submit",
             summary="Refused: this platform never submits a manuscript")
def submit_to_venue(
    journal_id: int,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Always **409**. Present so that "submit this" gets a stated reason instead of a 404.

    The route calls ``journals.shortlist.refuse_auto_submission`` and reports its own words, so
    the refusal comes from the guard, not from a paraphrase of it. No submission row is created,
    no package is touched, no request leaves the machine.
    """
    deps.stamp_project(request, project.id)
    journal = deps.row_or_404(session.get(models.Journal, journal_id), "journal", journal_id)
    if journal.project_id != project.id:
        return deps.refuse(404, "journal_not_in_project",
                           f"journal {journal_id} belongs to another project")
    submission = session.scalar(
        select(models.PublicationSubmission)
        .where(models.PublicationSubmission.project_id == project.id,
               models.PublicationSubmission.journal_id == journal.id)
        .order_by(models.PublicationSubmission.id.desc()))
    service_text = ""
    try:
        journal_shortlist.refuse_auto_submission(f"{journal.code} via {project.code}")
    except PermissionError as exc:
        service_text = str(exc)
    project_service.audit(
        session, project.id, "api.submission_refused", "journal", journal.id,
        after={"requested_by": request.headers.get("x-actor", ""),
               "no_submission_performed": True, "reason": service_text[:500]})
    return deps.refuse(
        409, "submission_not_automated",
        service_text or NO_SUBMISSION_TEXT,
        auto_submission=journal_shortlist.NO_AUTO_SUBMISSION,
        no_submission_performed=True,
        nothing_transmitted=True,
        gates=[ApprovalGate.JOURNAL_SELECTION.value, ApprovalGate.SUBMIT_PAPER.value,
               ApprovalGate.MAKE_PAYMENT.value],
        gate_states={
            "journal_selected_for_submission": bool(journal.selected_for_submission),
            "submission_approval_state": str(submission.submission_approval_state)
                                         if submission else "NO_PACKAGE",
        },
        package_exists=submission is not None,
        human_steps=human_submission_steps(project, journal, submission),
        what_this_platform_did=("recorded the refusal in the audit trail as "
                               "api.submission_refused; opened nothing, sent nothing, paid nothing"),
    )


@router.get("/projects/{ident}/submissions", summary="Prepared packages; submitted only if a human said so")
def list_submissions(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """Every row is ``submitted: false`` unless a person recorded a date and a reference.

    Each row is put through ``assert_not_submitted``, which is the service's own consistency
    check: a row claiming a submitted state with no ``submitted_manually_on`` date, or with no
    APPROVED gate behind it, comes back as ``state_consistency.consistent: false`` with the
    service's complaint rather than being quietly presented as prepared.
    """
    deps.stamp_project(request, project.id)
    rows = session.scalars(
        select(models.PublicationSubmission)
        .where(models.PublicationSubmission.project_id == project.id)
        .order_by(models.PublicationSubmission.id.desc()).limit(limit)
    ).all()
    out = [submission_row(s, session) for s in rows]
    inconsistent = [r for r in out if not r["state_consistency"]["consistent"]]
    return {
        "status": "ok", "project": project.code, "count": len(out),
        "submissions": out,
        "submitted_count": sum(1 for r in out if r["submitted"]),
        "prepared_count": sum(1 for r in out
                             if str(r["status"]) in journal_shortlist.ALLOWED_MACHINE_STATES),
        "inconsistent_rows": [r["code"] for r in inconsistent],
        "machine_writable_states": list(journal_shortlist.ALLOWED_MACHINE_STATES),
        "transmitted_by_this_platform": False,
        "guarantee": NO_SUBMISSION_TEXT,
        "note": "a package is prepared work product; the act of submitting belongs to a person "
                "and is recorded, never performed, by PATCH /api/v1/journals/submissions/{code}/record",
    }


@router.post("/journals/submissions/{submission_code}/submit",
             summary="Refused: no route in this API submits a manuscript")
def submit_package(
    submission_code: str,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """The path the approvals area documents: **409**, always, for every caller.

    ``submission_code`` accepts the human-readable code (``SUB-0001``) or the numeric id. The row
    is not touched: no status, no date, no approval field changes here.
    """
    submission = session.scalar(
        select(models.PublicationSubmission).where(
            models.PublicationSubmission.code == str(submission_code).strip().upper()))
    if submission is None:
        submission = session.get(models.PublicationSubmission, int(str(submission_code) or 0))
    if submission is None:
        raise deps.HTTPException(status_code=404,
                                 detail=f"no submission matching {submission_code!r}")
    deps.stamp_project(request, submission.project_id)
    journal = submission.journal
    project = session.get(models.ResearchProject, submission.project_id)
    service_text = ""
    try:
        journal_shortlist.refuse_auto_submission(
            f"{journal.title if journal else '?'} ({journal.code if journal else '?'})")
    except PermissionError as exc:
        service_text = str(exc)
    project_service.audit(
        session, submission.project_id, "api.submission_refused", "publication_submission",
        submission.id, after={"requested_path": f"/journals/submissions/{submission_code}/submit",
                              "no_submission_performed": True, "reason": service_text[:400]})
    return deps.refuse(
        409, "submission_not_automated",
        service_text or NO_SUBMISSION_TEXT,
        submission=submission.code, status=str(submission.status or ""),
        approval_state=str(submission.submission_approval_state or ""),
        no_submission_performed=True, nothing_transmitted=True,
        human_steps=(human_submission_steps(project, journal, submission)
                     if project and journal else ["record the venue on the submission first"]),
        record_your_own_submission=f"PATCH /api/v1/journals/submissions/{submission.code}/record",
    )


@router.patch("/journals/submissions/{submission_code}/record",
              summary="A human records that THEY submitted the package")
def record_submission(
    submission_code: str,
    body: SubmissionRecordBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """The only way a submission ever becomes ``submitted: true`` — a person's own statement.

    Needs a named human, a date, the SUBMIT_PAPER gate actually APPROVED, and the reference the
    venue gave. It writes the same columns the orchestrator's ``A07-submit`` step writes
    (``submitted_manually_on``, ``submission_reference``, ``approved_by``, ``approved_at``) and
    then re-runs ``assert_not_submitted`` so the row's own consistency is confirmed by the
    service rather than by this handler.
    """
    submission = session.scalar(
        select(models.PublicationSubmission).where(
            models.PublicationSubmission.code == str(submission_code).strip().upper()))
    if submission is None:
        submission = session.get(models.PublicationSubmission, int(str(submission_code) or 0))
    if submission is None:
        raise deps.HTTPException(status_code=404,
                                 detail=f"no submission matching {submission_code!r}")
    project = deps.project_by_ident(session, submission.project_id)
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            f"only the person who actually submitted a manuscript may record it; got {actor!r} "
            f"(kind {actor_kind})",
            control="publication submission record")
    if not body.submitted:
        return deps.refuse(
            409, "nothing_to_record",
            "submitted must be true — this route records a submission a person performed. To "
            "build the package, use POST .../journals/{journal_id}/package",
            submission=submission.code)
    from legalresearch.domain.timeutils import parse_date

    when = parse_date(body.submitted_on)
    if when is None:
        return deps.refuse(400, "submitted_on_required",
                           f"submitted_on must be an ISO date; got {body.submitted_on!r}. A "
                           "submission without a recorded date stays 'prepared'.")
    if not body.reference.strip():
        return deps.refuse(400, "reference_required",
                           "record the confirmation/reference the venue gave you, so the entry "
                           "can be checked later against the journal's own record")

    # A project may hold several historical SUBMIT_PAPER records (e.g. a rejected one followed by
    # an approved one), so pick the newest APPROVED record that is actually valid for this
    # submission: bound to it when the gate names a submission subject, not expired, and not
    # already consumed by an earlier recorded submission.
    now = utc_now()
    candidates = list(session.scalars(
        select(models.ApprovalRecord)
        .where(models.ApprovalRecord.project_id == project.id,
               models.ApprovalRecord.gate == ApprovalGate.SUBMIT_PAPER,
               models.ApprovalRecord.state == ApprovalState.APPROVED)
        .order_by(models.ApprovalRecord.decided_at.desc(), models.ApprovalRecord.id.desc())))

    def _expired(row: models.ApprovalRecord) -> bool:
        expires = row.expires_at
        if expires is None:
            return False
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires <= now

    def _bound_to_submission(row: models.ApprovalRecord) -> bool:
        subject_type = str(row.subject_type or "").strip().lower()
        subject_id = str(row.subject_id or "").strip()
        if subject_type in ("submission", "publication_submission"):
            return bool(subject_id) and subject_id in (str(submission.id),
                                                       str(submission.code or ""))
        return True

    gate = None
    blocked = ""
    for candidate in candidates:
        if not _bound_to_submission(candidate):
            blocked = blocked or "gate_subject_mismatch"
            continue
        if _expired(candidate):
            blocked = blocked or "gate_expired"
            continue
        if candidate.consumed_at is not None:
            blocked = blocked or "approval_consumed"
            continue
        gate = candidate
        break
    if gate is None:
        latest_id = candidates[0].id if candidates else None
        if blocked == "approval_consumed":
            return deps.refuse(
                409, "approval_consumed",
                "the approved SUBMIT_PAPER gate was already consumed by an earlier recorded "
                "submission; a new human decision is required before another submission can be "
                "recorded",
                gate=ApprovalGate.SUBMIT_PAPER.value, approval_id=latest_id,
                note="an approval authorises one recorded submission; it cannot be replayed")
        if blocked == "gate_expired":
            return deps.refuse(
                409, "gate_expired",
                "the approved SUBMIT_PAPER gate has expired and cannot authorise a submission",
                gate=ApprovalGate.SUBMIT_PAPER.value, approval_id=latest_id,
                note="an expired approval is not consent; ask a named person to decide a new gate")
        if blocked == "gate_subject_mismatch":
            return deps.refuse(
                409, "gate_subject_mismatch",
                "the approved SUBMIT_PAPER gate is bound to a different submission; it cannot "
                "authorise this one",
                gate=ApprovalGate.SUBMIT_PAPER.value, approval_id=latest_id,
                note="a subject-scoped approval covers only the object it names")
        state = str(submission.submission_approval_state or "")
        return deps.refuse(
            409, "gate_not_approved",
            "the SUBMIT_PAPER gate is not APPROVED by a named person, so this platform will not "
            f"mark a submission complete (gate state: {state or 'no record'}). Decide it first at "
            "POST /api/v1/approvals/{approval_id}/decision.",
            gate=ApprovalGate.SUBMIT_PAPER.value,
            approval_id=latest_id,
            note="approving the gate records the decision only; it still submits nothing")

    before = {"status": str(submission.status or ""),
              "submitted_manually_on": _iso(submission.submitted_manually_on),
              "submission_approval_state": str(submission.submission_approval_state or "")}
    submission.submitted_manually_on = when
    submission.submission_reference = body.reference.strip()[:128]
    submission.status = (body.status.strip().upper() or "SUBMITTED_BY_AUTHOR")[:48]
    submission.approved_by = actor[:64]
    submission.approved_at = now
    submission.submission_approval_state = ApprovalState.APPROVED
    if body.note.strip():
        submission.notes = f"{submission.notes} | {body.note.strip()}"[:4000]
    gate.consumed_at = now
    gate_payload = dict(gate.payload or {})
    gate_payload["consumed_by_name"] = actor[:200]
    gate_payload["consumed_for"] = "submission_recorded"
    gate_payload["consumed_submission"] = str(submission.code)
    gate.payload = gate_payload
    session.flush()
    verdict = journal_shortlist.assert_not_submitted(session, submission.id, action="verify")
    project_service.audit(
        session, project.id, "approval.consumed", "approval_record", gate.id,
        before={"consumed_at": ""},
        after={"gate": ApprovalGate.SUBMIT_PAPER.value, "consumed_at": _iso(gate.consumed_at),
               "consumed_by_name": actor, "consumed_for": "submission_recorded",
               "submission": submission.code},
        actor=actor, actor_kind="USER")
    project_service.audit(
        session, project.id, "submission.recorded_by_author", "publication_submission",
        submission.id, before=before,
        after={"reference": submission.submission_reference, "status": submission.status,
               "submitted_manually_on": _iso(submission.submitted_manually_on),
               "performed_by": actor, "transmitted_by_platform": False,
               "approval_id": gate.id},
        actor=actor, actor_kind="USER")
    return {
        "status": "recorded", "project": project.code,
        "submission": submission_row(submission, session),
        "service_consistency_check": verdict,
        "recorded_by": {"actor": actor, "actor_kind": "USER"},
        "before": before,
        "note": "a person states that they submitted it themselves; the platform performed no "
                "upload, sent no email and paid no fee",
        "guarantee": NO_SUBMISSION_TEXT,
    }
