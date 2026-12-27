"""Product-spine entities (migrations v8–v15), additive to the 52-table core.

Every table here supports one of the six engines the final prompt adds on top of the existing
platform: versioned research profile, the Opportunity Register, SARRE (source access and rights),
ROQE (qualification), ARCS (research control and charter), legal-as-of snapshots, manuscript
adaptation/package records and the verified portfolio.

Conventions held across this module:

* statuses are plain strings validated in the service layer, so a new value is a code change and
  never a column-type change;
* nothing here stores credentials — a tool connection records status and capability, never a key;
* human-only decisions carry ``decided_by``/``decided_by_kind`` and are refused for machine
  actors in the service layer, not merely labelled here;
* ``is_sample_data`` marks synthetic demonstration rows wherever one can exist.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from legalresearch.db.base import Base
from legalresearch.db.types import TimestampMixin
from legalresearch.domain.timeutils import utc_now

# --------------------------------------------------------------------------- vocabularies

INTAKE_ENGINES = ("A_RESEARCH_OPPORTUNITY", "B_EXTERNAL_OPPORTUNITY", "C_USER_INITIATED")
OPPORTUNITY_TYPES = (
    "RESEARCH_TOPIC", "CFP", "CONFERENCE", "GRANT", "CONSULTANCY", "FELLOWSHIP", "PUBLICATION_CALL",
)
OPPORTUNITY_STATES = (
    "DISCOVERED", "SCREENED", "SHORTLISTED", "CANDIDATE", "QUALIFIED", "HELD", "FAILED",
    "CONVERTED", "REJECTED", "ARCHIVED",
)
CANDIDATE_STATES = (
    "DRAFT", "PROFILE_SNAPSHOT", "QUALIFICATION_PENDING", "QUALIFIED", "HELD", "FAILED",
    "APPROVED_FOR_PROJECT", "REJECTED",
)
DISCOVERY_RUN_STATES = ("PENDING", "RUNNING", "COMPLETE", "FAILED", "PAUSED")
GATE_OUTCOMES = ("PASS", "FAIL", "INDETERMINATE", "HOLD")
QUALIFICATION_OUTCOMES = (
    "PASS", "FAIL", "HOLD", "INDETERMINATE", "NO_QUALIFIED_CANDIDATE",
)
HUMAN_REVIEW_STATES = ("UNREVIEWED", "IN_REVIEW", "REVIEWED_CONFIRMED", "REVIEWED_OVERRIDDEN")
SOURCE_STATUSES = (
    "OPEN_FULLTEXT_VERIFIED", "AUTHORISED_LICENSED_ACCESS", "USER_SUPPLIED_DOCUMENT",
    "AUTHOR_VERSION_AVAILABLE", "METADATA_ONLY", "ABSTRACT_ONLY", "ACCESS_PENDING",
    "RESTRICTED_ACCESS", "NOT_LOCATED", "RIGHTS_REVIEW_REQUIRED", "CORRECTED",
    "RETRACTED_OR_WITHDRAWN",
)
SOURCE_IMPORTANCE = ("CRITICAL", "HIGH", "CONTEXTUAL")
RIGHTS_DIMENSIONS = ("read", "retrieve", "process", "tdm", "retain", "export")
RIGHTS_STATES = ("ALLOWED", "NOT_ALLOWED", "CONDITIONAL", "UNKNOWN")
SOURCE_VERSION_KINDS = (
    "METADATA", "ABSTRACT", "PREPRINT", "ACCEPTED_MANUSCRIPT", "VERSION_OF_RECORD",
    "CORRECTED", "RETRACTED", "OFFICIAL_LEGAL",
)
ACCESS_METHODS = (
    "OPEN_URL_FETCH", "OA_LOCATION_LOOKUP", "INSTITUTIONAL_OR_LICENSED", "REPOSITORY",
    "PROVIDER_API_METADATA", "PROVIDER_API_ABSTRACT", "PROVIDER_API_FULLTEXT",
    "USER_UPLOAD", "INTERLIBRARY_OR_AUTHOR_REQUEST", "MANUAL_LIBRARY",
)
ACCESS_OUTCOMES = (
    "SUCCESS", "NOT_AVAILABLE", "RESTRICTED", "RATE_LIMITED", "BLOCKED_ROBOTS", "BLOCKED_LOGIN",
    "BLOCKED_CAPTCHA", "BLOCKED_WAF", "ERROR", "SKIPPED_POLICY",
)
ITERATION_OUTCOMES = (
    "CONTINUE", "REFRAME_MINOR", "CHANGE_REVIEW_REQUIRED", "HOLD_CRITICAL_EVIDENCE",
    "SUFFICIENT_WITH_LIMITATIONS", "STOP_NO_GO", "COMPLETED",
)
CHARTER_STATES = ("DRAFT", "PENDING_APPROVAL", "APPROVED", "SUPERSEDED", "REJECTED")
CHANGE_REQUEST_STATES = ("PENDING", "APPROVED", "REJECTED", "WITHDRAWN")
LEGAL_IN_FORCE_STATES = ("IN_FORCE", "NOT_IN_FORCE", "PARTIALLY_IN_FORCE", "REPEALED", "UNKNOWN")
MANUSCRIPT_STAGES = ("EARLY_LANDSCAPE", "PROVISIONAL_COMPATIBILITY", "FINAL_VENUE")
PACKAGE_STATUSES = (
    "DRAFT", "ASSEMBLY_INCOMPLETE", "READY_FOR_HUMAN_REVIEW", "HUMAN_APPROVED_FINAL",
    "WITHDRAWN",
)
READINESS_STATES = (
    "NOT_READY", "MAJOR_REVISION", "MINOR_REVISION", "SUBMISSION_READY_RECOMMENDED",
    "HUMAN_APPROVED_FINAL",
)
VALUE_ESTIMATE_TYPES = ("ACTUAL", "CONFIRMED", "PENDING", "ESTIMATED", "HYPOTHETICAL")
TOOL_CONNECTION_STATUSES = (
    "AVAILABLE", "CONNECTED", "KEY_REQUIRED", "PLAN_REQUIRED", "USER_ACTION_REQUIRED",
    "MANUAL_ONLY", "DEGRADED", "BLOCKED", "DISABLED", "NOT_TESTED", "UNAVAILABLE_NOT_VERIFIED",
)
PORTFOLIO_ITEM_TYPES = ("PUBLICATION", "RESEARCH_RECORD", "CONFERENCE", "GRANT", "CONSULTANCY", "OTHER")
PORTFOLIO_ITEM_STATES = ("PENDING_VERIFICATION", "VERIFIED_RECORD", "SUPERSEDED", "WITHDRAWN")


# --------------------------------------------------------------------------- v8: profile


class ResearchProfileVersion(Base, TimestampMixin):
    """Immutable snapshot of the working research profile.

    Created on every material profile write. ``diff`` records field-level before/after so a
    revert is an ordinary new version, never an edit of history.
    """

    __tablename__ = "research_profile_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    diff: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(48), default="edit", nullable=False)
    snapshot_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    reverted_from_version: Mapped[int | None] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_by_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


# --------------------------------------------------------------------------- v9: opportunities


class DiscoveryRun(Base, TimestampMixin):
    """A durable opportunity-discovery run. Independent of ``run_queue`` (which needs a project)."""

    __tablename__ = "discovery_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    intake_engine: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False, index=True)
    profile_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_profile_versions.id", ondelete="SET NULL"))
    inputs: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    stages: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    results: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_by_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (Index("ix_discovery_runs_engine_status", "intake_engine", "status"),)


class Opportunity(Base, TimestampMixin):
    """One entry in the Opportunity Register: a research problem or an external call.

    Distinct from ``ResearchCandidate`` (a considered option) and ``ResearchProject`` (a committed
    project). Nothing promotes an opportunity by itself.
    """

    __tablename__ = "opportunities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    opportunity_type: Mapped[str] = mapped_column(String(32), default="RESEARCH_TOPIC", nullable=False, index=True)
    intake_engine: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    discipline: Mapped[str] = mapped_column(String(96), default="", nullable=False)
    organiser: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    deadline: Mapped[date | None] = mapped_column(Date)
    canonical_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="DISCOVERED", nullable=False, index=True)
    discovery_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("discovery_runs.id", ondelete="SET NULL"))
    profile_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_profile_versions.id", ondelete="SET NULL"))
    raw: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_by_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class OpportunitySource(Base, TimestampMixin):
    """Where an opportunity was seen. Several sources for one row are provenance, not corroboration."""

    __tablename__ = "opportunity_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False, index=True)
    source_kind: Mapped[str] = mapped_column(String(48), nullable=False)
    external_id: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class OpportunityDedupKey(Base, TimestampMixin):
    """Normalised identifier used to collapse duplicates. Identifiers first, never title alone."""

    __tablename__ = "opportunity_dedup_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int] = mapped_column(
        ForeignKey("opportunities.id", ondelete="CASCADE"), nullable=False, index=True)
    key_type: Mapped[str] = mapped_column(String(32), nullable=False)
    key_value: Mapped[str] = mapped_column(String(512), nullable=False)
    __table_args__ = (UniqueConstraint("key_type", "key_value", name="uq_opportunity_dedup_key"),)


class ResearchCandidate(Base, TimestampMixin):
    """A considered research option derived from one or more opportunities and a profile version."""

    __tablename__ = "research_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id", ondelete="SET NULL"))
    profile_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_profile_versions.id", ondelete="SET NULL"))
    discovery_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("discovery_runs.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    problem_statement: Mapped[str] = mapped_column(Text, default="", nullable=False)
    research_question: Mapped[str] = mapped_column(Text, default="", nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    methodology_hint: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    origin: Mapped[str] = mapped_column(String(48), default="A_RESEARCH_OPPORTUNITY", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", nullable=False, index=True)
    provenance: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="SET NULL"))
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class IntakeRecord(Base, TimestampMixin):
    """One intake event from any of the three engines. Records the request; never a project."""

    __tablename__ = "intake_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    intake_engine: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id", ondelete="SET NULL"))
    candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_candidates.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(Text, default="", nullable=False)
    inputs: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    state: Mapped[str] = mapped_column(String(24), default="RECORDED", nullable=False)
    created_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="SET NULL"))
    actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)


class OpportunityPipelineEvent(Base, TimestampMixin):
    """Append-only transition log for opportunities and candidates."""

    __tablename__ = "opportunity_pipeline_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id", ondelete="SET NULL"))
    candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_candidates.id", ondelete="SET NULL"))
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="SET NULL"))
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    from_state: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    to_state: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="SYSTEM", nullable=False)
    detail: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


# --------------------------------------------------------------------------- v10: SARRE / access


class ProviderCapabilitySnapshot(Base, TimestampMixin):
    """Point-in-time snapshot of provider and external-tool capability/configuration state."""

    __tablename__ = "provider_capability_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tool_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class SourceAccessCase(Base, TimestampMixin):
    """One source the research needs, its importance and its current access status."""

    __tablename__ = "source_access_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    identifier: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    importance: Mapped[str] = mapped_column(String(16), default="CONTEXTUAL", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ACCESS_PENDING", nullable=False, index=True)
    needed_for: Mapped[str] = mapped_column(Text, default="", nullable=False)
    waterfall_step: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    waterfall_log: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    is_sample_data: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SourceRightsProfile(Base, TimestampMixin):
    """Rights across six independent dimensions. A dimension not evidenced stays UNKNOWN."""

    __tablename__ = "source_rights_profiles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_access_case_id: Mapped[int | None] = mapped_column(
        ForeignKey("source_access_cases.id", ondelete="CASCADE"), index=True)
    identifier: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    version_kind: Mapped[str] = mapped_column(String(32), default="METADATA", nullable=False)
    rights: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    rights_basis: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    quotation_policy: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    license_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    license_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    terms_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    verified_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    verified_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    __table_args__ = (Index("ix_rights_case_version", "source_access_case_id", "version_kind"),)


class AccessAttempt(Base, TimestampMixin):
    """One step of the access waterfall, recorded whether it succeeded or was refused."""

    __tablename__ = "access_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_access_case_id: Mapped[int] = mapped_column(
        ForeignKey("source_access_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(48), nullable=False)
    target_host: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    detail: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    attempted_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


# --------------------------------------------------------------------------- v11: qualification


class QualificationAssessment(Base, TimestampMixin):
    """A deterministic ROQE assessment: eight gates, nine weighted criteria, ECI, sensitivity."""

    __tablename__ = "qualification_assessments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("research_candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    rubric_version: Mapped[str] = mapped_column(String(32), nullable=False)
    thresholds_version: Mapped[str] = mapped_column(String(32), nullable=False)
    threshold_profile: Mapped[str] = mapped_column(String(32), default="PILOT", nullable=False)
    gates: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    gate_outcome: Mapped[str] = mapped_column(String(16), default="HOLD", nullable=False)
    merit_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    eci_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    eci_components: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    critical_criteria_ok: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sensitivity: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    disqualifying: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), default="HOLD", nullable=False, index=True)
    outcome_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    inputs_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    computed_by: Mapped[str] = mapped_column(String(16), default="DETERMINISTIC", nullable=False)
    assessor_role: Mapped[str] = mapped_column(String(64), default="QUALIFICATION_ENGINE", nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    tool_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    human_review_state: Mapped[str] = mapped_column(String(24), default="UNREVIEWED", nullable=False)
    reviewed_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    reviewed_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    review_note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class QualificationCriterionScore(Base, TimestampMixin):
    """One criterion's 0–5 rating with its rationale, counterargument, uncertainty and sources."""

    __tablename__ = "qualification_criterion_scores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    assessment_id: Mapped[int] = mapped_column(
        ForeignKey("qualification_assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    criterion: Mapped[str] = mapped_column(String(48), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    weighted_contribution: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, default="", nullable=False)
    counterargument: Mapped[str] = mapped_column(Text, default="", nullable=False)
    uncertainty: Mapped[str] = mapped_column(Text, default="", nullable=False)
    sources: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    assessor_role: Mapped[str] = mapped_column(String(64), default="QUALIFICATION_ENGINE", nullable=False)
    model_version: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    human_review_state: Mapped[str] = mapped_column(String(24), default="UNREVIEWED", nullable=False)
    __table_args__ = (
        UniqueConstraint("assessment_id", "criterion", name="uq_assessment_criterion"),
    )


class QualificationEvidence(Base, TimestampMixin):
    """Evidence cited for or against one gate outcome."""

    __tablename__ = "qualification_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    assessment_id: Mapped[int] = mapped_column(
        ForeignKey("qualification_assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    gate_code: Mapped[str] = mapped_column(String(8), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    locator: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    supports: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class QualificationDecision(Base, TimestampMixin):
    """A human decision on an assessment. A machine signer is refused by the service."""

    __tablename__ = "qualification_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(
        ForeignKey("research_candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    assessment_id: Mapped[int | None] = mapped_column(
        ForeignKey("qualification_assessments.id", ondelete="SET NULL"))
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    decided_by: Mapped[str] = mapped_column(String(120), nullable=False)
    decided_by_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    created_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="SET NULL"))


