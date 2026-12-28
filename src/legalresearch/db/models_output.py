"""Manuscripts, sections, peer review, journals and submission tracking."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legalresearch.db.base import Base
from legalresearch.db.types import EnumText, TimestampMixin
from legalresearch.domain.enums import ApprovalState, VerificationStatus
from legalresearch.domain.timeutils import utc_now


class ManuscriptVersion(Base, TimestampMixin):
    """An immutable draft revision. Editing creates a new version, never a rewrite."""

    __tablename__ = "manuscript_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    label: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    kind: Mapped[str] = mapped_column(
        String(48), default="LAW_REVIEW_ARTICLE", nullable=False
    )
    title: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    abstract: Mapped[str] = mapped_column(Text, default="", nullable=False)
    keywords: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    body_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    outline: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    citation_style: Mapped[str] = mapped_column(String(32), default="OSCOLA", nullable=False)
    bibliography: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    integrity_report: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", nullable=False)
    approval_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False
    )
    approved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    generated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    model_used: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    style_profile_used: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    sections: Mapped[list["ManuscriptSection"]] = relationship(
        back_populates="manuscript", cascade="all, delete-orphan", order_by="ManuscriptSection.ordinal"
    )
    project: Mapped["ResearchProject"] = relationship()  # noqa: F821

    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_manuscript_version"),
    )


class ManuscriptSection(Base, TimestampMixin):
    """Section-level draft text with the claims that support it."""

    __tablename__ = "manuscript_sections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    manuscript_id: Mapped[int] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    heading: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    purpose: Mapped[str] = mapped_column(Text, default="", nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    claim_codes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    source_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", nullable=False)
    reviewer_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    generated_by: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    model_used: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    manuscript: Mapped[ManuscriptVersion] = relationship(back_populates="sections")

    __table_args__ = (
        UniqueConstraint("manuscript_id", "ordinal", name="uq_section_ordinal"),
    )


class ResearchReview(Base, TimestampMixin):
    """Simulated peer review. Independent of the drafting agent by construction."""

    __tablename__ = "research_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    manuscript_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL"), index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    round_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    reviewer_role: Mapped[str] = mapped_column(String(64), default="peer_reviewer", nullable=False)
    recommendation: Mapped[str] = mapped_column(
        String(48), default="MAJOR_REVISION", nullable=False
    )
    novelty_assessment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    legal_significance: Mapped[str] = mapped_column(Text, default="", nullable=False)
    methodology_assessment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    literature_coverage: Mapped[str] = mapped_column(Text, default="", nullable=False)
    analytical_weaknesses: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    counterarguments: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    unsupported_propositions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    major_revisions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    minor_revisions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    scores: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    model_used: Mapped[str] = mapped_column(String(96), default="deterministic", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    manuscript: Mapped[ManuscriptVersion | None] = relationship()
    project: Mapped["ResearchProject"] = relationship()  # noqa: F821

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_review_project_code"),
    )


class Journal(Base, TimestampMixin):
    """Candidate outlet. Indexing claims are only as good as the checks recorded."""

    __tablename__ = "journals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    publisher: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    issn_print: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    issn_electronic: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    oissn: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    homepage: Mapped[str] = mapped_column(Text, default="", nullable=False)
    submission_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    author_guidelines_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    editorial_board_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scope: Mapped[str] = mapped_column(Text, default="", nullable=False)
    jurisdiction_focus: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    subjects: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    frequency: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    is_open_access: Mapped[bool | None] = mapped_column(Boolean)
    APC_amount: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    APC_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    APC_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    peer_review_policy: Mapped[str] = mapped_column(Text, default="", nullable=False)
    peer_review_basis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    indexing_claims: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    indexing_checks: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    ugc_care_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    editorial_board_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    red_flags: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    weaknesses: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    match_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    match_rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    legitimacy_state: Mapped[str] = mapped_column(String(32), default="UNCHECKED", nullable=False)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        EnumText(VerificationStatus), default=VerificationStatus.NOT_VERIFIED, nullable=False
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    shortlisted_rank: Mapped[int | None] = mapped_column(Integer)
    approval_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.NOT_REQUIRED, nullable=False
    )
    selected_for_submission: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    source_provider: Mapped[str] = mapped_column(String(48), default="manual", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship()  # noqa: F821
    submissions: Mapped[list["PublicationSubmission"]] = relationship(
        back_populates="journal", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_journal_project_code"),
        Index("ix_journal_issn", "issn_electronic", "issn_print"),
    )


class VenueAssessment(Base, TimestampMixin):
    """One recorded fit assessment of a manuscript against a venue, kept exactly as it was scored.

    ``journals.match_score``, ``match_rationale`` and ``shortlisted_rank`` carry the latest reading; this
    table carries the sequence. Each row is stamped with the scorer version that produced it, so a ranking
    from an older weighting can still be told apart from a new one instead of being quietly rescored into
    agreement. Rows are appended, never edited, and ``journal_id`` goes nullable so the assessment survives
    the venue record it was made about.
    """

    __tablename__ = "venue_assessments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    journal_id: Mapped[int | None] = mapped_column(
        ForeignKey("journals.id", ondelete="SET NULL"))
    journal_code: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    stage: Mapped[str] = mapped_column(String(24), default="scored", nullable=False)
    scorer_version: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    # The reading-order position this write assigned, if it assigned one. A rank, not an endorsement.
    position: Mapped[int | None] = mapped_column(Integer)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    components: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    weights: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    flags: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    manuscript_ref: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="SYSTEM", nullable=False)
    assessed_at: Mapped[datetime | None] = mapped_column(DateTime)

    __table_args__ = (
        Index("ix_venue_assessment_journal", "project_id", "journal_code", "id"),
    )


class JournalRequirement(Base, TimestampMixin):
    """One versioned snapshot of a venue's author requirements.

    Requirements change; the manuscript does not. Every capture creates a new version so a
    compliance check can name the exact requirement set it was measured against. A snapshot
    records where it came from and whether a machine or a person captured it.
    """

    __tablename__ = "journal_requirements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    journal_id: Mapped[int] = mapped_column(
        ForeignKey("journals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    requirements: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    captured_from: Mapped[str] = mapped_column(String(32), default="MANUAL", nullable=False)
    captured_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    journal: Mapped["Journal"] = relationship()

    __table_args__ = (
        UniqueConstraint("journal_id", "version", name="uq_journal_requirement_version"),
    )


class PublicationSubmission(Base, TimestampMixin):
    """Prepared submission package. Nothing here is ever sent automatically."""

    __tablename__ = "publication_submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    journal_id: Mapped[int | None] = mapped_column(
        ForeignKey("journals.id", ondelete="SET NULL"), index=True
    )
    manuscript_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL")
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    package_path: Mapped[str] = mapped_column(Text, default="", nullable=False)
    checklist: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    cover_letter_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    formatting_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    word_limit: Mapped[int | None] = mapped_column(Integer)
    compliance_gaps: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PREPARED", nullable=False)
    submission_approval_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False
    )
    approved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    submitted_manually_on: Mapped[date | None] = mapped_column(Date)
    submission_reference: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    fees_expected_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    journal: Mapped[Journal | None] = relationship(back_populates="submissions")
    manuscript: Mapped[ManuscriptVersion | None] = relationship()
    project: Mapped["ResearchProject"] = relationship()  # noqa: F821

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_submission_project_code"),
    )


class ExportArtifact(Base):
    """One rendered deliverable, content-addressed so a re-export with no change is recognisable.

    Two of its columns exist for the task manifest, and they change what this table can be asked:
    ``task_id``/``artifact_type`` tie a row to the declared task that produced it and to the name the
    document gave the deliverable, which is longer than ``kind`` (16 characters) was ever meant to
    hold. ``storage``/``ref`` say *where the bytes are*, because a JSON body lives in
    ``checkpoint_records`` while a rendered PDF lives under ``settings.export_dir`` -- and a provenance
    row that cannot say which is a claim about a file that may not exist.
    """

    __tablename__ = "export_artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    manuscript_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL"), index=True
    )
    task_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_tasks.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    artifact_type: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    storage: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    ref: Mapped[str] = mapped_column(Text, default="", nullable=False)
    path: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    byte_count: Mapped[int] = mapped_column("bytes", Integer, default=0, nullable=False)
    verification: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    generated_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("manuscript_id", "kind", "sha256", name="uq_export_artifact"),
        # Re-running a task that produced byte-identical output must not add a second provenance row.
        # SQLite treats NULL as distinct inside a unique index, so the rows this table already had --
        # manuscript exports with no ``task_id`` -- stay outside the rule and keep working unchanged.
        Index("uq_export_artifact_task", "task_id", "artifact_type", "sha256", unique=True),
    )


class WritingSample(Base, TimestampMixin):
    """Approved style profile input. Only genuine researcher writing belongs here."""

    __tablename__ = "writing_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source_document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL")
    )
    approved_for_style: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    style_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    features: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    project: Mapped["ResearchProject"] = relationship()  # noqa: F821
