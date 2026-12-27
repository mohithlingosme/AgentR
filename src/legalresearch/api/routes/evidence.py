"""Claims, evidence links, the ledger, and the only two paths to ``VERIFIED``.

This module is where the platform's honesty guarantee is enforced:

* A machine client **may** create a claim and **may** attach evidence to it — those are
  candidate statements, created ``NOT_VERIFIED`` with their provenance label.
* A machine client **may not** set a claim or a source to ``VERIFIED`` /
  ``PARTIALLY_VERIFIED``. The only routes that can are ``/claims/{id}/verification`` and
  ``/sources/{id}/verification``, which hand the caller's actor name to
  ``evidence.ledger.set_claim_verification`` / ``set_source_verification``. Those functions
  raise ``VerificationDenied`` for a non-human signer or an unmet precondition, and this API
  turns that into **HTTP 403 carrying the real reason** — it is never swallowed, never
  retried as a human, and never downgraded to a warning.
* ``attach_evidence`` is the only way to link a source to a claim, so pinpoints and locators
  come from the captured text (a quote that cannot be located is demoted to inference by the
  ledger itself), not from a caller's assertion.
* Editing a claim's *text* resets nothing silently, but the API refuses a ``verification_status``
  field on any write that is not the verification route.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.db import models
from legalresearch.domain.enums import (
    ProvenanceKind, ReviewerStatus, SourceKind, VerificationStatus,
)
from legalresearch.evidence import ledger
from legalresearch.evidence.ledger import RELATIONS, LEDGER_COLUMNS, VerificationDenied
from legalresearch.services import projects as project_service
from legalresearch.services import versioning

router = APIRouter(tags=["evidence"])

IMPORTANCE = ("CORE", "SUPPORTING", "MINOR")
CLAIM_TYPES = ("legal_proposition", "factual_assertion", "interpretive_claim",
               "comparative_claim", "recommendation")


class ClaimCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_text: str = Field(min_length=12, max_length=8000)
    claim_type: str = "legal_proposition"
    expected_source_kind: str = SourceKind.PRIMARY_LEGAL_AUTHORITY.value
    jurisdiction: str = ""
    statute_ref: str = ""
    case_ref: str = ""
    importance: str = "SUPPORTING"
    question_code: str = ""
    thesis_link: str = ""
    notes: str = ""
    created_by: str = "researcher"
    provenance: str = ProvenanceKind.RESEARCHER_INPUT.value
    verification_status: str | None = Field(
        default=None,
        description="accepted only when it equals NOT_VERIFIED; anything else is refused — "
                    "use POST /claims/{id}/verification with a named human")


class ClaimPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_text: str | None = Field(default=None, min_length=12, max_length=8000)
    claim_type: str | None = None
    statute_ref: str | None = None
    case_ref: str | None = None
    importance: str | None = None
    question_code: str | None = None
    thesis_link: str | None = None
    notes: str | None = None
    disputed: bool | None = None
    actor: str = "researcher"
    verification_status: str | None = None


class EvidenceAttach(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: int | None = None
    source_code: str | None = None
    relation: str = "SUPPORTS"
    locator: str = Field(default="", max_length=192,
                        description="stored as the evidence locator (section reference form)")
    section_ref: str = Field(default="", max_length=96)
    paragraph: str = Field(default="", max_length=64)
    page: int | None = Field(default=None, ge=1)
    pinpoint: str = Field(default="", max_length=256)
    quote_text: str = ""
    quote_provenance: str = ProvenanceKind.VERBATIM_QUOTE.value
    confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    note: str = ""
    added_by: str = "researcher"


class VerificationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(min_length=1, description=" | ".join(VerificationStatus.values()))
    actor: str = Field(min_length=1, description="the named human reviewer — required")
    note: str = ""
    reviewer_status: str | None = None
    expected_status: str = Field(
        default="",
        description="optional precondition: the verification status the caller believes the row "
                    "still carries. A mismatch answers 409 stale_version instead of overwriting a "
                    "sign-off the caller never saw. ``If-Match`` carries the same value.")


def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def claim_row(claim: models.ExtractedClaim, summary: ledger.SupportSummary | None = None) -> dict:
    return {
        "id": claim.id,
        "code": claim.code,
        "claim_text": claim.claim_text,
        "claim_type": claim.claim_type,
        "expected_source_kind": str(claim.expected_source_kind or ""),
        "jurisdiction": claim.jurisdiction,
        "statute_ref": claim.statute_ref,
        "case_ref": claim.case_ref,
        "importance": claim.importance,
        "question_code": claim.question_code,
        "thesis_link": claim.thesis_link,
        "verification_status": str(claim.verification_status or ""),
        # The value a later verification may name as its precondition. The status is the version:
        # it is what a reviewer read, it changes exactly when a sign-off is worth protecting, and
        # it needs no column.
        "verification_version": str(claim.verification_status or ""),
        "etag": f'"{claim.verification_status}"',
        "reviewer_status": str(claim.reviewer_status or ""),
        "needs_pinpoint": bool(claim.needs_pinpoint),
        "disputed": bool(claim.disputed),
        "settled_by_approval": str(claim.settled_by_approval or ""),
        "risk_note": claim.risk_note,
        "provenance": str(claim.provenance or ""),
        "machine_derived": str(claim.provenance or "") in (
            ProvenanceKind.AI_EXTRACTION.value, ProvenanceKind.AI_INFERENCE.value),
        "created_by": claim.created_by,
        "is_sample_data": bool(claim.is_sample_data),
        "manuscript_refs": list(claim.manuscript_refs or []),
        "evidence_count": len(claim.evidences or []),
        "last_evidence_change_at": _iso(claim.last_evidence_change_at),
        "updated_at": _iso(claim.updated_at),
        "support": summary.as_dict() if summary is not None else None,
    }


def evidence_row(ev: models.ClaimEvidence, source: models.ResearchSource | None = None) -> dict:
    src = source or ev.source
    return {
        "id": ev.id,
        "claim_id": ev.claim_id,
        "source_id": ev.source_id,
        "source_code": src.code if src else "",
        "source_kind": str(src.kind) if src else "",
        "title": (src.title[:200] if src else ""),
        "relation": ev.relation,
        "pinpoint": ev.pinpoint,
        "locator": ev.locator,
        "section_ref": ev.section_ref,
        "paragraph": ev.paragraph,
        "page": ev.page,
        "quote_text": ev.quote_text,
        "quote_provenance": str(ev.quote_provenance or ""),
        "url": ev.url,
        "source_url": (src.landing_url or src.url) if src else ev.url,
        "doi": ev.doi,
        "published_or_notified_on": ev.published_or_notified_on,
        "legal_status": ev.legal_status,
        "verification_status": str(ev.verification_status or ""),
        "reviewer_status": str(ev.reviewer_status or ""),
        "confidence": float(ev.confidence or 0),
        "added_by": ev.added_by,
        "is_sample_data": bool(ev.is_sample_data),
        "note": ev.note,
        "added_at": _iso(ev.added_at),
    }


def _claim_or_404(session: Session, ident: Any) -> models.ExtractedClaim:
    row = session.get(models.ExtractedClaim, int(ident)) if str(ident).isdigit() else None
    if row is None:
        row = session.scalar(select(models.ExtractedClaim)
                            .where(models.ExtractedClaim.code == str(ident)))
    return deps.row_or_404(row, "claim", ident)


def _denied(session: Session, project_id: int, action: str, entity: str, entity_id: Any,
            exc: Exception, actor: str, **extra) -> Any:
    """``VerificationDenied`` becomes 403 with its real text, plus a security audit row."""
    project_service.audit(session, project_id, f"api.{action}.denied", entity, entity_id or "",
                          after={"reason": str(exc)[:500], **{k: str(v)[:200] for k, v in extra.items()}},
                          actor=actor, actor_kind="AGENT")
    return deps.refuse(403, "verification_denied", str(exc),
                       attempted_by=actor, allowed_signer="a named human reviewer",
                       control="evidence.ledger HUMAN_ONLY_STATUSES")


# ------------------------------------------------------------------ claims


@router.get("/projects/{ident}/claims", summary="Claims with their support state")
def list_claims(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    verification_status: str | None = Query(default=None),
    importance: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict:
    stmt = (select(models.ExtractedClaim)
            .where(models.ExtractedClaim.project_id == project.id)
            .order_by(models.ExtractedClaim.code))
    if verification_status:
        stmt = stmt.where(models.ExtractedClaim.verification_status ==
                          deps.coerce_or_400(verification_status, VerificationStatus,
                                            "verification_status"))
    if importance:
        stmt = stmt.where(models.ExtractedClaim.importance == importance.strip().upper())
    if q:
        stmt = stmt.where(models.ExtractedClaim.claim_text.ilike(f"%{q.strip()}%"))
    rows = list(session.scalars(stmt.limit(limit)).all())
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "verification_statuses": VerificationStatus.values(), "importance": list(IMPORTANCE),
        "claim_types": list(CLAIM_TYPES),
        "note": "verification_status is a human judgement; machine_derived marks text an "
                "assistant wrote, which is not the same as being verified",
        "claims": [claim_row(c, ledger.support_summary(session, c.id)) for c in rows],
    }


@router.post("/projects/{ident}/claims", status_code=201, summary="Create a claim (never pre-verified)")
def create_claim(
    body: ClaimCreate,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Machine clients may create claims; every created claim is ``NOT_VERIFIED``."""
    wanted = str(body.verification_status or "").strip().upper()
    if wanted and wanted != VerificationStatus.NOT_VERIFIED.value:
        return deps.refuse(
            403, "verification_denied",
            f"a claim cannot be created as {wanted}. Create it as NOT_VERIFIED, attach evidence "
            f"with a locator, then have a named human call "
            f"POST /api/v1/claims/{{id}}/verification.",
            attempted_by=body.created_by, control="evidence.ledger HUMAN_ONLY_STATUSES")
    kind = deps.coerce_or_400(body.expected_source_kind, SourceKind, "expected_source_kind") \
        or SourceKind.PRIMARY_LEGAL_AUTHORITY
    provenance = deps.coerce_or_400(body.provenance, ProvenanceKind, "provenance") \
        or ProvenanceKind.RESEARCHER_INPUT
    importance = (body.importance or "SUPPORTING").strip().upper()
    if importance not in IMPORTANCE:
        return deps.refuse(400, "unknown_importance", f"importance must be one of {IMPORTANCE}")
    actor, actor_kind = deps.actor_identity(body.created_by, request)
    try:
        claim = ledger.create_claim(
            session, project.id, body.claim_text,
            claim_type=(body.claim_type or "legal_proposition").strip()[:48],
            expected_source_kind=kind,
            jurisdiction=body.jurisdiction or project.jurisdiction,
            statute_ref=body.statute_ref.strip(), case_ref=body.case_ref.strip(),
            importance=importance, question_code=body.question_code.strip(),
            created_by=actor, provenance=provenance, notes=body.notes)
    except ValueError as exc:
        return deps.refuse(400, "claim_rejected", str(exc))
    if body.thesis_link:
        claim.thesis_link = body.thesis_link.strip()[:4000]
        session.flush()
    project_service.audit(session, project.id, "api.claim_created", "extracted_claim", claim.id,
                          after={"code": claim.code, "verification_status": str(claim.verification_status),
                                 "provenance": str(claim.provenance)},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "created", "claim": claim_row(claim, ledger.support_summary(session, claim.id)),
            "note": "created as NOT_VERIFIED; it also needs a supporting source with a locator "
                    "before a human can verify it"}


