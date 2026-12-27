"""Call-for-papers records: what an opportunity says, where it said it, and when it was checked.

Three rules shape these tables. Every populated field can point back to a quoted line on the
official page (``evidence``), and a field the page did not state is listed in ``unknown_fields``
rather than guessed. ``legitimacy_state`` starts UNVERIFIED and is not changed by discovery: a
call being open says nothing about whether the venue is legitimate. A third rule covers rechecks: the
live row may move with the page, but the version it replaced is archived rather than rewritten.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from legalresearch.db.base import Base
from legalresearch.db.types import TimestampMixin


class CFPOpportunity(Base, TimestampMixin):
    """One call for papers, special issue, conference, chapter call or competition."""

    __tablename__ = "cfp_opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    organiser: Mapped[str] = mapped_column(Text, default="", nullable=False)
    publisher: Mapped[str] = mapped_column(Text, default="", nullable=False)
    venue: Mapped[str] = mapped_column(Text, default="", nullable=False)
    opportunity_type: Mapped[str] = mapped_column(
        String(32), default="UNKNOWN", nullable=False, index=True)
    theme: Mapped[str] = mapped_column(Text, default="", nullable=False)
    subthemes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    subject_areas: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    eligibility: Mapped[str] = mapped_column(Text, default="", nullable=False)
    word_limit_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    word_limit_min: Mapped[int | None] = mapped_column(Integer)
    word_limit_max: Mapped[int | None] = mapped_column(Integer)
    abstract_limit_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    keywords: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    citation_style: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    formatting_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ai_policy: Mapped[str] = mapped_column(Text, default="", nullable=False)
    originality_policy: Mapped[str] = mapped_column(Text, default="", nullable=False)
    procedure: Mapped[str] = mapped_column(Text, default="", nullable=False)
    fees: Mapped[str] = mapped_column(Text, default="", nullable=False)

    deadline: Mapped[datetime | None] = mapped_column(DateTime)
    deadline_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    deadline_timezone: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    previous_deadline: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(16), default="UNKNOWN", nullable=False, index=True)

    url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    source_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_evidence: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    extraction_state: Mapped[str] = mapped_column(
        String(16), default="PARTIAL", nullable=False)
    unknown_fields: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    legitimacy_state: Mapped[str] = mapped_column(
        String(24), default="UNVERIFIED", nullable=False)
    match: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    change_note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "fingerprint", name="uq_cfp_project_fingerprint"),
        Index("ix_cfp_project_deadline", "project_id", "deadline"),
    )


class CFPWatch(Base, TimestampMixin):
    """A feed or official page the researcher asked the platform to keep checking."""

    __tablename__ = "cfp_watches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    source_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    feed_type: Mapped[str] = mapped_column(String(12), default="AUTO", nullable=False)
    opportunity_type: Mapped[str] = mapped_column(
        String(32), default="UNKNOWN", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_status: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "url", name="uq_cfp_watch_project_url"),
    )


class CFPCaptureSnapshot(Base, TimestampMixin):
    """A version of a call that a later check superseded: what the page said, and the fit read from it.

    ``cfp_opportunities`` is the current view; this table is the history behind it. When a recheck
    finds the page changed, the state it replaces is archived first, so a recommendation made from
    last month's wording can still be shown with the evidence that produced it. Rows are never
    edited afterwards, and ``opportunity_id`` goes nullable rather than taking the record with the
    live row when a call is removed.
    """

    __tablename__ = "cfp_capture_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("cfp_opportunities.id", ondelete="SET NULL"))
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(32), default="", nullable=False, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    reason: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    # The check that superseded this version, not the one that first wrote it.
    actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="SYSTEM", nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime)
    changes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    __table_args__ = (
        Index("ix_cfp_snapshot_project_code", "project_id", "code", "id"),
    )


__all__ = ["CFPCaptureSnapshot", "CFPOpportunity", "CFPWatch"]
