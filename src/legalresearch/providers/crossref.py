"""Crossref discovery adapter (free; polite pooling via `mailto`).

Endpoints, both from the official REST API docs
(https://www.crossref.org/documentation/retrieve-metadata/rest-api/):
  GET /works            params used: `query.bibliographic`, `query.title`, `query.author`,
                        `query.container-title`, `rows`, `sort`, `order`, `select`, `mailto`,
                        and documented filter keys `from-pub-date`, `until-pub-date`, `type`,
                        `has-abstract`.
  GET /works/{doi}      single-work metadata; also the source of the `reference` list.

PEER REVIEW, HONESTLY: Crossref stores what a publisher deposits, so index membership is
no evidence of review — `peer_reviewed` is None for an ordinary journal article, with a
basis string saying so. True only when the deposit itself carries review evidence (the
optional `peer-review` field, or an `assertion` describing a review event); False only when
the *type* is a non-reviewed route (`posted-content`, `component`, `dataset`, ...).

CITATION DISCOVERY, HONESTLY: backward references only. Crossref documents a citing *count*
(`is-referenced-by-count`) but no "list works citing DOI X" query, so `citing_works()`
returns [] instead of inventing one; OpenAlex serves forward citation walking.
`asserted-link`/`peer-review` are absent from the documented `select` whitelist (verified via
the API's own `select-not-available` error), so they are read opportunistically, never relied on.
"""
from __future__ import annotations

import re

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import (
    clean_ws, doi_url, extract_doi, is_valid_doi, normalise_doi, truncate,
)
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway, ProviderUnavailable

BASE_URL = "https://api.crossref.org/works"  # Rest API "works" route, see module docstring

MAX_ROWS = 1000             # documented ceiling for `rows`
REFERENCE_CEILING = 100     # Crossref reference lists run to thousands

_SELECT = ",".join([
    "DOI", "URL", "resource", "title", "original-title", "subtitle", "container-title",
    "short-container-title", "type", "author", "editor", "issued", "published",
    "published-print", "published-online", "posted", "created", "deposited",
    "volume", "issue", "page", "article-number", "publisher", "subject",
    "is-referenced-by-count", "references-count", "ISSN", "ISBN",
    "abstract", "license", "link", "assertion", "update-policy", "content-domain",
    "alternative-id",
])
# `select` is validated strictly: one field the route does not serve makes the whole request
# a 400. `reference-count` and `language` are not available on /works (checked against the API
# on 2026-12-11), so they are absent here even though /works *responses* sometimes carry them.

_TYPE_MAP = {   # Crossref `type` values -> the platform's source taxonomy
    **dict.fromkeys(("journal-article", "proceedings-article", "peer-review", "editorial",
                     "abstract", "letter"), SourceType.ACADEMIC_ARTICLE),
    **dict.fromkeys(("book", "monograph", "edited-book", "reference-book"), SourceType.BOOK),
    **dict.fromkeys(("book-chapter", "book-section", "book-part"), SourceType.BOOK_CHAPTER),
    **dict.fromkeys(("report", "government-report", "research-report"), SourceType.REPORT),
    "posted-content": SourceType.PREPRINT,
    **dict.fromkeys(("component", "dataset", "software", "standard", "dissertation"),
                    SourceType.OTHER),
}
_NOT_REVIEWED = {"posted-content", "component", "dataset", "software"}
_NOT_FOUND_RE = re.compile(r"\bHTTP 40[49]\b|not found", re.I)
_CC_RE = re.compile(r"creativecommons\.org|openaccess|/tdm/|apache-org\.org", re.I)


def date_parts(item: dict, *keys: str) -> tuple[int | None, str]:
    """First (year, iso-date) found across Crossref date fields.

    Crossref dates look like {"date-parts": [[2022, 4, 18]]}. Partial dates such as
    [[2022]] and empty [[None]] are normal, hence the digit guard.
    """
    for key in keys:
        block = item.get(key)
        if not isinstance(block, dict):
            continue
        parts = block.get("date-parts")
        if not isinstance(parts, list) or not parts or not isinstance(parts[0], (list, tuple)):
            continue
        first = [p for p in parts[0] if str(p).isdigit()]
        if not first:
            continue
        try:
            year = int(str(first[0]))
        except (TypeError, ValueError):
            continue
        bits = [str(int(p)).zfill(2) if i else str(int(p)) for i, p in enumerate(first[:3])]
        return year, "-".join(bits)
    return None, ""


