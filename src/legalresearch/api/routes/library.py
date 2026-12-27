"""The library: sources, papers, screening decisions, discovery, ingest, dedup, network.

Discovery rules encoded here:

* **Free providers only.** ``providers.registry`` refuses to load a chargeable adapter, and
  every search still passes the ``CostController`` precheck, so a paid call cannot happen by
  accident. ``POST /library/search`` also refuses outright in offline mode.
* **Every row states its own truthfulness.** Each source row carries ``verification_status``,
  ``source_url``, ``provider``, ``full_text_status`` and ``is_sample_data``; screening rows keep
  ``analysis_provenance`` so machine-derived judgements stay labelled as machine-derived.
* **A screening decision is an opinion with a reason.** ``INCLUDE``/``EXCLUDE`` records who
  decided and why; ``is_sample_data`` records are never presented as discovered literature.
"""
from __future__ import annotations

import csv as csv_lib
import io
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.config import Settings
from legalresearch.db import models
from legalresearch.domain.enums import RetrievalAccess, SourceKind, SourceType, VerificationStatus
from legalresearch.domain.timeutils import utc_now
from legalresearch.extraction import bibtex as bibtex_extract
from legalresearch.extraction import ris as ris_extract
from legalresearch.graph import citations as citation_graph
from legalresearch.literature import screening
from legalresearch.services import discovery as discovery_service
from legalresearch.services import documents as document_service
from legalresearch.services import ingest as ingest_service
from legalresearch.services import library as library_service
from legalresearch.services import projects as project_service

router = APIRouter(tags=["library"])

SCREEN_DECISIONS = ("INCLUDE", "EXCLUDE", "REVIEW", "DEFER")
SCREEN_BY = ("machine_screening", "human_decision")
#: ``full_text=`` filter vocabulary.
FULL_TEXT_STATES = ("ANY", "EXTRACTED", "AVAILABLE", "NOT_RETRIEVED", "FAILED")
#: Registered providers that are not discovery indexes. Zotero holds what the researcher already
#: saved, so it is imported through its own route and never swept as "literature found".
NON_DISCOVERY_PROVIDERS = ("zotero",)


class SearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1, description="project code or id")
    queries: list[str] = Field(default_factory=list,
                              description="explicit queries; empty = derived from the project")
    providers: list[str] = Field(default_factory=list,
                                description="restrict to these free provider ids")
    limit_per_query: int = Field(default=20, ge=1, le=100)
    year_from: int | None = Field(default=None, ge=1800, le=2200)
    open_access_only: bool = False
    peer_reviewed_only: bool = False
    actor: str = "api-client"


class IngestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1)
    format: str = Field(default="json", description="json | ris | bibtex | csv")
    rows: list[dict[str, Any]] = Field(default_factory=list)
    text: str = Field(default="", description="raw RIS / BibTeX / CSV payload")
    kind: str = Field(default=SourceKind.SCHOLARLY_PUBLICATION.value)
    provider: str = Field(default="manual", max_length=48,
                         description="label for where the metadata came from")
    actor: str = "api-client"


class ScreeningBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(min_length=1, description=" | ".join(SCREEN_DECISIONS))
    reason: str = Field(min_length=3, description="why — stored verbatim with the decision")
    actor: str = Field(min_length=2, description="who decided")
    included_in_review: bool | None = None
    note: str = ""


def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


_CSV_ALIASES = {
    "title": ("title", "name", "article_title"),
    "authors": ("authors", "author", "author_names"),
    "year": ("year", "publication_year", "pub_year"),
    "venue": ("venue", "journal", "container", "book_title", "source"),
    "doi": ("doi",),
    "url": ("url",),
    "landing_url": ("landing_url",),
    "fulltext_url": ("fulltext_url", "pdf_url"),
    "abstract": ("abstract", "summary"),
    "jurisdiction": ("jurisdiction",),
    "language": ("language", "lang"),
    "published_on": ("published_on", "date", "day"),
    "publisher": ("publisher",),
    "subject_area": ("subject_area", "subject", "keywords"),
    "provider_record_id": ("id", "provider_record_id", "record_id"),
    "kind": ("kind", "record_class"),
    "source_type": ("source_type", "type"),
    "document_type": ("document_type",),
    "peer_reviewed": ("peer_reviewed", "peer_review"),
    "access": ("access", "access_status"),
    "citation_count": ("citation_count", "cited_by"),
}


