"""Semantic Scholar (AI2) Academic Graph adapter.

Endpoints, from the Swagger spec the API publishes at
https://api.semanticscholar.org/graph/v1/swagger.json (rendered at
https://api.semanticscholar.org/api-docs/graph, product docs at
https://www.semanticscholar.org/product/api):

  GET https://api.semanticscholar.org/graph/v1/paper/search
      params: `query` (plain text, no query syntax), `fields`, `limit` (<=100), `offset`
  GET https://api.semanticscholar.org/graph/v1/paper/search/match
      params: `query` (required), `fields`, `limit`, `offset` — best title match
  GET https://api.semanticscholar.org/graph/v1/paper/{paper_id}
      id formats documented in the spec: bare S2 sha, `CorpusId:<n>`, `DOI:<doi>`,
      `ARXIV:<id>` (also PMID/MAG/ACL/URL forms)
  GET https://api.semanticscholar.org/graph/v1/paper/{paper_id}/references
  GET https://api.semanticscholar.org/graph/v1/paper/{paper_id}/citations
      params: `fields` (subfields of `citedPaper` / `citingPaper` are requested the
      same way, e.g. `fields=citedPaper.title`), `limit` (<=1000), `offset`

KEY HANDLING
  `cost_class` is FREE_KEY_REQUIRED because a key exists and raises the ceiling, but
  `requires_key` is False: every route above works keyless at a shared, low rate.
  When a key is configured it is sent in the `x-api-key` header, which the spec states
  is case-sensitive. Keyless traffic hits 429 quickly; the gateway honours Retry-After
  and then raises ProviderUnavailable, and `access_limitations` records the truncation
  whenever the reported total exceeds the page we received.

WHAT IS NOT IMPLEMENTED, AND WHY
  * `POST /graph/v1/paper/batch` — the gateway is GET-only, so batched id lookups are
    skipped rather than reaching for another transport.
  * `GET /graph/v1/paper/search/bulk` — its own per-call limit and filter grammar add
    little for a 25-record discovery run.
  * Full text: S2's `openAccessPdf.url` is recorded as a link only; the
    `/full-document` route is not fetched, so no PDF body is pulled from this provider.
  * `related_papers` is not claimed. The Recommendations API
    (https://api.semanticscholar.org/api-docs/recommendations) exists but is a separate
    service with its own availability terms, so it is out of scope for a free,
    keyless discovery adapter.
"""
from __future__ import annotations

import re

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import (
    clean_ws, is_valid_doi, normalise_doi, truncate,
)
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway, ProviderUnavailable

GRAPH = "https://api.semanticscholar.org/graph/v1"  # Academic Graph API, see module docstring
SEARCH_URL = f"{GRAPH}/paper/search"
MATCH_URL = f"{GRAPH}/paper/search/match"
PAPER_URL = f"{GRAPH}/paper"

MAX_LIMIT = 100          # documented ceiling for /paper/search `limit`
NEIGHBOUR_LIMIT = 100    # per-request page for references/citations (spec allows 1000)
NEIGHBOUR_CEILING = 100  # total records walked
# A 404 (unknown paper) is an ordinary "no result"; 429/5xx must reach the caller.
_NOT_FOUND_RE = re.compile(r"HTTP 40[49]|not found", re.I)

_FIELDS = ",".join([
    "paperId", "title", "abstract", "year", "publicationDate", "venue",
    "publicationVenue", "publicationTypes", "authors", "externalIds", "url",
    "citationCount", "referenceCount", "isOpenAccess", "openAccessPdf",
    "fieldsOfStudy", "s2FieldsOfStudy", "journal", "textAvailability",
])
_NESTED = ",".join(f"{k}.{f}" for k in ("citedPaper", "citingPaper") for f in
                   ("paperId", "title", "abstract", "year", "publicationDate", "venue",
                    "externalIds", "url", "citationCount", "isOpenAccess", "openAccessPdf"))

_TYPE_BY_PUBTYPE = {
    "JournalArticle": SourceType.ACADEMIC_ARTICLE,
    "Review": SourceType.ACADEMIC_ARTICLE,
    "CaseReport": SourceType.ACADEMIC_ARTICLE,
    "ClinicalTrial": SourceType.ACADEMIC_ARTICLE,
    "Conference": SourceType.ACADEMIC_ARTICLE,
    "Book": SourceType.BOOK,
    "BookSection": SourceType.BOOK_CHAPTER,
    "Dataset": SourceType.OTHER,
}


def _text(value: object) -> str:
    if isinstance(value, (list, tuple)):
        return clean_ws(" ".join(clean_ws(str(v)) for v in value if v))
    return clean_ws(str(value or ""))


