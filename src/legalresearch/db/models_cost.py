"""Money, API usage and model-call accounting.

`cost_ledger` is the single source of truth for spend. Estimates are recorded with
direction `ESTIMATE` before a request is made and converted to `SPEND` afterwards, so
the controller can refuse work on committed (not just settled) spend.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legalresearch.db.base import Base
from legalresearch.db.types import EnumText, TimestampMixin
from legalresearch.domain.enums import ApprovalState, CostClass
from legalresearch.domain.timeutils import utc_now

if TYPE_CHECKING:
    from legalresearch.db.models_core import ResearchProject


class ApiUsage(Base, TimestampMixin):
    """One outbound call: endpoint, outcome, cache state and its cost."""

    __tablename__ = "api_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    endpoint: Mapped[str] = mapped_column(Text, default="", nullable=False)
    http_method: Mapped[str] = mapped_column(String(8), default="GET", nullable=False)
    request_summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="OK", nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    bytes_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_returned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    retried: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rate_limited: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cost_class: Mapped[CostClass] = mapped_column(
        EnumText(CostClass), default=CostClass.FREE, nullable=False
    )
    cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    approval_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.NOT_REQUIRED, nullable=False
    )
    approval_id: Mapped[int | None] = mapped_column(
        ForeignKey("approval_records.id", ondelete="SET NULL")
    )
    task_id: Mapped[int | None] = mapped_column(ForeignKey("research_tasks.id", ondelete="SET NULL"))
    run_queue_id: Mapped[int | None] = mapped_column(Integer, index=True)
    blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    block_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship()  # noqa: F821

    __table_args__ = (
        Index("ix_api_usage_provider_time", "provider", "occurred_at"),
    )


class CostEntry(Base, TimestampMixin):
    """Ledger row. `direction` is ESTIMATE, COMMIT, SPEND, REFUND or REVERSAL."""

    __tablename__ = "cost_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entry_code: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    item: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    purpose: Mapped[str] = mapped_column(Text, default="", nullable=False)
    provider: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    category: Mapped[str] = mapped_column(
        String(48), default="RESEARCH_DISCOVERY", nullable=False
    )
    cost_class: Mapped[CostClass] = mapped_column(
        EnumText(CostClass), default=CostClass.FREE, nullable=False
    )
    direction: Mapped[str] = mapped_column(String(16), default="SPEND", nullable=False)
    amount_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    approved_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    approval_id: Mapped[int | None] = mapped_column(
        ForeignKey("approval_records.id", ondelete="SET NULL")
    )
    approval_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.NOT_REQUIRED, nullable=False
    )
    receipt_or_reference: Mapped[str] = mapped_column(Text, default="", nullable=False)
    api_usage_id: Mapped[int | None] = mapped_column(
        ForeignKey("api_usage.id", ondelete="SET NULL")
    )
    task_id: Mapped[int | None] = mapped_column(ForeignKey("research_tasks.id", ondelete="SET NULL"))
    run_queue_id: Mapped[int | None] = mapped_column(Integer, index=True)
    settled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    supersedes_entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("cost_ledger.id", ondelete="SET NULL")
    )
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship(back_populates="cost_entries")

    __table_args__ = (
        UniqueConstraint("project_id", "entry_code", name="uq_cost_entry_code"),
        Index("ix_cost_project_time", "project_id", "occurred_at"),
    )


class LlmCall(Base, TimestampMixin):
    """Model usage log. Prompt text is not stored by default; only its fingerprint."""

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agent_name: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    #: ``task_instance_id``: the ``research_tasks.code`` of the declared task whose work made this
    #: call, or empty for a call no manifest owns (a person pressing "run this agent", a scheduler
    #: tick, a pipeline step). This is the manifest's own audit field, and it is the code rather than
    #: the row id for the reason ``run_events.task_id`` gives: an usage row has to keep saying which
    #: task it belonged to after that row is gone. ``cost/task_budget.py`` stamps it, and it is what
    #: turns ``llm_calls`` from a project-wide log into the per-task drill-down the workbench shows.
    task_instance_id: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    backend: Mapped[str] = mapped_column(String(32), default="none", nullable=False)
    model: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    prompt_code: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    prompt_fingerprint: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    includes_manuscript_text: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    contains_confidential: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    external_upload: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="OK", nullable=False)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fallback_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    output_chars: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    #: What the model actually cost in tokens, when the backend reports it. Ollama answers a
    # prompt with `prompt_eval_count` / `eval_count`; without these two columns the dashboard can
    # say "the model ran" but not how much of the work was the model's.
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    prompt_chars: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    approval_id: Mapped[int | None] = mapped_column(
        ForeignKey("approval_records.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped["ResearchProject"] = relationship()  # noqa: F821
