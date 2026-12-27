"""Projects, questions, tasks, approvals, audit trail and checkpoints."""
from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from legalresearch.db.base import Base
from legalresearch.db.types import EnumText, TimestampMixin
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, CostClass, StageId, TaskKind, TaskStatus,
)
from legalresearch.domain.timeutils import utc_now

if TYPE_CHECKING:  # annotations only; these modules import each other's tables lazily
    from legalresearch.db.models_cost import CostEntry
    from legalresearch.db.models_evidence import ExtractedClaim
    from legalresearch.db.models_output import ResearchGap
    from legalresearch.db.models_plan import ResearchProtocol, ScheduledJob, TopicCandidate
    from legalresearch.db.models_sources import ResearchSource


class User(Base, TimestampMixin):
    """Local researcher account: a name to attribute decisions to, not a login.

    There is no authentication flow in this platform — it is a single-workstation tool, so
    `password_hash` is a reserved column that nothing writes or verifies, and `is_active` is
    metadata rather than an access switch. A fresh install has no users at all.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    email: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="RESEARCHER", nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    orcid: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    affiliation: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    preferences: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    # Deleting an account must not take the research with it. `owner_id` declares ON DELETE SET NULL,
    # so the schema already says the project outlives the user. No delete cascade is declared here and
    # `passive_deletes` is on: a loaded collection has its `owner_id` nulled by the flush, an unloaded
    # one is left to the database. `delete-orphan` — the usual default for a parent list — would have
    # destroyed the project, every source under it and the whole evidence ledger instead.
    projects: Mapped[list["ResearchProject"]] = relationship(
        back_populates="owner", passive_deletes=True,
        foreign_keys="ResearchProject.owner_id",
    )


class ResearchProject(Base, TimestampMixin):
    __tablename__ = "research_projects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    short_title: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    jurisdiction: Mapped[str] = mapped_column(String(64), default="India", nullable=False)
    comparator_jurisdictions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    research_problem: Mapped[str] = mapped_column(Text, default="", nullable=False)
    abstract: Mapped[str] = mapped_column(Text, default="", nullable=False)
    keywords: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE", nullable=False, index=True)
    current_stage: Mapped[StageId | None] = mapped_column(EnumText(StageId))
    cut_off_date: Mapped[date | None] = mapped_column(Date)

    # ---- budget envelope (enforced by legalresearch.cost.ledger, not by the UI) ----
    currency: Mapped[str] = mapped_column(String(8), default="INR", nullable=False)
    budget_max_inr: Mapped[float] = mapped_column(Float, default=200.0, nullable=False)
    paid_api_budget_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    paid_api_approved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    allow_network: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # ---- thesis state: needs human approval before it is treated as settled ----
    thesis_statement: Mapped[str] = mapped_column(Text, default="", nullable=False)
    thesis_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False
    )
    thesis_approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    thesis_approved_at: Mapped[datetime | None] = mapped_column(DateTime)

    publication_readiness: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    settings_overrides: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    owner: Mapped[User | None] = relationship(
        back_populates="projects", foreign_keys=[owner_id]
    )
    questions: Mapped[list["ResearchQuestion"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    tasks: Mapped[list["ResearchTask"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    sources: Mapped[list["ResearchSource"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    claims: Mapped[list["ExtractedClaim"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    topics: Mapped[list["TopicCandidate"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    protocols: Mapped[list["ResearchProtocol"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    jobs: Mapped[list["ScheduledJob"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    gaps: Mapped[list["ResearchGap"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    cost_entries: Mapped[list["CostEntry"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    approvals: Mapped[list["ApprovalRecord"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    decisions: Mapped[list["ProjectDecision"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )

    @property
    def budget_spent_inr(self) -> float:
        return sum(e.amount_inr for e in self.cost_entries if e.direction == "SPEND")

    @property
    def budget_remaining_inr(self) -> float:
        return round(self.budget_max_inr - self.budget_spent_inr, 4)


class ResearchQuestion(Base, TimestampMixin):
    __tablename__ = "research_questions"
    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_question_project_code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_type: Mapped[str] = mapped_column(String(32), default="doctrinal", nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="India", nullable=False)
    methodology_hint: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", nullable=False)
    answer_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    answer_state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False
    )
    linked_authority_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    linked_claim_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    project: Mapped[ResearchProject] = relationship(back_populates="questions")


class ResearchTask(Base, TimestampMixin):
    """A unit of work in the automation graph.

    `kind` separates deterministic work from LLM analysis from human approval so a
    simple deterministic step is never dressed up as an autonomous agent.
    """

    __tablename__ = "research_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(48), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    stage: Mapped[StageId | None] = mapped_column(EnumText(StageId), index=True)
    kind: Mapped[TaskKind] = mapped_column(
        EnumText(TaskKind), default=TaskKind.DETERMINISTIC, nullable=False
    )
    agent_name: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    provider: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    cost_class: Mapped[CostClass] = mapped_column(
        EnumText(CostClass), default=CostClass.FREE, nullable=False
    )
    status: Mapped[TaskStatus] = mapped_column(
        EnumText(TaskStatus), default=TaskStatus.PENDING, nullable=False, index=True
    )
    #: The declared manifest's own vocabulary (12 states), written by the scheduler. Kept beside
    #: ``status`` rather than inside it: ``TaskStatus`` has eight members and the manifest has
    #: twelve, and the difference (``ready``, ``claimed``, ``retry_wait``, ``cancelled``) is
    #: scheduling information the engine does not carry. ``domain/task_states.project`` is the one
    #: place the two agree, and empty means "this task was never declared in a manifest".
    manifest_state: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    depends_on: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    input_payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    output_payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), default="", nullable=False)

    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    error_log: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approval_gate: Mapped[ApprovalGate | None] = mapped_column(EnumText(ApprovalGate))
    approval_id: Mapped[int | None] = mapped_column(ForeignKey("approval_records.id", ondelete="SET NULL"))

    estimated_cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    actual_cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    #: What the task actually used, beside what the manifest declared it may use. The ceilings arrive
    #: with the compiled step (``input_payload["resource_budget"]``); these are the totals, and they are
    #: columns rather than keys inside ``checkpoint`` because the only correct way to raise one is
    #: ``SET col = col + n`` -- a JSON document cannot be incremented without reading it first, and a
    #: read-then-write is the race that loses a call. ``cost/task_budget.py`` is the writer, from the
    #: two doors a call passes through (``llm/gateway.py``, ``providers/http.py``), and a ceiling that
    #: is reached stops the next call rather than being discovered afterwards.
    actual_model_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    actual_input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    actual_output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    actual_external_requests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    resumable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)

    project: Mapped[ResearchProject] = relationship(back_populates="tasks")

    __table_args__ = (
        UniqueConstraint("project_id", "code", name="uq_task_project_code"),
        Index("ix_task_project_status", "project_id", "status"),
        Index("ix_task_stage", "project_id", "stage"),
    )


class ProjectDecision(Base, TimestampMixin):
    """Research Director log: what was decided, why, and what was rejected."""

    __tablename__ = "project_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stage: Mapped[StageId | None] = mapped_column(EnumText(StageId))
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    alternatives: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    dependencies: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    decided_by: Mapped[str] = mapped_column(String(32), default="research_director", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="AGENT", nullable=False)
    unsupported_conclusion_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    project: Mapped[ResearchProject] = relationship(back_populates="decisions")


class ApprovalRecord(Base, TimestampMixin):
    """Human sign-off. Automated code may create PENDING, never APPROVED."""

    __tablename__ = "approval_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    gate: Mapped[ApprovalGate] = mapped_column(EnumText(ApprovalGate), nullable=False, index=True)
    subject_type: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    subject_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    state: Mapped[ApprovalState] = mapped_column(
        EnumText(ApprovalState), default=ApprovalState.PENDING, nullable=False, index=True
    )
    requested_by: Mapped[str] = mapped_column(String(32), default="system", nullable=False)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("research_tasks.id", ondelete="SET NULL"))
    #: What this approval covers, e.g. {"run_id": 7, "step": "S21"}. Empty means the whole
    #: project. The decision record is the signature; ``consumed_at`` marks actual use.
    scope_json: Mapped[dict | None] = mapped_column(JSON)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime)

    project: Mapped[ResearchProject] = relationship(back_populates="approvals")

    __table_args__ = (
        Index("ix_approval_pending", "project_id", "state", "gate"),
    )


class WorkflowRun(Base, TimestampMixin):
    """One execution of the 16-stage pipeline; restart-safe via `state`."""

    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), default="pipeline", nullable=False)
    status: Mapped[TaskStatus] = mapped_column(
        EnumText(TaskStatus), default=TaskStatus.PENDING, nullable=False
    )
    current_stage: Mapped[StageId | None] = mapped_column(EnumText(StageId))
    started_at: Mapped[datetime | None] = mapped_column(DateTime, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_stages: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    state: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)


class CheckpointRecord(Base, TimestampMixin):
    """Resumable progress for long jobs (bulk search, full-text extraction)."""

    __tablename__ = "checkpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scope: Mapped[str] = mapped_column(String(64), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "scope", "key", "version", name="uq_checkpoint_key_version"),
        Index("ix_checkpoint_current", "project_id", "scope", "is_current"),
    )


class AuditLog(Base, TimestampMixin):
    """Append-only trail. Records masked values only; secrets never reach here."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(64), default="system", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="SYSTEM", nullable=False)
    action: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    before: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    after: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    __table_args__ = (
        Index("ix_audit_entity", "entity_type", "entity_id"),
        Index("ix_audit_project_time", "project_id", "created_at"),
    )