def _rows_from_csv(text: str) -> tuple[list[dict], list[str]]:
    """Tabular researcher metadata → ``bulk_from_dicts`` row shape, with stated coercion.

    There is no CSV parser in :mod:`legalresearch.extraction` (only RIS and BibTeX), so this uses the
    standard library and coerces the two fields the ingest layer types strictly: ``authors`` (a
    list, split on ``;``) and ``peer_reviewed`` (bool or *unknown*, never guessed).
    """
    warnings: list[str] = []
    reader = csv_lib.reader(io.StringIO(text))
    header = next(reader, None)
    if not header:
        return [], ["csv had no header row"]
    columns = [str(h or "").strip().lower() for h in header]
    resolved: dict[str, int] = {}
    for field, names in _CSV_ALIASES.items():
        for name in names:
            if name in columns:
                resolved[field] = columns.index(name)
                break
    if "title" not in resolved:
        return [], [f"csv has no title column; found {columns}"]
    used = {columns[i] for i in resolved.values() if i < len(columns)}
    unknown = [c for c in columns if c and c not in used]
    if unknown:
        warnings.append(f"columns ignored (no ingest field for them): {unknown[:12]}")

    rows: list[dict] = []
    for number, raw in enumerate(reader, start=2):
        if not any(str(cell or "").strip() for cell in raw):
            continue
        row: dict[str, Any] = {}
        for field, index in resolved.items():
            if index >= len(raw):
                continue
            value = str(raw[index] or "").strip()
            if value:
                row[field] = value
        authors = str(row.get("authors") or "")
        if authors:
            row["authors"] = [a.strip() for a in authors.replace(",", ";").split(";") if a.strip()]
        peer = str(row.get("peer_reviewed") or "").strip().lower() if "peer_reviewed" in row else ""
        if peer:
            row["peer_reviewed"] = peer in ("1", "true", "yes", "y")
        count = str(row.get("citation_count") or "").replace(",", "").strip()
        row["citation_count"] = int(count) if count.isdigit() else None
        row["provider_record_id"] = str(row.get("provider_record_id") or f"csv-row-{number}")
        rows.append(row)
    warnings.append(f"{len(rows)} csv data rows read from {len(columns)} columns")
    return rows, warnings


def source_row(source: models.ResearchSource, *, abstract: bool = False) -> dict:
    """Uniform source projection. ``verification_status`` and ``source_url`` are always present."""
    paper = source.paper
    row = {
        "id": source.id,
        "code": source.code,
        "kind": str(source.kind or ""),
        "source_type": str(source.source_type or ""),
        "provider": source.provider,
        "provider_record_id": source.provider_record_id,
        "title": source.title,
        "authors": list(source.authors or []),
        "year": source.year,
        "published_on": _iso(source.published_on),
        "venue": source.venue,
        "doi": source.doi,
        "source_url": source.landing_url or source.url or "",
        "url": source.url,
        "landing_url": source.landing_url,
        "fulltext_url": source.fulltext_url,
        "full_text_status": source.full_text_status,
        "access": str(source.access or ""),
        "language": source.language,
        "jurisdiction": source.jurisdiction,
        "peer_reviewed": source.peer_reviewed,
        "peer_review_basis": source.peer_review_basis,
        "paywall_note": source.paywall_note,
        "citation_count": source.citation_count,
        "relevance_score": float(source.relevance_score or 0),
        "verification_status": str(source.verification_status or ""),
        "reviewer_status": str(source.reviewer_status or ""),
        "verified_by": source.verified_by,
        "verified_at": _iso(source.verified_at),
        "verification_note": source.verification_note,
        "is_sample_data": bool(source.is_sample_data),
        "document_ids": [d.id for d in (source.documents or [])],
        "evidence_count": len(source.evidences or []),
        "updated_at": _iso(source.updated_at),
    }
    if abstract:
        row["abstract"] = source.abstract
    if paper is not None:
        row["paper"] = paper_row(paper, source)
    return row


def paper_row(paper: models.AcademicPaper, source: models.ResearchSource | None = None) -> dict:
    provenance = dict(paper.analysis_provenance or {})
    return {
        "id": paper.id,
        "source_id": paper.source_id,
        "screening_status": str(paper.screening_status or ""),
        "screening_decision": str(paper.screening_decision or ""),
        "screening_reason": paper.screening_reason,
        "relevance_score": float(source.relevance_score or 0) if source else 0.0,
        "relevance_rationale": paper.relevance_rationale,
        "included_in_review": bool(paper.included_in_review),
        "research_question": paper.research_question,
        "methodology": str(paper.methodology or ""),
        "methodology_note": paper.methodology_note,
        "main_arguments": deps.redact(list(paper.main_arguments or [])),
        "findings": paper.findings,
        "limitations": paper.limitations,
        "research_gap_stated": paper.research_gap_stated,
        "legal_authorities_cited": deps.redact(list(paper.legal_authorities_cited or [])),
        "subject_area": paper.subject_area,
        "contribution_summary": paper.contribution_summary,
        "overlap_notes": paper.overlap_notes,
        "originality_status": str(paper.originality_status or ""),
        "overlap_score": float(paper.overlap_score or 0),
        "extraction_status": str(paper.extraction_status or ""),
        "extracted_by": paper.extracted_by,
        "is_sample_data": bool(paper.is_sample_data),
        "volume": paper.volume, "issue": paper.issue,
        "first_page": paper.first_page, "last_page": paper.last_page,
        "publisher": paper.publisher,
        "analysis_provenance": deps.redact(provenance),
        "machine_derived": bool(str(paper.extracted_by or "").endswith("_agent")) or bool(provenance),
    }