def _text(value: object) -> str:
    """Crossref keeps titles/container-titles in one-element lists."""
    if isinstance(value, (list, tuple)):
        return clean_ws(" ".join(clean_ws(str(v)) for v in value if v))
    return clean_ws(str(value or ""))


def _strip_jats(raw: object) -> str:
    """Crossref abstracts arrive as JATS/XML; drop the markup."""
    text = clean_ws(str(raw or ""))
    return clean_ws(re.sub(r"</?jats:[^>]*>|</?[A-Za-z][^>]*>", " ", text))


class CrossrefAdapter(ProviderAdapter):
    id = "crossref"
    label = "Crossref"
    cost_class = CostClass.FREE
    homepage = "https://www.crossref.org"
    docs_url = "https://www.crossref.org/documentation/retrieve-metadata/rest-api/"
    requires_key = False
    capabilities = {
        "keyword_search", "title_search", "author_search", "doi_lookup", "citation_discovery",
    }

    # ------------------------------------------------------------------ search

    def build_params(self, request: SearchRequest) -> dict:
        filters = request.filters or SearchFilters()
        params: dict = {"rows": max(1, min(int(filters.limit or 25), MAX_ROWS)), "select": _SELECT}
        flt: list[str] = []
        query = clean_ws(request.query)
        phrases = [p for p in (clean_ws(x) for x in request.phrases) if p]

        if filters.title or (phrases and not filters.doi):
            params["query.title"] = clean_ws(filters.title) or " ".join(phrases)
        if filters.author:
            params["query.author"] = clean_ws(filters.author)
        if filters.journal:
            params["query.container-title"] = clean_ws(filters.journal)
        if query and "query.title" not in params:
            params["query.bibliographic"] = query

        if filters.year_from:
            flt.append(f"from-pub-date:{int(filters.year_from)}-01-01")
        if filters.year_to:
            flt.append(f"until-pub-date:{int(filters.year_to)}-12-31")
        if filters.abstract:
            flt.append("has-abstract:true")   # documented Crossref filter
        if filters.peer_reviewed_only:
            # The only honest review proxy Crossref can filter on is the deposit type.
            flt.append("type:journal-article")
        if flt:
            params["filter"] = ",".join(flt)

        sort = {"citations": "is-referenced-by-count", "citation_count": "is-referenced-by-count",
                "newest": "published", "date": "published", "most_recent": "published",
                "oldest": "published"}.get((filters.sort or "relevance").lower())
        if sort:
            params["sort"] = sort
            if (filters.sort or "").lower() == "oldest":
                params["order"] = "asc"
        mailto = clean_ws(self.settings.researcher_email)
        if mailto:
            params["mailto"] = mailto        # Crossref polite pool
        return params

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """A DOI filter means "this exact work", so it takes the single-work route and
        stops there — one request, no fuzzy fallback. `base.by_doi` builds on this."""
        doi = normalise_doi((request.filters or SearchFilters()).doi)
        if doi and not is_valid_doi(doi):
            # The DOI is interpolated into a request path, so a malformed one is refused
            # outright rather than silently degrading into a keyword search.
            return SearchResponse(provider=self.id, query_text=request.query, records=[],
                                  status="EMPTY", error=f"not a valid DOI: {doi}")
        if doi:
            message = self._fetch_work(http, doi)
            records = self.records([message], self.to_record) if message else []
            return SearchResponse(provider=self.id, query_text=request.query, records=records,
                                  total_available=len(records), status="OK" if records else "EMPTY",
                                  access_limitations=self._limitations())
        payload = http.get_json(BASE_URL, provider=self.id, params=self.build_params(request),
                                cost_class=self.cost_class, purpose="literature search")
        message = payload.get("message") if isinstance(payload, dict) else None
        items = message.get("items") if isinstance(message, dict) else None
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=self.records(items or [], self.to_record),
            total_available=message.get("total-results") if isinstance(message, dict) else None,
            status="OK" if isinstance(items, list) else "EMPTY",
            access_limitations=self._limitations(),
        )

    def _limitations(self) -> str:
        base = ("Crossref holds publisher-deposited metadata; abstracts and full-text links "
                "exist for a minority of deposits and are never followed past the publisher page.")
        if not self.settings.researcher_email:
            return ("researcher_email is unset, so requests miss Crossref's polite pool. " + base)
        return base

    # --------------------------------------------------------------- doi lookup

    def _fetch_work(self, http: HttpGateway, doi: str) -> dict | None:
        """GET https://api.crossref.org/works/{doi} — documented single-work route."""
        if not doi or re.search(r"\s", doi):
            return None
        params = {"mailto": self.settings.researcher_email} if self.settings.researcher_email else None
        try:
            payload = http.get_json(f"{BASE_URL}/{doi}", provider=self.id, params=params,
                                    cost_class=self.cost_class, purpose="doi lookup")
        except ProviderUnavailable as exc:
            # An unknown DOI (404) must not sink a search; a 429/5xx must still surface.
            if not _NOT_FOUND_RE.search(exc.detail or ""):
                raise
            return None
        message = payload.get("message") if isinstance(payload, dict) else None
        return message if isinstance(message, dict) and message.get("DOI") else None

    # ------------------------------------------------------------------ mapping

    def to_record(self, item: dict) -> NormalizedRecord | None:
        if not isinstance(item, dict):
            return None
        title = _text(item.get("title")) or _text(item.get("original-title"))
        if not title:
            return None
        doi = normalise_doi(item.get("DOI")) or extract_doi(clean_ws(str(item.get("URL", ""))))
        year, published_on = date_parts(
            item, "published-print", "published-online", "posted", "published", "issued", "created")
        authors = []
        for author in item.get("author") or []:
            if not isinstance(author, dict):
                continue
            name = clean_ws(f"{author.get('given') or ''} {author.get('family') or ''}".strip())
            authors.append(name or clean_ws(str(author.get("name") or "")))
        work_type = clean_ws(item.get("type"))
        resource = item.get("resource") if isinstance(item.get("resource"), dict) else {}
        primary = resource.get("primary") if isinstance(resource.get("primary"), dict) else {}
        landing = clean_ws(primary.get("URL")) or clean_ws(str(item.get("URL") or "")) or doi_url(doi)
        links = [link for link in (item.get("link") or []) if isinstance(link, dict)]
        pdf = clean_ws(str(next((link.get("URL") for link in links if "pdf" in str(link).lower()), "")))
        licences = [link for link in (item.get("license") or []) if isinstance(link, dict)]
        licence_url = clean_ws(str(next((link.get("URL") for link in licences), "")))
        asserted = [clean_ws(str(a.get("URL") or a.get("url") or ""))
                    for a in (item.get("asserted-link") or []) if isinstance(a, dict)]
        asserted = [a for a in asserted if a]
        open_signal = bool(licence_url and _CC_RE.search(licence_url)) or bool(asserted) or bool(pdf)
        peer_reviewed, peer_basis = self._peer_review(item, work_type)
        references = [r for r in (item.get("reference") or []) if isinstance(r, dict)]
        cited_by = item.get("is-referenced-by-count")
        ref_count = item.get("references-count")
        if ref_count is None:
            ref_count = item.get("reference-count")

        external: dict = {}
        if item.get("ISSN"):
            external["issns"] = [clean_ws(str(x)) for x in item["ISSN"] if x]
        if item.get("ISBN"):
            external["isbns"] = [clean_ws(str(x)) for x in item["ISBN"] if x]
        if asserted:
            external["asserted_links"] = asserted
        if licence_url:
            external["licence"] = licence_url

        return self.make_record(
            provider_record_id=doi or landing or title[:200],
            title=title,
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=_TYPE_MAP.get(work_type)
            or (SourceType.ACADEMIC_ARTICLE if work_type.endswith("article") else SourceType.OTHER),
            document_type=work_type,
            authors=[a for a in authors if a],
            year=year,
            published_on=published_on,
            venue=_text(item.get("container-title")) or _text(item.get("short-container-title")),
            venue_type="journal" if work_type == "journal-article"
            else ("conference" if "proceedings" in work_type else ""),
            doi=doi,
            url=doi_url(doi) or landing,
            landing_url=landing,
            fulltext_url=(pdf or (asserted[0] if asserted else "") or licence_url) if open_signal else "",
            abstract=truncate(_strip_jats(item.get("abstract")), 3000),
            language=clean_ws(item.get("language")) or "en",
            citation_count=cited_by if isinstance(cited_by, int) else None,
            referenced_work_count=ref_count if isinstance(ref_count, int) else len(references),
            is_open_access=True if open_signal else None,
            access=RetrievalAccess.FULL_TEXT_OPEN if open_signal else RetrievalAccess.METADATA_ONLY,
            peer_reviewed=peer_reviewed,
            peer_review_basis=peer_basis,
            volume=clean_ws(item.get("volume")),
            issue=clean_ws(item.get("issue")),
            pages=clean_ws(item.get("page")) or clean_ws(item.get("article-number")),
            publisher=clean_ws(item.get("publisher")),
            subject_area="; ".join(_text(s) for s in (item.get("subject") or [])[:3]),
            external_ids=external,
            raw=item,
        )

    @staticmethod
    def _peer_review(item: dict, work_type: str) -> tuple[bool | None, str]:
        """Only deposit evidence counts; index membership never does."""
        review = item.get("peer-review")
        if isinstance(review, list) and any(
            clean_ws(str(r.get("status", ""))).lower() in {"reviewed", "accepted"}
            for r in review if isinstance(r, dict)
        ):
            return True, ("The Crossref deposit carries an explicit publisher-reported "
                          "peer-review event for this article.")
        assertions = " ".join(
            clean_ws(str(a.get("value", ""))) for a in (item.get("assertion") or [])
            if isinstance(a, dict)).lower()
        if "peer review" in assertions or "reviewed" in assertions:
            return True, ("Publisher-deposited `assertion` metadata states a review step for this "
                          "article; the statement was read from the deposit, not inferred.")
        if work_type in _NOT_REVIEWED:
            return False, (f"Crossref type `{work_type}` is not a route to a reviewed article; "
                           "no peer review is claimed.")
        return None, ("Crossref records publisher-deposited metadata and does not state whether this "
                      "article was peer reviewed; inclusion in Crossref is not evidence of review.")

    # --------------------------------------------------------- citation walking

    def referenced_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        """The deposit's `reference` list: DOI-bearing entries plus unstructured strings."""
        doi = normalise_doi(record.doi)
        message = self._fetch_work(http, doi) if doi else None
        refs = (message or record.raw or {}).get("reference") or []
        return self.records(refs[:REFERENCE_CEILING], self._reference_to_stub)

    def citing_works(self, http: HttpGateway, record: NormalizedRecord) -> list[NormalizedRecord]:
        """Intentionally empty — see the module docstring. Crossref documents no route that
        lists the works citing a DOI, and inventing one is not acceptable here."""
        return []

    def _reference_to_stub(self, ref: dict) -> NormalizedRecord | None:
        if not isinstance(ref, dict):
            return None
        doi = normalise_doi(ref.get("DOI"))
        title = _text(ref.get("article-title")) or _text(ref.get("unstructured"))
        if not title and not doi:
            return None
        return self.make_record(
            provider_record_id=doi or title[:200] or clean_ws(str(ref.get("key") or "")),
            title=title or f"Unstructured reference {doi}",
            doi=doi,
            url=doi_url(doi),
            landing_url=doi_url(doi),
            authors=[clean_ws(str(ref.get("author")))] if ref.get("author") else [],
            year=ref.get("year"),
            venue=_text(ref.get("journal-title")) or _text(ref.get("volume-title")),
            document_type="reference",
            access=RetrievalAccess.METADATA_ONLY,
            raw=ref,
        )

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        links = [record.fulltext_url, record.landing_url, record.url]
        return [x for x in dict.fromkeys(clean_ws(str(link or "")) for link in links) if x]
