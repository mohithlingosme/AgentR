"""OpenAlex discovery adapter (free; an API key is optional, never required).

Every URL and parameter used here comes from the official documentation and was
checked against the live API before use — nothing is invented.

  GET https://api.openalex.org/works
      Works entity API: https://developers.openalex.org/
      Filter syntax:    https://help.openalex.org/api/filtering
      Search syntax:    https://help.openalex.org/api/searching
  GET https://api.openalex.org/works/{id}
      Same Works entity reference (used by nothing here; id lookups go through
      the `ids.openalex` filter so a batch costs one request instead of N).

Filter keys used are all on the published works filter list (see the filtering
page above): `from_publication_date`, `to_publication_date`, `open_access.is_oa`,
`language`, `doi`, `raw_author_name.search`, `display_name.search`, `cites`,
`related_to`, `ids.openalex`, `primary_location.source.is_in_doaj`,
`primary_location.source.issn`.  `title.search` and `openalex_id` are documented
legacy aliases of `display_name.search` / `ids.openalex`; this module uses the
current names.

DELIBERATELY NOT IMPLEMENTED
  * Change tracking / incremental sync: the four `from_updated_date`-style sync
    filters need a Member+ or Partner plan (the API answers 403 "Plan upgrade
    required"), so they are left out entirely. No paid route is ever taken.
  * There is no OpenAlex recommender service. `related_papers()` uses the
    documented free `related_to:<work id>` filter, which is OpenAlex's own
    similarity ranking over its corpus — it is honest as "works OpenAlex treats as
    related" and is labelled that way in `access_limitations`; it is not a
    third-party recommendation API.
  * Peer review: OpenAlex never asserts that an individual article was reviewed.
    `peer_reviewed=True` is set only when the hosting journal is DOAJ-indexed (a
    checkable signal that the journal declares a review process); otherwise it
    stays None. Presence in the OpenAlex index is never treated as peer review.
"""
from __future__ import annotations

import re

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import (
    clean_ws, extract_doi, is_valid_doi, normalise_doi, truncate,
)
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway

BASE_URL = "https://api.openalex.org/works"  # Works endpoint — developers.openalex.org

MAX_PER_PAGE = 100        # documented per_page ceiling for ordinary pagination
ID_CHUNK = 25             # ids per batched `ids.openalex:W1|W2|...` call (limit is 100)
CITATION_CEILING = 60     # never walk an unbounded reference list

ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dXx]$")

_SELECT = ",".join([
    "id", "doi", "title", "display_name", "publication_year", "publication_date",
    "abstract_inverted_index", "authorships", "primary_location", "best_oa_location",
    "open_access", "type", "language", "cited_by_count", "referenced_works",
    "referenced_works_count", "related_works", "ids", "biblio", "primary_topic",
    "is_retracted",
])

_TYPE_MAP = {   # OpenAlex `type` -> the platform's source taxonomy
    **dict.fromkeys(("article", "retracted-article", "peer-review"),
                    SourceType.ACADEMIC_ARTICLE),
    **dict.fromkeys(("book", "edited-book"), SourceType.BOOK),
    **dict.fromkeys(("report", "tech-report"), SourceType.REPORT),
    **dict.fromkeys(("conference-paper", "conference-abstract", "proceedings", "dataset",
                     "dissertation", "paratext", "other"), SourceType.OTHER),
    "preprint": SourceType.PREPRINT,
    "book-chapter": SourceType.BOOK_CHAPTER,
}

_SORTS = {
    "citations": "cited_by_count:desc", "citation_count": "cited_by_count:desc",
    "newest": "publication_date:desc", "date": "publication_date:desc",
    "most_recent": "publication_date:desc", "oldest": "publication_date:asc",
}


