"""India Code adapter — the official consolidated statute repository of India.

India Code is a DSpace 7+ repository, so it exposes a real, documented machine-readable
REST contract (HAL+JSON). This is the one Indian legal source where keyword search,
structured metadata and full text are all genuinely available to an automated client.

URLS ACTUALLY FETCHED AND CONFIRMED (probe run 2026-12-11, from this workstation,
with the platform's own User-Agent):

  GET https://indiacode.gov.in/server/api/discover/search/objects?query=payment+systems&size=2
      -> 200 application/hal+json, 33 KB, `_embedded.searchResult._embedded.objects[]`,
         each with `_embedded.indexableObject` (uuid, handle, name, metadata).
  GET https://indiacode.gov.in/server/api/core/items/<uuid>
      -> 200, item metadata (dc.title, dc.date.issued, dc.identifier.*).
  GET https://indiacode.gov.in/server/api/core/items/<uuid>/bundles
      -> 200, bundles ORIGINAL / TEXT / THUMBNAIL, each with a `bitstreams` link.
  GET https://indiacode.gov.in/server/api/core/bundles/<bundle-uuid>/bitstreams
      -> 200, `<title>-<year>.pdf.txt` bitstream with a `content` link.
  GET https://indiacode.gov.in/server/api/core/bitstreams/<bitstream-uuid>/content
      -> 200 text/plain, the actual statute text (15 KB for the PSS Regulations, 2008).
  GET https://indiacode.gov.in/server/api/discover/browses
      -> 200, browse definitions incl. `dateissued` (dc.date.issued).
  GET https://indiacode.gov.in/handle/123456789/506530
      -> 200 text/html — but it is the Angular shell (title "India Code", no rows), so
         the handle URL is used as the CITATION url and the REST API as the data url.
  GET https://indiacode.gov.in/robots.txt
      -> HTTP 500 (the host errors on that path). The gateway's robots gate treats an
         unreadable robots.txt as "proceed cautiously", which is http.py's own documented
         behaviour; nothing here bypasses it.

NOT USED, BECAUSE NOT VERIFIED
  * `GET /server/api/config/properties` -> 405 here, so no config endpoints are called.
  * Server-side `f=` facet filters and `sort=` options were not confirmed against this
    instance's search configuration, so year/jurisdiction filtering is applied
    client-side to the rows the API actually returned — never presented as if the
    server had filtered them.
  * The legacy `http://test1.indiacode.nic.in/handle/...` value inside
    `dc.identifier.uri` is a staging host; records use the canonical
    `https://indiacode.gov.in/handle/<handle>` instead and keep the raw value for audit.

Reference for the shape of the API: the DSpace 7 REST contract
(https://dspace.github.io/dspace-7-docs/), whose `/server/api/discover/search/objects`
and `/server/api/core/*` routes are what the live responses above show.
"""
from __future__ import annotations

import json
import re
from typing import Any

from legalresearch.domain.enums import (
    CostClass, LegalStatus, RetrievalAccess, SourceKind, SourceType,
)
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import BlockedByBudget, HttpGateway, ProviderUnavailable
from legalresearch.providers.legal._common import (
    binding_flags_for_regulator, empty_listing, extract_headings, fetch_page, legal_record,
    legal_status_from_words, looks_like_forbidden, parse_site_date, robots_disallowed,
    source_type_for, title_year, unavailable, year_of,
)

API = "https://indiacode.gov.in/server/api"
SITE = "https://indiacode.gov.in"
SEARCH_URL = f"{API}/discover/search/objects"          # verified 200 (docstring above)
HANDLE_PATH = "/handle/{handle}"                        # verified 200 (citation url)

MAX_PAGE = 50          # DSpace default page-size ceiling; staying inside it needs no paging logic

_COLLECTION_TYPES = {
    "ACT": SourceType.STATUTE,
    "AMENDED_ACT": SourceType.STATUTE,
    "REGULATION": SourceType.SUBORDINATE_LEGISLATION,
    "RULE": SourceType.SUBORDINATE_LEGISLATION,
    "RULES": SourceType.SUBORDINATE_LEGISLATION,
    "NOTIFICATION": SourceType.GAZETTE_NOTIFICATION,
    "ORDINANCE": SourceType.STATUTE,
}


