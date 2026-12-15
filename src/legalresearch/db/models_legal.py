"""Indian (and comparative) legal authority records.

Binding law is kept structurally separate from commentary and voluntary guidance:
`binding_weight` plus `is_primary` decide whether a record can support a legal
proposition, and an official URL is required before anything can be verified.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legalresearch.db.base import Base
from legalresearch.db.types import EnumText, TimestampMixin
from legalresearch.db.models_sources import ResearchSource
from legalresearch.domain.enums import (
    AuthorityWeight, JudicialTreatment, LegalStatus, ProvenanceKind, ReviewerStatus,
    VerificationStatus,
)


class LegalAuthority(Base, TimestampMixin):
    __tablename__ = "legal_authorities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[int] = mapped_column(
        ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)

    full_citation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    short_citation: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="India", nullable=False)
    issuer: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    instrument_year: Mapped[int | None] = mapped_column(Integer)
    act_no: Mapped[str] = mapped_column(String(48), default="", nullable=False)

    enacted_on: Mapped[date | None] = mapped_column(Date)
    notified_on: Mapped[date | None] = mapped_column(Date)
    commencement_date: Mapped[date | None] = mapped_column(Date)
    effective_from: Mapped[date | None] = mapped_column(Date)
    repealed_on: Mapped[date | None] = mapped_column(Date)
    last_amended_on: Mapped[date | None] = mapped_column(Date)
    version_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    commencement_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    legal_status: Mapped[LegalStatus] = mapped_column(
        EnumText(LegalStatus), default=LegalStatus.UNKNOWN, nullable=False
    )

    official_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    alternative_urls: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    gazette_ref: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    binding_weight: Mapped[AuthorityWeight] = mapped_column(
        EnumText(AuthorityWeight), default=AuthorityWeight.UNKNOWN, nullable=False
    )
    is_voluntary_guidance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    proposition_supported: Mapped[str] = mapped_column(Text, default="", nullable=False)
    interpretation_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    subsequent_treatment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    conflicting_authority_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    related_authority_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    disputed_interpretation: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    disputed_note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False
    )
    reviewer_status: Mapped[ReviewerStatus] = mapped_column(
        EnumText(ReviewerStatus), default=ReviewerStatus.UNREVIEWED, nullable=False
    )
    verification_basis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    verified_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    accessed_at: Mapped[datetime | None] = mapped_column(DateTime)

    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    raw: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    source: Mapped[ResearchSource] = relationship(back_populates="legal_authority")
    project: Mapped["ResearchProject"] = relationship()  # noqa: F821
    provisions: Mapped[list["StatutoryProvision"]] = relationship(
        back_populates="authority", cascade="all, delete-orphan"
    )
    case: Mapped["Case | None"] = relationship(
        back_populates="authority", uselist=False, cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_authority_project_code"),
        Index("ix_authority_status", "project_id", "legal_status", "verification_status"),
    )


class StatutoryProvision(Base, TimestampMixin):
    """A section/clause/paragraph of a statutory or regulatory instrument."""

    __tablename__ = "statutory_provisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    authority_id: Mapped[int] = mapped_column(
        ForeignKey("legal_authorities.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provision_ref: Mapped[str] = mapped_column(String(96), nullable=False)
    heading: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    subsections: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    paragraph_no: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    locator: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    amendment_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    repealed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    replaced_by: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    equivalent_provision: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    interpretation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    provenance: Mapped[ProvenanceKind] = mapped_column(
        EnumText(ProvenanceKind), default=ProvenanceKind.OFFICIAL_TEXT, nullable=False
    )
    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False
    )
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    authority: Mapped[LegalAuthority] = relationship(back_populates="provisions")

    __table_args__ = (
        UniqueConstraint("authority_id", "provision_ref", name="uq_provision_authority_ref"),
        Index("ix_provision_text_ref", "provision_ref"),
    )


class Case(Base, TimestampMixin):
    """Judicial decision analysis: ratio, obiter, bench strength, later treatment.

    A case is always attached to a `LegalAuthority` row, which carries the source URL
    and verification status. Every analysis therefore has a trail back to the text.
    """

    __tablename__ = "cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    authority_id: Mapped[int] = mapped_column(
        ForeignKey("legal_authorities.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )

    case_name: Mapped[str] = mapped_column(String(512), nullable=False)
    neutral_citation: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    indian_citations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    docket_no: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    court: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    court_level: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    bench_strength: Mapped[int | None] = mapped_column(Integer)
    judges: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    decided_on: Mapped[date | None] = mapped_column(Date)
    appeal_from: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    parties: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    sources_urls: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    issues: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    facts_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    arguments_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ratio_decidendi: Mapped[str] = mapped_column(Text, default="", nullable=False)
    obiter_dicta: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    holdings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    outcome: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    statutes_considered: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    provisions_discussed: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    key_paragraphs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    judicial_treatment: Mapped[JudicialTreatment] = mapped_column(
        EnumText(JudicialTreatment), default=JudicialTreatment.UNKNOWN, nullable=False
    )
    followed_by: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    distinguished_by: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    overruled_by: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    treated_as_good_law: Mapped[bool | None] = mapped_column(Boolean)
    conflict_candidates: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    conflict_note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    binding_weight: Mapped[AuthorityWeight] = mapped_column(
        EnumText(AuthorityWeight), default=AuthorityWeight.UNKNOWN, nullable=False
    )
    analysis_provenance: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False
    )
    verification_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    verified_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    authority: Mapped[LegalAuthority] = relationship(back_populates="case")
    project: Mapped["ResearchProject"] = relationship()  # noqa: F821

    __table_args__ = (
        Index("ix_case_court_decided", "court", "decided_on"),
        Index("ix_case_treatment", "project_id", "judicial_treatment"),
    )


class ComparativeAnalysis(Base, TimestampMixin):
    """Foreign instrument compared against the Indian position.

    `selection_rationale` is required: a comparator has to be justified, not picked
    because its legislation happens to be interesting.
    """

    __tablename__ = "comparative_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    authority_id: Mapped[int | None] = mapped_column(
        ForeignKey("legal_authorities.id", ondelete="SET NULL"), index=True
    )
    research_question_code: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    topic: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    selection_rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    functional_equivalent: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    legal_principles: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    institutional_structure: Mapped[str] = mapped_column(Text, default="", nullable=False)
    enforceability: Mapped[str] = mapped_column(Text, default="", nullable=False)
    remedies: Mapped[str] = mapped_column(Text, default="", nullable=False)
    divergences: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    convergences: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    transferability_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    transferability_rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    transplant_risks: Mapped[str] = mapped_column(Text, default="", nullable=False)
    caveats: Mapped[str] = mapped_column(Text, default="", nullable=False)
    superficial_check: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False
    )
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    authority: Mapped[LegalAuthority | None] = relationship()
    project: Mapped["ResearchProject"] = relationship()  # noqa: F821

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_comparative_project_code"),
        Index("ix_comparative_jurisdiction", "project_id", "jurisdiction"),
    )
