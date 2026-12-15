"""e-Gazette of India adapter — the authoritative *publication event* for an instrument.

The Central e-Gazette (Department of Publications, https://egazette.gov.in) is where a Central
Act's commencement notification, a set of rules, or a regulator instrument is actually
published. It proves one thing nothing else in this stack can prove on its own: that the
Government placed this text on the Gazette on the printed date. The operative legal fact — "the
Act came into force on 9 February 2007 by virtue of S.O. 131(E)" — exists nowhere else. It does
**not** prove the instrument is in force for your purpose today: a court may have stayed it, a
later notification may have superseded it, and not every section need have commenced.
``raw["proves"]`` records the narrow claim on every row so a downstream tool cannot widen it.

Parts of the Gazette: Part I (Ordinary — Acts, ordinances), Part II Section 1 (subordinate
legislation), Part III (Extraordinary — notifications, S.O. numbers). The part is a fact a
researcher supplies; this adapter copies only a Part token a page actually printed, because
guessing a Part is how a citation ends up pointing at the wrong book.

WHAT THIS PROBE ACTUALLY SAW (2026-12-11, from this workstation, project User-Agent, one
request per URL):

  GET https://egazette.gov.in/                          -> 200 text/html, 66 KB,
      ``<title>eGazette Home``. Server-rendered, and it printed **exactly one** document-shaped
      href in the entire page: ``SearchMenu.aspx``. It also carries
      ``<script>history.go(2)</script>`` (it expects to be arrived at from elsewhere). No
      notification rows, no Part listing, no gazette PDF on it.
  GET https://egazette.gov.in/SearchMenu.aspx           -> 200, ~19.5 KB, **0 anchors**
  GET https://egazette.gov.in/AdvancedSearch.aspx       -> 200, ~19.6 KB, **0 anchors**
  GET https://egazette.gov.in/WriteReadData/userlk/RecentUploads.aspx
                                                        -> 200, ~19.6 KB, 2 layout tables,
                                                          **0 anchors**, carries __VIEWSTATE
  GET https://egazette.gov.in/OrdinaryGazette.aspx
      /ExtraordinaryGazette.aspx /DepartmentWiseGazette.aspx /GazetteArchive.aspx
                                                        -> all 200, all ~19.5 KB shells
  GET https://egazette.gov.in/robots.txt                -> HTTP 404 (no robots file served;
      the body is an IIS "404 - File or directory not found." shell). ``http.py`` treats an
      unreadable robots.txt as "proceed cautiously", its own documented behaviour; nothing here
      bypasses a rule that *is* readable.
  GET https://egazette.nic.in/                          -> DNS does not resolve from here.

WHY THERE IS NO AUTOMATED SEARCH ON THIS SOURCE
  Every listing page is the same ASP.NET WebForms chrome. The document list is produced by a
  postback (``__VIEWSTATE`` / ``__EVENTVALIDATION``) to the same URL, and the HTML reaching a
  GET-only client contains no links at all. This platform's gateway issues GETs, so the
  notification list cannot be read automatically. A keyword search would need a scripted
  session, which this project does not drive and will not fake a result for.

WHAT THIS ADAPTER THEREFORE DOES
  * ``search()`` walks ``LISTING_PATHS`` anyway — a portal this fragile changes, and an
    unparseable answer must be *observed*, not assumed. If any page starts returning real rows
    they are mapped normally; today the honest outcome is METADATA_ONLY carrying the per-URL
    reasons and the exact page a researcher should open. **No status here ever claims a result
    set the portal did not deliver.**
  * ``record_from_gazette_page()`` is the supported path: the researcher saves the page
    themselves, and a record is built from what that HTML prints (an ``S.O. 123(E)`` serial, a
    labelled date, the document's own title heading). Absent pieces stay empty. It never invents
    an S.O. number and never completes a partial date.

MAINTAINER — when the portal changes:
  Open https://egazette.gov.in in a browser, use Search Menu, and copy the URL of the Part-wise
  results page (it carries ``Part``/``Language``/``Date`` values and leads to
  ``DisplayDetails.aspx`` or a ``.pdf``). If that URL is reachable by plain GET and its rows are
  in the HTML, put it in ``LISTING_PATHS``. The row readers (``parse_document_rows``, then
  ``link_rows``) are host-agnostic and need no change; the URL list is the only edit.
"""
from __future__ import annotations

import json
import re
from typing import Any

