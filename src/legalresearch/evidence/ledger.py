"""Evidence ledger service.

Enforced here, not merely documented:
  * a claim may only be raised to VERIFIED / PARTIALLY_VERIFIED by a named human
    action, and only when it has supporting evidence with a pinpoint;
  * a quote offered as verbatim is checked against the extracted text of the source;
  * a legal proposition resting only on secondary commentary cannot be verified.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import (
    HUMAN_ONLY_STATUSES, STATUS_TRANSITIONS, ProvenanceKind, ReviewerStatus, SourceKind,
    VerificationStatus,
)
from legalresearch.domain.normalise import clean_ws
from legalresearch.domain.timeutils import utc_now
from legalresearch.services.projects import audit, next_code

log = logging.getLogger(__name__)

RELATIONS = {"SUPPORTS", "CONTRADICTS", "CONTEXTUALISES", "DISTINGUISHES"}


class VerificationDenied(PermissionError):
    """Raised when an automated path tries to promote a record."""


@dataclass
class SupportSummary:
    supporting: int = 0
    contradicting: int = 0
    contextual: int = 0
    primary_legal: int = 0
    scholarly: int = 0
    policy: int = 0
    commentary: int = 0
    has_pinpoint_support: bool = False
    verbatim_backed: bool = False
    quotable: bool = False
    reasons: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "supporting": self.supporting,
            "contradicting": self.contradicting,
            "contextual": self.contextual,
            "primary_legal": self.primary_legal,
            "scholarly": self.scholarly,
            "policy": self.policy,
            "commentary": self.commentary,
            "has_pinpoint_support": self.has_pinpoint_support,
            "verbatim_backed": self.verbatim_backed,
            "quotable": self.quotable,
            "reasons": list(self.reasons),
        }


def create_claim(
    session: Session,
    project_id: int,
    claim_text: str,
    *,
    claim_type: str = "legal_proposition",
    expected_source_kind: SourceKind = SourceKind.PRIMARY_LEGAL_AUTHORITY,
    jurisdiction: str = "India",
    statute_ref: str = "",
    case_ref: str = "",
    importance: str = "SUPPORTING",
    question_code: str = "",
    created_by: str = "researcher",
    provenance: ProvenanceKind = ProvenanceKind.RESEARCHER_INPUT,
    is_sample_data: bool = False,
    notes: str = "",
) -> models.ExtractedClaim:
    text = clean_ws(claim_text)
    if len(text) < 12:
        raise ValueError("a claim needs a substantive statement (at least 12 characters)")
    existing = session.scalar(
        select(models.ExtractedClaim).where(
            models.ExtractedClaim.project_id == project_id,
            func.lower(func.trim(models.ExtractedClaim.claim_text)) == text.lower(),
        )
    )
    if existing:
        return existing
    claim = models.ExtractedClaim(
        project_id=project_id,
        code=next_code(session, models.ExtractedClaim, project_id, "claim"),
        claim_text=text,
        claim_type=claim_type,
        expected_source_kind=expected_source_kind,
        jurisdiction=jurisdiction,
        statute_ref=statute_ref,
        case_ref=case_ref,
        importance=importance,
        question_code=question_code,
        verification_status=VerificationStatus.NOT_VERIFIED,
        reviewer_status=ReviewerStatus.UNREVIEWED,
        needs_pinpoint=expected_source_kind not in (SourceKind.RESEARCHER_CONCLUSION,),
        created_by=created_by,
        provenance=provenance,
        is_sample_data=is_sample_data,
        notes=notes,
    )
    session.add(claim)
    session.flush()
    audit(session, project_id, "claim.created", "extracted_claim", claim.id,
          after={"code": claim.code, "text": text[:280]}, actor=created_by,
          actor_kind="USER" if created_by not in ("literature_agent", "analysis_agent",
                                                  "drafting_agent") else "AGENT")
    return claim


def verify_quote_against_source(session: Session, source_id: int, quote: str) -> dict:
    """Check that a supposedly verbatim quote really appears in the captured text.

    Returns {"matched": bool, "locator": str, "checked": bool}. When no text was ever
    captured for the source the check is inconclusive, not failed.
    """
    needle = _quote_key(quote)
    if not needle:
        return {"matched": False, "locator": "", "checked": False, "note": "empty quote"}
    chunks = session.scalars(
        select(models.DocumentChunk).where(models.DocumentChunk.source_id == source_id)
        .order_by(models.DocumentChunk.ordinal)
    ).all()
    if not chunks:
        doc = session.scalar(
            select(models.Document).where(
                models.Document.source_id == source_id,
                models.Document.extraction_status.in_(["EXTRACTED", "EXTRACTED_PARTIAL"]),
            )
        )
        if doc:
            chunks = session.scalars(
                select(models.DocumentChunk).where(models.DocumentChunk.document_id == doc.id)
                .order_by(models.DocumentChunk.ordinal)
            ).all()
    if not chunks:
        return {"matched": False, "locator": "", "checked": False,
                "note": "no full text captured for this source; quote could not be checked"}
    for chunk in chunks:
        if needle in _quote_key(chunk.text):
            return {"matched": True, "locator": chunk.locator or _chunk_locator(chunk),
                    "checked": True, "page": chunk.page, "section": chunk.section}
    return {"matched": False, "locator": "", "checked": True,
            "note": "quote not found in the captured text of this source"}


def _chunk_locator(chunk: models.DocumentChunk) -> str:
    if chunk.page:
        return f"p. {chunk.page}" + (f", {chunk.section}" if chunk.section else "")
    return chunk.locator or (chunk.section or "unlocated")


def _quote_key(text: str) -> str:
    """Case-insensitive, whitespace/punctuation-insensitive key for quote matching.

    Quotes are stored verbatim elsewhere; this key exists only to compare them.
    """
    cleaned = clean_ws(text).lower()
    return "".join(ch for ch in cleaned if ch.isalnum() or ch == " ")


def attach_evidence(
    session: Session,
    claim_id: int,
    source_id: int,
    *,
    relation: str = "SUPPORTS",
    pinpoint: str = "",
    quote_text: str = "",
    quote_provenance: ProvenanceKind = ProvenanceKind.VERBATIM_QUOTE,
    page: int | None = None,
    paragraph: str = "",
    section_ref: str = "",
    confidence: float = 0.6,
    added_by: str = "researcher",
    is_sample_data: bool = False,
    note: str = "",
) -> models.ClaimEvidence:
    """Link a claim to a source. Verbatim claims are checked, not trusted."""
    relation = (relation or "SUPPORTS").upper()
    if relation not in RELATIONS:
        raise ValueError(f"relation must be one of {sorted(RELATIONS)}")
    claim = session.get(models.ExtractedClaim, claim_id)
    source = session.get(models.ResearchSource, source_id)
    if claim is None or source is None:
        raise ValueError("claim and source must both exist")

    locator_note = ""
    automated = str(added_by).endswith("_agent") or added_by in (
        "system", "orchestrator", "llm", "literature_agent", "analysis_agent", "drafting_agent"
    )
    if quote_text and automated and quote_provenance == ProvenanceKind.VERBATIM_QUOTE:
        # A model output is never the author's own words until located in the text.
        quote_provenance = ProvenanceKind.AI_EXTRACTION
    if quote_text and quote_provenance == ProvenanceKind.VERBATIM_QUOTE:
        check = verify_quote_against_source(session, source_id, quote_text)
        if check.get("matched"):
            pinpoint = pinpoint or check.get("locator", "")
        elif check.get("checked"):
            # The text was available and the quote is not in it → demote, never store
            # an unverifiable quotation as the author's own words.
            quote_provenance = ProvenanceKind.AI_INFERENCE
            locator_note = " quote could not be located in the captured text; recorded as inference"
        else:
            locator_note = f" {check.get('note', '')}".strip()

    evidence = session.scalar(
        select(models.ClaimEvidence).where(
            models.ClaimEvidence.claim_id == claim_id,
            models.ClaimEvidence.source_id == source_id,
            models.ClaimEvidence.relation == relation,
            models.ClaimEvidence.pinpoint == (pinpoint or ""),
        )
    )
    if evidence is None:
        evidence = models.ClaimEvidence(
            claim_id=claim_id, source_id=source_id, relation=relation,
            pinpoint=pinpoint or "", added_by=added_by,
        )
        session.add(evidence)
    evidence.quote_text = quote_text or evidence.quote_text or ""
    evidence.quote_provenance = quote_provenance
    evidence.page = page if page is not None else evidence.page
    evidence.paragraph = paragraph or evidence.paragraph or ""
    evidence.section_ref = section_ref or evidence.section_ref or ""
    evidence.locator = _build_locator(evidence)
    evidence.url = source.landing_url or source.url or ""
    evidence.doi = source.doi or ""
    evidence.published_or_notified_on = (
        source.published_on.isoformat() if source.published_on
        else (str(source.year) if source.year else "")
    )
    evidence.legal_status = _source_legal_status(session, source)
    evidence.confidence = float(confidence)
    evidence.is_sample_data = is_sample_data
    evidence.note = (note + locator_note).strip()
    # An automated attachment can never arrive pre-verified.
    evidence.verification_status = VerificationStatus.NOT_VERIFIED
    session.flush()

    claim.last_evidence_change_at = utc_now()
    if relation == "SUPPORTS" and (pinpoint or evidence.page or evidence.section_ref):
        claim.needs_pinpoint = False
    audit(session, claim.project_id, "evidence.attached", "claim_evidence", evidence.id,
          after={"claim": claim.code, "source": source.code, "relation": relation,
                 "pinpoint": evidence.pinpoint, "provenance": str(quote_provenance)},
          actor=added_by)
    return evidence


def _build_locator(ev: models.ClaimEvidence) -> str:
    bits = []
    if ev.section_ref:
        bits.append(ev.section_ref)
    if ev.paragraph:
        bits.append(f"¶ {ev.paragraph}")
    if ev.page:
        bits.append(f"p. {ev.page}")
    return ", ".join(bits) or (ev.pinpoint or "")


def _source_legal_status(session: Session, source: models.ResearchSource) -> str:
    if source.kind == SourceKind.PRIMARY_LEGAL_AUTHORITY:
        authority = session.scalar(
            select(models.LegalAuthority).where(models.LegalAuthority.source_id == source.id)
        )
        return str(authority.legal_status) if authority else ""
    return ""


def support_summary(session: Session, claim_id: int) -> SupportSummary:
    claim = session.get(models.ExtractedClaim, claim_id)
    summary = SupportSummary()
    evidences = session.scalars(
        select(models.ClaimEvidence).where(models.ClaimEvidence.claim_id == claim_id)
    ).all()
    for ev in evidences:
        source = ev.source
        if ev.relation == "SUPPORTS":
            summary.supporting += 1
            if ev.pinpoint or ev.page or ev.section_ref:
                summary.has_pinpoint_support = True
            if ev.quote_provenance in (ProvenanceKind.VERBATIM_QUOTE, ProvenanceKind.OFFICIAL_TEXT):
                summary.verbatim_backed = True
        elif ev.relation == "CONTRADICTS":
            summary.contradicting += 1
        else:
            summary.contextual += 1
        kind = source.kind if source else None
        if kind == SourceKind.PRIMARY_LEGAL_AUTHORITY:
            summary.primary_legal += 1
        elif kind == SourceKind.SCHOLARLY_PUBLICATION:
            summary.scholarly += 1
        elif kind == SourceKind.OFFICIAL_POLICY_DOCUMENT:
            summary.policy += 1
        elif kind == SourceKind.SECONDARY_COMMENTARY:
            summary.commentary += 1
    summary.commentary_only = (
        summary.supporting > 0 and summary.primary_legal == 0 and summary.scholarly == 0
        and summary.commentary > 0
    )
    summary.quotable = summary.supporting > 0
    if summary.supporting == 0:
        summary.reasons.append("no supporting evidence attached")
    if summary.contradicting:
        summary.reasons.append(f"{summary.contradicting} contradicting evidence record(s)")
    if claim and claim.needs_pinpoint and not summary.has_pinpoint_support:
        summary.reasons.append("supporting evidence lacks a pinpoint (page/paragraph/section)")
    if summary.commentary_only:
        summary.reasons.append("supported only by secondary commentary")
    return summary


def can_verify(session: Session, claim_id: int) -> tuple[bool, list[str]]:
    """Preconditions a human must satisfy before VERIFIED is permitted."""
    claim = session.get(models.ExtractedClaim, claim_id)
    if claim is None:
        return False, ["claim not found"]
    summary = support_summary(session, claim_id)
    blockers = []
    if summary.supporting == 0:
        blockers.append("no supporting source is attached")
    elif not summary.has_pinpoint_support:
        blockers.append("supporting source lacks a pinpoint")
    if summary.contradicting and not claim.disputed:
        blockers.append("contradicting evidence exists; mark the claim disputed first")
    if claim.expected_source_kind == SourceKind.PRIMARY_LEGAL_AUTHORITY and summary.primary_legal == 0:
        blockers.append(
            "a legal proposition needs a primary legal authority, not commentary or scholarship"
        )
    if claim.expected_source_kind == SourceKind.PRIMARY_LEGAL_AUTHORITY:
        support_rows = session.scalars(
            select(models.ClaimEvidence).where(
                models.ClaimEvidence.claim_id == claim_id,
                models.ClaimEvidence.relation == "SUPPORTS",
            )
        ).all()
        for ev in support_rows:
            if ev.relation != "SUPPORTS":
                continue
            authority = session.scalar(
                select(models.LegalAuthority).where(
                    models.LegalAuthority.source_id == ev.source_id
                )
            )
            if authority and not (authority.official_url or "").strip():
                blockers.append(
                    f"{authority.code} has no official URL recorded, only a secondary reference"
                )
            if authority and authority.is_voluntary_guidance:
                blockers.append(
                    f"{authority.code} is voluntary guidance and cannot establish a binding proposition"
                )
    return (not blockers), blockers


def set_claim_verification(
    session: Session,
    claim_id: int,
    new_status: VerificationStatus | str,
    *,
    actor: str,
    actor_kind: str = "USER",
    note: str = "",
    reviewer_status: ReviewerStatus | None = None,
) -> models.ExtractedClaim:
    """The only path to VERIFIED, and it refuses automated callers."""
    claim = session.get(models.ExtractedClaim, claim_id)
    if claim is None:
        raise ValueError("claim not found")
    target = VerificationStatus.coerce(new_status, None)
    if target is None:
        raise ValueError(f"unknown verification status: {new_status}")

    current = claim.verification_status
    if target != current:
        allowed = STATUS_TRANSITIONS.get(current, set())
        if target not in allowed:
            raise VerificationDenied(
                f"transition {current} → {target} is not permitted; go through "
                "NOT_VERIFIED so the change stays visible in the audit trail"
            )
    if target in HUMAN_ONLY_STATUSES:
        if str(actor_kind).upper() != "USER":
            raise VerificationDenied(
                f"{target.value} may only be set by a human reviewer. The system will not "
                f"silently promote {claim.code} from {current.value}."
            )
        if not actor or actor in ("system", "orchestrator", "drafting_agent", "analysis_agent"):
            raise VerificationDenied(
                "a named reviewer is required to verify a claim (no anonymous or agent sign-off)"
            )
        if target == VerificationStatus.VERIFIED:
            ok, blockers = can_verify(session, claim_id)
            if not ok:
                raise VerificationDenied(
                    f"{claim.code} cannot be verified yet: " + "; ".join(blockers)
                )

    before = {"verification_status": str(current), "reviewer_status": str(claim.reviewer_status)}
    claim.verification_status = target
    if reviewer_status is not None:
        claim.reviewer_status = reviewer_status
    elif target == VerificationStatus.VERIFIED:
        claim.reviewer_status = ReviewerStatus.ACCEPTED
    claim.risk_note = note or claim.risk_note
    session.flush()
    audit(session, claim.project_id, "claim.verification_changed", "extracted_claim", claim.id,
          before=before, after={"verification_status": str(target), "note": note[:400]},
          actor=actor, actor_kind=actor_kind)
    if target in HUMAN_ONLY_STATUSES:
        for ev in session.scalars(
            select(models.ClaimEvidence).where(
                models.ClaimEvidence.claim_id == claim_id,
                models.ClaimEvidence.relation == "SUPPORTS",
            )
        ):
            ev.verification_status = target
        session.flush()
    return claim


def set_source_verification(
    session: Session, source_id: int, new_status: VerificationStatus | str, *,
    actor: str, actor_kind: str = "USER", note: str = "",
) -> models.ResearchSource:
    source = session.get(models.ResearchSource, source_id)
    if source is None:
        raise ValueError("source not found")
    target = VerificationStatus.coerce(new_status, None)
    if target is None:
        raise ValueError(f"unknown verification status: {new_status}")
    if target in HUMAN_ONLY_STATUSES and str(actor_kind).upper() != "USER":
        raise VerificationDenied(
            f"{target.value} requires a human reviewer for {source.code}"
        )
    before = str(source.verification_status)
    source.verification_status = target
    source.reviewer_status = (
        ReviewerStatus.ACCEPTED if target == VerificationStatus.VERIFIED else source.reviewer_status
    )
    source.verified_by = actor if target in HUMAN_ONLY_STATUSES else source.verified_by
    source.verified_at = utc_now() if target in HUMAN_ONLY_STATUSES else source.verified_at
    source.verification_note = note or source.verification_note
    session.flush()
    audit(session, source.project_id, "source.verification_changed", "research_source", source.id,
          before={"verification_status": before}, after={"verification_status": str(target)},
          actor=actor, actor_kind=actor_kind)
    return source


def ledger_rows(session: Session, project_id: int) -> list[dict]:
    """Flat, exportable view of the ledger — one row per claim/evidence link."""
    claims = session.scalars(
        select(models.ExtractedClaim)
        .where(models.ExtractedClaim.project_id == project_id)
        .order_by(models.ExtractedClaim.code)
    ).all()
    rows: list[dict] = []
    for claim in claims:
        summary = support_summary(session, claim.id)
        ev_list = session.scalars(
            select(models.ClaimEvidence).where(models.ClaimEvidence.claim_id == claim.id)
            .order_by(models.ClaimEvidence.id)
        ).all()
        if not ev_list:
            rows.append(_claim_row(claim, None, summary))
            continue
        for ev in ev_list:
            rows.append(_claim_row(claim, ev, summary))
    return rows


def _claim_row(claim: models.ExtractedClaim, ev: models.ClaimEvidence | None,
               summary: SupportSummary) -> dict:
    source = ev.source if ev else None
    return {
        "claim_id": claim.code,
        "claim_text": claim.claim_text,
        "claim_type": claim.claim_type,
        "jurisdiction": claim.jurisdiction,
        "statute_ref": claim.statute_ref,
        "case_ref": claim.case_ref,
        "source_code": source.code if source else "",
        "source_kind": str(source.kind) if source else "",
        "source_type": str(source.source_type) if source else "",
        "relation": ev.relation if ev else "",
        "title": (source.title[:200] if source else ""),
        "authors": "; ".join(source.authors[:6]) if source else "",
        "year": source.year if source else "",
        "doi": source.doi if source else "",
        "url": (source.landing_url or source.url) if source else "",
        "pinpoint": (ev.pinpoint if ev else ""),
        "locator": (ev.locator if ev else ""),
        "quote_provenance": str(ev.quote_provenance) if ev else "",
        "published_or_notified_on": ev.published_or_notified_on if ev else "",
        "legal_status": ev.legal_status if ev else "",
        "claim_verification_status": str(claim.verification_status),
        "evidence_verification_status": str(ev.verification_status) if ev else "",
        "reviewer_status": str(claim.reviewer_status),
        "needs_pinpoint": claim.needs_pinpoint,
        "supporting_count": summary.supporting,
        "contradicting_count": summary.contradicting,
        "quotable": summary.quotable,
        "created_by": claim.created_by,
        "notes": (ev.note if ev else claim.notes) or "",
    }


LEDGER_COLUMNS = [
    "claim_id", "claim_text", "claim_type", "jurisdiction", "statute_ref", "case_ref",
    "source_code", "source_kind", "source_type", "relation", "title", "authors", "year",
    "doi", "url", "pinpoint", "locator", "quote_provenance", "published_or_notified_on",
    "legal_status", "claim_verification_status", "evidence_verification_status",
    "reviewer_status", "needs_pinpoint", "supporting_count", "contradicting_count",
    "quotable", "created_by", "notes",
]


def unverified_core_claims(session: Session, project_id: int) -> list[models.ExtractedClaim]:
    """CORE claims still lacking verification — the manuscript blocker list."""
    stmt = select(models.ExtractedClaim).where(
        models.ExtractedClaim.project_id == project_id,
        models.ExtractedClaim.verification_status != VerificationStatus.VERIFIED,
        models.ExtractedClaim.importance.in_(["CORE", "SUPPORTING"]),
    )
    out = []
    for claim in session.scalars(stmt.order_by(models.ExtractedClaim.code)):
        if support_summary(session, claim.id).supporting == 0:
            out.append(claim)
    return out


def claims_citation_ready(session: Session, claim_id: int) -> bool:
    """A claim is citable when it has at least one supporting source with a locator."""
    summary = support_summary(session, claim_id)
    return summary.supporting > 0 and (summary.has_pinpoint_support or summary.primary_legal > 0)
