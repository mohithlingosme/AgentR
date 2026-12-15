"""Singapore Statutes Online adapter — foreign statute discovery, currently blocked.

WHY THIS SOURCE IS HERE
  A paper on algorithmic accountability that discusses the Singapore Personal Data Protection
  Act, or the Model AI Governance Framework, needs the Singapore text from Singapore's own
  publisher (Singapore Statutes Online, run by the Singapore Law Report / Ministry of Law's
  Supreme Court and Attorney-General's Chambers editorial office) — not from a mirror and not
  from memory. This adapter is a *foreign* source: a Singapore statute is not Indian law and
  is never a comparator that an Indian court is bound to follow. That caveat rides on every
  record.

WHAT WAS PROBED (2026-12-11, this workstation, project User-Agent, one request per URL)

  GET https://sso.agc.gov.sg/                          -> **HTTP 403**
  GET https://sso.agc.gov.sg/Act/PCA1971               -> **HTTP 403**
  GET https://sso.agc.gov.sg/AdvanceSearch?...&SearchTerm=data+protection
                                                       -> **HTTP 403**
  GET https://sso.agc.gov.sg/Singapore-Laws-Announcement -> **HTTP 403**
  GET https://sso.agc.gov.sg/robots.txt                -> **HTTP 403**
  Every response was the same 919-byte CloudFront error document:
      ``<TITLE>ERROR: The request could not be satisfied</TITLE>`` / ``<H1>403 ERROR</H1>`` /
      "Request blocked. We can't connect to the server for this app or website at this time."
  The `Server: CloudFront` header and the wording place the refusal at the CDN edge: the
  block is on the *client/network* (region or bot rules), not a robots.txt instruction. The
  site's own robots file could not be read, so ``http.py``'s documented "unreadable
  robots.txt -> proceed cautiously" branch is what applies; this adapter never attempts a
  workaround for a rule that *is* readable, and it does not rotate user agents or retry.

  Consequence: nothing about a Singapore statute could be observed through this client. That is
  a reachability finding, not a legal finding — the portal plainly works in a browser.

WHAT THIS ADAPTER DOES
  * ``search()`` re-attempts two documented URLs (the Act landing page and the advanced-search
    URL) so the answer comes from this run, not from an assumption, and returns
    ``status="BLOCKED"`` with the observed HTTP 403. Zero records. **A block is never reported
    as "no such law"** — that distinction is the whole point of the status vocabulary.
  * If the block is ever lifted (different network, allow-listed client, or the publisher
    offering an API), the same code path parses rows and produces records; the maintainer only
    edits ``LISTING_URLS`` / ``SEARCH_URL`` below.
  * ``record_from_saved_page(html, url)`` is the supported intake path today: the researcher
    saves the page, the machine copies only what the page prints.

MAINTAINER KNOBS
  ``LISTING_URLS``  pages that enumerate legislation (tried in order, GET only, capped)
  ``SEARCH_URL``    set only if a GET-able keyword-search route is verified; the platform has
                    no POST support, so a POST-only route cannot be driven from here
  ``ROW_SELECTOR``  optional CSS selector scoping the row scan to the content block
  ``SEARCH_EXTRA_PARAMS`` extra query params the route needs (e.g. ``{"Jurisdiction": "SL"}"``
"""
from __future__ import annotations

import re
from typing import Any

from legalresearch.domain.enums import CostClass, ProviderId, SourceType
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway
from legalresearch.providers.legal._common import (
    binding_flags_for_instrument, empty_listing, fetch_page, kind_for, legal_record,
    link_rows, parse_document_rows, parse_site_date, response, source_type_for, title_of,
    title_year, year_of,
)

SITE = "https://sso.agc.gov.sg"

#: Verified 403 on 2026-12-11. Kept as fetch targets so the block is observed each run rather
#: than asserted from a docstring, and so a lifted block starts working with no code change.
LISTING_URLS: tuple[str, ...] = (
    f"{SITE}/Legislation",          # index of Principal Acts / Subsidiary Legislation
    f"{SITE}/AdvanceSearch",        # the site's own search page (GET form of it)
)
#: Empty until a GET-able keyword route is verified. `search_param` is what it would use.
SEARCH_URL = ""
SEARCH_PARAM = "SearchTerm"
SEARCH_EXTRA_PARAMS: dict[str, Any] = {"Jurisdiction": "SL"}
ROW_SELECTOR = ""                   # e.g. "#searchResultTable" once a real listing is visible

MAX_PAGES = 2
MAX_RECORDS = 25

