"""Supreme Court of India adapter — official judgment *discovery*, nothing more.

This adapter finds documents on the Court's own infrastructure and hands over a URL a human
can open. It deliberately does **not** read a judgment: no holding, no ratio, no bench
strength, no overruling analysis. Those belong to the case-analysis layer, and inferring them
from a listing row is exactly the kind of fabrication this platform exists to prevent. What a
record from here proves is: *this document, with this title, is published by the Supreme
Court at this URL*. Whether it is good law is a separate question with a separate stage.

Every record must carry a real URL on an official host. A row without one is dropped rather
than carried as a title-only citation, because the brief's contract — and the integrity rule
it rests on — is that every case analysis travels with a source URL a person can check.

WHAT THIS PROBE ACTUALLY SAW (2026-12-11, from this workstation, platform User-Agent,
redirects off so one call == one request):

  GET https://www.sci.gov.in/robots.txt
      -> 200 text/plain: ``User-agent: *`` / ``Disallow: /wp-admin/`` /
         ``Allow: /wp-admin/admin-ajax.php``. Only the WordPress admin path is closed, so the
         gateway's robots gate permits the judgment pages used below.
  GET https://api.sci.gov.in/supremecourt/searchJudicatum?
      -> **HTTP 200 with a zero-length body** (``text/html; charset=UTF-8``, len 0), both
         bare and with ``coram``/``SortDBY``/``language``/``relDate``/``relDateComp`` params.
  GET https://api.sci.gov.in/supremecourt/showjudicatum?
      -> **HTTP 200 with a zero-length body** as well, same param sets.
      Both routes therefore exist and answer, but neither produced a parseable body for this
      client. They are NOT claimed to work. ``_try_api_endpoints`` still calls them, because
      the portal has historically started answering once its session cookie is warm, and each
      empty answer is reported as BLOCKED (``is_challenge_body("")`` is True) and recorded.
  GET https://judgmentapp.sci.gov.in/judgments/
      -> request never left: DNS ``getaddrinfo failed`` for that host from this network.
  GET https://main.sci.gov.in/judgments
      -> DNS ``getaddrinfo failed`` for that host from this network, too.
      So the two hosts usually cited for the judgment app are unreachable here; the adapter
      keeps them in ``OFFICIAL_JUDGMENT_HOSTS`` because the *documents* it does find live on
      official government CDNs, and a maintainer on a different network may see 200s.
  GET https://www.sci.gov.in/judgments
      -> 200 text/html, 117 KB, ``<title>Judgments and Gender | Supreme Court of India |
         India</title>``. A real server-rendered WordPress page (no JS shell), and the one
      path this probe could confirm actually carries document links, e.g.
         https://cdn.s3waas.gov.in/s3ec0490f1f4972d133619a60c30f3559e/uploads/2025-12-2025121262.pdf
         https://cdnbbsr.s3waas.gov.in/s3ec0490f1f4972d133619a60c30f3559e/uploads/2026-08-2026080311.pdf
      plus a pointer to the national portal ``https://judgments.ecourts.gov.in/KBJ/``.
      Two things follow, and both are handled below:
        (a) the PDFs are **not** on sci.gov.in — they sit on the MeitY shared-content CDN
            hosts used by the site's own upload bucket, so ``document_links()`` (same-host by
            design) returns nothing for them and ``_official_links`` extends the rule to an
            explicit allowlist of official hosts;
        (b) the file names are date-shaped, not titles. A row whose anchor text is missing or
            is a navigation label is **dropped and counted**, never titled from its filename.

DOCUMENTED BUT UNVERIFIED (coded defensively, never claimed):
  * the JSON field names in ``_api_record`` (``CASENUMBER``, ``CJDATE``, ``SUBJECT``,
    ``RAWDOC``, ``JPGAPP`` …). No live body was observed, so the mapper reads a list of
    candidate keys and takes only a value literally present; if nothing matches it yields no
    records and the adapter falls through to the HTML listing.
  * the date-window params above, which the API neither accepted nor rejected (it returned an
    empty 200 for every variation tried).
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from legalresearch.domain.enums import (
    AuthorityWeight, CostClass, ProviderId, SourceType,
)
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway
from legalresearch.providers.legal._common import (
    _in_navigation, abs_url, document_links, empty_listing, fetch_page, is_challenge_body,
    kind_for, legal_record, parse_document_rows, parse_site_date, response, title_year,
    unavailable, year_of,
)

SITE = "https://www.sci.gov.in"
API_ROOT = "https://api.sci.gov.in/supremecourt"

# Attempted first; both returned HTTP 200 with an empty body when this was probed.
API_ENDPOINTS: tuple[str, ...] = (
    f"{API_ROOT}/searchJudicatum",
    f"{API_ROOT}/showjudicatum",
)
# Verified 200 with server-rendered document links (module docstring).
HTML_LISTINGS: tuple[str, ...] = (
    f"{SITE}/judgments",
    f"{SITE}/judgment-archive",          # not fetched by this probe — defensive candidate
)

# sci.gov.in serves its PDFs from the Government of India content CDN bucket, so "official
# host" has to mean more than "same host as the page". Additions here need evidence.
OFFICIAL_JUDGMENT_HOSTS: tuple[str, ...] = (
    "sci.gov.in",
    "cdn.s3waas.gov.in",
    "cdnbbsr.s3waas.gov.in",
    "main.sci.gov.in",
    "judgmentapp.sci.gov.in",
)

MAX_PAGES = 3          # per path family; with the 2 API probes a search stays at <= 5 fetches
MAX_RECORDS = 25

_TITLED_ANCHOR_MIN = 8      # same floor document_links() uses, applied to the CDN hosts

# Candidate key spellings for the unverified JSON routes. Read-only: a value is used solely
# when the payload literally carries it under one of these names.
_TITLE_KEYS = ("SUBJECT", "subject", "case_name", "CASENAME", "title", "Title",
               "judgment_title", "caseType")
_URL_KEYS = ("url", "URL", "link", "RAWDOC", "JPGAPP", "JPGRES", "judgment_url",
             "document", "pdf", "file")
_DOCKET_KEYS = ("CASENUMBER", "case_number", "caseNumber", "DIARYNO", "diary_no",
                "sla_civil", "sla_criminal", "writlet", "petition_number", "WPC", "WP")
_DATE_KEYS = ("CJDATE", "cjdate", "date", "DATE", "judge_date", "date_filed", "published_on")
_LANG_KEYS = ("language", "LANGUAGE", "lang")
_PROVES = (
    "that the Supreme Court publishes this document at this URL under this title. It says "
    "nothing about the holding, the bench strength, whether later decisions have taken the "
    "view, or whether the text linked is the correctable/updated version — open it and read."
)


class SupremeCourtAdapter(ProviderAdapter):
    """Judgment discovery on the Supreme Court of India's own portals."""

    id = "supreme_court"
    label = "Supreme Court of India"
    provider_id = ProviderId.SUPREME_COURT
    cost_class = CostClass.FREE
    homepage = SITE
    docs_url = f"{SITE}/about-us"
    terms_url = f"{SITE}/disclaimer"
    capabilities = {"keyword_search", "listing_browse", "official_fulltext_link"}

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """JSON endpoints first, HTML listing as the fallback, honest failure as the last."""
        filters = request.filters or SearchFilters()
        limit = max(1, min(filters.limit or MAX_RECORDS, MAX_RECORDS))
        log: list[dict[str, str]] = []

        records = self._try_api_endpoints(http, request, filters, limit, log)
        if records:
            return self._ok(records, request, log, source="api")

        records = self._try_html_listings(http, request, filters, limit, log)
        if records:
            return self._ok(records, request, log, source="html")

        # Nothing parsed. Distinguish "the page said nothing" from "we could not read it".
        blocked = next((a for a in log if a["outcome"] in ("BLOCKED", "ERROR")), None)
        fetched_empty = any(a["outcome"] in ("NO_ROWS", "EMPTY") for a in log)
        if blocked and not fetched_empty:
            return response(
                self, request, status=blocked["outcome"],
                error=f"{blocked['url']}: {blocked['why']}"[:300], why=self._note(log))
        if fetched_empty:
            return empty_listing(self, request, blocked["url"] if blocked else HTML_LISTINGS[0],
                                 self._note(log))
        return unavailable(
            self, request,
            RuntimeError("; ".join(f"{a['url']} -> {a['why'][:80]}" for a in log)
                         or "no judgment listing could be read"),
            HTML_LISTINGS[0], status="ERROR")

    # ------------------------------------------------------- json attempt (unverified)

    def _try_api_endpoints(self, http: HttpGateway, request: SearchRequest,
                           filters: SearchFilters, limit: int,
                           log: list[dict[str, str]]) -> list[NormalizedRecord]:
        """Call the two documented JSON routes and map them *only* if a body arrives.

        Both answered HTTP 200 with a zero-length body on 2026-12-11, so in practice this
        returns [] and the adapter falls through to the HTML listing. That is recorded in the
        log rather than hidden.
        """
        out: list[NormalizedRecord] = []
        for url in API_ENDPOINTS:
            body, failure = fetch_page(
                http, self, url, request=request, accept="application/json",
                params=self._api_params(request, filters, limit),
                purpose=f"SCI judicatum API: {url.rsplit('/', 1)[-1]}")
            if failure is not None:
                log.append({"url": url, "outcome": failure.status,
                            "why": failure.error or failure.access_limitations})
                continue
            if is_challenge_body(body):
                log.append({"url": url, "outcome": "EMPTY",
                            "why": "HTTP 200 with an empty or challenge body — the route "
                                   "answers but says nothing (observed behaviour)"})
                continue
            try:
                payload = json.loads(body)
            except ValueError:
                log.append({"url": url, "outcome": "ERROR",
                            "why": "body was not JSON; no records taken from it"})
                continue
            for item in self._api_items(payload):
                record = self._api_record(item, url)
                if record is not None:
                    out.append(record)
                if len(out) >= limit:
                    break
            log.append({"url": url, "outcome": "ROWS" if out else "NO_ROWS",
                        "why": f"{len(out)} rows mapped from a live body"})
        return out[:limit]

    @staticmethod
    def _api_params(request: SearchRequest, filters: SearchFilters, limit: int) -> dict:
        """Param names the route has historically taken; it neither accepted nor rejected them."""
        params: dict[str, Any] = {"language": "1", "SortDBY": "FilingDate"}
        if request.query:
            params["q"] = request.query
            params["searchValue"] = request.query
        if filters.year_from:
            params["relDate"] = f"{filters.year_from}0101"
            params["relDateComp"] = ">="
        return params

    @staticmethod
    def _api_items(payload: Any) -> list[dict]:
        if isinstance(payload, list):
            return [p for p in payload if isinstance(p, dict)]
        if isinstance(payload, dict):
            for key in ("data", "records", "result", "results", "judicatum", "rows"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [p for p in value if isinstance(p, dict)]
        return []

    @classmethod
    def _first(cls, item: dict, keys: tuple[str, ...]) -> str:
        """The first value the payload literally prints under any candidate key.

        The JSON routes were never observed serving a body, so several spellings are offered
        per field. That is a *lookup* list, not a guess: a field stays empty unless the payload
        carries it under one of these exact names.
        """
        for key in keys:
            try:
                value = item.get(key)
            except AttributeError:
                return ""
            if isinstance(value, (str, int)) and clean_ws(str(value)):
                return clean_ws(str(value))
            if isinstance(value, dict):  # nested {"en": "..."} language variants appear here
                nested = cls._first(value, keys)
                if nested:
                    return nested
        return ""

    def _api_record(self, item: dict, via: str) -> NormalizedRecord | None:
        if not isinstance(item, dict):
            return None
        title = self._first(item, _TITLE_KEYS)
        url = self._absolute(self._first(item, _URL_KEYS))
        docket = self._first(item, _DOCKET_KEYS)
        printed_date = self._first(item, _DATE_KEYS)
        language = self._first(item, _LANG_KEYS)
        # No URL, no record: a judgment nobody can open cannot be verified later either.
        if len(title) < 6 or not url:
            return None
        external = {"docket_no": docket, "language": language,
                    "date": printed_date} if any((docket, language, printed_date)) else {}
        external = {k: v for k, v in external.items() if v}
        return self._record(
            title=title, url=url, landing=via, provider_record_id=docket or url,
            source_type=self._source_type(title), published=parse_site_date(printed_date),
            external=external,
            raw={"via_endpoint": via, "api_field_names": sorted(item)[:40],
                 "field_names_verified_live": False,
                 "date_printed": printed_date, "docket_printed": docket,
                 "language_printed": language},
        )

    # ----------------------------------------------------------- html fallback (verified)

    def _try_html_listings(self, http: HttpGateway, request: SearchRequest,
                           filters: SearchFilters, limit: int,
                           log: list[dict[str, str]]) -> list[NormalizedRecord]:
        out: list[NormalizedRecord] = []
        for url in HTML_LISTINGS[:MAX_PAGES]:
            body, failure = fetch_page(http, self, url, request=request,
                                       accept="text/html",
                                       purpose=f"SCI judgment listing: {url.rsplit('/', 1)[-1]}")
            if failure is not None:
                log.append({"url": url, "outcome": failure.status,
                            "why": failure.error or failure.access_limitations})
                continue
            rows = parse_document_rows(body, url, limit=limit)
            for row in rows:
                row["source_path"] = "table"
            untitled = 0
            already = {clean_ws(row.get("url")) for row in rows}
            for text, href in self._official_links(body, url):
                if href in already:
                    continue
                already.add(href)
                rows.append({"title": text, "url": href, "landing_url": url,
                             "date": "", "date_raw": "", "ambiguous_date": False,
                             "ref_no": "", "source_path": "anchor", "anchor_text": text})
            for row in rows:
                record = self._html_record(row, url)
                if record is not None:
                    out.append(record)
                elif clean_ws(row.get("url")):
                    untitled += 1
            log.append({"url": url, "outcome": "ROWS" if out else "NO_ROWS",
                        "why": (f"{len(rows)} candidate rows, {untitled} dropped for having no "
                                "descriptive anchor text")})
            if out:
                break
        return out[:limit]

    def _html_record(self, row: dict, via: str) -> NormalizedRecord | None:
        if not isinstance(row, dict):
            return None
        url = clean_ws(row.get("url"))
        # Anchor text is the only title this source prints. Never the filename, never a date
        # lifted out of the path — that would be authorship, not extraction.
        title = clean_ws(row.get("title")) or clean_ws(row.get("anchor_text"))
        if not url.startswith("http") or len(title) < _TITLED_ANCHOR_MIN:
            return None
        printed_date = clean_ws(row.get("date"))
        ref = clean_ws(row.get("ref_no"))
        external = {"docket_no": ref} if self._looks_like_docket(ref) else {}
        return self._record(
            title=truncate(title, 400), url=url, landing=clean_ws(row.get("landing_url")) or via,
            provider_record_id=url, source_type=self._source_type(f"{title} {url}"),
            published=printed_date if re.match(r"^\d{4}-\d{2}-\d{2}$", printed_date) else "",
            external=external,
            raw={"via_page": via, "row_reader": clean_ws(row.get("source_path")),
                 "date_printed": clean_ws(row.get("date_raw")),
                 "date_ambiguous": bool(row.get("ambiguous_date")),
                 "ref_printed": ref,
                 "filename": url.rsplit("/", 1)[-1][:120],
                 "listing_is_a_search": False},
        )

    # ----------------------------------------------------------------- shared builder

    def _record(self, *, title: str, url: str, landing: str, provider_record_id: str,
                source_type: SourceType, published: str, external: dict,
                raw: dict) -> NormalizedRecord:
        binding = self._binding(title)
        return legal_record(
            self,
            title=title,
            url=url,
            landing_url=landing or url,
            fulltext_url=url if url.lower().split("?")[0].endswith(".pdf") else "",
            provider_record_id=provider_record_id,
            kind=kind_for(binding),
            source_type=source_type,
            jurisdiction="India",
            published_on=published or "",
            year=title_year(title) or year_of(published or raw.get("date_printed", "")),
            issuer="Supreme Court of India",
            binding=binding,
            external_ids=external,
            raw={"proves": _PROVES, "official_homepage": SITE,
                 "holding_or_ratio_extracted": False, **raw},
        )

    def _binding(self, title: str) -> dict[str, Any]:
        """Judgment-flavoured variant of the shared classifier.

        ``binding_flags_for_regulator`` deliberately reports UNKNOWN weight because
        ``AuthorityWeight`` has no member for a regulator instrument. Here the member *does*
        exist — the record came from the Supreme Court's own portal — so the weight is set,
        with the caveats that a coordinate bench's statements are only persuasive and that
        nothing in a listing row says whether the decision was later overruled or rendered per
        incuriam. Those readings belong to a human and to the analysis layer.
        """
        from legalresearch.providers.legal._common import classify_instrument

        flags = classify_instrument(title)
        if flags["binding_status"] == "VOLUNTARY_GUIDANCE":
            flags["authority_weight"] = AuthorityWeight.VOLUNTARY_GUIDANCE
            flags["note"] = (
                "The row's own words present this as practice guidance or an administrative "
                "notice rather than a decision; it is not treated as binding authority. "
                + flags["note"]
            )
            return flags
        flags["binding_status"] = "BINDING"
        flags["authority_weight"] = AuthorityWeight.BINDING_SUPREME_COURT
        flags["note"] = (
            "Published by the Supreme Court of India, so Article 141 weight attaches to the "
            "document this URL leads to. The listing row does not state the bench, whether it "
            "is reported, or its later treatment, and this adapter read none of that; the "
            "PDF must be opened, and a co-ordinate bench's observations are persuasive only. "
            + flags["note"]
        )
        return flags

    @staticmethod
    def _source_type(text: str) -> SourceType:
        """JUDGMENT is what this source publishes; only a clearly non-judgment row escapes."""
        lowered = clean_ws(text).lower()
        if any(word in lowered for word in ("practice direction", "guidelines for",
                                            "appointment", "tender", "recruitment")):
            return SourceType.OTHER
        return SourceType.JUDGMENT

    # ------------------------------------------------------------------ url helpers

    @staticmethod
    def _official_host(url: str) -> bool:
        netloc = urlparse(url or "").netloc.lower()
        return any(netloc == host or netloc.endswith("." + host)
                   for host in OFFICIAL_JUDGMENT_HOSTS)

    def _absolute(self, value: str) -> str:
        """A URL only when the payload printed one, and only on an official host."""
        value = clean_ws(value)
        if not value:
            return ""
        if not value.startswith("http"):
            return ""      # a bare filename is not turned into a guessed download path
        return value if self._official_host(value) else ""

    @staticmethod
    def _looks_like_docket(value: str) -> bool:
        """Shape test only: petition-style identifiers, not a cell index or a bare year."""
        text = clean_ws(value)
        if not text or text.isdigit() and len(text) < 5:
            return False
        return bool(re.search(r"(?:SLP|WP|W(P|P(C|D|L)|P)|CA|CCA|OA|TA|TP(C)?|Diary)", text, re.I)) \
            or bool(re.search(r"\d{3,}\s*/\s*\d{2,4}", text))

    def _official_links(self, html: str, base: str) -> list[tuple[str, str]]:
        """``document_links`` widened to the CDN hosts the site actually serves PDFs from.

        ``document_links`` is same-host on purpose (it stops a page's outgoing links from
        becoming "results"), which silently drops every judgment PDF on sci.gov.in because the
        uploads live on a MeitY content CDN. The widening is limited to the explicit host
        allowlist above and keeps the other rules intact: same navigation filter, same anchor
        text floor, same PDF-shaped href.
        """
        from legalresearch.providers.legal._common import PDF_HREF_RE, soup

        doc = soup(html)
        if doc is None:
            return []
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for anchor in doc.find_all("a", href=True):
            href = abs_url(base, anchor["href"])
            text = clean_ws(anchor.get_text(" ", strip=True))
            if not href or href in seen or not self._official_host(href):
                continue
            if not PDF_HREF_RE.search(href) or _in_navigation(anchor):
                continue
            seen.add(href)
            out.append((text, href))
        # same-host document links the shared reader already sanctions, merged in
        for item in document_links(html, base):
            if item["url"] not in seen:
                seen.add(item["url"])
                out.append((item["title"], item["url"]))
        return out

    # ----------------------------------------------------------------- response bits

    def _ok(self, records: list[NormalizedRecord], request: SearchRequest,
            log: list[dict[str, str]], source: str) -> SearchResponse:
        for record in records:
            record.query_code = clean_ws(request.code)
            record.query_label = clean_ws(request.label)
        return SearchResponse(
            provider=self.id, query_text=request.query, records=records,
            total_available=len(records), status="OK",
            access_limitations=(
                "Rows came from the "
                + ("judicatum JSON route" if source == "api" else "HTML judgment listing")
                + ", which is a listing and not a search index: titles and links are copied "
                "verbatim, nothing is matched server-side, so relevance filtering happens "
                "after this call. No holding or ratio was read. " + self._note(log)))

    def _note(self, log: list[dict[str, str]]) -> str:
        outcomes = " | ".join(f"{a['url'].replace(SITE, '') or a['url']} -> {a['outcome']}"
                              f"{' (' + a['why'][:110] + ')' if a['why'] else ''}" for a in log)
        return (
            "Supreme Court of India exposes no confirmed machine-readable judgment search: the "
            "API routes answered 200 with an empty body when probed and the judgment app hosts "
            "did not resolve from this network, so the HTML listing is the working path. "
            f"Outcomes this call: {outcomes or 'none'}. For anything the listing does not "
            "surface, the human path is https://www.sci.gov.in/judgments and the national "
            "portal https://judgments.ecourts.gov.in/KBJ/, both linked from the page this "
            "adapter read."
        )

    # -------------------------------------------------------------------- plumbing

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        return [record.url] if record.url.startswith("http") else []

    def manual_locator(self, request: SearchRequest | None = None) -> dict[str, str]:
        """Where to look by hand when the automated path is empty — recorded, not fetched."""
        return {
            "judgments_page": f"{SITE}/judgments",
            "judgment_portal": "https://judgments.ecourts.gov.in/KBJ/",
            "api_routes": ", ".join(API_ENDPOINTS),
            "note": "Automated paths are fragile on this source. If the listing returns "
                    "nothing, a researcher must use the portal's own search and register the "
                    "document through manual intake.",
        }

    def status(self) -> dict:
        data = super().status()
        data["verified_listing_paths"] = [f"{SITE}/judgments"]
        data["unverified_api_endpoints"] = list(API_ENDPOINTS)
        return data


def request_terms(query: str) -> list[str]:
    """Significant query words, for callers that want the narrowing spelled out."""
    return [t for t in re.split(r'\s+(?:AND|OR|NOT)\s+|\s+', clean_ws(query)) if len(t) > 2]
