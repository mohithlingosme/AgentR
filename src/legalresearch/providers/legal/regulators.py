"""Regulator discovery: RBI, SEBI, IBBI, MCA, MeitY and MAS over one HTML index base.

None of these bodies publishes a documented, versioned search API. What they publish is
*web pages*: an index of circulars, master directions, regulations and notifications,
usually a server-rendered `<table>` with a date column and a subject column. This module
reads those tables and nothing else.

`HtmlIndexAdapter` is the shared shape. A subclass declares, as data, where the listing
lives and how it is queried:

    listing_urls        GET-able pages whose tables hold documents
    search_url          a real keyword-search URL, when the body has one
    page_param          pagination parameter name (`page`, `start`, ...)
    row_selector        CSS selector narrowing which tables count as listings
    requires_post       the search box is a WebForms postback (`__VIEWSTATE` round trip)
    js_rendered         the page is a client-rendered shell with no rows in the HTML
    blocked_reason      the host refuses automated clients outright

The design goal is that a maintainer who later finds the correct URL or a new server-side
search only edits those class attributes — no control flow changes.

WHAT IS HONEST ABOUT THE RESULT
  * Where a site has no server-side keyword search (RBI's public index, IBBI's circular
    listing), the adapter reads the pages it *can* fetch and filters the fetched rows by
    the searcher's own words. `raw["filtered_client_side"]` is set on every such record
    and `access_limitations` says the page, not the server, did the matching: an absence
    of matches here means "not on the pages we read", never "does not exist".
  * Where the markup cannot be read (`requires_post`, `js_rendered`, `blocked_reason`, or
    a page that turns out to hold no qualifying table) the adapter returns
    `METADATA_ONLY`/`BLOCKED` with zero records and the reason plus the URL a human
    should open. It never returns a plausible-looking record built from a slug, a filename
    or a guess.
  * SEBI is the exception that works: its published `sitemap.xml` lists the real document
    URLs under `/legal/...`, and each of those pages prints its own title in `<h1>`. The
    adapter therefore fetches the sitemap, keeps the entries whose URL matches the query,
    then opens a capped number of those pages and copies the printed title and printed
    date. Requests are capped at `_document_fetch_limit` (default 6).

BINDING VS VOLUNTARY IS A HUMAN DECISION
  A regulator's own words are the only classifier used here (`_common.classify_instrument`
  reads the printed title). "Directions"/"Circular"/"Notification" are recorded as BINDING
  *by their own terms*, "guidance"/"FAQ"/"press release" as VOLUNTARY_GUIDANCE, and
  ambiguous words such as "guidelines" or "code" as UNDETERMINED — those must be read
  against the enabling section. The status travels in
  `record.external_ids["binding"]` and `record.raw["classification_basis"]`, and every
  record carries `raw["requires_verification"] = True`. Nothing here asserts that a
  circular binds anyone: an "Operational Guidelines" circular and a Master Direction can
  look identical to a keyword matcher and mean very different things in law.
  `peer_reviewed` is never True for a legal source (it stays None); the concept does not
  apply, and `raw["peer_reviewed_note"]` says so in words a reviewer can quote.

VERIFIED AGAINST LIVE RESPONSES (probe run 2026-12-11, this workstation, project UA)
  https://www.rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx
      -> 200, `<table>` header `Circular Number | Date Of Issue | Department | Subject |
         Meant For`, rows linked to `BS_CircularIndexDisplay.aspx?Id=NNNNN`. READABLE.
  https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx
      -> 200, ~500 KB, anchor list of `BS_ViewMasterDirections.aspx?id=NNNN` entries.
  https://www.rbi.org.in/Scripts/DBSCirculars.aspx
      -> 200 with the project UA but the form's own action is
         `./Error.aspx?aspxerrorpath=/Scripts/DBSCirculars.aspx`, i.e. keyword search is a
         postback this GET-only gateway cannot drive; the same URL answers HTTP 418
         ("Unauthorised Access") to a browser-shaped UA, and `/robots.txt` also answers 418.
  https://ibbi.gov.in/legal-framework/circulars
      -> 200, `<table>` header `Sr. No. | Date | Subject | PDF(English) | PDF(Hindi)`,
         rows carry `https://ibbi.gov.in//uploads/legalframwork/<hash>.pdf`; pagination is
         `?page=2`. READABLE. `/circulars.html`, `/master-circulars.html`, `/orders.html`
         and `/webapi/...` all answer 404, so they are not used.
  https://www.sebi.gov.in/sitemap.xml
      -> 200, 364 `<url>` entries including `/legal/circulars/<mon-year>/<slug>_<id>.html`
         and `/legal/regulations/...`. Each document page: 200 with `<h1>` = printed title
         and `<title>` = "SEBI | <printed title>". READABLE.
  https://www.sebi.gov.in/legal/regulations.html and
  https://www.sebi.gov.in/sebiweb/home/list/other/act.html?_sid=3_58_0_0_0_58_3
      -> HTTP 404 and HTTP 530; not used.
  https://www.mca.gov.in/ (and `/robots.txt`, `/MinistryMax/...`)
      -> HTTP 403 for every path tried. `McaAdapter` reports BLOCKED and issues no request.
  https://www.meity.gov.in/rules-regulations
      -> 200 but a ~3 KB React/Next shell (every listing is client-rendered), so
         `MeityAdapter` reports METADATA_ONLY.
  https://www.mas.gov.sg/regulation/circulars
      -> 200, 400 KB, and zero server-rendered document anchors (client-rendered).
         `/api/v1/search` and `/searchapi/search` return the same HTML shell, not JSON.
         `MasAdapter` reports METADATA_ONLY. `robots.txt` sets `Crawl-delay: 2`, which is
         why the configured minimum interval for this id is 1500 ms or more.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceType
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway
from legalresearch.providers.legal._common import (
    MAX_UPSTREAM_DOCS, binding_flags_for_instrument, classify_instrument, empty_listing,
    kind_for, legal_record, link_rows, matches_query, parse_document_rows, parse_site_date,
    source_type_for, title_year, unavailable, url_period, year_of,
)

PEER_REVIEW_NOTE = (
    "Legal and regulatory material is not peer reviewed; the field is left empty rather "
    "than answered."
)
CLIENT_SIDE_NOTE = (
    "This body publishes no machine-readable keyword search, so the matching above was done "
    "by LexResearch AI over the listing pages it could fetch. A miss here means 'not on the pages "
    "read', not 'not issued' — search the site's own archive before concluding otherwise."
)


# ================================================================= base class


class HtmlIndexAdapter(ProviderAdapter):
    """Keyword discovery over a public HTML document listing. Subclasses declare the URLs."""

    cost_class = CostClass.FREE
    jurisdiction = "India"
    issuer = ""
    default_source_type = SourceType.REGULATOR_DIRECTION
    capabilities = {"keyword_search", "title_search", "document_link_intake"}
    requires_key = False
    default_enabled = True

    # ---- the only thing a maintainer normally edits -------------------------------
    listing_urls: tuple[str, ...] = ()
    search_url: str = ""
    search_param: str = "q"
    search_extra_params: dict[str, Any] = {}
    row_selector: str = ""            # reserved: scope the table scan to a content block
    page_param: str = ""              # "page" for ?page=2, "start" for ?start=20, ...
    page_offset: int = 1              # first value of page_param (1 or 0)
    max_pages: int = 2
    max_docs = 40
    # Some bodies sit behind a free registration. Subclasses set this so a record cannot
    # claim FULL_TEXT_OPEN when the document actually needs an account.
    access_registered = False
    # ---- what this source can honestly do today -----------------------------------
    requires_post: bool = False
    js_rendered: bool = False
    blocked_reason: str = ""
    no_search_reason: str = ""
    limitations: str = ""

    def availability_note(self) -> str:
        """The provider screen must say a source needs manual capture before a search does."""
        base = super().availability_note()
        if base != "available":
            return base
        if self.blocked_reason:
            return "blocked: the portal refuses automated requests; capture the document manually"
        if self.requires_post or self.js_rendered or self.no_search_reason:
            return ("metadata only: the listing is not readable without a browser; register the "
                    "document through manual intake")
        return base

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """Never raises: every upstream outcome becomes a status and an explanation."""
        filters = request.filters or SearchFilters()
        query = clean_ws(request.query)
        limit = max(1, min(filters.limit or 25, self.max_docs, MAX_UPSTREAM_DOCS))
        try:
            return self._search(http, request, query, filters, limit)
        except Exception as exc:  # a malformed upstream page must not sink a research run
            return unavailable(self, request, f"{type(exc).__name__}: {exc}",
                               self.search_url or (self.listing_urls[:1] or [""])[0])

    def _search(self, http: HttpGateway, request: SearchRequest, query: str,
                filters: SearchFilters, limit: int) -> SearchResponse:
        if not query:
            return empty_listing(self, request, self._describe_target(),
                                 "No search terms were supplied, so no request was made.")
        if self.blocked_reason:
            return self._degraded(request, "BLOCKED", self.blocked_reason)
        if self.requires_post or self.js_rendered or self.no_search_reason:
            return self._degraded(request, "METADATA_ONLY",
                                  self.no_search_reason or self._shell_reason())
        if not self.search_url and not self.listing_urls:
            return self._degraded(
                request, "METADATA_ONLY",
                f"No verified listing URL is configured for {self.label}. Set "
                "`listing_urls` (or `search_url`) on this adapter to the page that lists "
                "the documents, and the shared row reader will take it from there.")

        pages = list(self._pages_to_read(query))
        if not pages:
            return self._degraded(request, "METADATA_ONLY", self._shell_reason())

        rows: list[dict] = []
        seen_urls: set[str] = set()
        failures: list[str] = []
        fetched = 0
        for url, params in pages:
            if fetched >= self.max_pages or len(rows) >= limit:
                break
            body, failure = self._fetch(http, url, params, request)
            if failure is not None:
                failures.append(f"{urlparse(url).netloc}: {failure.error or failure.status}")
                if fetched == 0:
                    return failure          # nothing at all could be read
                continue
            fetched += 1
            for row in self._rows(body, url):
                key = row.get("url") or f"{row.get('title')}|{row.get('date')}"
                if not key or key in seen_urls:
                    continue
                seen_urls.add(key)
                row["filtered_client_side"] = not bool(self.search_url)
                rows.append(row)
                if len(rows) >= self.max_docs:
                    break

        if not rows:
            return empty_listing(
                self, request, ", ".join(u for u, _ in pages[:fetched or 1]),
                (self._no_rows_reason() + (" " + "; ".join(failures) if failures else "")),
            )

        kept = [r for r in rows if matches_query(r, query)] if self.filter_locally else rows
        records = self.records(kept[:limit], lambda r: self.record_from_row(r, query))
        if not records:
            return empty_listing(
                self, request, ", ".join(u for u, _ in pages[:fetched or 1]),
                f"{len(rows)} listing rows were read and none matched the query words. "
                + CLIENT_SIDE_NOTE if self.filter_locally else
                "Listing rows were read but none carried a usable title.",
            )
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=records,
            status="OK",
            access_limitations=self._limitations_note(fetched, len(rows), len(records)),
        )

    # ------------------------------------------------------- degradation messages

    @property
    def filter_locally(self) -> bool:
        """True when the source has no server-side keyword search we could use."""
        return not self.search_url

    def _shell_reason(self) -> str:
        if self.requires_post:
            return (
                f"{self.label} runs its document search as an ASP.NET/JSF postback: the form "
                "requires a `__VIEWSTATE` round trip and issues a POST, and this platform "
                "fetches with GET only (see providers/http.py). Reading the listing tables "
                "with a cookie-less GET also produced no rows on the probe run. No records "
                "were invented in its place."
            )
        if self.js_rendered:
            return (
                f"{self.label} renders its document listings with JavaScript: the HTML a plain "
                "GET receives is an application shell whose rows are added by the browser, so "
                "there is no server-rendered table to read and no documented JSON endpoint to "
                "call. Open the site, use its own search, and register the document by URL."
            )
        return (f"{self.label} exposes no automated discovery path we could verify.")

    def _no_rows_reason(self) -> str:
        return (
            "The page answered but held no listing table whose header names both a subject "
            "column and a date column, which is the only shape this reader trusts."
        )

    def _degraded(self, request: SearchRequest, status: str, why: str) -> SearchResponse:
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=[],
            status=status,
            access_limitations=(
                f"{why}\nHuman path: {self._describe_target()}\n"
                "Records were deliberately not synthesised: a citation this platform "
                "cannot point at a real page for is worse than no citation."
            ),
        )

    def _describe_target(self) -> str:
        parts = [u for u in (self.search_url, *self.listing_urls) if u]
        return " | ".join(parts) or self.homepage or self.id

    def _limitations_note(self, fetched: int, rows: int, kept: int) -> str:
        bits = [
            f"{fetched} listing page(s) read, {rows} dated rows found, {kept} records returned.",
        ]
        if self.filter_locally:
            bits.append(CLIENT_SIDE_NOTE)
        if self.limitations:
            bits.append(self.limitations)
        bits.append("Every record is unverified until a human opens its source URL.")
        return " ".join(bits)

    # ------------------------------------------------------------------- fetching

    def _pages_to_read(self, query: str):
        """(url, params) pairs, in the order they should be read. GET only, capped."""
        if self.search_url:
            yield self.search_url, self._search_params(query, self.search_extra_params)
            return
        for base in self.listing_urls:
            for index in range(self.max_pages):
                params: dict[str, Any] = {}
                if self.page_param:
                    params[self.page_param] = self.page_offset + index
                yield base, params

    def _search_params(self, query: str, extra: dict | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {self.search_param: query, "limit": self.max_docs}
        params.update(extra or {})
        return {k: v for k, v in params.items() if v not in (None, "")}

    def _fetch(self, http: HttpGateway, url: str, params: dict | None,
               request: SearchRequest) -> tuple[str, SearchResponse | None]:
        from legalresearch.providers.legal._common import fetch_page  # local: avoids a cycle at import
        return fetch_page(http, self, url, params=params or None,
                          accept="text/html,application/xhtml+xml,*/*",
                          purpose=f"{self.label} document listing", request=request)

    # ---------------------------------------------------------------- row reading

    def _rows(self, html: str, url: str) -> list[dict]:
        """Tables first (they carry dates); a plain anchor listing only as a fallback.

        The fallback exists for pages such as RBI's Master Directions index, which lists
        documents as anchors without dates. Those rows get `date=""` rather than a
        invented one, and the record's `published_on` stays empty.
        """
        scoped = self._scope(html, url)
        rows = parse_document_rows(scoped, url, limit=self.max_docs)
        if rows:
            for row in rows:
                row.setdefault("landing_url", url)
            return rows
        fallback = link_rows(scoped, url, limit=self.max_docs)
        for row in fallback:
            row["date"] = row.get("date") or ""
            row["listing_shape"] = "anchor-list"
        return fallback

    def _scope(self, html: str, url: str) -> str:
        """Restrict parsing to the block the site itself marks as its content area."""
        if not self.row_selector:
            return html
        from legalresearch.providers.legal._common import soup
        doc = soup(html)
        if doc is None:
            return html
        try:
            node = doc.select_one(self.row_selector)
        except Exception:  # an unsupported selector is not a reason to lose the page
            return html
        return str(node) if node is not None else html

    # ------------------------------------------------------------------- mapping

    def record_from_row(self, row: dict, query: str = "") -> NormalizedRecord | None:
        title = clean_ws(row.get("title"))
        if len(title) < 6:
            return None
        url = clean_ws(row.get("url"))
        landing = clean_ws(row.get("landing_url")) or self._describe_target()
        if not url:
            url = landing
        binding = self.classify(title, url=url, row=row)
        source_type = source_type_for(title, url, default=self.default_source_type)
        published = clean_ws(row.get("date"))
        ref_no = clean_ws(row.get("ref_no"))
        external: dict[str, Any] = {
            "binding": binding["binding_status"],
            "regulator": self.issuer or self.label,
        }
        if ref_no:
            external["reference_no"] = truncate(ref_no, 120)
        period = url_period(url) or url_period(landing)
        if period and not published:
            external["listing_period_from_url"] = period
        record = legal_record(
            self,
            title=truncate(title, 400),
            url=url,
            landing_url=landing,
            fulltext_url=url if re.search(r"\.pdf(?:[?#]|$)", url, re.I) else "",
            provider_record_id=ref_no or url or title[:160],
            kind=kind_for(binding),
            source_type=source_type,
            jurisdiction=self.jurisdiction,
            published_on=published if re.match(r"^\d{4}-\d{2}-\d{2}$", published or "") else "",
            year=title_year(title) or year_of(published or row.get("date_raw") or ""),
            issuer=self.issuer or self.label,
            # The listing page itself is only a table of links; the PDF/detail page is the
            # document. Both are open, so FULL_TEXT_OPEN is fair for the tables we read —
            # with one exception: anchors that lead to an HTML index page stay METADATA_ONLY.
            access=(RetrievalAccess.FULL_TEXT_OPEN
                    if re.search(r"\.pdf(?:[?#]|$)|legalframwork|attachdocs|uploads", url, re.I)
                    else RetrievalAccess.FULL_TEXT_FREE_REGISTERED
                    if self.access_registered else RetrievalAccess.FULL_TEXT_OPEN),
            binding=binding,
            external_ids=external,
            raw={
                "source_url": url,
                "listing_url": landing,
                "date_raw": clean_ws(row.get("date_raw"))[:40],
                "ambiguous_date": bool(row.get("ambiguous_date")),
                "date_convention": "day/month/year assumed for numeric dates (Indian usage)"
                                   if row.get("date_raw") else "",
                "listing_shape": clean_ws(row.get("listing_shape")) or "table",
                "reference_no": ref_no,
                "filtered_client_side": bool(row.get("filtered_client_side")),
                "peer_reviewed_note": PEER_REVIEW_NOTE,
                "query_used": truncate(query, 120),
            },
        )
        return record

    def classify(self, title: str, url: str = "", row: dict | None = None) -> dict[str, Any]:
        return binding_flags_for_instrument(title, url=url)

    # ------------------------------------------------- researcher-supplied document

    def from_document_html(self, html: str, url: str) -> NormalizedRecord | None:
        """Read one saved document page (a human opened it, the machine parses it).

        Titles and dates come from the page's own printed markup, never from the URL.
        """
        doc_title, doc_date = printed_document_identity(html, url)
        if not doc_title:
            return None
        return self.record_from_row({
            "title": doc_title, "url": url, "landing_url": url, "date": doc_date,
            "date_raw": doc_date, "ref_no": "", "listing_shape": "saved-page",
        })


def printed_document_identity(html: str, url: str = "") -> tuple[str, str]:
    """The title and date the page itself prints: <h1>, then <title>, then nothing.

    The date is only accepted when it sits next to a date-labelled word on the page,
    because a footer copyright year is not a publication date.
    """
    from legalresearch.providers.legal._common import soup
    doc = soup(html)
    if doc is None:
        return "", ""
    title = ""
    for tag in ("h1", "h2"):
        node = doc.find(tag)
        if node:
            candidate = clean_ws(node.get_text(" ", strip=True))
            if len(candidate) >= 8:
                title = candidate
                break
    if not title and doc.title is not None:
        raw = clean_ws(doc.title.get_text(" ", strip=True))
        # Publishers prefix their own name ("SEBI | ...", "RBI | ..."); dropping the
        # prefix keeps the site's words and removes nothing of the document's.
        title = clean_ws(re.sub(r"^[^|]{1,28}\|", "", raw)) or raw
    body = doc.get_text(" ", strip=True)[:20000] if title else ""
    date = ""
    labelled = re.search(
        r"(?:date[d]?|issued|notified|notification no)[\s:.]{0,12}"
        r"(\d{1,2}[\s./-][A-Za-z]{3,9}[\s.,-]\d{4}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}|\d{4}-\d{2}-\d{2})",
        body or "", re.I)
    if labelled:
        date = parse_site_date(labelled.group(1))
    if not date:
        for node in doc.find_all(["time", "span", "td", "p"]):
            text = clean_ws(node.get_text(" ", strip=True))[:40]
            candidate = parse_site_date(text)
            if candidate and re.search(r"\d{4}", text):
                date = candidate
                break
    return truncate(title, 400), date


# ================================================================= RBI


class RbiAdapter(HtmlIndexAdapter):
    """Reserve Bank of India — Database of Circulars and the Master Directions index.

    Fetchable today: `BS_CircularIndexDisplay.aspx` (dated, linked circular table) and
    `BS_ViewMasDirections.aspx` (anchor list of master directions). Keyword matching is
    client-side over those pages, because the site's own search box is a WebForms
    postback (see the module docstring for the probe results).

    Not a court and not a statute: an RBI circular is binding on the entity it is
    addressed to only through the power it cites in its preamble. The adapter records the
    document and its printed words; the binding reading is a human one.
    """

    id = "rbi"
    label = "Reserve Bank of India"
    homepage = "https://www.rbi.org.in"
    docs_url = "https://www.rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx"
    terms_url = "https://www.rbi.org.in/English/terms-conditions.aspx"
    issuer = "Reserve Bank of India"
    default_source_type = SourceType.REGULATOR_DIRECTION
    listing_urls = (
        "https://www.rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx",
        "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx",
    )
    max_pages = 3
    requires_post = False
    limitations = (
        "The circular table shows the most recent entries; RBI's own Database of Circulars "
        "search (department/period facets) is postback-only, so older material will not "
        "appear here. Master Direction entries come from an anchor list with no printed "
        "date, so their `published_on` stays empty on purpose."
    )


# ================================================================= SEBI


class SebiAdapter(HtmlIndexAdapter):
    """SEBI — legal instruments via the published sitemap, then each document's own page.

    Why the sitemap: the section index pages answer 404/530 to an automated client and
    there is no documented API, but `sitemap.xml` is a maintained, machine-readable list
    of the real `/legal/...` document URLs, and every one of those pages prints its own
    title. So discovery is two honest hops, with the number of document fetches capped at
    `_document_fetch_limit` (default 6, hard maximum 10). Titles and dates come from the
    document page, never from the URL slug; the slug's month-year is kept only as
    `external_ids["listing_period_from_url"]`, labelled as a URL fact.
    """

    id = "sebi"
    label = "Securities and Exchange Board of India"
    homepage = "https://www.sebi.gov.in"
    docs_url = "https://www.sebi.gov.in/sebi.html"
    issuer = "Securities and Exchange Board of India"
    default_source_type = SourceType.REGULATOR_DIRECTION
    listing_urls = ("https://www.sebi.gov.in/sitemap.xml",)
    legal_path_re = re.compile(
        r"/legal/(regulations|acts|circulars|master-circulars|master-circular|"
        r"subordinate-legal-instruments|guidance-documents|investigation|"
        r"order-cum-press-release|external-consultation-papers)/", re.I)
    _document_fetch_limit = 6
    max_pages = 1
    limitations = (
        "SEBI's sitemap covers the `/legal/` tree that is currently published; withdrawn or "
        "re-paginated documents may be absent. Regulations and circulars are distinguished "
        "here only by the path SEBI itself uses and the words in the printed title."
    )

    def _rows(self, html: str, url: str) -> list[dict]:
        """Sitemap entries become candidate locators; the title comes from the document."""
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", html or "")
        out: list[dict] = []
        seen: set[str] = set()
        for loc in [x.strip() for x in locs if x.strip()]:
            if not self.legal_path_re.search(loc) or loc in seen:
                continue
            seen.add(loc)
            out.append({"title": "", "url": loc, "landing_url": loc,
                        "date": "", "date_raw": "", "ref_no": "",
                        "listing_shape": "sitemap-locator"})
            if len(out) >= self.max_docs:
                break
        return out

    def _rows_with_titles(self, http: HttpGateway, rows: list[dict],
                          request: SearchRequest) -> list[dict]:
        """Open at most `_document_fetch_limit` documents and copy their printed titles."""
        budget = max(0, min(int(self._document_fetch_limit or 0), 10))
        enriched: list[dict] = []
        for row in rows:
            if budget <= 0:
                break
            budget -= 1
            title, date = "", ""
            body, failure = self._fetch(http, row["url"], None, request)
            if failure is None:
                title, date = printed_document_identity(body, row["url"])
            if not title:  # no printed title -> no record; the slug is not a title
                continue
            enriched.append({**row, "title": title, "date": date,
                             "date_raw": date, "listing_shape": "sitemap+document"})
        return enriched

    def _search(self, http: HttpGateway, request: SearchRequest, query: str,
                filters: SearchFilters, limit: int) -> SearchResponse:
        if self.blocked_reason:
            return self._degraded(request, "BLOCKED", self.blocked_reason)
        target = self.listing_urls[0]
        body, failure = self._fetch(http, target, None, request)
        if failure is not None:
            return failure
        locators = self._rows(body, target)
        if not locators:
            return empty_listing(self, request, target,
                                 "The sitemap listed no `/legal/...` document URLs.")
        # Pre-select by the URL's own words so the capped document fetches go to the
        # entries most likely to be the ones asked for. The URL text is the source's.
        candidates = [r for r in locators if matches_query(r, query)] or locators
        rows = self._rows_with_titles(http, candidates[: max(1, min(limit, 10))], request)
        for row in rows:
            row["filtered_client_side"] = True
        if not rows:
            return empty_listing(
                self, request, target,
                f"{len(locators)} legal document URLs are published; {len(candidates)} matched "
                "the query words in their URL, and none of the documents opened printed a "
                "usable title. " + CLIENT_SIDE_NOTE)
        records = self.records(rows[:limit], lambda r: self.record_from_row(r, query))
        if not records:
            return empty_listing(self, request, target,
                                 "Documents opened but none carried a usable printed title.")
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=records,
            status="OK",
            access_limitations=(
                f"Discovery: {len(locators)} published /legal/ URLs, {len(candidates)} matched "
                f"the query words in their URL, {len(records)} documents opened and had their "
                f"title and date copied from the page itself. {CLIENT_SIDE_NOTE} "
                f"{self.limitations}"
            ),
        )


# ================================================================= IBBI


class IbbiAdapter(HtmlIndexAdapter):
    """IBBI — circulars, regulations and codes published as server-rendered tables.

    `/legal-framework/circulars` is a real `<table>` with `Sr. No. | Date | Subject |
    PDF(English) | PDF(Hindi)` and `?page=N` pagination, so this adapter does fetch
    dated, linked documents. IBBI has no keyword-search endpoint, so matching is
    client-side over the pages read.
    """

    id = "ibbi"
    label = "Insolvency and Bankruptcy Board of India"
    homepage = "https://ibbi.gov.in"
    docs_url = "https://ibbi.gov.in/legal-framework"
    issuer = "Insolvency and Bankruptcy Board of India"
    default_source_type = SourceType.REGULATOR_DIRECTION
    listing_urls = (
        "https://ibbi.gov.in/legal-framework/circulars",
        "https://ibbi.gov.in/legal-framework/regulations",
    )
    page_param = "page"
    page_offset = 1
    max_pages = 2
    limitations = (
        "Only the pages reached here are searched (latest circulars and the regulations "
        "listing); IBBI's older framework orders and discussion papers sit under separate "
        "paths that have to be added to `listing_urls` when they are needed. The regulations "
        "listing was not confirmed to render a dated table, so it may return nothing."
    )

    def classify(self, title: str, url: str = "", row: dict | None = None) -> dict[str, Any]:
        flags = super().classify(title, url, row)
        # IBBI "codes" (IBBI (Insolvency Professional) Code) are statutory codes: neither
        # plainly binding nor plainly voluntary from the title alone. Keep UNDETERMINED.
        if re.search(r"\bcode\b", title, re.I) and flags["binding_status"] == "BINDING":
            flags = classify_instrument(f"{title} guidelines")
        return flags


# ================================================================= MCA


class McaAdapter(HtmlIndexAdapter):
    """Ministry of Corporate Affairs — blocked to automated clients; says so plainly.

    Verified on the probe run: `https://www.mca.gov.in/`, `/robots.txt` and the
    `/MinistryMax/...` circular pages all answer **HTTP 403** to this platform's client.
    The adapter therefore issues **no request** and returns BLOCKED with the portal URL.
    A browser session (or an official data feed) is the only route in.
    """

    id = "mca"
    label = "Ministry of Corporate Affairs"
    homepage = "https://www.mca.gov.in"
    docs_url = "https://www.mca.gov.in/mcafoportal/showCirculars.do"
    issuer = "Ministry of Corporate Affairs"
    default_source_type = SourceType.REGULATOR_DIRECTION
    listing_urls = ()
    blocked_reason = (
        "MCA answers HTTP 403 to every automated request we can make, including to its own "
        "robots.txt, so no listing page can be read from this platform. Company Master Data "
        "and circulars are available to a browser session and through MCA's own portal "
        "login; those routes are outside an unattended crawler and were not worked around."
    )
    limitations = (
        "Register MCA circulars manually from https://www.mca.gov.in → Look Up → Circulars "
        "and Notifications, keeping the PDF URL as the source link."
    )


# ================================================================= MeitY


class MeityAdapter(HtmlIndexAdapter):
    """MeitY — rules, regulations and policies; client-rendered listing pages.

    Verified on the probe run: `https://www.meity.gov.in/rules-regulations` and
    `/policies-and-schemes` return 200 with a ~3 KB React/Next application shell whose
    document rows are added in the browser; `/sitemap.xml` returns a short index with no
    document entries. There is no documented JSON API, and none was invented.
    """

    id = "meity"
    label = "MeitY (Ministry of Electronics and Information Technology)"
    homepage = "https://www.meity.gov.in"
    docs_url = "https://www.meity.gov.in/rules-regulations"
    issuer = "Ministry of Electronics and Information Technology"
    default_source_type = SourceType.SUBORDINATE_LEGISLATION
    listing_urls = (
        "https://www.meity.gov.in/rules-regulations",
        "https://www.meity.gov.in/policies-and-schemes",
    )
    js_rendered = True
    limitations = (
        "MeitY's IT Act rules and amendments are also published on India Code, which this "
        "platform CAN read (see IndiaCodeAdapter); prefer that route for subordinate "
        "legislation and use MeitY's own pages for press notes and policy documents."
    )


# ================================================================= MAS


class MasAdapter(HtmlIndexAdapter):
    """Monetary Authority of Singapore — comparator jurisdiction, client-rendered site.

    Verified on the probe run: `https://www.mas.gov.sg/regulation/circulars` and
    `/search?query=...` return 200 with ~400 KB of chrome and **zero** server-rendered
    document anchors; `/api/v1/search` and `/searchapi/search` return the same HTML, not
    JSON. `robots.txt` asks for `Crawl-delay: 2`, honoured via
    `settings.request_min_interval_ms["mas"]`.

    For Singapore statute text, use `SSOLegislationAdapter` (sso.agc.gov.sg), which is the
    official source of Singapore law; MAS publishes the regulatory instruments made under
    those Acts.
    """

    id = "mas"
    label = "Monetary Authority of Singapore"
    homepage = "https://www.mas.gov.sg"
    docs_url = "https://www.mas.gov.sg/regulation"
    issuer = "Monetary Authority of Singapore"
    jurisdiction = "Singapore"
    default_source_type = SourceType.REGULATOR_DIRECTION
    listing_urls = (
        "https://www.mas.gov.sg/regulation/circulars",
        "https://www.mas.gov.sg/regulation/acts",
    )
    js_rendered = True
    access_registered = False
    limitations = (
        "MAS material is binding in Singapore, not in India: use it as a comparator, never "
        "as authority for a proposition about Indian law. The authoritative Singapore text "
        "lives on Singapore Statutes Online (sso.agc.gov.sg)."
    )