def _source_or_404(session: Session, source_id: int) -> models.ResearchSource:
    row = session.get(models.ResearchSource, source_id)
    return deps.row_or_404(row, "library source", source_id)


# ------------------------------------------------------------------ listing


@router.get("/projects/{ident}/sources", summary="Library records with honest filters")
def list_sources(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    kind: str | None = Query(default=None, description="SourceKind"),
    source_type: str | None = Query(default=None, description="SourceType"),
    verification_status: str | None = Query(default=None, description="VerificationStatus"),
    screening_decision: str | None = Query(default=None, description=" | ".join(SCREEN_DECISIONS)),
    full_text: str | None = Query(default=None, description=" | ".join(FULL_TEXT_STATES)),
    access: str | None = Query(default=None, description="RetrievalAccess"),
    provider: str | None = Query(default=None, max_length=48),
    q: str | None = Query(default=None, max_length=200, description="title/venue substring"),
    include_sample: bool = Query(default=True),
    abstract: bool = Query(default=False, description="include the stored abstract text"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    stmt = (select(models.ResearchSource)
            .where(models.ResearchSource.project_id == project.id))
    if kind:
        stmt = stmt.where(models.ResearchSource.kind == deps.coerce_or_400(kind, SourceKind, "kind"))
    if source_type:
        stmt = stmt.where(models.ResearchSource.source_type ==
                          deps.coerce_or_400(source_type, SourceType, "source_type"))
    if verification_status:
        stmt = stmt.where(models.ResearchSource.verification_status ==
                          deps.coerce_or_400(verification_status, VerificationStatus,
                                             "verification_status"))
    if access:
        stmt = stmt.where(models.ResearchSource.access == deps.coerce_or_400(access, RetrievalAccess,
                                                                            "access"))
    if provider:
        stmt = stmt.where(models.ResearchSource.provider == provider)
    if not include_sample:
        stmt = stmt.where(models.ResearchSource.is_sample_data.is_(False))
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(models.ResearchSource.title.ilike(like),
                              models.ResearchSource.venue.ilike(like)))
    if screening_decision:
        decision = screening_decision.strip().upper()
        if decision not in SCREEN_DECISIONS:
            return deps.refuse(400, "unknown_screening_decision",
                               f"screening_decision must be one of {SCREEN_DECISIONS}")
        stmt = stmt.where(models.ResearchSource.id.in_(
            select(models.AcademicPaper.source_id)
            .where(models.AcademicPaper.screening_decision == decision)))
    if full_text and full_text.upper() != "ANY":
        wanted = full_text.strip().upper()
        if wanted not in FULL_TEXT_STATES:
            return deps.refuse(400, "unknown_full_text_state",
                               f"full_text must be one of {FULL_TEXT_STATES}")
        if wanted == "EXTRACTED":
            stmt = stmt.where(models.ResearchSource.full_text_status.in_(
                ["EXTRACTED", "EXTRACTED_PARTIAL"]))
        elif wanted == "AVAILABLE":
            stmt = stmt.where(models.ResearchSource.full_text_status != "NOT_RETRIEVED")
        else:
            stmt = stmt.where(models.ResearchSource.full_text_status == wanted)

    rows = list(session.scalars(
        stmt.order_by(models.ResearchSource.code).offset(offset).limit(limit)
    ).unique().all())
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "filters": {"kind": kind, "source_type": source_type,
                    "verification_status": verification_status,
                    "screening_decision": screening_decision, "full_text": full_text,
                    "access": access, "provider": provider, "q": q},
        "vocabularies": {"kind": SourceKind.values(), "verification_status": VerificationStatus.values(),
                        "screening_decision": list(SCREEN_DECISIONS),
                        "access": RetrievalAccess.values(), "full_text": list(FULL_TEXT_STATES)},
        "sources": [source_row(s, abstract=abstract) for s in rows],
    }