# --------------------------------------------------------------------------- v12: research control


class SearchRun(Base, TimestampMixin):
    """A recorded search inside an iteration: what was asked, where, and what arrived."""

    __tablename__ = "search_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    iteration_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_iterations.id", ondelete="SET NULL"))
    query: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(String(48), nullable=False)
    filters: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    results_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="RECORDED", nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)


class ResearchToolConnection(Base, TimestampMixin):
    """Connection state for one external research tool. Never stores credentials."""

    __tablename__ = "research_tool_connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tool_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), default="NOT_TESTED", nullable=False)
    auth_mode: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    capabilities: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_health: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    configured_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)


class ExternalToolRun(Base, TimestampMixin):
    """One operation performed against an external research tool, with what it returned."""

    __tablename__ = "external_tool_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tool_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="RECORDED", nullable=False)
    request_meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result_meta: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    items_imported: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), default="SYSTEM", nullable=False)


class ResearchCharterVersion(Base, TimestampMixin):
    """Versioned Research Charter. Material changes need human approval; old versions stay."""

    __tablename__ = "research_charter_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    fields: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    material_changes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    change_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    state: Mapped[str] = mapped_column(String(24), default="DRAFT", nullable=False, index=True)
    approved_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    approved_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_by_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)
    __table_args__ = (UniqueConstraint("project_id", "version", name="uq_charter_project_version"),)