@router.get("/claims/{claim_id}", summary="One claim with every evidence link")
def get_claim(
    claim_id: str,
    session: Session = Depends(deps.db_session),
) -> dict:
    claim = _claim_or_404(session, claim_id)
    summary = ledger.support_summary(session, claim.id)
    links = list(session.scalars(
        select(models.ClaimEvidence).where(models.ClaimEvidence.claim_id == claim.id)
        .order_by(models.ClaimEvidence.id)
    ).all())
    ok, blockers = ledger.can_verify(session, claim.id)
    return {"status": "ok", "project": claim.project_id,
            "claim": claim_row(claim, summary),
            "evidence": [evidence_row(ev) for ev in links],
            "citation_ready": ledger.claims_citation_ready(session, claim.id),
            "can_be_verified": ok,
            "verification_blockers": blockers,
            "note": "blockers are what a human reviewer would be signing past; the API will "
                    "still refuse a machine signer whatever the blockers say"}


@router.patch("/claims/{claim_id}", summary="Edit a claim (verification is not editable here)")
def patch_claim(
    claim_id: str,
    body: ClaimPatch,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    claim = _claim_or_404(session, claim_id)
    wanted = str(body.verification_status or "").strip().upper()
    if wanted and wanted != str(claim.verification_status or "").upper():
        return deps.refuse(
            403, "verification_denied",
            f"verification_status cannot be changed through PATCH. Use "
            f"POST /api/v1/claims/{claim.code}/verification with a named human reviewer.",
            attempted_by=body.actor, current=str(claim.verification_status), requested=wanted,
            control="evidence.ledger HUMAN_ONLY_STATUSES")
    actor, actor_kind = deps.actor_identity(body.actor, request)
    data = body.model_dump(exclude_unset=True, exclude={"actor", "verification_status"})
    if "importance" in data and data["importance"]:
        importance = str(data["importance"]).strip().upper()
        if importance not in IMPORTANCE:
            return deps.refuse(400, "unknown_importance", f"importance must be one of {IMPORTANCE}")
        data["importance"] = importance
    if "claim_type" in data and data["claim_type"]:
        data["claim_type"] = str(data["claim_type"]).strip()[:48]
    before: dict[str, Any] = {}
    for field, value in data.items():
        if value is None or not hasattr(claim, field):
            continue
        before[field] = str(getattr(claim, field))
        setattr(claim, field, value)
    if "claim_text" in before:
        # A rewritten proposition is a new proposition: it loses a prior human sign-off.
        if str(claim.verification_status) != VerificationStatus.NOT_VERIFIED.value:
            claim.verification_status = VerificationStatus.NOT_VERIFIED
            claim.reviewer_status = ReviewerStatus.UNREVIEWED
            before["verification_status"] = str(claim.verification_status)
    session.flush()
    project_service.audit(session, claim.project_id, "api.claim_updated", "extracted_claim",
                         claim.id, before=before, after=deps.redact(data),
                         actor=actor, actor_kind=actor_kind)
    return {"status": "updated", "changed": sorted(before),
            "claim": claim_row(claim, ledger.support_summary(session, claim.id)),
            "note": "editing the statement resets its verification, because the old sign-off "
                    "was about different words"}


@router.delete("/claims/{claim_id}", summary="Remove a claim, code confirmed by a human")
def delete_claim(
    claim_id: str,
    body: dict,
    session: Session = Depends(deps.db_session),
) -> dict:
    claim = _claim_or_404(session, claim_id)
    confirm = str(body.get("confirm_code") or "").strip()
    actor, actor_kind = deps.human_signature(body.get("actor"))
    if confirm != claim.code:
        return deps.refuse(409, "confirm_code_mismatch",
                           f"pass confirm_code={claim.code!r} to delete this claim",
                           expected=claim.code, got=confirm)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           f"deleting a ledger row needs a named human actor; got {actor!r}")
    project_service.audit(session, claim.project_id, "api.claim_deleted", "extracted_claim",
                         claim.id, before={"code": claim.code,
                                          "verification_status": str(claim.verification_status),
                                          "evidence_count": len(claim.evidences or [])},
                         actor=actor, actor_kind="USER")
    session.delete(claim)
    session.flush()
    return {"status": "deleted", "code": claim.code,
            "note": "its evidence links went with it; the sources themselves are untouched"}


