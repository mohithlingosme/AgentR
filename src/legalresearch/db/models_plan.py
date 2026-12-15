"""Planning state: candidate topics, the approved research protocol, scheduled jobs.

These three tables exist because the platform is asked to *plan* research, not only to execute
it. A plan is only reviewable if it is stored, so each row records what it was derived from
(``basis``), how it was produced (``model_used``), and — for the two that a researcher signs off
on — who decided and when. ``state``/``status`` columns start at PENDING or PROPOSED and only
move under a named human actor; automated code may create a row, never settle it.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legalresearch.db.base import Base
from legalresearch.db.models_core import ResearchProject, ResearchQuestion
from legalresearch.db.types import EnumText, TimestampMixin
from legalresearch.domain.enums import ApprovalState
from legalresearch.domain.timeutils import utc_now


class TopicCandidate(Base, TimestampMixin):
    """One candidate research topic produced by topic discovery.

    ``scores`` carries the inputs behind every subscore, not just the number, so a researcher can
    disagree with the ranking on the record rather than in a notebook. ``status`` starts at
    ``PROPOSED``; ``APPROVED`` requires a named human.
    """

    __tablename__ = "topic_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    working_title: Mapped[str] = mapped_column(Text, nullable=False)
    problem_statement: Mapped[str] = mapped_column(Text, default="", nullable=False)
    friction_type: Mapped[str] = mapped_column(String(32), default="gap", nullable=False)
    origin: Mapped[str] = mapped_column(String(48), default="signal", nullable=False, index=True)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="India", nullable=False)
    comparator_jurisdictions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    draft_questions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    interdisciplinary_links: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    scores: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    composite: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    basis: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    limitations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PROPOSED", nullable=False, index=True)
    decided_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"))
    decided_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    promoted_question_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_questions.id", ondelete="SET NULL"))
    model_used: Mapped[str] = mapped_column(String(96), default="deterministic", nullable=False)
    generation_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    project: Mapped[ResearchProject] = relationship(back_populates="topics")
    promoted_question: Mapped[ResearchQuestion | None] = relationship(
        foreign_keys=[promoted_question_id])

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_topic_project_code"),
        Index("ix_topic_project_status", "project_id", "status"),
        Index("ix_topic_project_score", "project_id", "composite"),
    )


class ResearchProtocol(Base, TimestampMixin):
    """The research protocol a project works to, versioned so edits stay reviewable.

    ``fields`` holds the named protocol sections; ``missing_fields`` names the ones that could not
    be filled from recorded material instead of inventing text for them. A new version is written
    whenever the plan changes, and only a human may set ``state`` to APPROVED — the protocol is a
    promise about method, and a machine cannot make that promise on an author's behalf.
    """

    __tablename__ = "research_protocols"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fields: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    missing_fields: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    source_records: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False, index=True
    )
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    approved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    edited_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime)
    generated_by: Mapped[str] = mapped_column(String(96), default="deterministic", nullable=False)
    limitations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    gate: Mapped[str] = mapped_column(String(48), default="RESEARCH_PROTOCOL", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    project: Mapped[ResearchProject] = relationship(back_populates="protocols")

    __table_args__ = (
        UniqueConstraint("project_id", "version", name="uq_protocol_project_version"),
        UniqueConstraint("project_id", "code", name="uq_protocol_project_code"),
        Index("ix_protocol_current", "project_id", "is_current", "state"),
    )


class ScheduledJob(Base, TimestampMixin):
    """A resumable background job definition: the row survives a restart, the timer does not.

    ``APScheduler`` holds the live timer (see :mod:`legalresearch.scheduler.runner`); this table is the
    durable record of what should run. Enabling a job never enables a paid call, an external
    upload, or an approval: the scheduled work runs under the same ``SYSTEM`` actor as everything
    else automated, so a gate stays PENDING no matter how many times the job fires.
    """

    __tablename__ = "scheduled_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(48), default="pipeline_run", nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    schedule_type: Mapped[str] = mapped_column(String(24), default="interval", nullable=False)
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    cron: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    run_at: Mapped[datetime | None] = mapped_column(DateTime)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    max_runs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    runs_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="SET NULL"))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    history: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), default="system", nullable=False)
    created_by_kind: Mapped[str] = mapped_column(String(16), default="SYSTEM", nullable=False)

    project: Mapped[ResearchProject | None] = relationship(back_populates="jobs")

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_job_project_code"),
        Index("ix_job_enabled", "enabled", "schedule_type"),
    )


class SchemaMigration(Base):
    """One row per applied schema step; the ledger behind ``legalresearch.cli migrate``.

    Deliberately minimal — a version number, a name, when it ran, and what it did. The platform is
    a single-file SQLite database on one workstation: a rollback-capable migration framework would
    be more machinery than the problem needs, and nothing here may drop a table anyway.
    """

    __tablename__ = "schema_migrations"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), default="", nullable=False)