class ResearchIteration(Base, TimestampMixin):
    """One research cycle against an approved charter version."""

    __tablename__ = "research_iterations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    charter_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_charter_versions.id", ondelete="SET NULL"))
    iteration_no: Mapped[int] = mapped_column(Integer, nullable=False)
    objective: Mapped[str] = mapped_column(Text, default="", nullable=False)
    research_question_ref: Mapped[str] = mapped_column(Text, default="", nullable=False)
    methods: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PLANNED", nullable=False, index=True)
    outcome: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    outcome_reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    findings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    open_issues: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    evidence_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    __table_args__ = (UniqueConstraint("project_id", "iteration_no", name="uq_iteration_project_no"),)


class ResearchChangeRequest(Base, TimestampMixin):
    """A proposed change to an approved charter or scope. Material changes wait for a person."""

    __tablename__ = "research_change_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    charter_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_charter_versions.id", ondelete="SET NULL"))
    iteration_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_iterations.id", ondelete="SET NULL"))
    change_type: Mapped[str] = mapped_column(String(48), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    material: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    affected_outputs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False, index=True)
    requested_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    requested_by_kind: Mapped[str] = mapped_column(String(16), default="USER", nullable=False)
    decided_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    decided_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    decision_note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class StaleOutputMark(Base, TimestampMixin):
    """Marks an existing output as stale after an approved material change — never deletes it."""

    __tablename__ = "stale_output_marks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    change_request_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_change_requests.id", ondelete="SET NULL"))
    output_type: Mapped[str] = mapped_column(String(48), nullable=False)
    output_id: Mapped[int | None] = mapped_column(Integer)
    output_ref: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    marked_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    marked_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
    cleared_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


