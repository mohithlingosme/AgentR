"""Ingest: provider records → normalised, deduplicated, enriched library rows.

Deduplication is two-tier on purpose. An exact identity (DOI, arXiv id, canonical
title hash) merges automatically. A merely *similar* title never auto-merges — it is
flagged as a possible duplicate for the researcher, because silently merging two
different papers is worse than showing a duplicate.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.domain.enums import (
    RetrievalAccess, SourceKind, SourceType, VerificationStatus,
)
from legalresearch.domain.normalise import (
    author_key, containment, is_valid_doi, normalise_doi, normalise_title, normalise_year,
    title_similarity,
)
from legalresearch.domain.timeutils import utc_now
from legalresearch.providers.base import NormalizedRecord, SearchRequest, SearchResponse
from legalresearch.services import versions
from legalresearch.services.projects import next_code

log = logging.getLogger(__name__)

FUZZY_TITLE_THRESHOLD = 0.82

ENRICHABLE_FIELDS = (
    "abstract", "fulltext_url", "landing_url", "url", "venue", "publisher",
    "citation_count", "referenced_work_count", "year", "doi", "volume", "issue",
    "pages", "language", "subject_area", "document_type",
)


@dataclass
class IngestResult:
    created: int = 0
    updated: int = 0
    exact_duplicates: int = 0
    possible_duplicates: int = 0
    rejected: int = 0
    keys: list[str] = field(default_factory=list)
    flagged: list[dict] = field(default_factory=list)
    paper_ids: list[int] = field(default_factory=list)
    #: Every source row this ingest touched, new or matched, in arrival order. Callers that have
    #: to do something to the records they just collected (label a judgment, require a URL)
    #: work from these ids instead of re-querying by title, which is how a duplicate silently
    #: skipped the labelling.
    source_ids: list[int] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "created": self.created,
            "updated": self.updated,
            "exact_duplicates": self.exact_duplicates,
            "possible_duplicates": self.possible_duplicates,
            "rejected": self.rejected,
            "flagged": self.flagged[:50],
        }


def _authors_json(authors: list[str]) -> str:
    return "; ".join(authors or [])


def find_existing_source(session: Session, project_id: int, record: NormalizedRecord):
    key = record.key
    source = session.scalar(
        select(models.ResearchSource).where(
            models.ResearchSource.project_id == project_id,
            models.ResearchSource.dedupe_key == key,
        )
    )
    if source:
        return source, "exact"
    doi = normalise_doi(record.doi)
    if doi and is_valid_doi(doi):
        source = session.scalar(
            select(models.ResearchSource).where(
                models.ResearchSource.project_id == project_id,
                models.ResearchSource.doi == doi,
            )
        )
        if source:
            return source, "doi"
    return None, ""


def find_similar_sources(session: Session, project_id: int, record: NormalizedRecord,
                        exclude_id: int | None = None, threshold: float = FUZZY_TITLE_THRESHOLD,
                        ) -> list[tuple[models.ResearchSource, float]]:
    """Near-matching titles already in the library, for human review."""
    needle = normalise_title(record.title)
    if len(needle) < 12:
        return []
    stmt = select(models.ResearchSource).where(
        models.ResearchSource.project_id == project_id,
        models.ResearchSource.kind == record.kind,
    )
    if exclude_id:
        stmt = stmt.where(models.ResearchSource.id != exclude_id)
    out: list[tuple[models.ResearchSource, float]] = []
    for other in session.scalars(stmt.limit(4000)):
        score = title_similarity(record.title, other.title)
        if score >= threshold:
            same_year = (record.year is None or other.year is None or record.year == other.year)
            if same_year or containment(record.title, other.title) >= 0.95:
                out.append((other, round(score, 3)))
    out.sort(key=lambda x: -x[1])
    return out[:5]


def upsert_record(session: Session, project_id: int, record: NormalizedRecord,
                  search_log_id: int | None = None,
                  result: IngestResult | None = None) -> tuple[models.ResearchSource, str]:
    """Persist one provider record. Returns (source, outcome)."""
    res = result or IngestResult()
    if not record.title or len(record.title.strip()) < 3:
        res.rejected += 1
        return None, "rejected"  # type: ignore[return-value]

    source, match_kind = find_existing_source(session, project_id, record)
    if source is not None:
        changed = _enrich(session, source, record)
        _merge_ids(session, source, record)
        source.raw_metadata = {**(source.raw_metadata or {}), record.provider: _raw(record)}
        if search_log_id and not source.search_query_id:
            source.search_query_id = search_log_id
        source.last_accessed_at = utc_now()
        res.updated += 1 if changed else 0
        res.exact_duplicates += 1
        res.keys.append(source.dedupe_key)
        res.source_ids.append(source.id)
        if record.kind == SourceKind.SCHOLARLY_PUBLICATION:
            _ensure_paper(session, source)
        session.flush()
        return source, "duplicate"

    key = record.key
    similar = find_similar_sources(session, project_id, record)
    code = next_code(session, models.ResearchSource, project_id, "source")
    source = models.ResearchSource(
        project_id=project_id,
        code=code,
        dedupe_key=key,
        kind=record.kind,
        source_type=record.source_type,
        provider=record.provider,
        provider_record_id=str(record.provider_record_id or "")[:190],
        title=record.title.strip(),
        normalised_title=normalise_title(record.title)[:500],
        authors=record.authors or [],
        author_key=author_key(record.authors)[:250],
        year=record.year,
        venue=(record.venue or "")[:500],
        venue_type=record.venue_type or "",
        doi=normalise_doi(record.doi)[:250],
        url=record.url or "",
        landing_url=record.landing_url or record.url or "",
        fulltext_url=record.fulltext_url or "",
        abstract=record.abstract or "",
        language=record.language or "en",
        jurisdiction=record.jurisdiction or "",
        access=record.access,
        peer_reviewed=record.peer_reviewed,
        peer_review_basis=record.peer_review_basis or "",
        verification_status=VerificationStatus.NOT_VERIFIED,
        citation_count=record.citation_count,
        relevance_score=0.0,
        search_query_id=search_log_id,
        retrieved_at=utc_now(),
        raw_metadata={record.provider: _raw(record)},
        notes="",
        is_sample_data=bool(record.raw.get("is_sample_data")),
    )
    session.add(source)
    session.flush()

    if record.kind == SourceKind.SCHOLARLY_PUBLICATION:
        _ensure_paper(session, source)

    res.created += 1
    res.keys.append(key)
    res.source_ids.append(source.id)
    for other, score in similar:
        res.possible_duplicates += 1
        res.flagged.append({
            "new_code": source.code, "new_title": source.title[:160],
            "existing_code": other.code, "existing_title": other.title[:160],
            "similarity": score, "provider": record.provider,
        })
        source.notes = (source.notes + f" possible duplicate of {other.code} (similarity {score})").strip()

    _merge_ids(session, source, record)
    if source.doi and not is_valid_doi(source.doi):
        source.notes = (source.notes + " DOI failed structural validation and was dropped").strip()
        source.doi = ""
    session.flush()
    return source, "created"


def _raw(record: NormalizedRecord) -> dict:
    raw = dict(record.raw or {})
    raw["_external_ids"] = record.external_ids
    raw["_query_code"] = record.query_code
    raw["_query_label"] = record.query_label
    return {k: v for k, v in raw.items() if _jsonable(v)}


def _jsonable(value) -> bool:
    try:
        json.dumps(value, default=str)
        return True
    except (TypeError, ValueError):
        return False


def _merge_ids(session: Session, source: models.ResearchSource, record: NormalizedRecord) -> None:
    paper = source.paper if source.paper is not None else _paper_for(session, source)
    if paper is None or record.kind != SourceKind.SCHOLARLY_PUBLICATION:
        return
    mapping = {
        "openalex": "openalex_id", "crossref": "crossref_id",
        "sem_scholar": "sem_scholar_id", "semantic_scholar": "sem_scholar_id",
        "doaj": "doaj_article_id", "arxiv": "arxiv_id", "ssrn": "ssrn_id",
        "pubmed": "pubmed_id", "isbn": "isbn",
    }
    for ext_key, column in mapping.items():
        value = (record.external_ids or {}).get(ext_key)
        if value and not getattr(paper, column):
            setattr(paper, column, str(value)[:96])
    for column, value in (
        ("volume", record.volume), ("issue", record.issue), ("publisher", record.publisher),
        ("document_type", record.document_type),
    ):
        if value and not getattr(paper, column):
            setattr(paper, column, str(value)[:256])
    if record.pages:
        parts = [p.strip() for p in str(record.pages).split("-")]
        if parts and parts[0] and not paper.first_page:
            paper.first_page = parts[0][:16]
        if len(parts) > 1 and parts[1] and not paper.last_page:
            paper.last_page = parts[1][:16]


def _paper_for(session: Session, source: models.ResearchSource):
    return session.scalar(
        select(models.AcademicPaper).where(models.AcademicPaper.source_id == source.id)
    )


def _ensure_paper(session: Session, source: models.ResearchSource) -> models.AcademicPaper:
    """Academic paper row alongside the source row; created on first scholarly ingest."""
    paper = _paper_for(session, source)
    if paper is not None:
        return paper
    paper = models.AcademicPaper(source_id=source.id, project_id=source.project_id)
    session.add(paper)
    session.flush()
    return paper


def _int(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _enrich(session: Session, source: models.ResearchSource, record: NormalizedRecord) -> bool:
    """Fill gaps only. An existing non-empty field is never overwritten by a provider."""
    changed = False
    incoming = {
        "abstract": record.abstract, "fulltext_url": record.fulltext_url,
        "landing_url": record.landing_url or record.url, "url": record.url,
        "venue": record.venue, "year": record.year, "doi": normalise_doi(record.doi),
        "language": record.language, "citation_count": record.citation_count,
    }
    for column, value in incoming.items():
        if value in (None, "", 0):
            continue
        current = getattr(source, column)
        if current in (None, "", 0) or (column == "citation_count" and not current):
            setattr(source, column, value)
            changed = True
    if record.fulltext_url and source.access == RetrievalAccess.METADATA_ONLY:
        source.access = RetrievalAccess.FULL_TEXT_OPEN
        changed = True
    if record.authors and not source.authors:
        source.authors = list(record.authors)
        source.author_key = author_key(record.authors)[:250]
        changed = True
    if record.peer_reviewed is not None and source.peer_reviewed is None:
        source.peer_reviewed = record.peer_reviewed
        source.peer_review_basis = record.peer_review_basis
        changed = True
    paper = _paper_for(session, source)
    if paper is not None and record.referenced_work_count and not paper.referenced_work_count:
        paper.referenced_work_count = record.referenced_work_count
        changed = True
    return changed


def record_search(session: Session, project_id: int, provider: str, request: SearchRequest,
                  response: SearchResponse, *, cost_inr: float = 0.0,
                  new_records: int = 0, duplicates: int = 0) -> models.SearchQueryLog:
    entry = models.SearchQueryLog(
        project_id=project_id,
        query_code=request.code or request.label or f"Q{utc_now().strftime('%H%M%S')}",
        label=request.label or request.query[:200],
        provider=provider,
        database_label=provider,
        query_text=request.query,
        query_strategy=request.filters.sort or "relevance",
        filters=request.filters.describe(),
        searched_at=utc_now(),
        results_returned=response.count,
        results_screened=response.count,
        relevant_count=new_records,
        new_records=new_records,
        duplicate_records=duplicates,
        total_available=response.total_available,
        status=response.status,
        error=response.error[:2000] if response.error else "",
        access_limitations=response.access_limitations[:2000],
        cost_inr=cost_inr,
        cache_hit=response.cache_hit,
        duration_ms=response.duration_ms,
        # LRAI-ENG-006: a search strategy is only reproducible if the recipe that built it is known.
        notes=versions.notes_line({"query_code": request.code or request.label or ""}),
    )
    session.add(entry)
    session.flush()
    return entry


def ingest_response(session: Session, project_id: int, response: SearchResponse,
                    request: SearchRequest | None = None,
                    search_log_id: int | None = None) -> IngestResult:
    result = IngestResult()
    for record in response.records:
        source, outcome = upsert_record(session, project_id, record,
                                        search_log_id=search_log_id, result=result)
        if outcome == "created" and source is not None and source.kind == SourceKind.SCHOLARLY_PUBLICATION:
            paper = _paper_for(session, source)
            if paper:
                result.paper_ids.append(paper.id)
    log.info("ingest %s: +%d new, %d dup, %d flagged", response.provider, result.created,
             result.exact_duplicates, result.possible_duplicates)
    return result


def bulk_from_dicts(session: Session, project_id: int, rows: list[dict], provider: str = "manual",
                    kind: SourceKind = SourceKind.SCHOLARLY_PUBLICATION) -> IngestResult:
    """Import researcher-supplied metadata (CSV/JSON/RIS already parsed to dicts)."""
    result = IngestResult()
    for row in rows:
        record = NormalizedRecord(
            provider=provider,
            provider_record_id=str(row.get("provider_record_id") or row.get("id") or ""),
            title=str(row.get("title") or ""),
            kind=SourceKind.coerce(row.get("kind"), kind) or kind,
            source_type=SourceType.coerce(row.get("source_type"), SourceType.ACADEMIC_ARTICLE)
            or SourceType.ACADEMIC_ARTICLE,
            authors=list(row.get("authors") or []),
            year=normalise_year(row.get("year")),
            venue=str(row.get("venue") or row.get("journal") or ""),
            doi=str(row.get("doi") or ""),
            url=str(row.get("url") or ""),
            landing_url=str(row.get("landing_url") or ""),
            fulltext_url=str(row.get("fulltext_url") or ""),
            abstract=str(row.get("abstract") or ""),
            jurisdiction=str(row.get("jurisdiction") or ""),
            language=str(row.get("language") or "en"),
            published_on=str(row.get("published_on") or row.get("date") or ""),
            publisher=str(row.get("publisher") or ""),
            document_type=str(row.get("document_type") or ""),
            subject_area=str(row.get("subject_area") or row.get("subject") or ""),
            access=RetrievalAccess.coerce(row.get("access"), RetrievalAccess.METADATA_ONLY)
            or RetrievalAccess.METADATA_ONLY,
            peer_reviewed=row.get("peer_reviewed") if isinstance(row.get("peer_reviewed"), bool) else None,
            peer_review_basis=str(row.get("peer_review_basis") or ""),
            citation_count=_int(row.get("citation_count")),
            external_ids=dict(row.get("external_ids") or {}),
            raw={"imported": True, "is_sample_data": bool(row.get("is_sample_data"))},
        )
        upsert_record(session, project_id, record, result=result)
    return result


def library_stats(session: Session, project_id: int) -> dict:
    total = session.scalar(
        select(func.count(models.ResearchSource.id)).where(
            models.ResearchSource.project_id == project_id
        )
    ) or 0
    by_kind = dict(
        session.execute(
            select(models.ResearchSource.kind, func.count(models.ResearchSource.id))
            .where(models.ResearchSource.project_id == project_id)
            .group_by(models.ResearchSource.kind)
        ).all()
    )
    verified = session.scalar(
        select(func.count(models.ResearchSource.id)).where(
            models.ResearchSource.project_id == project_id,
            models.ResearchSource.verification_status == VerificationStatus.VERIFIED,
        )
    ) or 0
    fulltext = session.scalar(
        select(func.count(models.ResearchSource.id)).where(
            models.ResearchSource.project_id == project_id,
            models.ResearchSource.full_text_status == "EXTRACTED",
        )
    ) or 0
    screened = session.scalar(
        select(func.count(models.AcademicPaper.id)).where(
            models.AcademicPaper.project_id == project_id,
            models.AcademicPaper.screening_status != "UNSCREENED",
        )
    ) or 0
    papers = session.scalar(
        select(func.count(models.AcademicPaper.id)).where(
            models.AcademicPaper.project_id == project_id
        )
    ) or 0
    return {
        "sources": total,
        "by_kind": {str(k): int(v) for k, v in by_kind.items()},
        "papers": papers,
        "screened": screened,
        "verified_sources": verified,
        "full_text_extracted": fulltext,
        "open_access": session.scalar(
            select(func.count(models.ResearchSource.id)).where(
                models.ResearchSource.project_id == project_id,
                models.ResearchSource.access == RetrievalAccess.FULL_TEXT_OPEN,
            )
        ) or 0,
    }
