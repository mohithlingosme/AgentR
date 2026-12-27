"""Aggregator: importing this module registers every table on the shared Base."""
from __future__ import annotations

from legalresearch.db.models_core import (
    ApprovalRecord,
    AuditLog,
    CheckpointRecord,
    ProjectDecision,
    ResearchProject,
    ResearchQuestion,
    ResearchTask,
    User,
    WorkflowRun,
)
from legalresearch.db.models_sources import (
    AcademicPaper,
    Citation,
    Document,
    DocumentChunk,
    LiteratureTheme,
    ResearchSource,
    SearchQueryLog,
    paper_theme_links,
)
from legalresearch.db.models_legal import (
    Case,
    ComparativeAnalysis,
    LegalAuthority,
    StatutoryProvision,
)
from legalresearch.db.models_evidence import (
    DISCLAIMER_TEXT,
    ClaimEvidence,
    ExtractedClaim,
    OriginalityReport,
    ResearchGap,
)
from legalresearch.db.models_output import (
    ExportArtifact,
    Journal,
    VenueAssessment,
    JournalRequirement,
    ManuscriptSection,
    ManuscriptVersion,
    PublicationSubmission,
    ResearchReview,
    WritingSample,
)
from legalresearch.db.models_queue import RunEvent, RunQueue
from legalresearch.db.models_citation import CitationVerification
from legalresearch.db.models_cost import ApiUsage, CostEntry, LlmCall
from legalresearch.db.models_flow import FlowRun
from legalresearch.db.models_cfp import CFPCaptureSnapshot, CFPOpportunity, CFPWatch
from legalresearch.db.models_plan import (
    ResearchProtocol,
    ScheduledJob,
    SchemaMigration,
    TopicCandidate,
)
from legalresearch.db.models_intelligence import (
    ChangeProposal,
    EvaluationRun,
    EvidenceReviewRecord,
    FeedbackEvent,
    PreferenceChange,
    ReadinessAssessment,
)

from legalresearch.db.models_growth import (
    AccessAttempt,
    AuthoritativeTextVersion,
    ContraryAuthorityReport,
    DiscoveryRun,
    ExternalToolRun,
    FootnoteMap,
    IntakeRecord,
    LegalSnapshot,
    ManuscriptAdaptation,
    Opportunity,
    OpportunityDedupKey,
    OpportunityPipelineEvent,
    OpportunitySource,
    Portfolio,
    PortfolioItem,
    ProviderCapabilitySnapshot,
    QualificationAssessment,
    QualificationCriterionScore,
    QualificationDecision,
    QualificationEvidence,
    ResearchCandidate,
    ResearchChangeRequest,
    ResearchCharterVersion,
    ResearchIteration,
    ResearchProfileVersion,
    ResearchToolConnection,
    ReviewerResponse,
    SearchRun,
    SourceAccessCase,
    SourceRightsProfile,
    StaleOutputMark,
    SubmissionPackage,
    ValueEstimate,
)

__all__ = [
    "ResearchProfileVersion", "DiscoveryRun", "Opportunity", "OpportunitySource",
    "OpportunityDedupKey", "ResearchCandidate", "IntakeRecord", "OpportunityPipelineEvent",
    "SourceAccessCase", "SourceRightsProfile", "AccessAttempt",
    "QualificationAssessment", "QualificationCriterionScore", "QualificationEvidence",
    "QualificationDecision", "SearchRun", "ResearchToolConnection", "ExternalToolRun",
    "ResearchCharterVersion", "ResearchIteration", "ResearchChangeRequest", "StaleOutputMark",
    "LegalSnapshot", "AuthoritativeTextVersion", "ContraryAuthorityReport",
    "ManuscriptAdaptation", "ReviewerResponse", "FootnoteMap", "SubmissionPackage",
    "Portfolio", "PortfolioItem", "ValueEstimate", "ProviderCapabilitySnapshot",
    "User", "ResearchProject", "ResearchQuestion", "ResearchTask", "ProjectDecision",
    "ApprovalRecord", "WorkflowRun", "CheckpointRecord", "AuditLog", "FlowRun",
    "ResearchSource", "AcademicPaper", "Citation", "Document", "DocumentChunk",
    "SearchQueryLog", "LiteratureTheme", "paper_theme_links",
    "LegalAuthority", "StatutoryProvision", "Case", "ComparativeAnalysis",
    "ExtractedClaim", "ClaimEvidence", "ResearchGap", "OriginalityReport",
    "ManuscriptVersion", "ManuscriptSection", "ResearchReview", "Journal",
    "JournalRequirement", "VenueAssessment",
    "PublicationSubmission", "WritingSample", "ApiUsage", "CostEntry", "LlmCall",
    "TopicCandidate", "ResearchProtocol", "ScheduledJob", "SchemaMigration",
    "CFPCaptureSnapshot", "CFPOpportunity", "CFPWatch",
    "RunQueue", "RunEvent", "CitationVerification", "ExportArtifact",
    "FeedbackEvent", "PreferenceChange", "EvidenceReviewRecord", "ReadinessAssessment",
    "EvaluationRun", "ChangeProposal",
    "DISCLAIMER_TEXT",
]