@router.get("/projects/{ident}/papers", summary="Scholarly records with their screening state")
def list_papers(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    screening_decision: str | None = Query(default=None),
    included_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    stmt = (select(models.AcademicPaper, models.ResearchSource)
            .join(models.ResearchSource, models.ResearchSource.id == models.AcademicPaper.source_id)
            .where(models.ResearchSource.project_id == project.id)
            .order_by(models.ResearchSource.code))
    if screening_decision:
        wanted = screening_decision.strip().upper()
        if wanted not in SCREEN_DECISIONS:
            return deps.refuse(400, "unknown_screening_decision",
                               f"screening_decision must be one of {SCREEN_DECISIONS}")
        stmt = stmt.where(models.AcademicPaper.screening_decision == wanted)
    if included_only:
        stmt = stmt.where(models.AcademicPaper.included_in_review.is_(True))
    pairs = list(session.execute(stmt.limit(limit)).all())
    return {
        "status": "ok", "project": project.code, "count": len(pairs),
        "note": "analysis_provenance says which fields a model filled and which the author stated",
        "papers": [{"source": source_row(s), "paper": paper_row(p, s)} for p, s in pairs],
    }


@router.get("/library/{source_id}", summary="One library record")
def get_library_item(
    source_id: int,
    session: Session = Depends(deps.db_session),
    full_text_preview: int = Query(default=0, ge=0, le=8000),
) -> dict:
    source = _source_or_404(session, source_id)
    row = source_row(source, abstract=True)
    evidences = list(session.scalars(
        select(models.ClaimEvidence).where(models.ClaimEvidence.source_id == source.id)
        .order_by(models.ClaimEvidence.id)
    ).all())
    row["evidences"] = [{
        "id": ev.id, "claim_id": ev.claim_id, "relation": ev.relation,
        "pinpoint": ev.pinpoint, "locator": ev.locator,
        "quote_provenance": str(ev.quote_provenance or ""),
        "verification_status": str(ev.verification_status or ""),
        "url": ev.url, "added_by": ev.added_by,
    } for ev in evidences]
    row["authority"] = None
    if source.legal_authority is not None:
        auth = source.legal_authority
        row["authority"] = {
            "id": auth.id, "code": auth.code,
            "citation": auth.short_citation or auth.full_citation,
            "full_citation": auth.full_citation,
            "issuer": auth.issuer, "jurisdiction": auth.jurisdiction,
            "legal_status": str(auth.legal_status or ""),
            "binding_weight": str(auth.binding_weight or ""),
            "official_url": auth.official_url,
            "gazette_ref": auth.gazette_ref,
            "verification_status": str(auth.verification_status or ""),
            "verified_by": auth.verified_by,
            "is_voluntary_guidance": bool(auth.is_voluntary_guidance),
            "is_sample_data": bool(auth.is_sample_data),
        }
    documents = list(source.documents or [])
    row["document_ids"] = [d.id for d in documents]
    if full_text_preview and documents:
        document_id = documents[0].id
        chunks = document_service.get_chunks(session, document_id)
        text = document_service.get_text(session, document_id, max_chars=full_text_preview)
        row["full_text_preview"] = text[:full_text_preview]
        row["full_text_preview_locators"] = [c.locator for c in chunks[:40]]
    return {"status": "ok", "source": row}


# ---------------------------------------------------------------- screening


@router.post("/projects/{ident}/screening/run", summary="Apply stated criteria to the library")
def run_screening(
    ident: str,
    body: dict,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    """Deterministic screening against explicit criteria. Results are machine proposals."""
    only_unscreened = bool(body.get("only_unscreened", True))
    limit = int(body.get("limit", 5000) or 5000)
    focus_terms = [str(t) for t in (body.get("focus_terms") or [])] or None
    criteria_kwargs: dict[str, Any] = {}
    for key in ("year_from", "year_to", "min_score", "require_abstract", "exclude_non_english"):
        if key in body and body[key] is not None:
            criteria_kwargs[key] = body[key]
    for key in ("include_terms", "exclude_terms", "jurisdictions_of_interest"):
        if isinstance(body.get(key), list):
            criteria_kwargs[key] = [str(v) for v in body[key]]
    criteria = screening.ScreeningCriteria(**criteria_kwargs)
    report = screening.run_screening(session, project.id, criteria,
                                    focus_terms=focus_terms, only_unscreened=only_unscreened,
                                    limit=min(limit, 20000))
    project_service.audit(session, project.id, "api.screening_run", "research_source", project.id,
                          after=report, actor=str(body.get("actor") or "screening_agent"))
    return {"status": "ok", "project": project.code, "result": report,
            "criteria": {k: v for k, v in criteria_kwargs.items()},
            "note": "a screening decision here is a machine proposal recorded on the paper row; "
                    "a human override goes through POST /library/{source_id}/screening"}


@router.post("/library/{source_id}/screening", summary="Record a screening decision for one record")
def set_screening_decision(
    source_id: int,
    body: ScreeningBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """The human counter-signature on an abstract-screening call."""
    source = _source_or_404(session, source_id)
    decision = body.decision.strip().upper()
    if decision not in SCREEN_DECISIONS:
        return deps.refuse(400, "unknown_screening_decision",
                           f"decision must be one of {SCREEN_DECISIONS}")
    actor, actor_kind = deps.actor_identity(body.actor, request)
    paper = source.paper
    if paper is None:
        return deps.refuse(
            409, "not_a_screenable_record",
            f"{source.code} is a {source.kind} row with no scholarly paper record, so there is "
            f"no screening state to set; abstract screening applies to ingested publications")
    before = {"screening_decision": str(paper.screening_decision or ""),
              "screening_reason": paper.screening_reason,
              "included_in_review": bool(paper.included_in_review)}
    paper.screening_decision = decision
    paper.screening_status = decision
    paper.screening_reason = body.reason.strip()[:2000]
    paper.included_in_review = (bool(body.included_in_review) if body.included_in_review is not None
                                else decision == "INCLUDE")
    # Provenance stays visible on the row: whoever/whatever decided, and when.
    paper.analysis_provenance = {
        **(paper.analysis_provenance or {}),
        "screening": {"by": actor, "actor_kind": actor_kind, "decision": decision,
                      "reason": body.reason.strip()[:500], "at": utc_now().isoformat()},
    }
    source.notes = (str(source.notes or "") + ("\n" if source.notes else "")
                    + f"[screening:{decision} by {actor}] {body.note.strip()}")[:4000]
    session.flush()
    project_service.audit(session, source.project_id, "api.screening_decision", "research_source",
                          source.id, before=before,
                          after={"screening_decision": decision, "by": actor,
                                 "actor_kind": actor_kind, "reason": paper.screening_reason},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "recorded", "decision": decision, "decided_by": actor,
            "actor_kind": actor_kind,
            "source": source_row(source),
            "note": "the reason is stored verbatim so the review can justify its sample; "
                    "an override by a person is marked USER in analysis_provenance"}


# ---------------------------------------------------------------- discovery / ingest


@router.post("/library/search", summary="Discovery through the enabled free providers only")
def library_search(
    body: SearchBody,
    request: Request,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """Runs ``services.discovery.run_discovery`` for the caller's (or derived) queries.

    Offline mode short-circuits *before* any adapter is touched: the response says so and
    reports the stored library instead. No provider here is chargeable — the registry refuses
    to import a paid adapter and the HTTP gateway re-checks the budget per call.
    """
    project = deps.project_by_ident(session, body.project)
    deps.stamp_project(request, project.id)
    allowed, reason = deps.network_state(settings, project)
    enabled = [a.id for a in _safe_adapters(settings)]
    if not allowed:
        return {"status": "OFFLINE", "project": project.code, "searched": False,
                "reason": reason,
                "providers_enabled": enabled,
                "library": ingest_service.library_stats(session, project.id),
                "note": "no outbound request was attempted"}
    if not enabled:
        return {"status": "NO_PROVIDERS", "project": project.code, "searched": False,
                "note": "every free provider is disabled (LRP_ENABLE_*) — nothing to search"}

    chosen = [str(p) for p in body.providers if str(p).strip()]
    unknown = [p for p in chosen if p not in enabled]
    if unknown:
        return deps.refuse(400, "provider_not_available",
                           f"these providers are not enabled free sources: {unknown}",
                           enabled=enabled)

    specs: list[discovery_service.QuerySpec] = []
    for idx, raw in enumerate(body.queries, start=1):
        text = str(raw or "").strip()
        if not text:
            continue
        specs.append(discovery_service.QuerySpec(
            label=f"API-Q{idx}", query=text[:400], year_from=body.year_from,
            open_access_only=body.open_access_only, peer_reviewed_only=body.peer_reviewed_only,
            jurisdiction=project.jurisdiction or "", providers=tuple(chosen),
            limit=body.limit_per_query))
    if not specs:
        specs = discovery_service.build_queries(session, project.id, limit=body.limit_per_query)
        if chosen:
            specs = [discovery_service.QuerySpec(
                label=s.label, query=s.query, year_from=body.year_from or s.year_from,
                open_access_only=body.open_access_only or s.open_access_only,
                peer_reviewed_only=body.peer_reviewed_only or s.peer_reviewed_only,
                jurisdiction=s.jurisdiction, providers=tuple(chosen), limit=s.limit) for s in specs]

    actor, actor_kind = deps.actor_identity(body.actor, request)
    report = discovery_service.run_discovery(session, project.id, specs=specs,
                                            provider_ids=chosen or None)
    project_service.audit(session, project.id, "api.library_search", "research_source", project.id,
                          after={"new": report.get("new"), "status": report.get("status"),
                                 "attempted": report.get("attempted_this_call"),
                                 "actor_kind": actor_kind},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "ok", "project": project.code, "free_providers_only": True,
            "providers_used": chosen or enabled, "report": report}


def _safe_adapters(settings: Settings) -> list[Any]:
    from legalresearch.providers import registry

    try:
        return [a for a in registry.enabled_adapters(settings)
                if a.id not in NON_DISCOVERY_PROVIDERS]
    except Exception:  # pragma: no cover - registry asserts on any paid adapter
        return []


@router.post("/library/ingest", summary="Ingest metadata (JSON rows or RIS/BibTeX/CSV text)")
def library_ingest(
    body: IngestBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """``bulk_from_dicts`` for structured rows; RIS/BibTeX/CSV text is parsed first.

    Ingested rows start as ``NOT_VERIFIED`` with the ``provider`` label the caller declared,
    because an import is a claim about metadata, not a verified record.
    """
    project = deps.project_by_ident(session, body.project)
    deps.stamp_project(request, project.id)
    kind = deps.coerce_or_400(body.kind, SourceKind, "kind") or SourceKind.SCHOLARLY_PUBLICATION
    fmt = (body.format or "json").strip().lower()
    rows = [dict(r) for r in body.rows]
    warnings: list[str] = []

    if body.text.strip():
        if fmt == "ris":
            parsed, warnings = ris_extract.parse_ris(body.text)
            rows += [ris_extract.record_to_source_fields(r) for r in parsed]
        elif fmt in ("bibtex", "bib"):
            parsed, warnings = bibtex_extract.parse_bibtex(body.text)
            rows += [bibtex_extract.entry_to_source_fields(e) for e in parsed]
        elif fmt == "csv":
            parsed, warnings = _rows_from_csv(body.text)
            rows += parsed
        elif fmt != "json":
            return deps.refuse(400, "unknown_format",
                               f"format must be json | ris | bibtex | csv, got {body.format!r}")

    rows = [r for r in rows if isinstance(r, dict) and str(r.get("title") or "").strip()]
    if not rows:
        return deps.refuse(400, "nothing_to_ingest",
                           "no usable rows: each row needs at least a title",
                           warnings=warnings[:10])

    result = ingest_service.bulk_from_dicts(session, project.id, rows,
                                           provider=body.provider.strip() or "manual", kind=kind)
    payload = result.as_dict()
    actor, _kind = deps.actor_identity(body.actor, request)
    project_service.audit(session, project.id, "api.library_ingest", "research_source", project.id,
                          after={"format": fmt, "row_count": len(rows),
                                 "created": payload.get("created"),
                                 "duplicates": payload.get("exact_duplicates")},
                          actor=actor)
    return {"status": "ok", "project": project.code, "format": fmt, "rows_received": len(rows),
            "parse_warnings": warnings[:10], "result": payload,
            "verification_note": "imported rows are NOT_VERIFIED until a human checks them "
                                 "against the source of record"}


UPLOAD_READ_CHUNK = 1 << 20


async def _read_upload_bounded(file: UploadFile, limit_bytes: int) -> tuple[bytes | None, int]:
    """Read an upload in fixed chunks, stopping one chunk past the size ceiling.

    Returns ``(None, bytes_seen)`` as soon as the payload crosses ``limit_bytes`` so an
    oversized request is never buffered in memory in full.
    """
    chunks: list[bytes] = []
    received = 0
    while True:
        block = await file.read(UPLOAD_READ_CHUNK)
        if not block:
            break
        received += len(block)
        if received > limit_bytes:
            return None, received
        chunks.append(block)
    return b"".join(chunks), received


@router.post("/library/uploads", summary="Store + extract an uploaded file (validated, default-confidential)")
async def library_upload(
    request: Request,
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
    project: str = Form(...),
    file: UploadFile = File(...),
    kind: str = Form(""),
    source_id: int | None = Form(None),
    extract: bool = Form(True),
    actor: str = Form("api-client"),
) -> dict:
    """Bytes go through ``extraction.safe_files.validate_upload`` inside ``ingest_file``.

    Rejected files never touch disk and the rejection reason is returned verbatim. Stored
    documents are confidential by default with ``external_upload_allowed=False``.
    """
    resolved = deps.project_by_ident(session, project)
    deps.stamp_project(request, resolved.id)
    limit_bytes = max(1, int(settings.upload_max_mb)) * 1024 * 1024
    data, received = await _read_upload_bounded(file, limit_bytes)
    if data is None:
        return deps.refuse(413, "upload_too_large",
                           f"upload exceeds LRP_UPLOAD_MAX_MB={settings.upload_max_mb} "
                           f"({limit_bytes} bytes) after reading {received} bytes",
                           max_bytes=limit_bytes)
    filename = str(file.filename or "upload.bin")
    source = None
    if source_id:
        source = _source_or_404(session, int(source_id))
        if source.project_id != resolved.id:
            return deps.refuse(409, "source_project_mismatch",
                               f"{source.code} belongs to another project")
    wanted_kind = deps.coerce_or_400(kind, SourceKind, "kind") if kind else None
    from legalresearch.extraction.safe_files import UploadRejected

    who, _kind = deps.actor_identity(actor, request)
    try:
        document = document_service.ingest_file(
            session, resolved.id, filename, data, source=source, kind=wanted_kind,
            origin="UPLOAD", extract=bool(extract))
    except UploadRejected as exc:
        project_service.audit(session, resolved.id, "api.upload_rejected", "document", 0,
                              after={"filename": filename, "reason": exc.message},
                              actor=who)
        validated = getattr(exc, "validated", None)
        return deps.refuse(415, "upload_rejected", exc.message,
                           rejection_code=str(getattr(validated, "code", "") or ""),
                           validated=deps.redact(validated.as_dict() if validated else {}))
    session.flush()
    project_service.audit(session, resolved.id, "api.upload_ingested", "document", document.id,
                          after={"filename": document.original_filename,
                                 "sha256": document.sha256[:16],
                                 "extraction_status": document.extraction_status},
                          actor=who)
    return {
        "status": "ok", "project": resolved.code,
        "document": {
            "id": document.id, "filename": document.original_filename,
            "extension": document.extension, "size_bytes": document.size_bytes,
            "sha256": document.sha256, "extraction_status": document.extraction_status,
            "extraction_error": document.extraction_error, "text_quality": document.text_quality,
            "ocr_recommended": bool(document.ocr_recommended),
            "page_count": document.page_count, "word_count": document.word_count,
            "is_confidential": bool(document.is_confidential),
            "external_upload_allowed": bool(document.external_upload_allowed),
            "provenance": str(document.provenance or ""), "origin": document.origin,
        },
        "note": "is_confidential=True and external_upload_allowed=False are the intake defaults; "
                "clearing them is a separate, audited human act",
    }


@router.get("/projects/{ident}/library/stats", summary="Library composition")
def library_stats(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
) -> dict:
    return {"status": "ok", "project": project.code,
            "library": ingest_service.library_stats(session, project.id),
            "documents": document_service.document_stats(session, project.id),
            "needs_attention": document_service.needs_attention(session, project.id)[:30]}


@router.get("/projects/{ident}/library/duplicates", summary="Dedup candidates for human review")
def dedup_candidates(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    threshold: float = Query(default=0.86, ge=0.5, le=1.0),
) -> dict:
    pairs = screening.possible_duplicates(session, project.id, threshold=threshold)
    flagged: list[dict] = []
    for source in session.scalars(
        select(models.ResearchSource).where(models.ResearchSource.project_id == project.id)
    ).all():
        meta = source.raw_metadata or {}
        if isinstance(meta, dict) and meta.get("possible_duplicate_of"):
            flagged.append({"code": source.code, "title": source.title[:160],
                            "possible_duplicate_of": str(meta["possible_duplicate_of"])})
    return {
        "status": "ok", "project": project.code, "threshold": threshold,
        "candidate_pairs": pairs, "count": len(pairs), "flagged_on_ingest": flagged,
        "note": "candidates only. Nothing was merged: a merge re-points evidence rows and needs "
                "a human decision (POST /library/duplicates/merge)",
    }


class MergeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str = Field(min_length=1, description="project code or id")
    keep_code: str = Field(min_length=1)
    drop_code: str = Field(min_length=1)
    actor: str = Field(min_length=2)
    reason: str = Field(default="", min_length=5,
                       description="why these are the same work — recorded in the audit trail")


@router.post("/library/duplicates/merge", summary="Merge two records into one, by hand")
def merge_duplicates(
    body: MergeBody,
    request: Request,
    session: Session = Depends(deps.db_session),
) -> dict:
    """Explicit keep/drop codes plus a human actor: no automatic merging of library rows."""
    project = deps.project_by_ident(session, body.project)
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(403, "human_actor_required",
                           f"merging library records changes the evidence ledger and needs a named "
                           f"human; got {actor!r}")
    if body.keep_code.strip() == body.drop_code.strip():
        return deps.refuse(400, "same_record", "keep_code and drop_code must differ")
    try:
        result = screening.merge_duplicates(session, project.id, body.keep_code.strip(),
                                           body.drop_code.strip(), actor=actor)
    except ValueError as exc:
        return deps.refuse(404, "merge_not_possible", str(exc))
    payload = deps.redact(dict(result or {}))
    project_service.audit(session, project.id, "api.duplicates_merged", "research_source",
                          project.id, after={**payload, "reason": body.reason[:500]},
                          actor=actor, actor_kind="USER")
    return {"status": "merged", "project": project.code, "result": payload,
            "note": "the dropped row's evidence links were re-pointed to the kept row"}


@router.get("/projects/{ident}/library/network", summary="Citation-network snapshot")
def citation_network(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    top_n: int = Query(default=10, ge=1, le=50),
    targets: int = Query(default=20, ge=1, le=100),
) -> dict:
    """``graph.citations.analyse`` — derived from *recorded* citations, never inferred edges."""
    snapshot = citation_graph.analyse(session, project.id, top_n=top_n)
    return {"status": "ok", "project": project.code,
            "note": "edges come from citation rows the platform stored or the researcher added; "
                    "an unlinked record is simply absent, not claimed to be unconnected",
            "network": snapshot.as_dict(),
            "retrieval_targets": citation_graph.suggest_retrieval_targets(session, project.id,
                                                                         limit=targets)}


@router.get("/projects/{ident}/documents", summary="Stored documents")
def list_documents(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    rows = list(session.scalars(
        select(models.Document).where(models.Document.project_id == project.id)
        .order_by(models.Document.id.desc()).limit(limit)
    ).all())
    return {"status": "ok", "project": project.code, "count": len(rows),
            "stats": document_service.document_stats(session, project.id),
            "documents": [{
                "id": d.id, "source_id": d.source_id, "filename": d.original_filename,
                "extension": d.extension, "size_bytes": d.size_bytes, "sha256": d.sha256,
                "extraction_status": d.extraction_status, "extraction_error": d.extraction_error,
                "text_quality": d.text_quality, "ocr_recommended": bool(d.ocr_recommended),
                "page_count": d.page_count, "word_count": d.word_count,
                "origin": d.origin, "provenance": str(d.provenance or ""),
                "is_confidential": bool(d.is_confidential),
                "external_upload_allowed": bool(d.external_upload_allowed),
                "created_at": _iso(d.created_at),
            } for d in rows]}


@router.get("/projects/{ident}/document-search", summary="Full-text search inside captured documents")
def search_documents(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    q: str = Query(min_length=2, max_length=300),
    document_id: int | None = Query(default=None),
    limit: int = Query(default=40, ge=1, le=200),
) -> dict:
    hits = document_service.search_in_documents(session, project.id, q, limit,
                                               document_id=document_id)
    return {"status": "ok", "project": project.code, "query": q, "count": len(hits),
            "note": "each hit carries its own locator, so a quotation can be checked at the page",
            "hits": [h.as_dict() for h in hits]}


@router.post("/projects/{ident}/fulltext", summary="Look for open copies through free providers")
def discover_fulltext(
    ident: str,
    body: dict,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    allowed, reason = deps.network_state(settings, project)
    if not allowed:
        return {"status": "OFFLINE", "project": project.code, "attempted": False,
                "reason": reason}
    limit = int(body.get("limit", 12) or 12)
    result = discovery_service.discover_fulltext(session, project.id, limit=max(1, min(limit, 50)),
                                                fetch=bool(body.get("fetch", True)))
    return {"status": "ok", "project": project.code, "result": result,
            "note": "an official link is not a licence: access level and licence note stay on the row"}


# ---------------------------------------------------------------- Zotero (researcher's own library)


class ZoteroImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(default="", max_length=300,
                       description="title/creator/keyword filter inside the library; empty = recent items")
    limit: int = Field(default=25, ge=1, le=100)
    actor: str = "api-client"


@router.get("/projects/{ident}/library/zotero", summary="How Zotero is configured (makes no request)")
def zotero_status(
    ident: str,
    project: models.ResearchProject = Depends(deps.get_project),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """The adapter's own account of its switches, so an operator can see *why* it is off."""
    state = library_service.zotero_status(settings)
    allowed, reason = deps.network_state(settings, project)
    return {"status": "ok", "project": project.code, "zotero": state,
            "network": {"allowed": allowed, "reason": reason},
            "note": ("reading a library needs the switch, a library ID and (for the Web API) a key; "
                     "this endpoint contacted nothing to answer")}


@router.post("/projects/{ident}/library/zotero/import", summary="Import saved Zotero items as metadata")
def zotero_import(
    body: ZoteroImportBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``services.library.import_zotero`` for this project, with the outcome audited.

    A disabled adapter or a network-switched-off project is a normal answer, not an error: the
    response says what is unset and the database is untouched. Nothing here is written back to
    the researcher's library.
    """
    deps.stamp_project(request, project.id)
    allowed, reason = deps.network_state(settings, project)
    if not allowed:
        # Same keys as a successful call, so a client never has to guess which fields exist.
        return {"status": "OFFLINE", "project": project.code, "imported": False,
                "reason": reason, "result": {"status": "OFFLINE", "items_read": 0, "created": 0,
                                             "updated": 0, "duplicates": 0, "reason": reason},
                "zotero": library_service.zotero_status(settings),
                "note": "no library request was attempted and no library row was written"}
    actor, actor_kind = deps.actor_identity(body.actor, request)
    result = library_service.import_zotero(session, project.id, query=body.query,
                                           limit=body.limit, settings=settings, actor=actor)
    session.flush()
    if result.get("status") != "OK":
        return {"status": result.get("status", "DISABLED"), "project": project.code,
                "imported": False, "result": result,
                "zotero": library_service.zotero_status(settings),
                "note": "no item was fetched and no library row was created or changed"}
    project_service.audit(session, project.id, "api.zotero_import", "research_source", project.id,
                          after={"items_read": result.get("items_read"),
                                 "created": result.get("created"),
                                 "duplicates": result.get("duplicates"),
                                 "actor_kind": actor_kind},
                          actor=actor, actor_kind=actor_kind)
    return {"status": "ok", "project": project.code, "imported": True, "result": result,
            "note": ("metadata only: full text and attachments were not fetched, and an item the "
                     "researcher saved is stored NOT_VERIFIED like any other intake path")}