# --------------------------------------------------------------------------- v13: legal as-of


class LegalSnapshot(Base, TimestampMixin):
    """A provision's state as of a date, with commencement, amendments, repeal and savings."""

    __tablename__ = "legal_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), index=True)
    instrument_title: Mapped[str] = mapped_column(Text, nullable=False)
    provision_ref: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    jurisdiction: Mapped[str] = mapped_column(String(64), default="India", nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    in_force_state: Mapped[str] = mapped_column(String(24), default="UNKNOWN", nullable=False)
    enactment_date: Mapped[date | None] = mapped_column(Date)
    commencement_date: Mapped[date | None] = mapped_column(Date)
    commencement_source: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    amendments: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    repeal: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    savings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    official_source_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    verified_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    verified_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class AuthoritativeTextVersion(Base, TimestampMixin):
    """A captured version of a provision's official text, with its effective window."""

    __tablename__ = "authoritative_text_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    legal_snapshot_id: Mapped[int | None] = mapped_column(
        ForeignKey("legal_snapshots.id", ondelete="CASCADE"), index=True)
    provision_ref: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    version_label: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    official_source_url: Mapped[str] = mapped_column(String(1024), default="", nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    capture_status: Mapped[str] = mapped_column(String(24), default="NOT_CAPTURED", nullable=False)
    captured_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)