BLOCK_REASON = (
    "Singapore Statutes Online refuses this client at its CDN edge. Verified on 2026-12-11: "
    "GET / , /Act/PCA1971 , /AdvanceSearch , /Singapore-Laws-Announcement and even /robots.txt "
    "all return the same CloudFront 919-byte document — \"403 ERROR / The request could not be "
    "satisfied / Request blocked\". The refusal is a network/bot rule at the edge, so there is "
    "nothing for a parser to read; no records were invented, and the block is reported as "
    "BLOCKED rather than as an empty result set, because 'we could not reach it' and 'the law "
    "does not exist' are different claims."
)

FOREIGN_NOTE = (
    "Singapore legislation. It is not a source of Indian law and carries no weight before an "
    "Indian court; treat it as comparator material and cite the section as printed on SSO."
)

_SSO_ID_RE = re.compile(r"/(Act|SL)/([A-Za-z]{2,10}\d{4})", re.I)


class SsoLegislationAdapter(ProviderAdapter):
    """Principal Acts and Subsidiary Legislation from Singapore Statutes Online."""

    id = "sso_legislation"
    label = "Singapore Statutes Online"
    provider_id = ProviderId.SSOLEG
    cost_class = CostClass.FREE
    jurisdiction = "Singapore"
    issuer = "Singapore Statutes Online (Supreme Court and Attorney-General's Chambers)"
    homepage = SITE
    docs_url = f"{SITE}/Help"
    terms_url = f"{SITE}/Terms-of-Use"
    default_source_type = SourceType.STATUTE
    capabilities = {"keyword_search", "title_search", "statute_link_intake"}
    requires_key = False
    default_enabled = True

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """Never raises. A blocked portal is reported as blocked, with the evidence."""
        filters = request.filters or SearchFilters()
        query = clean_ws(request.query) or clean_ws(filters.title)
        limit = max(1, min(filters.limit or MAX_RECORDS, MAX_RECORDS))
        if not query:
            return empty_listing(self, request, LISTING_URLS[0],
                                 "No search terms were supplied, so no request was made.")
        try:
            return self._search(http, request, query, filters, limit)
        except Exception as exc:
            return response(
                self, request, status="ERROR",
                error=f"{type(exc).__name__}: {clean_ws(str(exc))[:200]}",
                why="The SSO response could not be read, so no records were taken from it.")

    def _search(self, http: HttpGateway, request: SearchRequest, query: str,
                filters: SearchFilters, limit: int) -> SearchResponse:
        attempts: list[dict[str, str]] = []
        records: list[NormalizedRecord] = []
        targets = self._targets(query)
        for url, params in targets[:MAX_PAGES]:
            body, failure = fetch_page(
                http, self, url, params=params, request=request,
                accept="text/html,application/xhtml+xml,*/*",
                purpose=f"SSO legislation listing: {url[len(SITE):][:60] or '/'}")
            if failure is not None:
                attempts.append({"url": url, "outcome": failure.status,
                                 "why": clean_ws(failure.error or failure.access_limitations)[:180]})
                continue
            rows = parse_document_rows(body, url, limit=limit) or link_rows(body, url, limit=limit)
            for row in rows:
                record = self._record_from_row(row, url, query)
                if record is not None:
                    records.append(record)
            attempts.append({"url": url, "outcome": "ROWS" if rows else "NO_ROWS",
                             "why": f"{len(rows)} rows read"})
            if records:
                break
        records = self._apply_filters(records, filters, limit)
        note = self._note(attempts)
        if records:
            return SearchResponse(provider=self.id, query_text=request.query,
                                  records=records, status="OK", access_limitations=note)
        blocked = next((a for a in attempts if a["outcome"] == "BLOCKED"), None)
        if blocked is not None:
            return response(self, request, status="BLOCKED",
                            error=f"{blocked['url']}: {blocked['why']}"[:300],
                            why=f"{BLOCK_REASON}\n{note}")
        if any(a["outcome"] == "ROWS" for a in attempts):
            return empty_listing(self, request, attempts[0]["url"], note)
        return response(self, request, status="METADATA_ONLY", why=note)

    @staticmethod
    def _targets(query: str) -> list[tuple[str, dict[str, Any]]]:
        """GET-able targets, server-side search first when one is configured."""
        if SEARCH_URL:
            params: dict[str, Any] = {SEARCH_PARAM: query, "pageSize": MAX_RECORDS}
            params.update(SEARCH_EXTRA_PARAMS)
            return [(SEARCH_URL, params)]
        return [(url, dict(SEARCH_EXTRA_PARAMS)) for url in LISTING_URLS]

    def _apply_filters(self, records: list[NormalizedRecord], filters: SearchFilters,
                       limit: int) -> list[NormalizedRecord]:
        out = records
        if filters.year_from:
            out = [r for r in out if (r.year or 0) >= filters.year_from]
        if filters.year_to:
            out = [r for r in out if (r.year or 9999) <= filters.year_to]
        needle = clean_ws(filters.title).lower()
        if needle:
            out = [r for r in out if needle in r.title.lower()]
        return out[:limit]

    # ------------------------------------------------------------------- mapping

    def _record_from_row(self, row: dict, listing: str, query: str) -> NormalizedRecord | None:
        title = clean_ws(row.get("title"))
        if len(title) < 6:
            return None
        url = clean_ws(row.get("url")) or clean_ws(row.get("landing_url")) or listing
        if not url.startswith("http"):
            return None          # every record must be openable by a human
        landing = clean_ws(row.get("landing_url")) or url
        printed = clean_ws(row.get("date"))
        published = printed if re.match(r"^\d{4}-\d{2}-\d{2}$", printed) else ""
        binding = binding_flags_for_instrument(title, url=url)
        sso_id = _SSO_ID_RE.search(url)
        source_type = source_type_for(title, url, default=SourceType.STATUTE)
        if "subsidiary" in f"{title} {url}".lower():
            source_type = SourceType.SUBORDINATE_LEGISLATION
        return legal_record(
            self,
            title=truncate(title, 400),
            url=url,
            landing_url=landing,
            provider_record_id=(f"{sso_id.group(1).upper()}:{sso_id.group(2)}"
                                if sso_id else url),
            kind=kind_for(binding),
            source_type=source_type,
            jurisdiction=self.jurisdiction,
            published_on=published,
            year=title_year(title) or year_of(published or clean_ws(row.get("date_raw"))),
            issuer=self.issuer,
            binding=binding,
            external_ids={"binding": binding["binding_status"],
                          "foreign_comparator": FOREIGN_NOTE},
            raw={"source_url": url, "listing_url": listing,
                 "date_printed": clean_ws(row.get("date_raw"))[:40],
                 "ambiguous_date": bool(row.get("ambiguous_date")),
                 "requires_post_filter": not bool(SEARCH_URL),
                 "query_used": truncate(query, 120),
                 "peer_reviewed_note": "Legislation is not peer reviewed; the field is empty.",
                 "proves": "that SSO lists this instrument at this URL under this title. "
                           "Currency of a version on SSO is a separate look."},
        )

    def record_from_saved_page(self, html: str, url: str) -> NormalizedRecord | None:
        """Intake for a page the researcher saved from a browser.

        Reads only the page's own printed heading and a date sitting next to a date word; the
        SSO short name (``PCA 1971``) comes from the URL that SSO itself minted.
        """
        title = clean_ws(title_of(html)) or clean_ws(re.sub(r"<[^>]+>", " ", html or ""))[:200]
        title = truncate(re.sub(r"\s*\|\s*Singapore Statutes Online.*$", "", title, flags=re.I), 400)
        if len(title) < 8 or not url.startswith("http"):
            return None
        printed = ""
        match = re.search(r"(?:date[d]?|amended|commencement)[\s:.]{0,12}"
                          r"(\d{1,2}[\s./-][A-Za-z]{3,9}[\s.,-]\d{4}|\d{4}-\d{2}-\d{2})",
                          re.sub(r"<[^>]+>", " ", html or ""), re.I)
        if match:
            printed = parse_site_date(match.group(1))
        row = {"title": title, "url": url, "landing_url": url, "date": printed,
               "date_raw": printed}
        record = self._record_from_row(row, url, "")
        if record is not None:
            record.raw["intake"] = "researcher-saved page"
        return record

    # ------------------------------------------------------------------ messages

    def _note(self, attempts: list[dict[str, str]]) -> str:
        lines = "\n".join(f"  - {a['url']} -> {a['outcome']}: {a['why']}" for a in attempts)
        return (
            f"Requests attempted: {len(attempts)} (GET only, capped at {MAX_PAGES}).\n{lines}\n"
            f"Human path: {SITE} — search there, save the section page, and register it with "
            f"record_from_saved_page(). {FOREIGN_NOTE} Records are metadata until a human opens "
            "the SSO page and checks the version date and any commencement note."
        )

    def availability_note(self) -> str:
        if self.settings.offline_mode:
            return "disabled: offline mode"
        if not self.is_enabled():
            return "disabled by configuration (enable_sso_legislation = False)"
        return ("enabled but blocked: the CDN returns 403 to this client for every path, "
                "including /robots.txt (verified 2026-12-11) — searches are answered with a "
                "documented BLOCKED status and no records")