# ---------------------------------------------------------------- evidence links


@router.post("/claims/{claim_id}/evidence", status_code=201,
            summary="Link a source to a claim with a locator")
def attach_evidence(
    claim_id: str,
    body: EvidenceAttach,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """``ledger.attach_evidence`` is the only link path, so pinpoints stay checkable.

    ``locator`` is accepted for the caller's convenience and stored as ``section_ref``: the
    ledger builds the final locator from section/¶/page and falls back to the pinpoint, which
    is what keeps a locator consistent with the captured text instead of a free-floating string.
    """
    claim = _claim_or_404(session, claim_id)
    relation = (body.relation or "SUPPORTS").strip().upper()
    if relation not in RELATIONS:
        return deps.refuse(400, "unknown_relation", f"relation must be one of {sorted(RELATIONS)}")
    source = None
    if body.source_id:
        source = session.get(models.ResearchSource, int(body.source_id))
        if source is not None and source.project_id != claim.project_id:
            return deps.refuse(409, "source_project_mismatch",
                               f"{source.code} belongs to another project")
    elif body.source_code:
        source = session.scalar(select(models.ResearchSource).where(
            models.ResearchSource.project_id == claim.project_id,
            models.ResearchSource.code == body.source_code.strip()))
    if source is None:
        return deps.refuse(404, "source_not_found",
                           "supply an existing source_id or source_code from this project")
    provenance = deps.coerce_or_400(body.quote_provenance, ProvenanceKind, "quote_provenance") \
        or ProvenanceKind.VERBATIM_QUOTE
    actor, actor_kind = deps.actor_identity(body.added_by, request)
    try:
        ev = ledger.attach_evidence(
            session, claim.id, source.id,
            relation=relation, pinpoint=body.pinpoint.strip(),
            quote_text=body.quote_text, quote_provenance=provenance,
            page=body.page, paragraph=body.paragraph.strip(),
            section_ref=(body.section_ref or body.locator).strip()[:96],
            confidence=float(body.confidence), added_by=actor, note=body.note.strip())
    except ValueError as exc:
        return deps.refuse(400, "evidence_rejected", str(exc))
    project_service.audit(session, claim.project_id, "api.evidence_attached", "claim_evidence",
                         ev.id, after={"claim": claim.code, "source": source.code,
                                       "relation": relation, "locator": ev.locator,
                                       "quote_provenance": str(ev.quote_provenance),
                                       "actor_kind": actor_kind},
                         actor=actor, actor_kind=actor_kind)
    quote_check = None
    if body.quote_text:
        quote_check = ledger.verify_quote_against_source(session, source.id, body.quote_text)
    return {"status": "linked", "evidence": evidence_row(ev, source),
            "quote_check": quote_check,
            "stored_locator": ev.locator,
            "note": "the link is NOT_VERIFIED by construction; a quote that could not be found "
                    "in the captured text was relabelled as inference rather than kept as a quotation"}


@router.delete("/claims/{claim_id}/evidence/{evidence_id}", summary="Unlink evidence, by a human")
def detach_evidence(
    claim_id: str,
    evidence_id: int,
    body: dict | None = None,
    session: Session = Depends(deps.db_session),
) -> dict:
    """The body is optional so an omitted one is answered by the rules, not by a schema error:
    with no ``actor`` the call is an unnamed machine signature and is refused 403."""
    payload = body if isinstance(body, dict) else {}
    claim = _claim_or_404(session, claim_id)
    ev = session.get(models.ClaimEvidence, evidence_id)
    if ev is None or ev.claim_id != claim.id:
        return deps.refuse(404, "evidence_not_found",
                           f"evidence {evidence_id} is not linked to {claim.code}")
    actor, actor_kind = deps.human_signature(payload.get("actor"))
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           f"removing an evidence link changes what the ledger supports; "
                           f"it needs a named human actor, got {actor!r}")
    before = {"claim": claim.code, "source_id": ev.source_id, "relation": ev.relation,
              "locator": ev.locator, "verification_status": str(ev.verification_status)}
    session.delete(ev)
    claim.last_evidence_change_at = None
    session.flush()
    project_service.audit(session, claim.project_id, "api.evidence_detached", "claim_evidence",
                         evidence_id, before=before, actor=actor, actor_kind="USER")
    return {"status": "unlinked", "claim": claim.code,
            "support": ledger.support_summary(session, claim.id).as_dict()}


