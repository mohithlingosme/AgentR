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
from legalresearch.db.models_cfp import CFPOpportunity, CFPWatch
from legalresearch.db.models_plan import (
    ResearchProtocol,
    ScheduledJob,
    SchemaMigration,
    TopicCandidate,
)

__all__ = [
    "User", "ResearchProject", "ResearchQuestion", "ResearchTask", "ProjectDecision",
    "ApprovalRecord", "WorkflowRun", "CheckpointRecord", "AuditLog", "FlowRun",
    "ResearchSource", "AcademicPaper", "Citation", "Document", "DocumentChunk",
    "SearchQueryLog", "LiteratureTheme", "paper_theme_links",
    "LegalAuthority", "StatutoryProvision", "Case", "ComparativeAnalysis",
    "ExtractedClaim", "ClaimEvidence", "ResearchGap", "OriginalityReport",
    "ManuscriptVersion", "ManuscriptSection", "ResearchReview", "Journal",
    "JournalRequirement",
    "PublicationSubmission", "WritingSample", "ApiUsage", "CostEntry", "LlmCall",
    "TopicCandidate", "ResearchProtocol", "ScheduledJob", "SchemaMigration",
    "CFPOpportunity", "CFPWatch",
    "RunQueue", "RunEvent", "CitationVerification", "ExportArtifact",
    "DISCLAIMER_TEXT",
]