from legalresearch.domain.enums import CostClass, ProviderId, SourceType
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway
from legalresearch.providers.legal._common import (
    binding_flags_for_regulator, document_links, empty_listing, fetch_page, legal_record,
    link_rows, parse_document_rows, parse_site_date, response, source_type_for, title_year,
    unavailable, year_of,
)

SITE = "https://egazette.gov.in"
MIRROR = "https://egazette.nic.in"      # did not resolve from the probe host
HOME = f"{SITE}/"

#: Verified 200 as of 2026-12-11 — and verified to contain no document links at all.
#: Kept as fetch targets so a portal change is detected rather than assumed.
LISTING_PATHS: tuple[str, ...] = (
    f"{SITE}/SearchMenu.aspx",
    f"{SITE}/WriteReadData/userlk/RecentUploads.aspx",
    f"{SITE}/ExtraordinaryGazette.aspx",
    f"{SITE}/DepartmentWiseGazette.aspx",
)

#: Where a human should be sent. All verified 200; all shells to a GET client.
HUMAN_PATHS: dict[str, str] = {
    "search": f"{SITE}/SearchMenu.aspx",
    "advanced_search": f"{SITE}/AdvancedSearch.aspx",
    "ordinary": f"{SITE}/OrdinaryGazette.aspx",
    "extraordinary": f"{SITE}/ExtraordinaryGazette.aspx",
    "department_wise": f"{SITE}/DepartmentWiseGazette.aspx",
    "recent_uploads": f"{SITE}/WriteReadData/userlk/RecentUploads.aspx",
    "archive": f"{SITE}/GazetteArchive.aspx",
}

MAX_PAGES = 4          # bounded walk over LISTING_PATHS; a search never exceeds 5 fetches
MAX_RECORDS = 25

_SHELL_REASON = (
    "The e-Gazette renders every listing through an ASP.NET WebForms postback (__VIEWSTATE / "
    "__EVENTVALIDATION). Verified on 2026-12-11: SearchMenu, AdvancedSearch, RecentUploads, "
    "Ordinary/Extraordinary/DepartmentWise Gazette and GazetteArchive all answer HTTP 200 with "
    "~19.5 KB of site chrome and zero document anchors. This gateway issues GETs only, so the "
    "notification list cannot be read automatically. Nothing was guessed in its place: no "
    "titles, no S.O. numbers, no dates."
)

_PROVES = (
    "the publication event only: this is the copy the Government placed on the Central "
    "e-Gazette, on the date the page prints. It does not prove present currency, that every "
    "section commenced, or any judicial treatment. Read the notification text and look for a "
    "later notification."
)

# Only a *printed* part token, kept in the form the source wrote.
_PART_RE = re.compile(r"\bpart[\s\-:]*(I{1,3}|IV?|V|VI{0,3}|[1-3])\b", re.I)
# References the source actually printed. Two families: the S.O./C.O. serial that is the real
# gazette identifier, and a labelled "Gazette No. nnnn/yyyy". Both are shape-tested so a bare
# cell index or a lone year can never become a reference number.
_SERIAL_RE = re.compile(r"\b([SC])\.?\s?O\.\s*(\d{2,7})\s*\(([EWTH])\)", re.I)
_REF_RE = re.compile(
    r"\b((?:gazette|extraordinary|notification|supplement|f\.\s*no\.?)\s*(?:no|number|#)?\.?\s*"
    r"[:\-]?\s*\d{2,}[-/]\d{2,4}(?:[-/][0-9A-Za-z]+)*)", re.I)
