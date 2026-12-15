"""Sources, papers, citations, uploaded documents, search logs and themes.

`ResearchSource` is the hub: every claim links to a source row, and the specialised
records (academic papers, legal authorities, cases) attach 1:1 to it. That keeps the
evidence ledger uniform across scholarly and legal material.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON, Boolean, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String,
    Table, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legalresearch.db.base import Base
from legalresearch.db.types import EnumText, TimestampMixin
from legalresearch.domain.enums import (
    MethodologyKind, ProvenanceKind, RetrievalAccess, ReviewerStatus, SourceKind,
    SourceType, VerificationStatus,
)
from legalresearch.domain.timeutils import utc_now


paper_theme_links = Table(
    "paper_theme_links",
    Base.metadata,
    Column("paper_id", Integer, ForeignKey("academic_papers.id", ondelete="CASCADE"), primary_key=True),
    Column("theme_id", Integer, ForeignKey("literature_themes.id", ondelete="CASCADE"), primary_key=True),
)


if TYPE_CHECKING:
    from legalresearch.db.models_legal import LegalAuthority


class ResearchSource(Base, TimestampMixin):
    """Any record a claim can rest on, in one of five non-mixable classes."""

    __tablename__ = "research_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    kind: Mapped[SourceKind] = mapped_column(EnumText(SourceKind), nullable=False)
    source_type: Mapped[SourceType] = mapped_column(
        EnumText(SourceType), default=SourceType.OTHER, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(48), default="manual", nullable=False)
    provider_record_id: Mapped[str] = mapped_column(String(192), default="", nullable=False)

    title: Mapped[str] = mapped_column(Text, nullable=False)
    normalised_title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    subtitle: Mapped[str] = mapped_column(Text, default="", nullable=False)
    authors: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    author_key: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    year: Mapped[int | None] = mapped_column(Integer, index=True)
    published_on: Mapped[date | None] = mapped_column(Date)
    venue: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    venue_type: Mapped[str] = mapped_column(String(48), default="", nullable=False)

    doi: Mapped[str] = mapped_column(String(256), default="", nullable=False, index=True)
    url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    landing_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fulltext_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    abstract: Mapped[str] = mapped_column(Text, default="", nullable=False)

    access: Mapped[RetrievalAccess] = mapped_column(
        EnumText(RetrievalAccess), default=RetrievalAccess.METADATA_ONLY, nullable=False
    )
    full_text_status: Mapped[str] = mapped_column(
        String(32), default="NOT_RETRIEVED", nullable=False
    )
    peer_reviewed: Mapped[bool | None] = mapped_column(Boolean)
    peer_review_basis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    paywall_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    license_note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False
    )
    reviewer_status: Mapped[ReviewerStatus] = mapped_column(
        EnumText(ReviewerStatus), default=ReviewerStatus.UNREVIEWED, nullable=False
    )
    verification_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    verified_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)

    citation_count: Mapped[int | None] = mapped_column(Integer)
    relevance_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    search_query_id: Mapped[int | None] = mapped_column(
        ForeignKey("search_query_logs.id", ondelete="SET NULL")
    )
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)
    last_accessed_at: Mapped[datetime | None] = mapped_column(DateTime)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    raw_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship(back_populates="sources")  # noqa: F821
    paper: Mapped["AcademicPaper | None"] = relationship(
        back_populates="source", cascade="all, delete-orphan", uselist=False
    )
    legal_authority: Mapped["LegalAuthority | None"] = relationship(
        back_populates="source", cascade="all, delete-orphan", uselist=False
    )
    # `claim_evidence.source_id` is NOT NULL and declares ON DELETE CASCADE, so an evidence link
    # cannot outlive its source. Without delete-orphan the ORM issues an UPDATE setting that column
    # to NULL instead, which SQLite refuses: a source deletion becomes an IntegrityError rather than
    # the ledger links it the schema already promised to remove.
    evidences: Mapped[list["ClaimEvidence"]] = relationship(  # noqa: F821
        back_populates="source", cascade="all, delete-orphan",
    )
    documents: Mapped[list["Document"]] = relationship(back_populates="source")

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_source_project_code"),
        UniqueConstraint("project_id", "dedupe_key", name="uq_source_project_dedupe"),
        Index("ix_source_kind_status", "project_id", "kind", "verification_status"),
        Index("ix_source_provider", "provider", "provider_record_id"),
    )


class AcademicPaper(Base, TimestampMixin):
    """Scholarly work plus the screening/extraction matrix fields.

    `analysis_provenance` marks which analytical fields came from a model rather than
    from the author's own words, so machine inference is never read as a quotation.
    """

    __tablename__ = "academic_papers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(
        ForeignKey("research_sources.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )

    openalex_id: Mapped[str] = mapped_column(String(96), default="", nullable=False, index=True)
    crossref_id: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    sem_scholar_id: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    doaj_article_id: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    arxiv_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    ssrn_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    pubmed_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    isbn: Mapped[str] = mapped_column(String(32), default="", nullable=False)

    volume: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    issue: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    first_page: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    last_page: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    publisher: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    document_type: Mapped[str] = mapped_column(String(48), default="article", nullable=False)
    referenced_work_count: Mapped[int | None] = mapped_column(Integer)

    research_question: Mapped[str] = mapped_column(Text, default="", nullable=False)
    methodology: Mapped[MethodologyKind | None] = mapped_column(EnumText(MethodologyKind))
    methodology_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    main_arguments: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    findings: Mapped[str] = mapped_column(Text, default="", nullable=False)
    legal_authorities_cited: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    limitations: Mapped[str] = mapped_column(Text, default="", nullable=False)
    research_gap_stated: Mapped[str] = mapped_column(Text, default="", nullable=False)
    jurisdiction_focus: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    subject_area: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    overlap_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    contribution_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)

    relevance_rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    screening_status: Mapped[str] = mapped_column(
        String(32), default="UNSCREENED", nullable=False, index=True
    )
    screening_decision: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    screening_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    included_in_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    originality_status: Mapped[str] = mapped_column(String(48), default="UNASSESSED", nullable=False)
    overlap_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    extraction_status: Mapped[str] = mapped_column(
        String(32), default="NOT_STARTED", nullable=False
    )
    analysis_provenance: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    extracted_by: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    source: Mapped[ResearchSource] = relationship(back_populates="paper")
    project: Mapped["ResearchProject"] = relationship()  # noqa: F821
    themes: Mapped[list["LiteratureTheme"]] = relationship(
        secondary=paper_theme_links, back_populates="papers"
    )
    citing_edges: Mapped[list["Citation"]] = relationship(
        back_populates="citing_paper", cascade="all, delete-orphan",
        foreign_keys="Citation.citing_paper_id",
    )


class Citation(Base, TimestampMixin):
    """Citation edge between a collected paper and a work it references.

    The cited work may be unresolved (`cited_source_id` null) which is itself a
    research signal — an unmatched reference is not the same as a verified authority.
    """

    __tablename__ = "citations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    citing_paper_id: Mapped[int] = mapped_column(
        ForeignKey("academic_papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cited_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_sources.id", ondelete="SET NULL"), index=True
    )
    cited_raw: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cited_doi: Mapped[str] = mapped_column(String(256), default="", nullable=False, index=True)
    cited_title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cited_year: Mapped[int | None] = mapped_column(Integer)
    citation_type: Mapped[str] = mapped_column(
        String(24), default="reference", nullable=False
    )
    position: Mapped[int | None] = mapped_column(Integer)
    matched_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provenance: Mapped[ProvenanceKind] = mapped_column(
        EnumText(ProvenanceKind), default=ProvenanceKind.METADATA_FIELD, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    citing_paper: Mapped[AcademicPaper] = relationship(
        back_populates="citing_edges", foreign_keys=[citing_paper_id]
    )
    cited_source: Mapped[ResearchSource | None] = relationship(foreign_keys=[cited_source_id])

    __table_args__ = (
        UniqueConstraint(
            "citing_paper_id", "cited_doi", "cited_raw", name="uq_citation_edge"
        ),
        Index("ix_citation_cited_doi", "cited_doi"),
    )


class Document(Base, TimestampMixin):
    """An uploaded or downloaded file. The original bytes are always preserved."""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_sources.id", ondelete="SET NULL"), index=True
    )
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    extension: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    media_class: Mapped[str] = mapped_column(String(32), default="OTHER", nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    word_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    extraction_status: Mapped[str] = mapped_column(
        String(32), default="PENDING", nullable=False, index=True
    )
    extraction_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    extractor: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    text_quality: Mapped[str] = mapped_column(String(24), default="UNKNOWN", nullable=False)
    ocr_recommended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_encrypted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_confidential: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    external_upload_allowed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    license_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    origin: Mapped[str] = mapped_column(String(32), default="UPLOAD", nullable=False)
    provenance: Mapped[ProvenanceKind] = mapped_column(
        EnumText(ProvenanceKind), default=ProvenanceKind.OFFICIAL_TEXT, nullable=False
    )
    meta: Mapped[dict] = mapped_column("metadata", JSON, default=dict, nullable=False)

    project: Mapped["ResearchProject"] = relationship()  # noqa: F821
    source: Mapped[ResearchSource | None] = relationship(back_populates="documents")
    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class DocumentChunk(Base, TimestampMixin):
    """Page/section-addressable text so every extracted quote has a locator."""

    __tablename__ = "document_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_sources.id", ondelete="SET NULL"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    locator: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    heading: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    extractor: Mapped[str] = mapped_column(String(48), default="", nullable=False)

    document: Mapped[Document] = relationship(back_populates="chunks")

    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_chunk_ordinal"),
        Index("ix_chunk_doc_page", "document_id", "page"),
    )


class SearchQueryLog(Base, TimestampMixin):
    """Every external search is recorded: query text, provider, date, counts."""

    __tablename__ = "search_query_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    query_code: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    label: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    provider: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    database_label: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    query_strategy: Mapped[str] = mapped_column(String(32), default="relevance", nullable=False)
    filters: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    searched_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    results_returned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    results_screened: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    relevant_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_records: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_records: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_available: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="OK", nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    access_limitations: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship()  # noqa: F821


class LiteratureTheme(Base, TimestampMixin):
    """Thematic classification buckets, optionally nested."""

    __tablename__ = "literature_themes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("literature_themes.id", ondelete="SET NULL")
    )
    keywords: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    synthesis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    gap_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(48), default="taxonomy", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    papers: Mapped[list[AcademicPaper]] = relationship(
        secondary=paper_theme_links, back_populates="themes"
    )

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_theme_project_code"),
    )
