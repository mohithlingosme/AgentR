"""Common provider contract: one adapter interface for every discovery source.

Adapters return `NormalizedRecord` values so the ingest layer never learns
provider-specific JSON shapes, and so a new source costs one file to add.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, Iterable

from legalresearch.config import Settings, get_settings
from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import (
    dedupe_key, is_valid_doi, normalise_authors, normalise_doi, normalise_year,
)
from legalresearch.providers.http import HttpGateway


@dataclass
class SearchFilters:
    year_from: int | None = None
    year_to: int | None = None
    doi: str = ""
    title: str = ""
    author: str = ""
    abstract: str = ""
    journal: str = ""
    jurisdiction: str = ""
    subject: str = ""
    open_access_only: bool = False
    peer_reviewed_only: bool = False
    language: str = "en"
    limit: int = 25
    sort: str = "relevance"

    def describe(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", False)}


@dataclass
class SearchRequest:
    query: str
    label: str = ""
    code: str = ""
    filters: SearchFilters = field(default_factory=SearchFilters)

    @property
    def phrases(self) -> list[str]:
        """Exact-phrase clauses quoted in the query string."""
        import re

        return re.findall(r'"([^"]+)"', self.query or "")

    @property
    def terms(self) -> list[str]:
        import re

        return [t for t in re.split(r'\s+(?:AND|OR|NOT)\s+|\s+', self.query or "") if t]


@dataclass
class NormalizedRecord:
    provider: str
    provider_record_id: str
    title: str
    kind: SourceKind = SourceKind.SCHOLARLY_PUBLICATION
    source_type: SourceType = SourceType.ACADEMIC_ARTICLE
    authors: list[str] = field(default_factory=list)
    year: int | None = None
    published_on: str = ""
    venue: str = ""
    venue_type: str = ""
    doi: str = ""
    url: str = ""
    landing_url: str = ""
    fulltext_url: str = ""
    abstract: str = ""
    language: str = "en"
    jurisdiction: str = ""
    citation_count: int | None = None
    referenced_work_count: int | None = None
    is_open_access: bool | None = None
    access: RetrievalAccess = RetrievalAccess.METADATA_ONLY
    peer_reviewed: bool | None = None
    peer_review_basis: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    publisher: str = ""
    document_type: str = ""
    subject_area: str = ""
    external_ids: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)
    cost_class: CostClass = CostClass.FREE
    query_code: str = ""
    query_label: str = ""

    @property
    def key(self) -> str:
        return dedupe_key(
            doi=self.doi, title=self.title,
            arxiv_id=self.external_ids.get("arxiv"), isbn=self.external_ids.get("isbn"),
            url=self.landing_url or self.url,
        )

    def as_dict(self) -> dict:
        data = self.__dict__.copy()
        data["kind"] = self.kind.value
        data["source_type"] = self.source_type.value
        data["access"] = self.access.value
        data["cost_class"] = self.cost_class.value
        data["dedupe_key"] = self.key
        return data


@dataclass
class SearchResponse:
    provider: str
    query_text: str
    records: list[NormalizedRecord] = field(default_factory=list)
    total_available: int | None = None
    status: str = "OK"
    error: str = ""
    duration_ms: int = 0
    cache_hit: bool = False
    access_limitations: str = ""

    @property
    def count(self) -> int:
        return len(self.records)


class ProviderAdapter(abc.ABC):
    """A discovery source. Nothing here may issue a billable call unprompted."""

    id: str = "base"
    label: str = "Base"
    cost_class: CostClass = CostClass.FREE
    homepage: str = ""
    capabilities: set[str] = {"keyword_search"}
    docs_url: str = ""
    terms_url: str = ""
    requires_key: bool = False
    default_enabled: bool = True

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()

    # ------------------------------------------------------------- capability

    def is_enabled(self) -> bool:
        flag = getattr(self.settings, f"enable_{self.id}", None)
        enabled = self.default_enabled if flag is None else bool(flag)
        if self.requires_key and not self._key():
            return False
        return enabled and not self.settings.offline_mode

    def _key(self) -> str:
        return getattr(self.settings, f"{self.id}_api_key", "") or getattr(
            self.settings, f"{self.id.replace('-', '_')}_api_key", ""
        ) or ""

    def availability_note(self) -> str:
        if not self.is_enabled():
            if self.requires_key and not self._key():
                return "disabled: no API key configured (a free key is optional)"
            return "disabled by configuration"
        if self.cost_class in (CostClass.PAID, CostClass.OPTIONAL_PAID):
            return "paid-capable: blocked until the operator approves spend"
        return "available"

    def supports(self, capability: str) -> bool:
        return capability in self.capabilities

    # ---------------------------------------------------------------- search

    @abc.abstractmethod
    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        ...

    def by_doi(self, http: HttpGateway, doi: str) -> NormalizedRecord | None:
        if not self.supports("doi_lookup"):
            return None
        doi = normalise_doi(doi)
        if not doi:
            return None
        response = self.search(http, SearchRequest(
            query=doi, filters=SearchFilters(doi=doi, limit=5),
        ))
        http.note_records(len(response.records))
        for rec in response.records:
            if normalise_doi(rec.doi) == doi:
                return rec
        return None

    def by_title(self, http: HttpGateway, title: str, year: int | None = None) -> list[NormalizedRecord]:
        if not self.supports("title_search"):
            return []
        response = self.search(http, SearchRequest(
            query=f'"{title}"', filters=SearchFilters(title=title, year_from=year, year_to=year, limit=10),
        ))
        http.note_records(len(response.records))
        return response.records

    def referenced_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        return []

    def citing_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        return []

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        return []

    # ----------------------------------------------------------------- utils

    def make_record(self, **kw) -> NormalizedRecord:
        kw.setdefault("provider", self.id)
        kw.setdefault("cost_class", self.cost_class)
        kw["doi"] = normalise_doi(kw.get("doi"))
        kw["title"] = (kw.get("title") or "").strip()
        if "authors" in kw:
            kw["authors"] = normalise_authors(kw.get("authors"))
        if "year" in kw:
            kw["year"] = normalise_year(kw.get("year"))
        if kw.get("doi") and not is_valid_doi(kw["doi"]):
            kw["external_ids"] = {**kw.get("external_ids", {}), "invalid_doi": kw["doi"]}
            kw["doi"] = ""
        return NormalizedRecord(**kw)

    def records(self, items: Iterable[Any], mapper) -> list[NormalizedRecord]:
        out: list[NormalizedRecord] = []
        for item in items or []:
            try:
                rec = mapper(item)
            except Exception:  # a malformed upstream record must not sink the search
                continue
            if rec and rec.title:
                rec.title = rec.title.strip()
                out.append(rec)
        return out

    def status(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "enabled": self.is_enabled(),
            "cost_class": self.cost_class.value,
            "capabilities": sorted(self.capabilities),
            "requires_key": self.requires_key,
            "key_configured": bool(self._key()),
            "note": self.availability_note(),
            "homepage": self.homepage,
            "docs_url": self.docs_url,
            "terms_url": self.terms_url,
        }


def merge_records(records: Iterable[NormalizedRecord]) -> list[NormalizedRecord]:
    """Collapse duplicates across providers, keeping the richest record."""
    best: dict[str, NormalizedRecord] = {}
    for rec in records:
        key = rec.key
        existing = best.get(key)
        if existing is None:
            best[key] = rec
            continue
        score = lambda r: (  # noqa: E731
            bool(r.doi), bool(r.abstract), bool(r.fulltext_url), r.citation_count or 0
        )
        if score(rec) > score(existing):
            merged = rec
            merged.external_ids = {**existing.external_ids, **rec.external_ids}
            merged.raw = {**existing.raw, **rec.raw}
            if not merged.authors:
                merged.authors = existing.authors
            if not merged.venue:
                merged.venue = existing.venue
            best[key] = merged
    return list(best.values())