class ContraryAuthorityReport(Base, TimestampMixin):
    """Contrary and supporting authority for one central proposition of the research."""

    __tablename__ = "contrary_authority_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    proposition: Mapped[str] = mapped_column(Text, nullable=False)
    authorities: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    search_scope: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="RECORDED", nullable=False)
    limitations: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)


# --------------------------------------------------------------------------- v14: manuscript / publication


class ManuscriptAdaptation(Base, TimestampMixin):
    """A venue-specific derivative of the neutral master manuscript."""

    __tablename__ = "manuscript_adaptations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    source_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL"))
    journal_id: Mapped[int | None] = mapped_column(
        ForeignKey("journals.id", ondelete="SET NULL"))
    venue_name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    stage: Mapped[str] = mapped_column(String(32), default="FINAL_VENUE", nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", nullable=False)
    changes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    word_count: Mapped[int | None] = mapped_column(Integer)
    format_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    approved_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    approved_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)


class ReviewerResponse(Base, TimestampMixin):
    """A point-by-point response to a reviewer comment, tied to the changes it claims."""

    __tablename__ = "reviewer_responses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    manuscript_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL"))
    reviewer_source: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    reviewer_comment: Mapped[str] = mapped_column(Text, nullable=False)
    response_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    linked_changes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="DRAFT", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)


