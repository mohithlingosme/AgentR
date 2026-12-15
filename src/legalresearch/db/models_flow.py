"""Durable identity for the one-click research flow.

The workflow rows remember what each step did; this table remembers that *a run exists*: who
started it, whether it is executing, waiting on a person, paused, cancelled or finished, and when
the runner last touched it. ``active_slot`` is 1 while a run is live and NULL once it is terminal;
the unique constraint on ``(project_id, active_slot)`` is the database-level guard against two
concurrent runs for the same project.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from legalresearch.db.base import Base
from legalresearch.db.types import TimestampMixin


class FlowRun(Base, TimestampMixin):
    """One persistent execution of the directed flow for one project."""

    __tablename__ = "flow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="QUEUED", nullable=False, index=True)
    #: 1 while this run owns the project, NULL after it is terminal. See module docstring.
    active_slot: Mapped[int | None] = mapped_column(Integer, default=1)
    actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)
    max_steps: Mapped[int] = mapped_column(Integer, default=24, nullable=False)
    chunks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    steps_done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    current_phase: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    next_action: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    stop_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    detail: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "active_slot", name="uq_flow_run_active_slot"),
        Index("ix_flow_run_project_created", "project_id", "created_at"),
    )


__all__ = ["FlowRun"]
