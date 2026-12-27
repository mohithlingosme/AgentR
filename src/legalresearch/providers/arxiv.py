"""arXiv adapter — the public Atom query API, parsed with defusedxml ElementTree.

Endpoint and parameters come from the official arXiv API documentation
(https://info.arxiv.org/help/api/user-manual.html and
https://info.arxiv.org/help/api/basics.html; the query interface itself is
http://export.arxiv.org/api/query):

  GET http://export.arxiv.org/api/query
      params used, all documented: `search_query`, `start`, `max_results`,
      `sortBy` (relevance | lastUpdatedDate | submittedDate),
      `sortOrder` (ascending | descending), `id_list`.

      `search_query` supports the documented field prefixes `ti:`, `au:`, `abs:`,
      `cat:`, `all:`, `jr:`, boolean operators `AND`, `OR`, `ANDNOT`, grouping with
      parentheses, and exact phrases in double quotes.

  `http://export.arxiv.org` is the documented host; it now answers with a 301 to the
  https URL, which the gateway follows (`allow_redirects=True`).

  arXiv's API terms ask for at most one request every three seconds; `config.py`
  already sets `request_min_interval_ms["arxiv"] = 3000`, and this module never
  parallelises.

PREPRINTS ARE NOT PEER REVIEWED
  arXiv is a submission server, not a journal. Every record gets
  `SourceKind.SCHOLARLY_PUBLICATION` + `SourceType.PREPRINT` and
  `peer_reviewed=False`, with a basis string that says a preprint is not peer
  reviewed by default. When the entry carries `arxiv:journal_ref` the *published*
  venue is recorded in `external_ids.journal_ref` and the venue string, but the
  article is still reported as an arXiv preprint — a journal reference is a
  citation string, not a peer-review certificate, and we never upgrade
  `peer_reviewed` from it.

WHAT IS NOT IMPLEMENTED, AND WHY
  * Citation traversal: arXiv's API returns metadata only (no reference list, no
    citing works), so `referenced_works()` / `citing_works()` are not offered and
    `citation_discovery` is absent from `capabilities`.
  * No PDF text extraction and no parsing of the arXiv S3/HTTP file listings —
    links are recorded, bodies are not fetched.
"""
from __future__ import annotations

import re
from xml.etree.ElementTree import Element, ParseError  # nosec B405 - Element/ParseError only; parsing uses defusedxml
from defusedxml.ElementTree import fromstring

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import clean_ws, extract_doi, normalise_year, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway

# Documented query interface (see module docstring).
QUERY_URL = "http://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"

MAX_RESULTS = 300        # documented ceiling; we keep runs far below it
ARXIV_ID_RE = re.compile(
    r"^(?:\d{4}\.\d{4,5}(?:v\d+)?|[A-Za-z0-9][A-Za-z0-9.-]*/\d{7}(?:v\d+)?)$"
)
PEER_REVIEW_BASIS = (
    "arXiv is a submission server: a preprint is not peer reviewed by default. This "
    "record is the arXiv version and no review evidence was found or claimed."
)


def _text(node: Element | None) -> str:
    return clean_ws(node.text) if node is not None and node.text else ""


def _strip_tags(text: str) -> str:
    return clean_ws(text.replace("<tex>", "").replace("</tex>", "").replace("$", ""))


