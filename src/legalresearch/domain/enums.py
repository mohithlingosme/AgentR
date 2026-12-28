"""Cost / verification / workflow vocabularies used across the platform.

These enums are persisted by value (TEXT) so the schema stays portable between
SQLite and PostgreSQL and so historical rows survive enum evolution.
"""
from __future__ import annotations

from enum import Enum


class StrEnum(str, Enum):
    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return self.value

    @classmethod
    def values(cls) -> list[str]:
        return [m.value for m in cls]

    @classmethod
    def coerce(cls, raw: object, default: "StrEnum | None" = None) -> "StrEnum | None":
        if raw is None:
            return default
        text = str(raw).strip()
        for member in cls:
            if member.value == text or member.value.lower() == text.lower():
                return member
        return default


# --------------------------------------------------------------------------- cost


class CostClass(StrEnum):
    """How a provider can consume money."""

    FREE = "FREE"  # public, no charge, rate-limited only
    FREE_KEY_REQUIRED = "FREE_KEY_REQUIRED"  # needs a no-cost account key
    OPTIONAL_PAID = "OPTIONAL_PAID"  # may charge; hard-disabled unless approved
    PAID = "PAID"  # charges per call
    HUMAN = "HUMAN"  # operator time, no cash cost
    LOCAL = "LOCAL"  # on-device compute, no cash cost


