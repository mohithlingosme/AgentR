"""CourtListener / RECAP adapter — US federal decisions, for comparator research only.

CourtListener (Free Law Project) indexes PACER dockets and US court opinions behind a
documented REST API. In this platform it is the *comparator* source: good for a paper that
wants to say "the US position is X", worthless for establishing what Indian law is. Every
record it emits therefore carries the non-binding caveat on the record itself, because the
failure mode this project cares about most is a foreign decision quietly becoming authority.

WHAT THIS PROBE ACTUALLY SAW (2026-12-11, from this workstation, platform User-Agent):

  GET https://www.courtlistener.com/api/rest/v4/search/?type=o&q=arbitration&court=scotus&count=3
      -> **HTTP 401**, ``application/json``:
         ``{"detail":"Authentication credentials were not provided."}``
      The endpoint exists and speaks JSON, but it refused an anonymous caller. A free token
      (account -> "Tokens & Applications") is therefore required *in practice*, even though
      this adapter is written keyless-first and does not demand one.
  GET https://www.courtlistener.com/robots.txt
      -> **HTTP 403**, a CloudFront "The request could not be satisfied / Request blocked" page.
      No readable robots file for this client, so ``http.py``'s documented "unreadable
      robots.txt -> proceed cautiously" branch applies. Nothing here bypasses a rule that *is*
      readable.

NOT VERIFIED — SO NOTHING HERE CLAIMS IT:
  * **No 2xx body was ever observed.** The result envelope and every field name in
    ``to_record`` are the documented v4 shapes, not captured ones. The mapper therefore reads
    several spellings, takes only a value literally present, and yields no record rather than
    guessing. Each record carries ``raw["field_names_verified_live"] = False`` so a reader can
    see the provenance of that uncertainty. The tests exercise it against a hand-authored
    fixture that mimics the documented shape; that fixture is not captured traffic.
  * ``page_size``, ``order_by`` and ``page`` are documented v4 search parameters. The server
    neither accepted nor rejected them here, because it refused authentication first.
  * Rate limits: CourtListener publishes account-tier dependent limits and asks clients to
    stay around one request per second. **The precise free-tier figures were not verified by
    this probe and are deliberately not restated here as numbers.** What was verified is that
    keyless ``/search/`` returns 401, so on 2026-12-11 there was no keyless rate to observe at
    all. Throttling in any case comes from the gateway's
    ``settings.request_min_interval_ms["courtlistener"]`` (1200 ms), not from anything assumed
    in this file.

Registered disabled by default (``default_enabled = False``; config
``enable_courtlistener = False``): it is off-jurisdiction for the platform's main use and needs
a token to be worth calling.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from legalresearch.domain.enums import (
    AuthorityWeight, CostClass, ProviderId, SourceKind, SourceType,
)
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway
from legalresearch.providers.legal._common import (
    classify_instrument, empty_listing, fetch_page, legal_record, response, title_year,
    year_of,
)

SITE = "https://www.courtlistener.com"
SEARCH_URL = f"{SITE}/api/rest/v4/search/"
TOKEN_ENV = "LRP_COURTLISTENER_API_TOKEN"

MAX_PAGES = 3          # the stated ceiling is 5 pages per search; staying lower is polite
MAX_RECORDS = 25

# The caveat travels on the record, not just in this docstring, so it survives into the
# evidence ledger and outlives whatever this file says later.
COMPARATOR_CAVEAT = (
    "United States decision. It does not bind an Indian court: Article 141 attaches to the "
    "Supreme Court of India, and foreign authority is persuasive at best. Use for comparator "
    "analysis only, never as a statement of what Indian law requires."
)

# Documented field spellings for ``type=o`` opinion results. Unobserved: see module docstring.
_TITLE_KEYS = ("caseName", "case_name", "name", "title")
_URL_KEYS = ("absolute_url", "download_url", "filepath_har", "url")
_DATE_KEYS = ("dateFiled", "date_filed", "publication_date")
_COURT_KEYS = ("court", "court_id", "jurisdiction")
_SNIPPET_KEYS = ("snippet", "summary", "syllabus")
_CITE_KEYS = ("citation", "caseCitation", "cite", "fed_appellate_case_name_and_citation")
_STATUS_KEYS = ("status", "precedential_status")


class CourtListenerAdapter(ProviderAdapter):
    """US court opinions through the CourtListener REST v4 search endpoint."""

    id = "courtlistener"
    label = "CourtListener / RECAP"
    provider_id = ProviderId.COURTLISTENER
    cost_class = CostClass.FREE          # free tier, but a token is needed to be served
    homepage = SITE
    docs_url = f"{SITE}/help/api/rest/v4/search/"
    terms_url = f"{SITE}/terms/privacy/"
    requires_key = False                 # keyless-first by design; see availability_note()
    default_enabled = False              # config: enable_courtlistener = False
    capabilities = {"keyword_search", "comparator_research", "official_fulltext_link"}

    # ------------------------------------------------------------------- config

    @property
    def token(self) -> str:
        return clean_ws(getattr(self.settings, "courtlistener_api_token", ""))

    def availability_note(self) -> str:
        if not self.is_enabled():
            return (
                "disabled by configuration (enable_courtlistener = False): a US comparator "
                "source, off unless the researcher needs it"
                if not self.settings.offline_mode else "disabled: offline mode"
            )
        if self.token:
            return "available with the configured token (US comparator source only)"
        return (f"enabled but keyless: v4 /search/ returned HTTP 401 when probed on "
                f"2026-12-11, so set {TOKEN_ENV} to a free token before expecting records")

    def _headers(self) -> dict[str, str]:
        """Send the token only when one is configured. Never a hardcoded value."""
        return {"Authorization": f"Token {self.token}"} if self.token else {}

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        filters = request.filters or SearchFilters()
        limit = max(1, min(filters.limit or MAX_RECORDS, MAX_RECORDS))
        records: list[NormalizedRecord] = []
        total: int | None = None
        pages_walked = 0
        failure: SearchResponse | None = None

        while pages_walked < MAX_PAGES and len(records) < limit:
            params = self.build_params(request, filters, limit, page=pages_walked + 1)
            body, failure = fetch_page(
                http, self, SEARCH_URL, request=request, accept="application/json",
                params=params, headers=self._headers(),
                purpose=f"CourtListener v4 search: {request.query[:60]}")
            pages_walked += 1
            if failure is not None:
                break
            payload = self._as_dict(body)
            if payload is None:
                failure = response(
                    self, request, status="ERROR",
                    error="the response body was not a JSON object",
                    why="CourtListener answered but the payload could not be read, so no "
                        "records were taken from it. Nothing was invented in its place.")
                break
            total = self._count_of(payload)
            page_rows = self._results(payload)
            for item in page_rows:
                record = self.to_record(item, request)
                if record is not None:
                    records.append(record)
            if not page_rows or not clean_ws(payload.get("next")):
                break

        records = self._apply_local_filters(records, filters)
        if not records:
            if failure is not None:
                return self._explain(failure)
            return empty_listing(self, request, SEARCH_URL, self._limitations(total, pages_walked))
        return SearchResponse(
            provider=self.id, query_text=request.query, records=records[:limit],
            total_available=total, status="OK",
            access_limitations=self._limitations(total, pages_walked))

    def _explain(self, failure: SearchResponse) -> SearchResponse:
        """Add the token and comparator guidance to whatever ``fetch_page`` reported."""
        if failure.status == "BLOCKED" and "401" in (failure.error or ""):
            failure.error = f"{failure.error} — keyless call; set {TOKEN_ENV}"
        failure.access_limitations = (
            f"{failure.access_limitations} {COMPARATOR_CAVEAT} No records were invented while "
            "the source was unavailable."
        )
        return failure

    # ----------------------------------------------------------------- parameters

    def build_params(self, request: SearchRequest, filters: SearchFilters,
                     limit: int, page: int = 1) -> dict[str, Any]:
        """``type=o`` selects judicial opinions (not RECAP filings or people)."""
        query = clean_ws(request.query)
        if not query and clean_ws(filters.title):
            query = f'"{clean_ws(filters.title)}"'
        if not query and clean_ws(filters.author):
            query = clean_ws(filters.author)
        if not query:
            query = "opinion"
        params: dict[str, Any] = {
            "type": "o",
            "q": query,
            "page_size": max(1, min(limit, 100)),
            "page": max(1, page),
        }
        if filters.sort in ("newest", "date"):
            params["order_by"] = "dateFiled desc"
        needle = clean_ws(filters.jurisdiction)
        # A US court id belongs in `court`. An Indian one belongs in no parameter at all: this
        # source cannot answer for Indian law, and silently dropping it beats a fake filter.
        if needle and needle.lower() not in ("india", "in", "united states", "us", "usa"):
            params["court"] = needle[:24]
        return params

    def _apply_local_filters(self, records: list[NormalizedRecord],
                             filters: SearchFilters) -> list[NormalizedRecord]:
        """Client-side narrowing, labelled as such in ``access_limitations``."""
        out = records
        if filters.year_from:
            out = [r for r in out if (r.year or 0) >= filters.year_from]
        if filters.year_to:
            out = [r for r in out if (r.year or 9999) <= filters.year_to]
        if clean_ws(filters.title):
            needle = clean_ws(filters.title).lower()
            out = [r for r in out if needle in r.title.lower()]
        return out

    # ------------------------------------------------------------------- mapping

    @staticmethod
    def _as_dict(body: str) -> dict | None:
        try:
            payload = json.loads(body or "")
        except ValueError:
            return None
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _results(payload: dict) -> list[dict]:
        rows = payload.get("results")
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    @staticmethod
    def _count_of(payload: dict) -> int | None:
        raw = payload.get("count")
        try:
            return int(raw) if raw is not None else None
        except (TypeError, ValueError):
            return None

    def to_record(self, item: dict, request: SearchRequest | None = None
                  ) -> NormalizedRecord | None:
        if not isinstance(item, dict):
            return None
        title = self._first(item, _TITLE_KEYS)
        url = self._official_url(self._first(item, _URL_KEYS))
        if len(title) < 4 or not url:
            return None       # no title or no openable URL means nothing a human can check
        printed_date = self._first(item, _DATE_KEYS)
        published = self._iso(printed_date)
        external: dict[str, Any] = {"comparator_only": COMPARATOR_CAVEAT}
        for key, field in (("cluster_id", "cluster_id"), ("docket_id", "docket_id"),
                           ("opinion_id", "id"), ("court_id", "court_id"),
                           ("docket_number", "docketNumber"), ("case_name_full", "cause")):
            value = self._id(item.get(field))
            if value:
                external[key] = value
        flags = self._binding(title, self._first(item, _STATUS_KEYS))
        record = legal_record(
            self,
            title=truncate(title, 400),
            url=url,
            landing_url=url,
            fulltext_url=self._pdf(item),
            provider_record_id=(self._id(item.get("cluster_id"))
                                or self._id(item.get("id")) or url),
            kind=SourceKind.PRIMARY_LEGAL_AUTHORITY if flags["binding_status"]
            != "VOLUNTARY_GUIDANCE" else SourceKind.OFFICIAL_POLICY_DOCUMENT,
            source_type=SourceType.JUDGMENT,
            jurisdiction="United States",
            published_on=published,
            year=title_year(title) or year_of(published or printed_date),
            abstract=truncate(self._strip_tags(self._first(item, _SNIPPET_KEYS)), 800),
            issuer="United States federal courts (indexed by CourtListener / RECAP)",
            binding=flags,
            external_ids=external,
            raw={
                "proves": (
                    "that CourtListener indexes this US decision at this URL with these fields. "
                    "It is a mirror of a public record, not the reporter of record: the citation "
                    "must be confirmed against the court's own copy, and the decision is not "
                    "authority in India."
                ),
                "field_names_verified_live": False,     # no 2xx body was ever observed
                "api_response_fields": sorted(item)[:40],
                "court_printed": self._first(item, _COURT_KEYS),
                "date_printed": printed_date,
                "citation_printed": self._first(item, _CITE_KEYS),
                "status_printed": flags["matched"][0] if flags["matched"] else self._first(
                    item, _STATUS_KEYS),
                "is_binding_in_india": False,
            },
        )
        record.query_label = clean_ws(request.label) if request is not None else ""
        record.query_code = clean_ws(request.code) if request is not None else ""
        return record

    def _binding(self, title: str, status_printed: str) -> dict[str, Any]:
        """Persuasive in India, whatever the row says about its own weight.

        ``classify_instrument`` reads the document's words for the *US* side of it (an opinion
        is binding there); the weight reported for this platform is FOREIGN_PERSUASIVE, and a
        row printing a non-precedential status is passed through unchanged in ``raw``.
        """
        flags = classify_instrument(title)
        if flags["binding_status"] == "VOLUNTARY_GUIDANCE":
            flags["authority_weight"] = AuthorityWeight.COMMENTARY_ONLY
            flags["note"] = (
                "The row's own words present this as administrative or non-decisional material. "
                + flags["note"])
            return flags
        flags["binding_status"] = "PERSUASIVE_ONLY"
        flags["authority_weight"] = AuthorityWeight.FOREIGN_PERSUASIVE
        flags["is_primary"] = False
        flags["is_voluntary_guidance"] = False
        flags["note"] = (
            f"{COMPARATOR_CAVEAT} Precedential status as printed by the source: "
            f"{status_printed or 'not stated in the row'} — check it, since a non-precedential "
            "or vacated opinion carries no weight even in its own circuit. CourtListener is an "
            "index, not the reporter of record."
        )
        return flags

    # -------------------------------------------------------------- url utilities

    def _official_url(self, value: str) -> str:
        """A CourtListener URL, absolute or root-relative. Nothing else becomes a citation."""
        value = clean_ws(value)
        if not value:
            return ""
        if value.startswith("/"):
            return f"{SITE}{value}"
        if value.startswith("http") and urlparse(value).netloc.lower().endswith(
                "courtlistener.com"):
            return value
        return ""

    def _pdf(self, item: dict) -> str:
        """A PDF the payload named, resolved only onto CourtListener's own host.

        ``local_path``-style fields are root-relative: the path is printed by the source and the
        host is the source itself, so joining them is completion of a printed URL, not a guess.
        A path on any other host is dropped rather than followed.
        """
        for key in ("pdf_url", "local_path_pdf", "download_url_path", "local_path"):
            value = clean_ws(item.get(key))
            if not isinstance(value, str) or not value.lower().split("?")[0].endswith(".pdf"):
                continue
            joined = self._official_url(value)
            if joined:
                return joined
        return ""

    @staticmethod
    def _text(value: Any) -> str:
        """Scalars as printed text. ``clean_ws`` only accepts strings, and ids arrive as ints.

        Bools are refused: a flag field is not an identifier, and ``True`` in a docket column
        would be a fabricated value.
        """
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            return ""
        return clean_ws(str(value))

    def _first(self, item: dict, keys: tuple[str, ...]) -> str:
        for key in keys:
            value = self._text(item.get(key))
            if value:
                return value
        return ""

    def _id(self, value: Any) -> str:
        return self._text(value)

    @staticmethod
    def _iso(value: str) -> str:
        """A complete date only when the payload printed one. A bare year stays a year.

        Mirrors ``parse_site_date``'s refusal to complete a partial date: CourtListener prints
        ``dateFiled`` as ``YYYY-MM-DD``, and anything shorter is reported without a day.
        """
        text = clean_ws(value)
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})\b", text)
        return text[:10] if m else ""

    @staticmethod
    def _strip_tags(text: str) -> str:
        """Search hits arrive wrapped in <em>/<b>; the markup is not part of the quotation."""
        return clean_ws(re.sub(r"<[^>]+>", " ", clean_ws(text)))

    # ------------------------------------------------------------------ reporting

    def _limitations(self, total: int | None, pages_walked: int) -> str:
        counts = f"CourtListener reports {total} matches; " if total is not None else ""
        return (
            f"{counts}this call read {pages_walked} page(s) and kept at most {MAX_RECORDS} rows. "
            "The response field names are the documented v4 shapes and were never observed in a "
            "live body by this probe. Year/title narrowing, where applied, was done client-side "
            "on the rows returned and not by the server. " + COMPARATOR_CAVEAT
        )

    def status(self) -> dict:
        data = super().status()
        data["verified_listing_paths"] = []      # only a 401 was observed for the search route
        data["key_required_in_practice"] = True
        return data