def abstract_from_inverted_index(inverted: dict | None) -> str:
    """Rebuild readable text from OpenAlex's `abstract_inverted_index`.

    The field maps each word to the list of positions it occupies, so reading the
    abstract is "sort every (position, word) pair by position and join".
    """
    if not isinstance(inverted, dict) or not inverted:
        return ""
    pairs: list[tuple[int, str]] = []
    seen: set[int] = set()
    for word, positions in inverted.items():
        if not isinstance(positions, (list, tuple)):
            continue
        for pos in positions:
            if isinstance(pos, bool) or not isinstance(pos, int) or pos in seen:
                continue
            seen.add(pos)
            pairs.append((pos, str(word)))
    pairs.sort(key=lambda p: p[0])
    return clean_ws(" ".join(word for _pos, word in pairs))


def short_id(raw: object) -> str:
    """`https://openalex.org/W123` (or a bare `W123`) -> `W123`."""
    text = clean_ws(str(raw or ""))
    return text.rsplit("/", 1)[-1].strip() if text else ""


def pages_from(biblio: dict) -> str:
    first, last = clean_ws(biblio.get("first_page")), clean_ws(biblio.get("last_page"))
    if first and last:
        return f"{first}-{last}"
    return first or last


class OpenAlexAdapter(ProviderAdapter):
    id = "openalex"
    label = "OpenAlex"
    cost_class = CostClass.FREE
    homepage = "https://openalex.org"
    docs_url = "https://developers.openalex.org/"
    requires_key = False
    capabilities = {
        "keyword_search", "title_search", "author_search", "doi_lookup",
        "citation_discovery", "related_papers",
    }

    # ------------------------------------------------------------------ search

    def build_params(self, request: SearchRequest) -> dict:
        """Translate a SearchRequest into documented OpenAlex query parameters."""
        filters = request.filters or SearchFilters()
        params: dict = {
            "per_page": max(1, min(int(filters.limit or 25), MAX_PER_PAGE)),
            "select": _SELECT,
        }
        flt: list[str] = []
        query = clean_ws(request.query)

        if filters.doi:
            # Works carry DOIs as resolver URLs; the docs filter on that form.
            flt.append(f"doi:https://doi.org/{normalise_doi(filters.doi)}")
        elif filters.title:
            flt.append(f"display_name.search:{clean_ws(filters.title)}")
        elif filters.author:
            flt.append(f"raw_author_name.search:{clean_ws(filters.author)}")
            if query:
                params["search"] = query
        elif query:
            params["search"] = query

        if filters.year_from:
            flt.append(f"from_publication_date:{int(filters.year_from)}-01-01")
        if filters.year_to:
            flt.append(f"to_publication_date:{int(filters.year_to)}-12-31")
        if filters.open_access_only:
            flt.append("open_access.is_oa:true")
        if filters.peer_reviewed_only:
            # Proxy, not proof: DOAJ indexes journals that declare a review process.
            flt.append("primary_location.source.is_in_doaj:true")
        if filters.language and not filters.doi:
            # A DOI lookup must not be narrowed further: works whose language OpenAlex
            # never recorded would silently disappear from their own identifier lookup.
            flt.append(f"language:{filters.language}")
        if filters.journal and not filters.doi and not filters.title:
            # An ISSN has a documented filter key; a bare journal *name* does not, so
            # it is folded into the free-text search rather than an invented parameter.
            journal = clean_ws(filters.journal)
            if ISSN_RE.match(journal):
                flt.append(f"primary_location.source.issn:{journal}")
            elif "search" in params:
                params["search"] = f"{params['search']} {journal}"

        if flt:
            params["filter"] = ",".join(flt)
        sort = _SORTS.get((filters.sort or "relevance").lower())
        if sort:
            params["sort"] = sort
        return self._with_credentials(params)

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        filters = request.filters or SearchFilters()
        if filters.doi and not is_valid_doi(filters.doi):
            # A string that cannot be a DOI is not worth a request: the filter would answer
            # with nothing anyway, and callers of `by_doi` then see an honest no-match.
            return SearchResponse(provider=self.id, query_text=request.query, records=[],
                                  status="EMPTY", error=f"not a valid DOI: {filters.doi}")
        payload = http.get_json(BASE_URL, provider=self.id, params=self.build_params(request),
                                cost_class=self.cost_class, purpose="literature search")
        payload = payload if isinstance(payload, dict) else {}
        results = payload.get("results")
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=self.records(results or [], self.to_record),
            total_available=meta.get("count"),
            status="OK" if isinstance(results, list) else "EMPTY",
            access_limitations=self._limitations(),
        )

    def _limitations(self) -> str:
        if self.settings.researcher_email:
            return ("Anonymous OpenAlex traffic shares one per-IP budget; identify with a "
                    "free key for steady throughput.")
        return ("No researcher_email configured, so requests are not politely pooled; "
                "keyless OpenAlex shares one per-IP budget and answers 429 under load.")

    def _with_credentials(self, params: dict) -> dict:
        mailto = clean_ws(self.settings.researcher_email)
        if mailto:
            params["mailto"] = mailto      # polite pooling, not authentication
        key = clean_ws(getattr(self.settings, "openalex_api_key", ""))
        if key:
            params["api_key"] = key        # optional free key: budget only
        return params

    # ------------------------------------------------------------------ mapping

    def to_record(self, work: dict) -> NormalizedRecord | None:
        if not isinstance(work, dict):
            return None
        title = clean_ws(work.get("title") or work.get("display_name"))
        if not title:
            return None
        oa = work.get("open_access") if isinstance(work.get("open_access"), dict) else {}
        primary = work.get("primary_location") if isinstance(work.get("primary_location"), dict) else {}
        best_oa = work.get("best_oa_location") if isinstance(work.get("best_oa_location"), dict) else {}
        source = primary.get("source") if isinstance(primary.get("source"), dict) else {}
        source = source or (best_oa.get("source") if isinstance(best_oa.get("source"), dict) else {})
        biblio = work.get("biblio") if isinstance(work.get("biblio"), dict) else {}
        ids = work.get("ids") if isinstance(work.get("ids"), dict) else {}
        openalex_id = short_id(ids.get("openalex") or work.get("id"))
        authors = [
            (a.get("author") or {}).get("display_name")
            for a in (work.get("authorships") or []) if isinstance(a, dict)
        ]
        pdf_url = clean_ws(best_oa.get("pdf_url") or primary.get("pdf_url") or oa.get("oa_url"))
        landing = clean_ws(primary.get("landing_page_url") or best_oa.get("landing_page_url"))
        oa_url = clean_ws(oa.get("oa_url"))
        is_oa = bool(oa.get("is_oa"))
        peer_reviewed, peer_basis = self._peer_review(source, work.get("type"))

        external: dict = {"openalex": openalex_id} if openalex_id else {}
        for attr in ("arxiv", "pmid", "pmcid", "mag"):
            if ids.get(attr):
                external[attr] = short_id(ids[attr])
        if work.get("is_retracted"):
            external["is_retracted"] = True

        return self.make_record(
            provider_record_id=openalex_id or clean_ws(work.get("id")),
            title=title,
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=_TYPE_MAP.get(clean_ws(work.get("type")), SourceType.OTHER),
            document_type=clean_ws(work.get("type")),
            authors=[a for a in authors if a],
            year=work.get("publication_year"),
            published_on=clean_ws(work.get("publication_date")),
            venue=clean_ws(source.get("display_name")),
            venue_type=clean_ws(source.get("type")),
            doi=normalise_doi(work.get("doi")) or extract_doi(clean_ws(work.get("id"))),
            url=clean_ws(work.get("doi")) or landing or oa_url,
            landing_url=landing or oa_url,
            fulltext_url=pdf_url if (is_oa and pdf_url) else "",
            abstract=truncate(abstract_from_inverted_index(work.get("abstract_inverted_index")), 3000),
            language=clean_ws(work.get("language")) or "en",
            citation_count=work.get("cited_by_count"),
            referenced_work_count=(work.get("referenced_works_count")
                                   if work.get("referenced_works_count") is not None
                                   else len(work.get("referenced_works") or [])),
            is_open_access=bool(oa.get("is_oa")) if oa else None,
            access=RetrievalAccess.FULL_TEXT_OPEN if (is_oa and (pdf_url or oa_url))
            else RetrievalAccess.METADATA_ONLY,
            peer_reviewed=peer_reviewed,
            peer_review_basis=peer_basis,
            volume=clean_ws(biblio.get("volume")),
            issue=clean_ws(biblio.get("issue")),
            pages=pages_from(biblio),
            subject_area=clean_ws((work.get("primary_topic") or {}).get("display_name")),
            external_ids=external,
            raw=work,
        )

    @staticmethod
    def _peer_review(source: dict, work_type: object) -> tuple[bool | None, str]:
        if source.get("is_in_doaj"):
            return True, ("Host journal is listed in DOAJ, which requires a stated peer-review "
                          "process. The journal record was checked, not this article.")
        if clean_ws(str(work_type or "")) == "preprint" or source.get("type") == "repository":
            return False, ("Record sits in a preprint server/repository: OpenAlex claims no "
                           "journal peer review for it.")
        if source:
            return None, ("OpenAlex does not state whether this article was peer reviewed; "
                          "being indexed in OpenAlex is not evidence of review.")
        return None, "No hosting venue is recorded, so peer-review status cannot be inferred."

    # --------------------------------------------------------- citation walking

    def related_papers(self, http: HttpGateway, record: NormalizedRecord,
                       limit: int = 10) -> list[NormalizedRecord]:
        """Works OpenAlex treats as related (`related_to:` is a documented free filter)."""
        ident = self._openalex_id(record)
        if not ident:
            return []
        payload = self._get(http, {"filter": f"related_to:{ident}",
                                   "per_page": max(1, min(int(limit), MAX_PER_PAGE))})
        return self.records(payload.get("results") or [], self.to_record)

    def referenced_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        """Follow the work's own `referenced_works` ids, 25 per request."""
        ids = [x for x in (short_id(v) for v in (record.raw or {}).get("referenced_works") or []) if x]
        ids = ids[:CITATION_CEILING]
        if not ids:
            return []
        out: list[NormalizedRecord] = []
        for start in range(0, len(ids), ID_CHUNK):
            chunk = ids[start:start + ID_CHUNK]
            payload = self._get(http, {"filter": f"ids.openalex:{'|'.join(chunk)}",
                                       "per_page": len(chunk)})
            out.extend(self.records(payload.get("results") or [], self.to_record))
        return out[:CITATION_CEILING]

    def citing_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        """Works that cite this one — the documented `cites:` filter."""
        ident = self._openalex_id(record)
        if not ident:
            return []
        payload = self._get(http, {"filter": f"cites:{ident}", "per_page": CITATION_CEILING,
                                   "sort": "cited_by_count:desc"})
        return self.records(payload.get("results") or [], self.to_record)

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        links = [record.fulltext_url, record.landing_url, record.url]
        return [x for x in dict.fromkeys(clean_ws(str(link or "")) for link in links) if x]

    def _openalex_id(self, record: NormalizedRecord) -> str:
        return short_id(record.external_ids.get("openalex") or (record.raw or {}).get("id")
                        or record.provider_record_id)

    def _get(self, http: HttpGateway, params: dict) -> dict:
        base = {"select": _SELECT}
        base.update(params)
        self._with_credentials(base)
        payload = http.get_json(BASE_URL, provider=self.id, params=base,
                                cost_class=self.cost_class, purpose="citation network")
        return payload if isinstance(payload, dict) else {}
