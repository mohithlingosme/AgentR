"""DOAJ (Directory of Open Access Journals) article-search adapter.

Endpoint, from the official API documentation at https://doaj.org/api/v1/docs
(base URL `https://doaj.org/api/`, "This page documents v.4.0.0 of the DOAJ API"):

  GET https://doaj.org/api/search/articles/{search_query}
      The query is a path segment and is percent-encoded here. Query parameters
      used: `pageSize`, `sort`.

Query-string behaviour was checked against the live API:

  * DOAJ states the query part is an Elasticsearch query string, so field-scoped
    clauses work: `title:"..."`, `doi:10...`, `issn:...`, `abstract:...`,
    `bibjson.author.name:"..."`, `bibjson.journal.title:"..."`,
    `bibjson.year:YYYY`, `bibjson.year:[FROM TO TO]`, and AND / OR / NOT.
  * The `filter=` parameter documented for older DOAJ API versions is IGNORED by
    v4: live checks returned an identical `total` for every value tried, including
    a nonsense key. All constraints are therefore expressed in the query string.
    Nothing in this module sends `filter`.

ACCESS AND PEER REVIEW
  DOAJ indexes only fully open-access journals, so records are marked
  `RetrievalAccess.FULL_TEXT_OPEN`. They are also marked `peer_reviewed=True` — but
  read the basis string carefully: DOAJ's inclusion criteria require a journal to
  operate a stated peer-review process, so the *journal record* is our evidence. We
  have not verified that the individual article went through that process, and this
  module never claims otherwise.

WHAT IS NOT IMPLEMENTED, AND WHY
  * No citation traversal. DOAJ's public article API documents search and record
    retrieval only; it exposes no reference list and no citing-works route, so
    `referenced_works()` / `citing_works()` are not offered and `citation_discovery`
    is not in `capabilities`. The `bibjson.reference` field is publisher-supplied
    and not exposed by the search API, so it is not parsed.
  * No full-text download: DOAJ points at the publisher's own copy.
"""
from __future__ import annotations

import re
from urllib.parse import quote

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import (
    STOPWORDS, clean_ws, normalise_doi, normalise_year, truncate,
)
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway

SEARCH_URL = "https://doaj.org/api/search/articles/"  # DOAJ API v4, see module docstring
MAX_PAGE_SIZE = 100        # DOAJ caps a page at 100 articles

PEER_REVIEW_BASIS = (
    "Listed in DOAJ, which requires a stated peer-review process; the journal record "
    "was checked, not the article."
)


#: DOAJ answers 400 "Query contains disallowed Lucene features" for anything that looks like
#: an operator, and research questions arrive full of them (`?` at the end of every RQ). Its
#: default operator is also AND, so a whole 30-word question matches nothing: the clause is
#: reduced to distinctive terms. A quoted phrase stays a phrase.
_LUCENE_OPERATORS = re.compile(r"""[+\-!^~*?/\\[\]{}():]+""")

#: The shared stopword list is built for titles, so it keeps the words a question starts with.
#: Those are the ones that decide nothing about the subject, so they go here as well.
_QUESTION_WORDS = STOPWORDS | {"how", "what", "why", "when", "who", "whom", "whose", "which",
                               "does", "do", "did", "should", "would", "could", "can", "may",
                               "whether", "unless", "versus", "vs"}


def safe_clause(text: str, *, max_terms: int = 8) -> str:
    """Free text as a clause DOAJ accepts: operators stripped, exact phrases preserved."""
    parts: list[str] = []
    for chunk in re.split(r'("[^"]+")', clean_ws(text or "")):
        if chunk.startswith('"') and chunk.endswith('"'):
            parts.append(chunk)
        elif chunk:
            parts.extend(w for w in _LUCENE_OPERATORS.sub(" ", chunk).split()
                         if w.lower().strip(",.") not in _QUESTION_WORDS)
    return " ".join(parts[:max_terms])


def _date_parts(bibjson: dict) -> tuple[int | None, str]:
    """bibjson carries `year` and `month` as separate strings."""
    year = normalise_year(bibjson.get("year"))
    month = clean_ws(str(bibjson.get("month") or ""))
    if year and month.isdigit() and len(month) <= 2:
        return year, f"{year}-{int(month):02d}-01"
    return year, f"{year}" if year else ""