class ApprovalState(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class TopicStatus(StrEnum):
    """Where a candidate topic stands. Only a human may set APPROVED or REJECTED."""

    PROPOSED = "PROPOSED"
    SHORTLISTED = "SHORTLISTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    DEFERRED = "DEFERRED"


class JobKind(StrEnum):
    """What a scheduled job is allowed to do. Every kind is free, local, non-approving."""

    PIPELINE_RUN = "PIPELINE_RUN"
    LIBRARY_REFRESH = "LIBRARY_REFRESH"
    COST_REPORT = "COST_REPORT"
    # Re-check one call-for-papers watch. Fetches and stores; never approves or contacts anyone.
    CFP_WATCH = "CFP_WATCH"
    # Local maintenance. These touch no research record except to measure it.
    BACKUP = "BACKUP"
    CACHE_CLEANUP = "CACHE_CLEANUP"
    DB_INTEGRITY = "DB_INTEGRITY"
    LOG_ROTATION = "LOG_ROTATION"


class JobRunStatus(StrEnum):
    NOT_RUN = "NOT_RUN"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


# --------------------------------------------------------------------- sources


class SourceKind(StrEnum):
    """Record class for the evidence ledger. Never mixed across classes."""

    PRIMARY_LEGAL_AUTHORITY = "PRIMARY_LEGAL_AUTHORITY"
    SCHOLARLY_PUBLICATION = "SCHOLARLY_PUBLICATION"
    OFFICIAL_POLICY_DOCUMENT = "OFFICIAL_POLICY_DOCUMENT"
    SECONDARY_COMMENTARY = "SECONDARY_COMMENTARY"
    RESEARCHER_CONCLUSION = "RESEARCHER_CONCLUSION"


class SourceType(StrEnum):
    STATUTE = "statute"
    SUBORDINATE_LEGISLATION = "subordinate_legislation"
    REGULATOR_DIRECTION = "regulator_direction"
    REGULATOR_GUIDANCE = "regulator_guidance"
    GAZETTE_NOTIFICATION = "gazette_notification"
    CONSULTATION_PAPER = "consultation_paper"
    JUDGMENT = "judgment"
    ACADEMIC_ARTICLE = "academic_article"
    PREPRINT = "preprint"
    BOOK = "book"
    BOOK_CHAPTER = "book_chapter"
    REPORT = "report"
    WORKING_PAPER = "working_paper"
    LEGISLATIVE_HISTORY = "legislative_history"
    COMMENTARY = "commentary"
    RESEARCHER_NOTE = "researcher_note"
    OTHER = "other"


class ProviderId(StrEnum):
    OPENALEX = "openalex"
    CROSSREF = "crossref"
    DOAJ = "doaj"
    SEMANTIC_SCHOLAR = "semantic_scholar"
    ARXIV = "arxiv"
    SSRN = "ssrn"
    HATHI_TRUST = "hathitrust"
    INTERNET_ARCHIVE = "internet_archive"
    INDIA_CODE = "india_code"
    E_GAZETTE = "e_gazette"
    RBI = "rbi"
    SEBI = "sebi"
    IBBI = "ibbi"
    MCA = "mca"
    MEITY = "meity"
    SUPREME_COURT = "supreme_court"
    HIGH_COURT = "high_court"
    COURTLISTENER = "courtlistener"
    EUR_LEX = "eur_lex"
    SSOLEG = "sso_legislation"
    MAS = "mas"
    ZOTERO = "zotero"
    CONSSENSUS = "consensus"
    OLLAMA = "ollama"
    OPENAI_COMPATIBLE = "openai_compatible"
    FILE_UPLOAD = "file_upload"
    MANUAL = "manual"


class RetrievalAccess(StrEnum):
    FULL_TEXT_OPEN = "FULL_TEXT_OPEN"
    FULL_TEXT_FREE_REGISTERED = "FULL_TEXT_FREE_REGISTERED"
    METADATA_ONLY = "METADATA_ONLY"
    PAYWALLED = "PAYWALLED"
    INACCESSIBLE = "INACCESSIBLE"


# ---------------------------------------------------------------- verification


class VerificationStatus(StrEnum):
    """Permitted statuses. VERIFIED is human-only; see evidence.service."""

    VERIFIED = "VERIFIED"
    PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
    NOT_VERIFIED = "NOT_VERIFIED"
    INACCESSIBLE = "INACCESSIBLE"
    CONTRADICTED = "CONTRADICTED"


class ReviewerStatus(StrEnum):
    UNREVIEWED = "UNREVIEWED"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    NEEDS_MORE_EVIDENCE = "NEEDS_MORE_EVIDENCE"


class ProvenanceKind(StrEnum):
    """Keeps an author's own words separate from a machine's inference."""

    AUTHOR_STATEMENT = "AUTHOR_STATEMENT"
    OFFICIAL_TEXT = "OFFICIAL_TEXT"
    VERBATIM_QUOTE = "VERBATIM_QUOTE"
    AI_EXTRACTION = "AI_EXTRACTION"
    AI_INFERENCE = "AI_INFERENCE"
    RESEARCHER_INPUT = "RESEARCHER_INPUT"
    METADATA_FIELD = "METADATA_FIELD"


class LegalStatus(StrEnum):
    IN_FORCE = "IN_FORCE"
    NOT_YET_IN_FORCE = "NOT_YET_IN_FORCE"
    PARTIALLY_NOTIFIED = "PARTIALLY_NOTIFIED"
    AMENDED = "AMENDED"
    REPEALED = "REPEALED"
    SUPERSEDED = "SUPERSEDED"
    UNDER_CHALLENGE = "UNDER_CHALLENGE"
    UNKNOWN = "UNKNOWN"


class AuthorityWeight(StrEnum):
    """Indian court hierarchy plus non-binding material."""

    BINDING_SUPREME_COURT = "BINDING_SUPREME_COURT"
    BINDING_HIGH_COURT = "BINDING_HIGH_COURT"
    PERSUASIVE_COORDINATE_BENCH = "PERSUASIVE_COORDINATE_BENCH"
    PERSUASIVE_OBITER = "PERSUASIVE_OBITER"
    FOREIGN_BINDING = "FOREIGN_BINDING"
    FOREIGN_PERSUASIVE = "FOREIGN_PERSUASIVE"
    VOLUNTARY_GUIDANCE = "VOLUNTARY_GUIDANCE"
    COMMENTARY_ONLY = "COMMENTARY_ONLY"
    UNKNOWN = "UNKNOWN"


class JudicialTreatment(StrEnum):
    """How later courts handled an authority."""

    GOOD_LAW = "GOOD_LAW"
    FOLLOWED = "FOLLOWED"
    DISTINGUISHED = "DISTINGUISHED"
    PER_INCURIAM = "PER_INCURIAM"
    OVERRULED = "OVERRULED"
    REFERRED_TO_LARGER_BENCH = "REFERRED_TO_LARGER_BENCH"
    UNCONSIDERED = "UNCONSIDERED"
    UNKNOWN = "UNKNOWN"


class MethodologyKind(StrEnum):
    DOCTRINAL = "DOCTRINAL"
    COMPARATIVE = "COMPARATIVE"
    LAW_AND_ECONOMICS = "LAW_AND_ECONOMICS"
    EMPIRICAL_QUANTITATIVE = "EMPIRICAL_QUANTITATIVE"
    EMPIRICAL_QUALITATIVE = "EMPIRICAL_QUALITATIVE"
    SOCIO_LEGAL = "SOCIO_LEGAL"
    HISTORICAL = "HISTORICAL"
    THEORETICAL_CONCEPTUAL = "THEORETICAL_CONCEPTUAL"
    INTERDISCIPLINARY = "INTERDISCIPLINARY"
    DESK_RESEARCH = "DESK_RESEARCH"
    UNKNOWN = "UNKNOWN"


class OriginalityFinding(StrEnum):
    """Calibrated output only. There is deliberately no 'guaranteed original'."""

    STRONGLY_DIFFERENTIATED = "STRONGLY_DIFFERENTIATED"
    DIFFERENTIATED_WITH_QUALIFICATIONS = "DIFFERENTIATED_WITH_QUALIFICATIONS"
    PARTIALLY_OVERLAPPING = "PARTIALLY_OVERLAPPING"
    SUBSTANTIALLY_DUPLICATED = "SUBSTANTIALLY_DUPLICATED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class NoveltyClass(StrEnum):
    """Whether the claimed gap survives the search — `LRAI-PRD-007` TASK-04.

    ``OriginalityFinding`` is a proximity grade: it describes how close the collected corpus
    looks. It cannot answer the question the charter actually asks, because a project with
    twelve stored papers and no answered search is *close to nothing* and still reads as
    differentiated. This enum carries the five outcome words the charter names, and each one
    is derived from evidence the platform holds, not from the overlap number alone.

    ``SUPPORTED`` is the strongest value on purpose. There is deliberately no "novelty
    confirmed": the claim stays provisional until a named human settles the
    ``ORIGINALITY_CONCLUSION`` gate (TASK-05).
    """

    SUPPORTED = "SUPPORTED"        # every gap ingredient the charter lists is on record
    PROBABLE = "PROBABLE"          # differentiated and searched, but a leg of the evidence is thin
    UNCERTAIN = "UNCERTAIN"        # unanswered searches, shallow screening or contested overlap
    PRE_EMPTED = "PRE_EMPTED"      # a collected record already answers the same question
    NO_GAP = "NO_GAP"              # nothing unresolved is being claimed as a gap


class TaskKind(StrEnum):
    DETERMINISTIC = "DETERMINISTIC"
    LLM_ANALYTICAL = "LLM_ANALYTICAL"
    HUMAN_APPROVAL = "HUMAN_APPROVAL"
    EXTERNAL_FETCH = "EXTERNAL_FETCH"


class TaskStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"
    BUDGET_HALTED = "BUDGET_HALTED"


class StageId(StrEnum):
    """The 16 documented research stages."""

    TOPIC_DISCOVERY = "TOPIC_DISCOVERY"
    PROBLEM_FORMULATION = "PROBLEM_FORMULATION"
    ORIGINALITY_ASSESSMENT = "ORIGINALITY_ASSESSMENT"
    LITERATURE_DISCOVERY = "LITERATURE_DISCOVERY"
    LITERATURE_SCREENING = "LITERATURE_SCREENING"
    CITATION_NETWORK = "CITATION_NETWORK"
    STATUTORY_RESEARCH = "STATUTORY_RESEARCH"
    CASE_LAW_ANALYSIS = "CASE_LAW_ANALYSIS"
    COMPARATIVE_RESEARCH = "COMPARATIVE_RESEARCH"
    METHODOLOGY_SELECTION = "METHODOLOGY_SELECTION"
    LITERATURE_SYNTHESIS = "LITERATURE_SYNTHESIS"
    LEGAL_ANALYSIS = "LEGAL_ANALYSIS"
    MANUSCRIPT_DRAFTING = "MANUSCRIPT_DRAFTING"
    PEER_REVIEW = "PEER_REVIEW"
    JOURNAL_DISCOVERY = "JOURNAL_DISCOVERY"
    PUBLICATION_PREPARATION = "PUBLICATION_PREPARATION"


class ApprovalGate(StrEnum):
    """Explicit human sign-off points. Automated code may never pass these.

    Membership here is not enforcement: a gate is a gate only where a check refuses the act without
    it. ``GATE_EFFECTS`` in ``domain/gates.py`` states the effect of each, and a member with no
    enforcement site is a documentation problem, not a safety property.
    """

    FINAL_THESIS = "FINAL_THESIS"
    RESEARCH_PROTOCOL = "RESEARCH_PROTOCOL"
    TOPIC_SELECTION = "TOPIC_SELECTION"
    ORIGINALITY_CONCLUSION = "ORIGINALITY_CONCLUSION"
    DISPUTED_INTERPRETATION_SETTLED = "DISPUTED_INTERPRETATION_SETTLED"
    PRIMARY_AUTHORITY_REVIEW = "PRIMARY_AUTHORITY_REVIEW"
    RESEARCH_GAP_AND_CONTRIBUTION = "RESEARCH_GAP_AND_CONTRIBUTION"
    HUMAN_SUBJECTS = "HUMAN_SUBJECTS"
    FINAL_MANUSCRIPT = "FINAL_MANUSCRIPT"
    JOURNAL_SELECTION = "JOURNAL_SELECTION"
    CONTACT_EDITOR = "CONTACT_EDITOR"
    SUBMIT_PAPER = "SUBMIT_PAPER"
    MAKE_PAYMENT = "MAKE_PAYMENT"
    SHARE_CONFIDENTIAL = "SHARE_CONFIDENTIAL"
    PAID_API_SPEND = "PAID_API_SPEND"
    EXTERNAL_MODEL_UPLOAD = "EXTERNAL_MODEL_UPLOAD"


# ----------------------------------------------------------------- escalation


STATUS_TRANSITIONS: dict[VerificationStatus, set[VerificationStatus]] = {
    VerificationStatus.NOT_VERIFIED: {
        VerificationStatus.PARTIALLY_VERIFIED,
        VerificationStatus.VERIFIED,
        VerificationStatus.INACCESSIBLE,
        VerificationStatus.CONTRADICTED,
    },
    VerificationStatus.PARTIALLY_VERIFIED: {
        VerificationStatus.VERIFIED,
        VerificationStatus.NOT_VERIFIED,
        VerificationStatus.INACCESSIBLE,
        VerificationStatus.CONTRADICTED,
    },
    VerificationStatus.INACCESSIBLE: {
        VerificationStatus.NOT_VERIFIED,
        VerificationStatus.PARTIALLY_VERIFIED,
        VerificationStatus.VERIFIED,
    },
    VerificationStatus.CONTRADICTED: {
        VerificationStatus.NOT_VERIFIED,
        VerificationStatus.PARTIALLY_VERIFIED,
        VerificationStatus.VERIFIED,
    },
    VerificationStatus.VERIFIED: {
        # A verified record may always be demoted when new evidence appears.
        VerificationStatus.NOT_VERIFIED,
        VerificationStatus.PARTIALLY_VERIFIED,
        VerificationStatus.CONTRADICTED,
        VerificationStatus.INACCESSIBLE,
    },
}

# Only a human action may raise a record to VERIFIED / PARTIALLY_VERIFIED.
HUMAN_ONLY_STATUSES = {VerificationStatus.VERIFIED, VerificationStatus.PARTIALLY_VERIFIED}
