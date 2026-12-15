"""Persisted external citation lookups.

A row records one attempt to confirm that a citation's identifier resolves to the work the
manuscript claims it is. It never asserts human verification: ``result`` is a machine verdict
(``MATCH``, ``NO_MATCH``, ``INCONCLUSIVE``, ``BLOCKED``) stored beside the researcher's own
verification state, which lives elsewhere and is never overwritten by a lookup.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from legalresearch.db.base import Base
from legalresearch.domain.timeutils import utc_now

MATCH = "MATCH"
NO_MATCH = "NO_MATCH"
INCONCLUSIVE = "INCONCLUSIVE"
BLOCKED = "BLOCKED"
RESULTS = (MATCH, NO_MATCH, INCONCLUSIVE, BLOCKED)


class CitationVerification(Base):
    __tablename__ = "citation_verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    citation_id: Mapped[int] = mapped_column(
        ForeignKey("citations.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    query: Mapped[str] = mapped_column(Text, default="", nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    record_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)

    __table_args__ = (
        Index("ix_citation_verification", "citation_id", "checked_at"),
    )


__all__ = ["BLOCKED", "CitationVerification", "INCONCLUSIVE", "MATCH", "NO_MATCH", "RESULTS"]