class ArxivAdapter(ProviderAdapter):
    id = "arxiv"
    label = "arXiv"
    cost_class = CostClass.FREE
    homepage = "https://arxiv.org"
    docs_url = "https://info.arxiv.org/help/api/index.html"
    requires_key = False
    capabilities = {"keyword_search", "title_search", "author_search", "doi_lookup"}

    # ------------------------------------------------------------------ search

    def build_params(self, request: SearchRequest) -> dict:
        filters = request.filters or SearchFilters()
        limit = max(1, min(int(filters.limit or 25), MAX_RESULTS))
        if filters.doi:
            # No documented DOI search on the arXiv API; fall back to an all-field
            # term search rather than inventing a route.
            return self._query_params(f'all:"{clean_ws(filters.doi)}"', limit, filters)
        clauses: list[str] = []
        if filters.title:
            clauses.append(f'ti:"{clean_ws(filters.title)}"')
        if filters.author:
            clauses.append(f'au:"{clean_ws(filters.author)}"')
        if filters.subject:
            clauses.append(f"cat:{clean_ws(filters.subject)}")
        query = clean_ws(request.query)
        text = " ".join(query.replace(" AND ", " AND ").split())
        if text:
            if '"' in text or ":" in text or " AND " in text or " OR " in text:
                clauses.append(text if not clauses else f"({text})")
            else:
                words = [w for w in text.split() if w]
                clauses.append(" ".join(f"all:{w}" for w in words[:12]) if len(words) > 1
                               else f"all:{words[0]}" if words else "")
        if not clauses:
            return {}
        return self._query_params(" AND ".join(c for c in clauses if c), limit, filters)

    def _query_params(self, search_query: str, limit: int, filters: SearchFilters) -> dict:
        params = {"search_query": search_query, "start": 0, "max_results": limit}
        sort = {"newest": "submittedDate", "date": "submittedDate",
                "most_recent": "lastUpdatedDate", "oldest": "submittedDate"}.get(
                    (filters.sort or "relevance").lower())
        if sort:
            params["sortBy"] = sort
            params["sortOrder"] = "ascending" if (filters.sort or "").lower() == "oldest" else "descending"
        return params

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        params = self.build_params(request)
        if not params:
            return SearchResponse(provider=self.id, query_text=request.query, records=[],
                                  status="EMPTY", access_limitations="Nothing to search for.")
        body = http.get_bytes(QUERY_URL, provider=self.id, params=params,
                              cost_class=self.cost_class, purpose="preprint search")
        payload = self._parse(body)
        # arXiv answers a zero-hit or malformed query with an error-carrying <entry>
        # that has no usable id; `self.records()` also drops entries without a title.
        entries = [e for e in payload.findall(f"{ATOM}entry") if _text(e.find(f"{ATOM}id"))]
        total = _text(payload.find(f"{OPENSEARCH}totalResults"))
        records = self.records(entries, self.to_record)
        limitations = self._limitations()
        if total.isdigit() and int(total) > len(entries):
            limitations += (f" Truncated: arXiv reports {total} matches for this query and "
                            f"returned {len(entries)} on this page.")
        return SearchResponse(
            provider=self.id, query_text=request.query, records=records,
            total_available=int(total) if total.isdigit() else None,
            status="OK" if entries else "EMPTY", access_limitations=limitations,
        )

    @staticmethod
    def _parse(body: bytes | str) -> Element:
        text = body.decode("utf-8", "replace") if isinstance(body, (bytes, bytearray)) else str(body)
        try:
            return fromstring(text)
        except ParseError:
            return Element(f"{ATOM}feed")

    def _limitations(self) -> str:
        return ("arXiv covers physics, mathematics, computer science (cs.*), quantitative "
                "biology/finance, statistics and some economics (econ.*) categories; it is not "
                "a general legal-index source. Records are preprints unless the researcher "
                "confirms a published version.")

    # ------------------------------------------------------------------ mapping

    def to_record(self, entry: Element) -> NormalizedRecord | None:
        if not isinstance(entry, Element):
            return None
        raw_id = _text(entry.find(f"{ATOM}id"))
        arxiv_id = self.arxiv_id_from_url(raw_id)
        title = _strip_tags(_text(entry.find(f"{ATOM}title")))
        if not title or not arxiv_id:
            return None
        authors = [_text(a.find(f"{ATOM}name")) for a in entry.findall(f"{ATOM}author")]
        authors = [a for a in authors if a]
        published = _text(entry.find(f"{ATOM}published"))
        pdf_url, landing = "", clean_ws(raw_id).replace("http://", "https://")
        for link in entry.findall(f"{ATOM}link"):
            href = clean_ws(link.get("href"))
            if not href:
                continue
            if clean_ws(link.get("title")) == "pdf" or "pdf" in clean_ws(link.get("type")):
                pdf_url = href
            elif clean_ws(link.get("rel")) == "alternate" and not landing:
                landing = href
        journal_ref = _text(entry.find(f"{ARXIV}journal_ref"))
        doi = clean_ws(_text(entry.find(f"{ARXIV}doi"))) or extract_doi(
            _text(entry.find(f"{ARXIV}comment")))
        categories = [clean_ws(c.get("term")) for c in entry.findall(f"{ATOM}category")]
        categories = [c for c in categories if c]
        primary = clean_ws((entry.find(f"{ARXIV}primary_category").get("term")
                            if entry.find(f"{ARXIV}primary_category") is not None else ""))
        external = {"arxiv": arxiv_id}
        if journal_ref:
            external["journal_ref"] = journal_ref
        if doi:
            external["publisher_doi"] = doi

        return self.make_record(
            provider_record_id=arxiv_id,
            title=title,
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=SourceType.PREPRINT,
            document_type="preprint",
            authors=authors,
            year=normalise_year(published),
            published_on=published[:10],
            venue=_strip_tags(journal_ref) or "arXiv",
            venue_type="repository",
            doi=doi,
            url=landing or f"https://arxiv.org/abs/{arxiv_id}",
            landing_url=landing or f"https://arxiv.org/abs/{arxiv_id}",
            fulltext_url=pdf_url or f"https://arxiv.org/pdf/{arxiv_id}",
            abstract=truncate(_strip_tags(_text(entry.find(f"{ATOM}summary"))), 3000),
            is_open_access=True,
            access=RetrievalAccess.FULL_TEXT_OPEN,
            peer_reviewed=False,
            peer_review_basis=PEER_REVIEW_BASIS,
            pages="",
            publisher="arXiv",
            subject_area=primary or (categories[0] if categories else ""),
            external_ids=external,
            raw={"id": raw_id, "categories": categories, "updated": _text(entry.find(f"{ATOM}updated")),
                 "comment": _text(entry.find(f"{ARXIV}comment"))},
        )

    @staticmethod
    def arxiv_id_from_url(raw: str) -> str:
        """`https://arxiv.org/abs/1802.08061v1` -> `1802.08061v1`.

        Modern ids are `YYMM.NNNNN(vN)`; legacy ids carry an archive prefix, e.g.
        `math.GT/0309136`. Anything else (an error entry's id, a feed UUID) is rejected.
        """
        text = clean_ws(raw)
        if not text:
            return ""
        candidate = text.split("/abs/", 1)[1] if "/abs/" in text else text.rsplit("/", 1)[-1]
        candidate = clean_ws(candidate)
        return candidate if ARXIV_ID_RE.match(candidate) else ""
