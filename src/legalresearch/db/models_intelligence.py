"""Research Intelligence tables: feedback, governed preference changes, evidence review
attestations, readiness assessments, offline evaluations and change proposals.

These tables are additive and created by ``init_schema`` (``Base.metadata.create_all``); they do
not alter the migration ledger or any existing table. Every machine-written row that records a
human act carries the actor's name and kind, and decisions that change preferences or move a
manuscript to SUBMISSION_READY require ``actor_kind == "USER"`` enforced in the service layer.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from legalresearch.db.base import Base
from legalresearch.db.types import TimestampMixin
from legalresearch.domain.timeutils import utc_now


class FeedbackEvent(Base, TimestampMixin):
    """One explicit researcher signal about a candidate, venue, claim or protocol field.

    Feedback is never inferred from clicks or dwell time. A row exists only because a named
    caller submitted it, and it never changes a score by itself.
    """

    __tablename__ = "feedback_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), index=True
    )
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    target_label: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    signal: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    reason_code: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    area_key: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="AGENT", nullable=False)
    profile_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    __table_args__ = (
        Index("ix_feedback_project_time", "project_id", "occurred_at"),
    )


class PreferenceChange(Base, TimestampMixin):
    """A proposed, approved or dismissed change to the saved profile (or later, the rubric).

    Suggestions are derived deterministically from explicit feedback. Applying one requires a
    named human through ``POST /research-intelligence/suggestions/{fingerprint}/decision``; the
    applied profile row is written through ``services.profile.save`` so the profile history
    records the change like any other edit.
    """

    __tablename__ = "preference_changes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    area_key: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    area_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    current_value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    proposed_value: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source_event_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PROPOSED", nullable=False, index=True)
    decided_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    applied_profile_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    applied_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class EvidenceReviewRecord(Base, TimestampMixin):
    """First-class evidence-review attestation tied to the exact evidence ledger state."""

    __tablename__ = "evidence_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ledger_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ledger_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    claims_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    verified_claims_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    claims_without_evidence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reviewed_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    __table_args__ = (
        Index("ix_evidence_review_project_time", "project_id", "reviewed_at"),
    )


class ReadinessAssessment(Base, TimestampMixin):
    """Immutable, versioned assessment produced by the four-state readiness machine."""

    __tablename__ = "readiness_assessments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    manuscript_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL")
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    checks: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    blockers: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    advisory_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(64), default="readiness-1", nullable=False)
    human_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    final_manuscript_approval_id: Mapped[int | None] = mapped_column(
        ForeignKey("approval_records.id", ondelete="SET NULL")
    )
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_readiness_project_version"),
        Index("ix_readiness_project_state", "project_id", "state"),
    )


class EvaluationRun(Base, TimestampMixin):
    """One offline evaluation of the frozen rubric / scoring / verification behaviour."""

    __tablename__ = "evaluation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    suite: Mapped[str] = mapped_column(String(64), nullable=False)
    suite_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="COMPLETED", nullable=False)
    total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    passed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    results: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    environment: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class ChangeProposal(Base, TimestampMixin):
    """Governed continuous-improvement proposal. Approval records a decision; it never applies
    itself to frozen scoring weights or code."""

    __tablename__ = "change_proposals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    current_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    proposed_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    diff: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    evaluation_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="SET NULL")
    )
    evaluation_comparison: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PROPOSED", nullable=False, index=True)
    proposed_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    approved_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
