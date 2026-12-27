"""Durable work queue and its append-only event log.

``run_queue`` is the single execution path for research steps: a row is claimed under an
``owner`` token with a lease, and exactly one worker may hold it at a time. The states form
a closed set; only the queue service moves a row between them, and every move appends one
``run_events`` row in the same transaction.

``idempotency_key`` is unique only while a row is active (queued, claimed, running or parked
on a gate). Two enqueues for the same logical step therefore collapse into one row, while a
retried step after completion is allowed to create a new row.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, DateTime, ForeignKey, Index, Integer, String, Text, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from legalresearch.db.base import Base
from legalresearch.db.types import TimestampMixin
from legalresearch.domain.timeutils import utc_now

QUEUED = "QUEUED"
CLAIMED = "CLAIMED"
RUNNING = "RUNNING"
WAITING_APPROVAL = "WAITING_APPROVAL"
DONE = "DONE"
FAILED = "FAILED"
CANCELLED = "CANCELLED"
BUDGET_HALTED = "BUDGET_HALTED"

QUEUE_STATES = (QUEUED, CLAIMED, RUNNING, WAITING_APPROVAL, DONE, FAILED, CANCELLED,
                BUDGET_HALTED)
ACTIVE_STATES = (QUEUED, CLAIMED, RUNNING, WAITING_APPROVAL)

#: The partial unique index only binds rows in these states.
_ACTIVE_SQL = "state IN ('QUEUED','CLAIMED','RUNNING','WAITING_APPROVAL')"


class RunQueue(Base, TimestampMixin):
    __tablename__ = "run_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    flow_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("flow_runs.id", ondelete="SET NULL"), index=True
    )
    workflow_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("workflow_runs.id", ondelete="SET NULL"), index=True
    )
    step_code: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    #: The manifest's execution pool (``research``, ``connectors``, …), empty for every row the
    #: platform queued before a manifest existed. ``claim`` counts active rows per pool so a pool
    #: at its ceiling cannot be handed another lease; the count needs a column, not payload JSON.
    worker_pool: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    state: Mapped[str] = mapped_column(String(24), default=QUEUED, nullable=False, index=True)
    outcome: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    available_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    owner: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    fencing_token: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(200))
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)

    __table_args__ = (
        Index("ix_run_queue_claim", "state", "available_at", "priority", "id"),
        Index("ix_run_queue_project_state", "project_id", "state"),
        Index("ix_run_queue_pool_state", "worker_pool", "state"),
        Index("ux_run_queue_active_idem", "idempotency_key", unique=True,
              sqlite_where=text(_ACTIVE_SQL)),
    )


class RunEvent(Base, TimestampMixin):
    """Append-only. Application code inserts; nothing updates or deletes these rows.

    The eight manifest columns below are the eleven audit fields ``observability`` asks for: three of
    the fields are rows this table already wrote (``kind`` is the action, ``project_id`` the scope,
    ``created_at`` the timestamp) and eight were added so none of them has to be dug out of
    ``detail_json``. ``domain/task_events.AUDIT_FIELD_COLUMNS`` is the mapping, and it is asserted
    against these columns by ``tests/test_task_events.py``.

    The strings default to empty rather than to a marker because a queue event that predates the
    manifest (``QUEUED``, ``CLAIMED``, ``RECLAIMED``, …) genuinely has no task code, no role and no
    policy verdict: an empty field says so, and ``tests/test_task_events.py`` reads a *manifest* event
    as incomplete when one of them is missing. Each string also carries a ``server_default`` beside the
    Python default, because ``services/queue.py`` appends lease events with a raw ``INSERT`` naming only
    its own columns, and a default the ORM applies would not reach that statement. The two artifact-id
    lists are nullable instead of ``NOT NULL`` for one reason: a callable default is not a DDL literal,
    so only a nullable column can be added to a table that already has rows
    (``db/migrations.py:_add_column_ddl``), and this schema never rebuilds a table to add a field.
    """

    __tablename__ = "run_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_queue_id: Mapped[int] = mapped_column(
        ForeignKey("run_queue.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    #: ``event_id``: a stable id for this record, so a reader can name an event without knowing the
    #: table's row number and a replay can spot the row it already saw by content as well as by cursor.
    event_id: Mapped[str] = mapped_column(String(36), default="", server_default="", nullable=False)
    #: ``task_instance_id``: the manifest task code (``TASK-004``). Not a foreign key, for the reason in
    #: the class docstring; the numeric row id travels in ``detail_json["task_row_id"]``.
    task_id: Mapped[str] = mapped_column(String(24), default="", server_default="", nullable=False)
    #: ``agent_role``: the registered agent the task resolved to, not the role name the document used.
    #: The declared role travels in ``detail_json["manifest_role"]``, because what ran is the fact.
    agent_role: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    #: ``agent_version``: the content digest of that agent (``orchestration/manifest_authority``),
    #: labelled as one because no semantic version exists for a role.
    agent_version: Mapped[str] = mapped_column(String(32), default="", server_default="", nullable=False)
    #: ``actor_type``: who acted, from ``domain/task_events.ACTOR_TYPES``.
    actor_type: Mapped[str] = mapped_column(String(16), default="", server_default="", nullable=False)
    #: ``policy_decision``: the verdict and its reason, e.g. ``allowed: every declared dependency is
    #: satisfied``. Non-empty for every manifest event; see ``domain/task_events.POLICY_VERDICTS``.
    policy_decision: Mapped[str] = mapped_column(String(300), default="", server_default="", nullable=False)
    #: ``input_artifact_ids`` / ``output_artifact_ids``: the ``export_artifacts`` rows this event read
    #: or wrote. Ids, not contents -- the body is in ``checkpoints`` and its digest is on the row.
    input_artifact_ids: Mapped[list | None] = mapped_column(JSON, default=list)
    output_artifact_ids: Mapped[list | None] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    __table_args__ = (
        Index("ix_run_events_run", "run_queue_id", "id"),
        # The replay cursor is ``id``, so a reader asking for one task's stream after a given id wants
        # (project, task, id) in that order rather than a scan of the whole log.
        Index("ix_run_events_task", "project_id", "task_id", "id"),
    )


__all__ = ["ACTIVE_STATES", "BUDGET_HALTED", "CANCELLED", "CLAIMED", "DONE", "FAILED",
           "QUEUE_STATES", "QUEUED", "RUNNING", "RunEvent", "RunQueue", "WAITING_APPROVAL"]