_DATE_SHAPE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class EGazetteAdapter(ProviderAdapter):
    """Notifications published in the Gazette of India (Parts I, II and III)."""

    id = "e_gazette"
    label = "e-Gazette of India"
    provider_id = ProviderId.E_GAZETTE
    jurisdiction = "India"
    cost_class = CostClass.FREE
    homepage = SITE
    docs_url = HUMAN_PATHS["search"]
    terms_url = f"{SITE}/Disclaimer.aspx"       # path not verified by the probe
    capabilities = {"keyword_search", "listing_browse", "gazette_notification_intake"}

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """Walk the candidate listing pages; report the real outcome of each.

        Today they all answer with a postback shell, so the honest result is a metadata-only
        response naming the page a researcher should open. If one ever returns rows, they are
        mapped through the same ``legal_record`` path as everything else here.
        """
        filters = request.filters or SearchFilters()
        limit = max(1, min(filters.limit or MAX_RECORDS, MAX_RECORDS))
        records: list[NormalizedRecord] = []
        attempts: list[dict[str, str]] = []
        untitled = 0

        for url in LISTING_PATHS[:MAX_PAGES]:
            body, failure = fetch_page(
                http, self, url, request=request, accept="text/html",
                purpose=f"e-Gazette listing probe: {url.split('/', 3)[-1][:60]}")
            if failure is not None:
                attempts.append({"url": url, "outcome": failure.status,
                                 "why": failure.error or failure.access_limitations})
                continue
            rows = self._rows(body, url, limit)
            untitled += self._count_untitled(body, url)
            if not rows:
                attempts.append({"url": url, "outcome": "SHELL",
                                 "why": "answered, but the HTML carried no subject+date table "
                                        "and no labelled document links"})
                continue
            for row in rows:
                record = self.to_record(row, request)
                if record is not None:
                    records.append(record)
            attempts.append({"url": url, "outcome": "ROWS", "why": f"{len(rows)} rows"})
            if records:
                break       # one answering page is enough; do not spend the walk on more

        records = self._apply_local_filters(records, filters, limit, request.query)
        note = self._note(attempts, untitled)

        if records:
            return SearchResponse(
                provider=self.id, query_text=request.query, records=records,
                total_available=len(records), status="OK", access_limitations=note)
        blocked = next((a for a in attempts if a["outcome"] in ("BLOCKED", "ERROR")), None)
        if blocked is not None:
            return response(self, request, status=blocked["outcome"], why=note,
                            error=f"{blocked['url']}: {blocked['why']}"[:300])
        if any(a["outcome"] == "ROWS" for a in attempts):
            # rows existed but none survived (no URL, or the local filters removed them)
            return empty_listing(self, request, attempts[0]["url"], note)
        if any(a["outcome"] == "SHELL" for a in attempts):
            # reached the portal, got chrome, got nothing to read -> say precisely that
            return response(self, request, status="METADATA_ONLY", why=note)
        return unavailable(self, request,
                           RuntimeError(note or "no listing candidate was reachable"),
                           HOME, status="ERROR")

    # ----------------------------------------------------------------- parsing

    def _rows(self, body: str, url: str, limit: int) -> list[dict]:
        """Table rows, then a plain anchor list; JSON if the Department ever publishes one."""
        rows = parse_document_rows(body, url, limit=limit)
        for row in rows:
            row["source_path"] = "table"
        if rows:
            return rows
        if body.strip()[:1] in "{[":
            mapped = self._map_json_rows(body, url, limit)
            if mapped:
                return mapped
        out = link_rows(body, url, limit=limit)
        for row in out:
            row["source_path"] = "links"
        return out

    def _map_json_rows(self, body: str, url: str, limit: int) -> list[dict]:
        """Accept a JSON listing if one ever exists. Never observed; nothing is invented."""
        try:
            payload = json.loads(body)
        except ValueError:
            return []
        if isinstance(payload, list):
            candidates: Any = payload
        elif isinstance(payload, dict):
            candidates = (payload.get("data") or payload.get("rows")
                          or payload.get("results") or payload.get("Records") or [])
        else:
            candidates = []
        out: list[dict] = []
        for item in candidates if isinstance(candidates, list) else []:
            if not isinstance(item, dict):
                continue
            title = self._first(item, ("title", "Title", "notification_title", "subject",
                                       "Subject", "name"))
            href = self._first(item, ("url", "Url", "pdf", "PDF", "link", "file", "document"))
            printed_date = self._first(item, ("date", "Date", "publish_date", "pub_date",
                                              "uploaded_on", "gazette_date"))
            if not title or not href:
                continue
            out.append({
                "title": title, "url": href, "landing_url": url,
                "date": parse_site_date(printed_date), "date_raw": printed_date,
                "ambiguous_date": False,
                "ref_no": self._first(item, ("ref_no", "RefNo", "gazette_no", "notification_no",
                                             "so_number")),
                "source_path": "json",
            })
            if len(out) >= limit:
                break
        return out

    @staticmethod
    def _first(item: dict, keys: tuple[str, ...]) -> str:
        for key in keys:
            value = clean_ws(item.get(key))
            if value:
                return value
        return ""

    def _count_untitled(self, body: str, url: str) -> int:
        """Links that point at a document but print no descriptive anchor text (dropped)."""
        titled = {link["url"] for link in document_links(body, url)}
        every = {link["url"] for link in document_links(body, url, pdf_only=False)}
        return len(every - titled)

    # ------------------------------------------------------------------ mapping

    def to_record(self, row: dict, request: SearchRequest | None = None
                  ) -> NormalizedRecord | None:
        if not isinstance(row, dict):
            return None
        title = clean_ws(row.get("title"))
        url = clean_ws(row.get("url"))
        # A gazette row without its document URL proves nothing and cannot be checked later,
        # so it is dropped instead of being carried as a bare citation.
        if len(title) < 6 or not url.startswith("http"):
            return None
        printed_ref = clean_ws(row.get("ref_no"))
        gazette_ref = self._gazette_ref(printed_ref, title)
        part = self._part_printed(f"{title} {url}")
        published = clean_ws(row.get("date"))
        external: dict[str, Any] = {}
        if part:
            external["part"] = part
        if gazette_ref:
            external["gazette_ref"] = gazette_ref
            external["serial_number"] = gazette_ref
        record = legal_record(
            self,
            title=truncate(title, 400),
            url=url,
            landing_url=clean_ws(row.get("landing_url")) or HOME,
            fulltext_url=(url if url.lower().split("?")[0].endswith((".pdf", ".htm", ".html"))
                          else ""),
            provider_record_id=gazette_ref or url,
            source_type=source_type_for(title, url, default=SourceType.GAZETTE_NOTIFICATION),
            jurisdiction=self.jurisdiction,
            published_on=published if _DATE_SHAPE.match(published) else "",
            year=title_year(title) or year_of(published or clean_ws(row.get("date_raw"))),
            issuer=self.issuer_name(),
            binding=self._binding(title),
            external_ids=external,
            raw={
                "proves": _PROVES,
                "listing_url": clean_ws(row.get("landing_url")) or HOME,
                "row_reader": clean_ws(row.get("source_path")),
                "date_printed": clean_ws(row.get("date_raw")),
                "date_ambiguous": bool(row.get("ambiguous_date")),
                "ref_printed": printed_ref,
                "gazette_ref_printed": bool(gazette_ref),
                "part_printed": part,
                "listing_is_a_search": False,     # no confirmed search contract
                "official_homepage": SITE,
                "mirror_host_unresolved": MIRROR,
            },
        )
        record.query_label = clean_ws(request.label) if request is not None else ""
        record.query_code = clean_ws(request.code) if request is not None else ""
        return record

    @staticmethod
    def issuer_name() -> str:
        return "Department of Publication, Ministry of Planning (Gazette of India)"

    @staticmethod
    def _part_printed(text: str) -> str:
        m = _PART_RE.search(clean_ws(text))
        # The substring exactly as printed ("PART III" stays upper-case): the Part letter is the
        # datum, and re-casing it would put this adapter's formatting into the record.
        return clean_ws(m.group(0)) if m else ""

    @staticmethod
    def _gazette_ref(*texts: str) -> str:
        """A reference literally printed in the row. Never assembled, never completed."""
        for text in texts:
            value = clean_ws(text)
            m = _SERIAL_RE.search(value)
            if m:
                return f"{m.group(1).upper()}.O. {m.group(2)}({m.group(3).upper()})"
            m = _REF_RE.search(value)
            if m:
                return clean_ws(m.group(1))[:120]
        return ""

    def _binding(self, title: str) -> dict[str, Any]:
        """``binding_flags_for_regulator`` plus the gazette-specific caveat.

        A notification is binding by nature, but so is a Gazette notice of an appointment or a
        tender — the words in the title decide, and where the title is silent the record stays
        UNDETERMINED rather than being upgraded to law. ``AuthorityWeight`` has no member for
        "instrument published in the Gazette", so the weight remains UNKNOWN and the binding
        status travels separately in ``raw``.
        """
        flags = binding_flags_for_regulator(title)
        flags["note"] = (
            f"{flags['note']} Gazette publication is evidenced by the linked copy; the legal "
            "effect still turns on the text of the notification and on any later notification, "
            "both of which a human has to read."
        )
        return flags

    # ------------------------------------------------ manual intake (researcher-run)

    def record_from_gazette_page(self, html: str, url: str,
                                 part: str = "") -> NormalizedRecord | None:
        """Build a record from a saved Gazette page the researcher opened themselves.

        Reads only what the page prints: an ``S.O. 123(E)``-style serial, a date next to a
        "dated"/"dt." label, and the document's own <title>/<h1>. Anything absent stays empty,
        and without both a title and a URL there is no record.
        """
        text = re.sub(r"<[^>]+>", " ", clean_ws(html))
        gazette_ref = self._gazette_ref(text)
        date = ""
        labelled = re.search(
            r"(?:dated|dtd\.?|dt\.?|published in the gazette)[\s:.]{0,10}(?:the\s+)?(?:of\s+)?"
            r"(\d{1,2}(?:st|nd|rd|th)?[\s./-]+[A-Za-z]{3,9}\s*,?\s*\d{4}"
            r"|\d{1,2}[./-]\d{1,2}[./-]\d{4})",
            text, re.I)
        if labelled:
            printed = labelled.group(1)
            # "the 15th March, 2024" is how the Gazette prints a date; the ordinal suffix is
            # typography on the same day number, so removing it reads the printed date rather
            # than completing one. Anything the page does not print stays empty.
            date = parse_site_date(re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", printed))
        title = ""
        for pattern in (r"<title[^>]*>([^<]{12,200})</title>",
                        r"<h[12][^>]*>([^<]{12,200})</h[12]>"):
            hit = re.search(pattern, html or "", re.I)
            if hit:
                title = clean_ws(hit.group(1))
                break
        if not title or not clean_ws(url).startswith("http"):
            return None
        return self.to_record({
            "title": title,
            "url": clean_ws(url),
            "landing_url": clean_ws(url),
            "date": date,
            "date_raw": labelled.group(1) if labelled else "",
            "ambiguous_date": False,
            "ref_no": gazette_ref,
            "source_path": "researcher-saved page",
        })

    # ----------------------------------------------------------------- filtering

    def _apply_local_filters(self, records: list[NormalizedRecord], filters: SearchFilters,
                             limit: int, query: str = "") -> list[NormalizedRecord]:
        """Client-side narrowing, and an honest match flag on each surviving row."""
        terms = self.query_terms(query, filters)
        out = records
        if filters.year_from:
            out = [r for r in out if (r.year or 0) >= filters.year_from]
        if filters.year_to:
            out = [r for r in out if (r.year or 9999) <= filters.year_to]
        if filters.jurisdiction:
            needle = filters.jurisdiction.strip().lower()
            out = [r for r in out if needle in (r.jurisdiction or "").lower()]
        for record in out:
            haystack = f"{record.title} {record.abstract}".lower()
            record.raw["query_term_match"] = bool(terms) and all(
                term in haystack for term in terms)
        if terms:
            out = sorted(out, key=lambda r: not r.raw["query_term_match"])
        return out[:limit]

    @staticmethod
    def query_terms(query: str = "", filters: SearchFilters | None = None) -> list[str]:
        """Significant words from the query (and a supplied title), lower-cased."""
        text = f"{clean_ws(query)} {clean_ws(getattr(filters, 'title', ''))}".lower()
        return [t for t in re.split(r"\s+(?:AND|OR|NOT)\s+|\s+|[\",;:()]", text)
                if len(t) > 2 and not t.isdigit()]

    def _note(self, attempts: list[dict[str, str]], untitled: int) -> str:
        outcomes = " | ".join(
            f"{a['url'].replace(SITE, '') or '/'} -> {a['outcome']}"
            f"{' (' + a['why'][:110] + ')' if a['why'] else ''}" for a in attempts)
        paths = "\n".join(f"  {name}: {url}" for name, url in HUMAN_PATHS.items())
        head = (
            "The Central e-Gazette has no confirmed machine-readable keyword search. The "
            "candidates were fetched and their real outcomes are listed below. Any year or term "
            "narrowing was applied client-side to the rows returned, not by the server."
        )
        tail = ""
        if untitled:
            tail = (f" {untitled} document link(s) carried no descriptive anchor text and were "
                    "dropped rather than titled from their filenames.")
        maintainer = (f" If every candidate failed, the portal has moved: open "
                      f"{HUMAN_PATHS['search']} in a browser, copy the Part-wise results URL, "
                      "and put it in LISTING_PATHS in this module.")
        return (f"{head} {outcomes}.{tail}{maintainer}\n{_SHELL_REASON}\n"
                "Open one of these in a browser and register the notification by hand (title, "
                "S.O. number, date, part), or hand the saved page to "
                f"record_from_gazette_page(html, url):\n{paths}")

    # ------------------------------------------------------------------ plumbing

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        return [record.url] if record.url.startswith("http") else []

    def status(self) -> dict:
        data = super().status()
        # Deliberately empty: every verified path returns a shell, so none is a working listing.
        data["verified_listing_paths"] = []
        data["verified_shell_paths"] = list(HUMAN_PATHS.values())
        data["human_paths"] = dict(HUMAN_PATHS)
        return data
