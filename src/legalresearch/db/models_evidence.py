"""The evidence ledger: claims, the evidence attached to them, gaps, originality.

Two invariants are enforced here and in `legalresearch.evidence.service`:
  1. `VERIFIED` may only be reached through a human action;
  2. a machine-derived statement is never stored as a verbatim author quote.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legalresearch.db.base import Base
from legalresearch.db.types import EnumText, TimestampMixin
from legalresearch.db.models_sources import ResearchSource
from legalresearch.domain.enums import (
    ApprovalState, NoveltyClass, OriginalityFinding, ProvenanceKind, ReviewerStatus, SourceKind,
    VerificationStatus,
)
from legalresearch.domain.timeutils import utc_now

DISCLAIMER_TEXT = (
    "This report is a bounded, evidence-weighted assessment of how differentiated the "
    "proposed contribution is against the literature actually searched. It is not an "
    "originality certificate and cannot guarantee that no prior work exists."
)


class ExtractedClaim(Base, TimestampMixin):
    """One research proposition that a manuscript sentence will rest on."""

    __tablename__ = "extracted_claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    claim_type: Mapped[str] = mapped_column(
        String(48), default="legal_proposition", nullable=False
    )
    expected_source_kind: Mapped[SourceKind] = mapped_column(
        EnumText(SourceKind), default=SourceKind.PRIMARY_LEGAL_AUTHORITY, nullable=False
    )
    jurisdiction: Mapped[str] = mapped_column(String(64), default="India", nullable=False)
    statute_ref: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    case_ref: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    importance: Mapped[str] = mapped_column(String(24), default="SUPPORTING", nullable=False)
    question_code: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    thesis_link: Mapped[str] = mapped_column(Text, default="", nullable=False)

    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False,
        index=True,
    )
    reviewer_status: Mapped[ReviewerStatus] = mapped_column(
        EnumText(ReviewerStatus), default=ReviewerStatus.UNREVIEWED, nullable=False
    )
    needs_pinpoint: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    disputed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    settled_by_approval: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False
    )
    risk_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(48), default="researcher", nullable=False)
    provenance: Mapped[ProvenanceKind] = mapped_column(
        EnumText(ProvenanceKind), default=ProvenanceKind.RESEARCHER_INPUT, nullable=False
    )
    last_evidence_change_at: Mapped[datetime | None] = mapped_column(DateTime)
    manuscript_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship(back_populates="claims")  # noqa: F821
    evidences: Mapped[list["ClaimEvidence"]] = relationship(
        back_populates="claim", cascade="all, delete-orphan",
        order_by="ClaimEvidence.id",
    )

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_claim_project_code"),
        Index("ix_claim_project_status", "project_id", "verification_status"),
    )

    @property
    def has_support(self) -> bool:
        return any(e.relation == "SUPPORTS" for e in self.evidences)

    @property
    def has_contradiction(self) -> bool:
        return any(e.relation == "CONTRADICTS" for e in self.evidences)


class ClaimEvidence(Base, TimestampMixin):
    """A link between a claim and a source, with its pinpoint and locator."""

    __tablename__ = "claim_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim_id: Mapped[int] = mapped_column(
        ForeignKey("extracted_claims.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    relation: Mapped[str] = mapped_column(String(24), default="SUPPORTS", nullable=False)
    pinpoint: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    locator: Mapped[str] = mapped_column(String(192), default="", nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    paragraph: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    section_ref: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    quote_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    quote_provenance: Mapped[ProvenanceKind] = mapped_column(
        EnumText(ProvenanceKind), default=ProvenanceKind.VERBATIM_QUOTE, nullable=False
    )
    url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    doi: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    published_or_notified_on: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    legal_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False
    )
    reviewer_status: Mapped[ReviewerStatus] = mapped_column(
        EnumText(ReviewerStatus), default=ReviewerStatus.UNREVIEWED, nullable=False
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    added_by: Mapped[str] = mapped_column(String(48), default="researcher", nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    claim: Mapped[ExtractedClaim] = relationship(back_populates="evidences")
    source: Mapped[ResearchSource] = relationship(back_populates="evidences")

    __table_args__ = (
        UniqueConstraint(
            "claim_id", "source_id", "relation", "pinpoint", name="uq_claim_evidence_link"
        ),
        Index("ix_evidence_relation", "claim_id", "relation"),
    )


class ResearchGap(Base, TimestampMixin):
    __tablename__ = "research_gaps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    gap_type: Mapped[str] = mapped_column(String(48), default="doctrinal", nullable=False)
    evidence_basis: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    supporting_claim_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    competing_work: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    confidence_rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    addressed_by_question: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    unresolved: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", nullable=False)
    created_by: Mapped[str] = mapped_column(String(48), default="originality_engine", nullable=False)
    requires_human_review: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship(back_populates="gaps")  # noqa: F821

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_gap_project_code"),
    )


class OriginalityReport(Base, TimestampMixin):
    """Calibrated originality findings — never an absolute certificate."""

    __tablename__ = "originality_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    finding: Mapped[OriginalityFinding] = mapped_column(
        EnumText(OriginalityFinding),
        default=OriginalityFinding.INSUFFICIENT_EVIDENCE,
        nullable=False,
    )
    # The charter's outcome word for the *claim*, kept beside the proximity grade: a finding of
    # STRONGLY_DIFFERENTIATED over an unsearched corpus is not a supported gap (LRAI-PRD-007 TASK-04).
    novelty_class: Mapped[NoveltyClass] = mapped_column(
        EnumText(NoveltyClass),
        default=NoveltyClass.UNCERTAIN,
        nullable=False,
    )
    novelty_basis: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    dimensions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    existing_landscape: Mapped[str] = mapped_column(Text, default="", nullable=False)
    closest_studies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    similar_arguments: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    underexamined_authorities: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    disputed_questions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    potential_contribution: Mapped[str] = mapped_column(Text, default="", nullable=False)
    alternative_formulations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    search_limitations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    method_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    disclaimer: Mapped[str] = mapped_column(Text, default=DISCLAIMER_TEXT, nullable=False)
    approval_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False
    )
    approved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    model_used: Mapped[str] = mapped_column(String(96), default="deterministic", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    project: Mapped["ResearchProject"] = relationship()  # noqa: F821

    __table_args__ = (
        UniqueConstraint("project_id", "code", "version", name="uq_originality_version"),
    )