def _values(item: dict, field: str) -> list[str]:
    """DSpace metadata cells -> plain values, ignoring language/authority wrappers."""
    meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    cells = meta.get(field) or []
    out = []
    for cell in cells:
        if isinstance(cell, dict):
            value = clean_ws(cell.get("value"))
            if value:
                out.append(value)
    return out


def _value(item: dict, field: str) -> str:
    values = _values(item, field)
    return values[0] if values else ""


class IndiaCodeAdapter(ProviderAdapter):
    """Central Acts and Regulations published by the Department of Legal Affairs."""

    # Must stay `india_code`: Settings.enable_india_code, the request_min_interval_ms
    # entry and legal.LEGAL_PROVIDER_IDS all resolve the adapter by this id.
    id = "india_code"
    label = "India Code (indiacode.gov.in)"
    cost_class = CostClass.FREE
    homepage = SITE
    docs_url = f"{SITE}/rest"
    terms_url = f"{SITE}/terms-of-use-website"
    capabilities = {
        "keyword_search", "statute_lookup", "title_search", "official_fulltext_link",
        "section_headings", "dspace_browse",
    }

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """One DSpace request, mapped defensively; never raises out of this method."""
        filters = request.filters or SearchFilters()
        query = clean_ws(request.query)
        if not query:
            return empty_listing(
                self, request, SEARCH_URL,
                "No search terms were given, so no request was made.",
            )
        params = {"query": query, "size": max(1, min(filters.limit or 25, MAX_PAGE))}
        try:
            payload = http.get_json(SEARCH_URL, provider=self.id, params=params,
                                    cost_class=self.cost_class,
                                    purpose=f"India Code search: {query[:60]}")
            records = self._apply_local_filters(self._map_payload(payload), filters)
            page = self._page_of(payload)
        except BlockedByBudget as exc:
            return robots_disallowed(self, request, exc, SEARCH_URL)
        except (ProviderUnavailable, RuntimeError, ValueError, TypeError) as exc:
            return unavailable(self, request, exc, SEARCH_URL,
                               status="BLOCKED" if looks_like_forbidden(exc) else "ERROR")
        except Exception as exc:  # a malformed upstream payload must not sink a run
            return unavailable(self, request, f"{type(exc).__name__}: {exc}", SEARCH_URL)
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=records,
            total_available=page.get("totalElements"),
            status="OK" if records else "EMPTY",
            access_limitations=(
                "India Code publishes the consolidated text as on the date shown per entry; "
                "amendments not yet carried into the consolidation, and pending ordinances or "
                "court stays, will not appear here. Re-read the official page before citing a "
                "section number."
                if records else
                "The DSpace search returned no rows for this query. India Code indexes only "
                "Central Acts, Regulations, Rules and notifications — State legislation and "
                "most ministry circulars are not in it."
            ),
        )

    @staticmethod
    def _page_of(payload: dict) -> dict:
        """DSpace puts the page counters on the searchResult, not on the envelope."""
        if not isinstance(payload, dict):
            return {}
        embedded = payload.get("_embedded") if isinstance(payload.get("_embedded"), dict) else {}
        search = embedded.get("searchResult") if isinstance(embedded.get("searchResult"), dict) else {}
        for candidate in (search.get("page"), payload.get("page")):
            if isinstance(candidate, dict) and candidate.get("totalElements") is not None:
                return candidate
        return {}

    def _map_payload(self, payload: dict) -> list[NormalizedRecord]:
        """Both DSpace envelopes are handled: the paged searchResult and a bare object.

        A live `size=1` probe against this instance returned `_embedded.searchResult.
        _embedded.objects[]`; some proxy/cache paths on the same host have returned the
        single `indexableObject` envelope instead. Accepting both costs nothing and
        avoids silently reporting EMPTY when the rows are present.
        """
        payload = payload if isinstance(payload, dict) else {}
        embedded = payload.get("_embedded") if isinstance(payload.get("_embedded"), dict) else {}
        search = embedded.get("searchResult") if isinstance(embedded.get("searchResult"), dict) else {}
        objects = search.get("_embedded", {}).get("objects", []) if isinstance(
            search.get("_embedded"), dict) else []
        objects = objects or embedded.get("objects") or []
        items = []
        for wrapper in objects if isinstance(objects, list) else []:
            if not isinstance(wrapper, dict):
                continue
            item = wrapper.get("_embedded", {}).get("indexableObject") or {}
            if not isinstance(item, dict):
                item = wrapper
            if isinstance(item, dict) and item.get("uuid"):
                items.append(item)
        if not items:  # bare single-object envelope
            direct = embedded.get("indexableObject")
            if isinstance(direct, dict) and direct.get("uuid"):
                items.append(direct)
        return self.records(items, self.to_record)

    def _apply_local_filters(self, records: list[NormalizedRecord],
                             filters: SearchFilters) -> list[NormalizedRecord]:
        """Client-side narrowing of what the API returned (labelled as such upstream)."""
        out = records
        if filters.year_from:
            out = [r for r in out if (r.year or 0) >= filters.year_from]
        if filters.year_to:
            out = [r for r in out if (r.year or 9999) <= filters.year_to]
        if filters.jurisdiction:
            needle = filters.jurisdiction.strip().lower()
            out = [r for r in out if needle in (r.jurisdiction or "").lower()
                   or needle in str(r.raw.get("state_name", "")).lower()]
        if filters.title:
            needle = clean_ws(filters.title).lower()
            out = [r for r in out if needle in r.title.lower()]
        return out[: max(1, filters.limit or 25)]

    # ------------------------------------------------------------------ mapping

    def to_record(self, item: dict) -> NormalizedRecord | None:
        if not isinstance(item, dict):
            return None
        title = clean_ws(_value(item, "dc.title") or item.get("name"))
        if not title:
            return None
        uuid = clean_ws(item.get("uuid") or item.get("id"))
        handle = clean_ws(item.get("handle"))
        landing = f"{SITE}/handle/{handle}" if handle else f"{API}/core/items/{uuid}"
        collection = _value(item, "dc.identifier.collection").upper()
        issued = parse_site_date(_value(item, "dc.date.issued")) or _value(item, "dc.date.issued")
        parent_act = _value(item, "dc.identifier.act_name")
        repealed = _value(item, "dc.identifier.repealed").lower() or _value(
            item, "dc.identifier.act_repealed").lower()
        if repealed == "true":
            legal_status, status_basis = LegalStatus.REPEALED, "India Code flags this entry as repealed"
        elif repealed == "false":
            legal_status, status_basis = LegalStatus.IN_FORCE, (
                "India Code flags this entry as not repealed; consolidation date not "
                "separately confirmed")
        else:
            legal_status, status_basis = legal_status_from_words(title)

        # India Code indexes individual sections as their own items ("Definitions.",
        # "Settlement of disputes."). Their bare headings are not unique across statutes,
        # so the citation title carries the parent Act and the dedupe key stays honest.
        entry_level = collection
        display_title = title
        classify_against = title
        if collection == "SECTION" and parent_act:
            display_title = f"{parent_act}: {title}"
            classify_against = parent_act
        binding = binding_flags_for_regulator(classify_against)
        kind = (SourceKind.OFFICIAL_POLICY_DOCUMENT
                if binding["binding_status"] == "VOLUNTARY_GUIDANCE"
                else SourceKind.PRIMARY_LEGAL_AUTHORITY)
        ministry = _value(item, "dc.identifier.ministry_name")
        department = _value(item, "dc.identifier.department_name")
        record = legal_record(
            self,
            title=display_title,
            url=landing,
            landing_url=landing,
            # No direct file URL exists in a DSpace search response: the PDF/text lives two
            # hops away (item -> bundles -> bitstreams -> content). text_bitstreams() and
            # fulltext_links() resolve it on request, so nothing is guessed here.
            fulltext_url="",
            provider_record_id=uuid,
            kind=kind,
            source_type=source_type_for(title, default=_COLLECTION_TYPES.get(collection, SourceType.STATUTE)),
            jurisdiction="India",
            published_on=issued if re.match(r"^\d{4}-\d{2}-\d{2}$", issued or "") else "",
            year=title_year(title) or year_of(issued),
            abstract=truncate(_value(item, "dc.description"), 800),
            issuer="; ".join(p for p in (ministry, department) if p) or "Government of India",
            access=RetrievalAccess.FULL_TEXT_OPEN,
            binding=binding,
            external_ids={"dspace_uuid": uuid, "handle": handle,
                          "act_id": _value(item, "dc.identifier.act_id"),
                          "act_number": _value(item, "dc.identifier.act_number")},
            raw={
                "entry_level": entry_level,
                "source_heading": title if display_title != title else "",
                "dspace_collection": collection,
                "parent_act_name": parent_act,
                "parent_act_year": _value(item, "dc.date.act_year"),
                "state_name": _value(item, "dc.identifier.state_name"),
                "entry_date": _value(item, "dc.date.entry_date"),
                "last_modified": clean_ws(item.get("lastModified")),
                "legal_status_basis": status_basis,
                "repealed_flag": repealed or "absent",
                "raw_identifier_uri": _value(item, "dc.identifier.uri"),
                "api_item": f"{API}/core/items/{uuid}",
                "official_homepage": SITE,
            },
        )
        return record

    # ------------------------------------------------------------- provision text

    def text_bitstreams(self, http: HttpGateway, record: NormalizedRecord) -> list[dict]:
        """Bundle/bitstream inventory for an item (PDF + extracted text)."""
        uuid = record.external_ids.get("dspace_uuid") or record.provider_record_id
        if not uuid:
            return []
        bundles, failure = fetch_page(http, self, f"{API}/core/items/{uuid}/bundles",
                                      accept="application/json")
        if failure:
            return []
        out: list[dict] = []
        try:
            payload = json.loads(bundles)
        except ValueError:
            return []
        for bundle in payload.get("_embedded", {}).get("bundles", []) or []:
            name = clean_ws(bundle.get("name"))
            bid = clean_ws(bundle.get("uuid") or bundle.get("id"))
            if not bid:
                continue
            bs_body, failure = fetch_page(http, self,
                                          f"{API}/core/bundles/{bid}/bitstreams?size=50",
                                          accept="application/json")
            if failure:
                continue
            try:
                bs_payload = json.loads(bs_body)
            except ValueError:
                continue
            for bitstream in bs_payload.get("_embedded", {}).get("bitstreams", []) or []:
                out.append({
                    "bundle": name,
                    "uuid": clean_ws(bitstream.get("uuid") or bitstream.get("id")),
                    "name": clean_ws(bitstream.get("name")),
                    "size_bytes": bitstream.get("sizeBytes"),
                    "content_url": ((bitstream.get("_links") or {}).get("content") or {}).get("href", ""),
                })
        return out

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        return [b["content_url"] for b in self.text_bitstreams(http, record)
                if b.get("content_url")]

    def section_headings(self, http: HttpGateway, record: NormalizedRecord,
                         *, limit: int = 60) -> dict[str, Any]:
        """Section/regulation headings printed in the consolidated text itself.

        Returns `{"status": ..., "headings": [...], "note": ...}`. When the text stream
        is missing or is a scanned PDF with no extractable text, status explains that —
        it never returns headings the document does not print.
        """
        streams = [b for b in self.text_bitstreams(http, record)
                   if b.get("name", "").endswith(".txt") or b.get("bundle") == "TEXT"]
        if not streams:
            return {
                "status": "NO_TEXT_STREAM",
                "headings": [],
                "note": ("India Code holds only the PDF for this entry (or the TEXT bundle is "
                         "empty), so no section text can be read mechanically. Open "
                         f"{record.landing_url or record.url} and cite by page."),
            }
        body, failure = fetch_page(http, self, streams[0]["content_url"] or "",
                                   accept="text/plain")
        if failure:
            return {"status": failure.status, "headings": [], "note": failure.access_limitations}
        arrangement = self._arrangement_of_sections(body)
        headings = extract_headings(body, limit=limit)
        if not headings and not arrangement:
            return {
                "status": "NO_MATCHING_HEADINGS",
                "headings": [],
                "note": ("The extracted text does not print section headings in a recognisable "
                         "form; no locator may be quoted from it without a human read."),
            }
        return {
            "status": "OK",
            "headings": arrangement or headings,
            "text_chars": len(body),
            "note": "Headings are copied verbatim from the extracted text stream; the numbering "
                    " still has to be checked against the consolidated PDF before citing.",
        }

    def section_entries(self, http: HttpGateway, record: NormalizedRecord,
                       *, limit: int = 60) -> dict[str, Any]:
        """The per-section entries India Code itself publishes for the parent Act.

        India Code indexes each section as its own DSpace item whose handle page cites
        that section, which is a better locator source than scraping the PDF text. This
        derives them from a search on the Act's own title — so the coverage is exactly
        whatever that query returned, and the note says so.
        """
        parent = clean_ws(record.raw.get("parent_act_name")) or record.title
        response = self.search(http, SearchRequest(
            query=parent, filters=SearchFilters(title=parent, limit=max(limit, 25))))
        sections = [
            r for r in response.records
            if r.raw.get("entry_level") == "SECTION"
            and (r.external_ids.get("act_id") == record.external_ids.get("act_id")
                 or clean_ws(r.raw.get("parent_act_name")).lower() == parent.lower())
        ]
        if not sections:
            return {
                "status": "NO_SECTION_ENTRIES" if response.status == "OK" else response.status,
                "headings": [],
                "note": response.access_limitations or (
                    f"No per-section items came back for {parent!r}; use section_headings() "
                    "on the consolidated text instead."),
            }
        return {
            "status": "OK",
            "headings": [{
                "ref": "",
                "heading": clean_ws(r.raw.get("source_heading")) or r.title,
                "locator": r.url,
            } for r in sections[:limit]],
            "note": (
                f"Derived from {len(sections)} SECTION-level items India Code returned for "
                f"{parent!r}; section numbers are not printed in those titles, so each locator "
                "is the repository handle page for that section — open it and read the number."
            ),
        }

    def _arrangement_of_sections(self, text: str) -> list[dict]:
        """The 'ARRANGEMENT OF SECTIONS' front matter, when the statute prints one."""
        match = re.search(r"ARRANGEMENT OF (?:SECTIONS|PROVISIONS)(.*?)\(^1?\)?\s*$",
                          text or "", re.I | re.S)
        window = match.group(1) if match else ""
        if not window:
            return []
        out = []
        for line in window.splitlines():
            m = re.match(r"\s*(\d+[A-Za-z]?(?:\.\d+)?)\s+(.+?)\s*$", line)
            if m and len(clean_ws(m.group(2))) > 3:
                out.append({"ref": m.group(1), "heading": truncate(clean_ws(m.group(2)), 160),
                            "locator": f"arrangement of sections: {m.group(1)}"})
            if len(out) >= 200:
                break
        return out

    # ------------------------------------------------------------- browsing aids

    def browse_collection(self, http: HttpGateway, collection: str = "dateissued",
                          limit: int = 20) -> SearchResponse:
        """A verified DSpace browse route, used as a 'what is newest' fallback."""
        body, failure = fetch_page(http, self, f"{API}/discover/browses/{collection}/items",
                                   params={"size": max(1, min(limit, MAX_PAGE))},
                                   accept="application/json")
        if failure:
            return failure
        try:
            payload = json.loads(body)
        except ValueError:
            return unavailable(self, None, RuntimeError("browse response was not JSON"),
                               f"{API}/discover/browses/{collection}/items")
        items = []
        for wrapper in payload.get("_embedded", {}).get("objects", []) or []:
            item = wrapper.get("_embedded", {}).get("indexableObject") if isinstance(wrapper, dict) else None
            if isinstance(item, dict) and item.get("uuid"):
                items.append(item)
        records = self.records(items, self.to_record)
        return SearchResponse(
            provider=self.id, query_text=f"browse:{collection}", records=records,
            status="OK" if records else "EMPTY",
            access_limitations=(
                "This is the repository's own browse listing (newest entries first), not a "
                "keyword search; use it to spot recent notifications only."
            ),
        )