class FootnoteMap(Base, TimestampMixin):
    """Footnote marker → text → citation link for an editable manuscript export."""

    __tablename__ = "footnote_maps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    manuscript_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL"))
    notes: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    rendered_format: Mapped[str] = mapped_column(String(24), default="docx", nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)


class SubmissionPackage(Base, TimestampMixin):
    """The 16-artifact publication package and its manifest. Nothing here submits anything."""

    __tablename__ = "submission_packages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    package_code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("research_projects.id", ondelete="CASCADE"), nullable=False, index=True)
    manuscript_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("manuscript_versions.id", ondelete="SET NULL"))
    journal_id: Mapped[int | None] = mapped_column(
        ForeignKey("journals.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", nullable=False)
    manifest: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    manifest_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    readiness_state: Mapped[str] = mapped_column(String(32), default="NOT_READY", nullable=False)
    contents: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    approved_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    approved_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    approval_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)


# --------------------------------------------------------------------------- v15: portfolio / value


class Portfolio(Base, TimestampMixin):
    """A named collection of verified research records."""

    __tablename__ = "portfolios"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    owner: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)


class PortfolioItem(Base, TimestampMixin):
    """A portfolio entry. Only a named human may mark it a VERIFIED_RECORD."""

    __tablename__ = "portfolio_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    portfolio_id: Mapped[int] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id: Mapped[int | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="SET NULL"))
    item_type: Mapped[str] = mapped_column(String(32), default="RESEARCH_RECORD", nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING_VERIFICATION", nullable=False)
    verification_ref: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    verified_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    verified_by_kind: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)


class ValueEstimate(Base, TimestampMixin):
    """A monetary estimate with an explicit type — an estimate is never shown as actual."""

    __tablename__ = "value_estimates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    portfolio_id: Mapped[int | None] = mapped_column(
        ForeignKey("portfolios.id", ondelete="CASCADE"), index=True)
    portfolio_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("portfolio_items.id", ondelete="SET NULL"))
    opportunity_id: Mapped[int | None] = mapped_column(
        ForeignKey("opportunities.id", ondelete="SET NULL"))
    label: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    amount_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    estimate_type: Mapped[str] = mapped_column(String(16), default="HYPOTHETICAL", nullable=False)
    basis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_ref: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    confidence: Mapped[str] = mapped_column(String(16), default="LOW", nullable=False)
    expected_date: Mapped[date | None] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(120), default="", nullable=False)