def _text(value: object) -> str:
    if isinstance(value, (list, tuple)):
        return clean_ws(" ".join(clean_ws(str(v)) for v in value if v))
    return clean_ws(str(value or ""))


class DoajAdapter(ProviderAdapter):
    id = "doaj"
    label = "DOAJ"
    cost_class = CostClass.FREE
    homepage = "https://doaj.org"
    docs_url = "https://doaj.org/api/v1/docs"
    requires_key = False      # keys are publisher-only; the search API is anonymous
    capabilities = {"keyword_search", "title_search", "author_search", "doi_lookup"}

    # ------------------------------------------------------------------ search

    def build_query(self, request: SearchRequest) -> str:
        """Compose an Elasticsearch-style DOAJ query string (documented syntax)."""
        filters = request.filters or SearchFilters()
        clauses: list[str] = []
        doi = normalise_doi(filters.doi)
        if doi:
            clauses.append(f"doi:{doi}")
        title = clean_ws(filters.title)
        if title:
            clauses.append(f'title:"{title}"')
        author = clean_ws(filters.author)
        if author:
            clauses.append(f'bibjson.author.name:"{author}"')
        journal = clean_ws(filters.journal)
        if journal:
            if journal.count("-") == 1 and len(journal) == 9:
                clauses.append(f"issn:{journal}")
            else:
                clauses.append(f'bibjson.journal.title:"{journal}"')
        query = safe_clause(clean_ws(request.query))
        if query and not doi:
            clauses.append(query if '"' in query else f'({query})')
        year_from, year_to = filters.year_from, filters.year_to
        if year_from and year_to and int(year_from) == int(year_to):
            clauses.append(f"bibjson.year:{int(year_from)}")
        elif year_from or year_to:
            lo = int(year_from) if year_from else 1500
            hi = int(year_to) if year_to else 2100
            clauses.append(f"bibjson.year:[{lo} TO {hi}]")
        return " AND ".join(c for c in clauses if c)

    def build_params(self, request: SearchRequest) -> dict:
        filters = request.filters or SearchFilters()
        params: dict = {"pageSize": max(1, min(int(filters.limit or 25), MAX_PAGE_SIZE))}
        sort = {"newest": "bibjson.year:desc", "date": "bibjson.year:desc",
                "most_recent": "bibjson.year:desc", "oldest": "bibjson.year:asc"}.get(
                    (filters.sort or "relevance").lower())
        if sort:
            params["sort"] = sort
        return params

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        query = self.build_query(request)
        if not query:
            return SearchResponse(provider=self.id, query_text=request.query, records=[],
                                  status="EMPTY", access_limitations="Nothing to search for.")
        url = f"{SEARCH_URL}{quote(query, safe='')}"
        payload = http.get_json(url, provider=self.id, params=self.build_params(request),
                                cost_class=self.cost_class, purpose="open-access literature search")
        payload = payload if isinstance(payload, dict) else {}
        results = payload.get("results")
        records = self.records(results or [], self.to_record)
        limitations = self._limitations()
        if isinstance(results, list) and int(payload.get("total") or 0) > len(results):
            limitations = (limitations + " " if limitations else "") + (
                f"DOAJ reports {payload.get('total')} matches but returns one page at a time "
                f"(max {MAX_PAGE_SIZE} per request); this response is a page, not the set.")
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=records,
            total_available=payload.get("total"),
            status="OK" if isinstance(results, list) else "EMPTY",
            access_limitations=limitations,
        )

    def _limitations(self) -> str:
        return ("DOAJ indexes only fully open-access journals. It exposes article metadata "
                "and a link to the publisher's copy, and no citation graph, so citation "
                "discovery is not available from this source. Rate limit: 2 requests/second.")

    # ------------------------------------------------------------------ mapping

    def to_record(self, result: dict) -> NormalizedRecord | None:
        if not isinstance(result, dict):
            return None
        bibjson = result.get("bibjson")
        if not isinstance(bibjson, dict):
            return None
        title = _text(bibjson.get("title"))
        if not title:
            return None
        journal = bibjson.get("journal") if isinstance(bibjson.get("journal"), dict) else {}
        year, published_on = _date_parts(bibjson)
        doi = normalise_doi(bibjson.get("doi"))
        fulltext = ""
        for link in bibjson.get("link") or []:
            if not isinstance(link, dict):
                continue
            url = clean_ws(link.get("url"))
            if not url:
                continue
            if clean_ws(str(link.get("type") or "")).lower() == "fulltext" or not fulltext:
                fulltext = url
            if fulltext and clean_ws(str(link.get("type") or "")).lower() == "fulltext":
                break
        fulltext = clean_ws(bibjson.get("fulltext_link")) or fulltext
        issns: list[str] = []
        for ident in bibjson.get("identifier") or []:
            if not isinstance(ident, dict):
                continue
            kind = clean_ws(str(ident.get("type") or "")).lower()
            value = clean_ws(str(ident.get("id") or ""))
            if not value:
                continue
            if kind == "doi" and not doi:
                doi = normalise_doi(value)
            elif kind in {"pissn", "eissn", "issn"}:
                issns.append(value)
        authors = []
        for author in bibjson.get("author") or []:
            if isinstance(author, dict):
                name = _text(author.get("name")) or clean_ws(
                    f"{author.get('given') or ''} {author.get('family') or ''}".strip())
                if name:
                    authors.append(name)
            elif author:
                authors.append(_text(author))
        external: dict = {"doaj": clean_ws(result.get("id"))} if result.get("id") else {}
        if issns:
            external["issns"] = issns
        publisher = clean_ws(journal.get("publisher"))
        article_type = clean_ws(str(bibjson.get("article_type") or ""))

        return self.make_record(
            provider_record_id=clean_ws(result.get("id")) or doi or title[:200],
            title=title,
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=SourceType.ACADEMIC_ARTICLE,
            document_type=article_type or "article",
            authors=authors,
            year=year,
            published_on=published_on,
            venue=_text(journal.get("title")),
            venue_type="journal",
            doi=doi,
            url=fulltext or (f"https://doaj.org/article/{clean_ws(result.get('id'))}"
                             if result.get("id") else ""),
            landing_url=f"https://doaj.org/article/{clean_ws(result.get('id'))}"
            if result.get("id") else fulltext,
            fulltext_url=fulltext,
            abstract=truncate(_text(bibjson.get("abstract")), 3000),
            # DOAJ stores journal languages as uppercase ISO-639-1 ("EN"); the platform
            # convention is the bare lowercase code, and only the first listed one fits.
            language=str(clean_ws((journal.get("language") or ["en"])[0]
                                  if isinstance(journal.get("language"), list)
                                  else journal.get("language")) or "en").lower()[:8],
            jurisdiction=self._country(journal.get("country")),
            is_open_access=True,
            access=RetrievalAccess.FULL_TEXT_OPEN,
            peer_reviewed=True,
            peer_review_basis=PEER_REVIEW_BASIS,
            volume=clean_ws(journal.get("volume")),
            issue=clean_ws(journal.get("number")),
            pages=pages_from(bibjson),
            publisher=publisher,
            subject_area="; ".join(
                clean_ws(str(s.get("term"))) for s in (bibjson.get("subject") or [])
                if isinstance(s, dict) and s.get("term"))[:240],
            external_ids=external,
            raw=result,
        )

    @staticmethod
    def _country(code: object) -> str:
        text = clean_ws(str(code or "")).upper()
        return {"IN": "India", "GB": "United Kingdom", "US": "United States",
                "BR": "Brazil", "ZA": "South Africa", "NG": "Nigeria", "ID": "Indonesia",
                "MY": "Malaysia", "PK": "Pakistan", "BD": "Bangladesh", "KE": "Kenya"}.get(text, "")


def pages_from(bibjson: dict) -> str:
    first, last = clean_ws(str(bibjson.get("start_page") or "")), clean_ws(str(bibjson.get("end_page") or ""))
    if first and last:
        return f"{first}-{last}"
    return first or last