# ---------------------------------------------------------------- verification


@router.post("/claims/{claim_id}/verification", summary="Human-only claim verification")
def verify_claim(
    claim_id: str,
    body: VerificationBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """The only route that can move a claim to ``VERIFIED``; it needs a named human.

    ``evidence.ledger`` refuses in three separate ways and all three are returned as 403 with
    its own words: a non-human ``actor_kind``, an anonymous/agent signer, or preconditions that
    are not met (no supporting source, no pinpoint, contradicting evidence, missing primary
    authority, an authority with no official URL, voluntary guidance).
    """
    claim = _claim_or_404(session, claim_id)
    target = deps.coerce_or_400(body.status, VerificationStatus, "status")
    want = deps.version_precondition(request, body.expected_status,
                                     enum_cls=VerificationStatus, field="expected_status")
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        # Named here rather than left to the ledger's own refusal so an automated signer gets the
        # rule instead of a state-specific message, and so the version below is never compared (and
        # never confirmed) for a caller that could not write the row in the first place.
        return deps.refuse(
            403, "human_actor_required",
            f"only a named human may record a claim verification; {actor!r} is treated as an "
            "automated signer",
            claim=claim.code, control="evidence.ledger HUMAN_ONLY_STATUSES")
    # A stale human write raises 409 stale_version from here; nothing on the row has moved by then.
    versioning.check_state(claim.verification_status, want, resource="claim", identity=claim.code)
    reviewer = deps.coerce_or_400(body.reviewer_status, ReviewerStatus, "reviewer_status") \
        if body.reviewer_status else None
    try:
        row = ledger.set_claim_verification(session, claim.id, target, actor=actor,
                                           actor_kind=actor_kind, note=body.note.strip(),
                                           reviewer_status=reviewer)
    except VerificationDenied as exc:
        return _denied(session, claim.project_id, "claim_verification", "extracted_claim",
                       claim.id, exc, actor, target=str(target))
    except ValueError as exc:
        return deps.refuse(400, "verification_rejected", str(exc))
    ok, blockers = ledger.can_verify(session, claim.id)
    return {"status": "recorded", "claim": claim_row(row, ledger.support_summary(session, row.id)),
            "verification_status": str(row.verification_status),
            "expected_status": want,
            "signed_by": actor, "signed_as": "human",
            "preconditions_now_met": ok, "remaining_blockers": blockers,
            "note": "the ledger records who signed and when; a later edit to the claim text "
                    "resets this"}


@router.get("/claims/{claim_id}/verification-prereqs", summary="What a reviewer would be signing past")
def verification_prereqs(
    claim_id: str,
    session: Session = Depends(deps.db_session),
) -> dict:
    claim = _claim_or_404(session, claim_id)
    ok, blockers = ledger.can_verify(session, claim.id)
    summary = ledger.support_summary(session, claim.id)
    return {"status": "ok", "claim": claim.code, "can_be_verified": ok,
            "blockers": blockers, "support": summary.as_dict(),
            "human_only_statuses": [str(s) for s in ledger.HUMAN_ONLY_STATUSES],
            "note": "meeting these is necessary, not sufficient: a person still has to sign"}


@router.post("/sources/{source_id}/verification", summary="Human-only source verification")
def verify_source(
    source_id: int,
    body: VerificationBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    source = deps.row_or_404(session.get(models.ResearchSource, source_id), "library source", source_id)
    target = deps.coerce_or_400(body.status, VerificationStatus, "status")
    want = deps.version_precondition(request, body.expected_status,
                                     enum_cls=VerificationStatus, field="expected_status")
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            f"only a named human may record a source verification; {actor!r} is treated as an "
            "automated signer",
            source=source.code, control="evidence.ledger HUMAN_ONLY_STATUSES")
    versioning.check_state(source.verification_status, want, resource="library source",
                           identity=source.code)
    try:
        row = ledger.set_source_verification(session, source.id, target, actor=actor,
                                            actor_kind=actor_kind, note=body.note.strip())
    except VerificationDenied as exc:
        return _denied(session, source.project_id, "source_verification", "research_source",
                       source.id, exc, actor, target=str(target))
    except ValueError as exc:
        return deps.refuse(400, "verification_rejected", str(exc))
    return {"status": "recorded", "source_code": row.code,
            "verification_status": str(row.verification_status),
            "verification_version": str(row.verification_status),
            "etag": f'"{row.verification_status}"',
            "expected_status": want,
            "verified_by": row.verified_by, "verified_at": _iso(row.verified_at),
            "signed_as": "human",
            "note": "verification here is about this record (its metadata and text), not about "
                    "every proposition attached to it"}


@router.post("/evidence/verify-quote", summary="Check a quote against the captured text")
def verify_quote(
    body: dict,
    session: Session = Depends(deps.db_session),
) -> dict:
    """``ledger.verify_quote_against_source``: matched / not matched / not checkable."""
    quote = str(body.get("quote") or body.get("quote_text") or "")
    if not quote.strip():
        return deps.refuse(400, "quote_required", "body.quote must carry the text to check")
    source_ident = body.get("source_id") or body.get("source")
    if not source_ident:
        return deps.refuse(400, "source_required", "body.source_id is required")
    source = session.get(models.ResearchSource, int(source_ident)) if str(source_ident).isdigit() \
        else None
    if source is None:
        return deps.refuse(404, "source_not_found", f"no library source {source_ident!r}")
    result = ledger.verify_quote_against_source(session, source.id, quote)
    return {"status": "ok", "source_code": source.code,
            "source_url": source.landing_url or source.url, "result": result,
            "note": "checked=False means no text was captured for this source, so the quote is "
                    "unconfirmable here — not that it is wrong"}


# ----------------------------------------------------------------- ledger


@router.get("/evidence/ledger", summary="The flat evidence ledger, one row per claim/link")
def evidence_ledger(
    request: Request,
    session: Session = Depends(deps.db_session),
    project: str = Query(min_length=1, description="project code or id"),
) -> dict:
    resolved = deps.project_by_ident(session, project)
    deps.stamp_project(request, resolved.id)
    rows = ledger.ledger_rows(session, resolved.id)
    tally = {"verified_claims": 0, "unverified_claims": 0, "quotable_claims": 0,
             "claims_without_support": 0}
    seen: set[str] = set()
    for row in rows:
        code = str(row.get("claim_id") or "")
        if code in seen:
            continue
        seen.add(code)
        if str(row.get("claim_verification_status")) == VerificationStatus.VERIFIED.value:
            tally["verified_claims"] += 1
        else:
            tally["unverified_claims"] += 1
        if row.get("quotable"):
            tally["quotable_claims"] += 1
        if not int(row.get("supporting_count") or 0):
            tally["claims_without_support"] += 1
    return {
        "status": "ok", "project": resolved.code, "columns": list(LEDGER_COLUMNS),
        "count": len(rows), "tally": tally, "rows": rows,
        "note": "every row carries claim_verification_status and evidence_verification_status "
                "separately, plus the locator and URL the link was made from",
    }


@router.get("/evidence/gaps", summary="What the ledger cannot yet support")
def evidence_gaps(
    request: Request,
    session: Session = Depends(deps.db_session),
    project: str = Query(min_length=1, description="project code or id"),
) -> dict:
    """Core claims with no support, unquotable claims, and authorities still unconfirmed."""
    from legalresearch.legal import statutes as statute_service

    resolved = deps.project_by_ident(session, project)
    deps.stamp_project(request, resolved.id)
    blockers = ledger.unverified_core_claims(session, resolved.id)
    rows = ledger.ledger_rows(session, resolved.id)
    no_pinpoint = [r for r in rows
                   if r.get("relation") == "SUPPORTS" and not str(r.get("locator") or "").strip()]
    contradicting = sorted({str(r.get("claim_id")) for r in rows
                            if int(r.get("contradicting_count") or 0) > 0})
    return {
        "status": "ok", "project": resolved.code,
        "core_claims_without_support": [{
            "code": c.code, "claim_text": c.claim_text[:400], "importance": c.importance,
            "verification_status": str(c.verification_status),
            "expected_source_kind": str(c.expected_source_kind),
            "question_code": c.question_code,
        } for c in blockers],
        "supporting_links_without_locator": [
            {"claim": r.get("claim_id"), "source": r.get("source_code"),
             "title": r.get("title"), "url": r.get("url")} for r in no_pinpoint[:100]],
        "claims_with_contradicting_evidence": contradicting,
        "unconfirmed_authorities": statute_service.unconfirmed_authorities(session, resolved.id),
        "note": "a gap is stated as a gap. Nothing here is filled in with a plausible-looking "
                "citation",
    }


@router.get("/evidence/export", summary="Ledger as CSV text")
def evidence_export(
    request: Request,
    session: Session = Depends(deps.db_session),
    project: str = Query(min_length=1),
) -> dict:
    """Same rows as ``/evidence/ledger`` in a pasteable grid (the file-writing export lives
    under ``/manuscript/export``)."""
    import csv as csv_lib
    import io

    resolved = deps.project_by_ident(session, project)
    deps.stamp_project(request, resolved.id)
    rows = ledger.ledger_rows(session, resolved.id)
    buffer = io.StringIO()
    writer = csv_lib.DictWriter(buffer, fieldnames=list(LEDGER_COLUMNS), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
    return {"status": "ok", "project": resolved.code, "columns": list(LEDGER_COLUMNS),
            "rows": len(rows), "csv": buffer.getvalue()}