class SemanticScholarAdapter(ProviderAdapter):
    id = "semantic_scholar"
    label = "Semantic Scholar"
    cost_class = CostClass.FREE_KEY_REQUIRED
    homepage = "https://www.semanticscholar.org/product/api"
    docs_url = "https://api.semanticscholar.org/api-docs/graph"
    requires_key = False     # every route above works keyless, at a low shared rate
    capabilities = {
        "keyword_search", "title_search", "doi_lookup", "citation_discovery",
    }

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        filters = request.filters or SearchFilters()
        title = clean_ws(filters.title)
        doi = normalise_doi(filters.doi)
        limit = max(1, min(int(filters.limit or 25), MAX_LIMIT))
        if doi and is_valid_doi(doi) and not title:
            paper = self._fetch_paper(http, f"DOI:{doi}")     # documented id prefix
            records = self.records([paper], self.to_record) if paper else []
            return SearchResponse(provider=self.id, query_text=request.query, records=records,
                                  total_available=len(records),
                                  status="OK" if records else "EMPTY",
                                  access_limitations=self._limitations())
        if title and not filters.author:
            url, query = MATCH_URL, title
        else:
            url = SEARCH_URL
            query = " ".join(x for x in (clean_ws(filters.author), clean_ws(request.query)) if x)
        if not query:
            return SearchResponse(provider=self.id, query_text=request.query, records=[],
                                  status="EMPTY", access_limitations="Nothing to search for.")
        payload = http.get_json(url, provider=self.id,
                                params={"query": query, "fields": _FIELDS, "limit": limit},
                                headers=self._headers(), cost_class=self.cost_class,
                                purpose="literature search")
        payload = payload if isinstance(payload, dict) else {}
        data = payload.get("data")
        records = self.records(self._in_window(data, filters), self.to_record)
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=records,
            total_available=payload.get("total"),
            status="OK" if isinstance(data, list) else "EMPTY",
            access_limitations=self._truncation(payload, data, records),
        )

    @staticmethod
    def _in_window(data: object, filters: SearchFilters) -> list:
        """S2 has no year filter on /paper/search, so the window is applied locally."""
        rows = [d for d in (data or []) if isinstance(d, dict)]
        if filters.year_from:
            rows = [r for r in rows if (r.get("year") or 9999) >= int(filters.year_from)]
        if filters.year_to:
            rows = [r for r in rows if (r.get("year") or 0) <= int(filters.year_to)]
        return rows

    def _headers(self) -> dict:
        key = clean_ws(getattr(self.settings, "semantic_scholar_api_key", ""))
        return {"x-api-key": key} if key else {}    # spec: header name is case-sensitive

    def _limitations(self) -> str:
        if self._headers():
            return ("Authenticated with a free S2 key; results are still a relevance page, "
                    "not the whole match set.")
        return ("Keyless Semantic Scholar shares a low anonymous rate limit; the gateway "
                "retries 429 with Retry-After and then stops rather than hammering the API. "
                "Abstracts and full text are omitted when the paper is not open access.")

    def _truncation(self, payload: dict, data: object, records: list) -> str:
        note = self._limitations()
        total = payload.get("total")
        if isinstance(total, int) and isinstance(data, list) and total > len(data):
            note += (f" Truncated: the API reports {total} matches and returns at most "
                     f"{MAX_LIMIT} per request, so this is one relevance page.")
        if not records and isinstance(data, list) and data:
            note += " Some results were dropped: no usable title after mapping."
        return note.strip()

    # ------------------------------------------------------------------ mapping

    def _fetch_paper(self, http: HttpGateway, paper_id: str) -> dict | None:
        try:
            payload = http.get_json(f"{PAPER_URL}/{paper_id}", provider=self.id,
                                    params={"fields": _FIELDS}, headers=self._headers(),
                                    cost_class=self.cost_class, purpose="paper lookup")
        except ProviderUnavailable as exc:
            if not _NOT_FOUND_RE.search(exc.detail or ""):
                raise
            return None
        return payload if isinstance(payload, dict) and payload.get("title") else None

    def to_record(self, paper: dict) -> NormalizedRecord | None:
        if not isinstance(paper, dict):
            return None
        # /references and /citations wrap the paper in `citedPaper` / `citingPaper` and keep
        # the citing sentence beside it, so the wrapper is unwrapped before anything is read.
        for key in ("citedPaper", "citingPaper"):
            nested = paper.get(key)
            if isinstance(nested, dict) and nested.get("title"):
                paper = {**nested, "_context": paper.get("contexts") or [],
                         "_influential": bool(paper.get("isInfluential"))}
                break
        title = _text(paper.get("title"))
        if not title:
            return None
        external = paper.get("externalIds") if isinstance(paper.get("externalIds"), dict) else {}
        # The Graph API mixes casings in this object (`DOI`, `CorpusId`, and `arXiv`/`ARXIV`
        # all appear in responses), so ids are matched case-insensitively rather than
        # trusting one spelling.
        ext = {str(k).lower(): v for k, v in external.items() if str(k)}
        doi = normalise_doi(ext.get("doi"))
        venue = paper.get("publicationVenue") if isinstance(paper.get("publicationVenue"), dict) else {}
        oa_pdf = paper.get("openAccessPdf") if isinstance(paper.get("openAccessPdf"), dict) else {}
        pdf_url = clean_ws(oa_pdf.get("url"))
        is_oa = bool(paper.get("isOpenAccess")) and bool(pdf_url)
        pub_types = [_text(t) for t in (paper.get("publicationTypes") or []) if t]
        authors = [_text(a.get("name")) for a in (paper.get("authors") or []) if isinstance(a, dict)]
        journal = paper.get("journal") if isinstance(paper.get("journal"), dict) else {}
        paper_id = clean_ws(paper.get("paperId"))
        source_type = SourceType.PREPRINT if (
            "Preprint" in pub_types or ext.get("arxiv") and not venue
        ) else next(iter((_TYPE_BY_PUBTYPE[t] for t in pub_types if t in _TYPE_BY_PUBTYPE)),
                     SourceType.ACADEMIC_ARTICLE if venue else SourceType.OTHER)
        ids = {"s2": paper_id} if paper_id else {}
        for attr, key in (("doi", "doi"), ("arxiv", "arxiv"), ("pmid", "pubmed"),
                          ("corpusid", "corpusid"), ("mag", "mag"), ("acl", "acl")):
            if ext.get(key):
                ids[attr] = clean_ws(str(ext[key]))
        if paper.get("_influential"):
            ids["influential_in_context"] = True
        subjects = [_text(f.get("name")) for f in (paper.get("s2FieldsOfStudy") or [])
                    if isinstance(f, dict)]

        peer_reviewed, peer_basis = self._peer_review(venue, pub_types, source_type)
        return self.make_record(
            provider_record_id=paper_id or doi or title[:200],
            title=title,
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=source_type,
            document_type=", ".join(pub_types),
            authors=[a for a in authors if a],
            year=paper.get("year"),
            published_on=_text(paper.get("publicationDate")),
            venue=_text(venue.get("name")) or _text(paper.get("venue")) or _text(journal.get("name")),
            venue_type=_text(venue.get("type")).lower(),
            doi=doi,
            url=clean_ws(paper.get("url")) or (f"https://www.semanticscholar.org/paper/{paper_id}"
                                               if paper_id else ""),
            landing_url=clean_ws(paper.get("url")),
            fulltext_url=pdf_url if is_oa else "",
            abstract=truncate(_text(paper.get("abstract")), 3000),
            citation_count=paper.get("citationCount") if isinstance(paper.get("citationCount"), int) else None,
            referenced_work_count=paper.get("referenceCount")
            if isinstance(paper.get("referenceCount"), int) else None,
            is_open_access=bool(paper.get("isOpenAccess")) if "isOpenAccess" in paper else None,
            access=RetrievalAccess.FULL_TEXT_OPEN if is_oa else RetrievalAccess.METADATA_ONLY,
            peer_reviewed=peer_reviewed,
            peer_review_basis=peer_basis,
            volume=_text(journal.get("volume")),
            # The documented journal object is {name, volume, pages}; there is no issue field.
            pages=_text(journal.get("pages")),
            subject_area="; ".join(subjects)[:240],
            external_ids=ids,
            raw=paper,
        )

    @staticmethod
    def _peer_review(venue: dict, pub_types: list, source_type: SourceType) -> tuple[bool | None, str]:
        if source_type is SourceType.PREPRINT or "Preprint" in pub_types:
            return False, ("Semantic Scholar classifies this as a preprint: no peer review is "
                           "claimed for it.")
        if venue.get("type") and "journal" in _text(venue.get("type")).lower():
            return None, ("Semantic Scholar links the paper to a journal but does not state that "
                          "this article was peer reviewed; index presence is not evidence of review.")
        return None, ("Semantic Scholar gives venue and publication-type metadata only; peer-review "
                      "status cannot be inferred from its graph.")

    # --------------------------------------------------------- citation walking

    def referenced_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        return self._neighbours(http, record, "references", "citedPaper")

    def citing_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        return self._neighbours(http, record, "citations", "citingPaper")

    def _neighbours(self, http: HttpGateway, record: NormalizedRecord,
                    route: str, wrap: str) -> list[NormalizedRecord]:
        ident = self._paper_id(record)
        if not ident:
            return []
        fields = ",".join(f for f in _NESTED.split(",") if f.startswith(wrap)) + ",contexts,isInfluential"
        try:
            payload = http.get_json(f"{PAPER_URL}/{ident}/{route}", provider=self.id,
                                    params={"fields": fields, "limit": NEIGHBOUR_LIMIT},
                                    headers=self._headers(), cost_class=self.cost_class,
                                    purpose=f"citation network ({route})")
        except ProviderUnavailable as exc:
            if not _NOT_FOUND_RE.search(exc.detail or ""):
                raise
            return []
        data = payload.get("data") if isinstance(payload, dict) else None
        return self.records(data or [], self.to_record)[:NEIGHBOUR_CEILING]

    def _paper_id(self, record: NormalizedRecord) -> str:
        doi = normalise_doi(record.doi)
        if doi:
            return f"DOI:{doi}"
        paper_id = clean_ws(record.external_ids.get("s2") or record.provider_record_id or "")
        # Only two id shapes are used: a documented `DOI:` prefix, or a bare S2 sha
        # (40 hex chars). Other documented prefixes exist but are not reconstructed
        # from partially-populated records, to avoid guessing an unverified form.
        if len(paper_id) == 40 and all(c in "0123456789abcdef" for c in paper_id.lower()):
            return paper_id
        return ""
