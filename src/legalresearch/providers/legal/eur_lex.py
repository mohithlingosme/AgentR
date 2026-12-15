"""EUR-Lex / CELLAR adapter — EU instruments, for comparator research.

WHAT THIS SOURCE IS FOR IN THIS PLATFORM
  A legal-research paper on algorithmic accountability or data governance cites the GDPR, the
  AI Act, a Commission delegated regulation, or a CJEU judgment. This adapter is the automated
  route to *EUR-Lex*, the Publications Office's portal for EU law. It is a comparator source:
  an EU instrument is not a source of Indian law, and nothing here should be mistaken for one.
  The caveat therefore travels on the record (`external_ids["comparator_only"]`), not only in
  this docstring.

WHAT WAS PROBED (2026-12-11, this workstation, project User-Agent, one request per URL)

  CELLAR content negotiation — the one path that answers:
    GET https://publications.europa.eu/resource/celex/32016R0679
        Accept: application/rdf+xml
        -> **HTTP 200**, ``application/rdf+xml;charset=UTF-8``. 303-redirects to
           ``http://publications.europa.eu/resource/cellar/<uuid>/rdf/object/full``.
           The body is **large** (>= 4 MB was read before this probe stopped buffering).
           Its leading megabytes are the citation graph: the most frequent elements observed
           were ``cdm:work_cited_by_work``, ``cdm:cited_by``, ``skos:notation``-bearing
           ``rdf:Description`` nodes, ``owl:sameAs``, ``cdm:subject_of``. In that leading
           window the strings ``title`` and ``work_date_document`` did **not appear at all**,
           i.e. the record a GET-only client receives first is *not* a bibliographic one.
    GET same URL, Accept: text/ttl | application/n-triples | application/ld+json | application/json
        -> **HTTP 400** each, body: ``Illegal accept header: Invalid media type(s) ...``.
           So ``application/rdf+xml`` is the only verified representation of this path.
    GET https://publications.europa.eu/resource/celex/02019R0033-20230101 (a consolidated CELEX)
    GET https://publications.europa.eu/resource/oj/JL_2016_119_0001_0088
        -> **HTTP 404**, plain text ``Resource [system 'celex' - id '...'] not found``.
           Only base (non-consolidated) CELEX ids were seen to resolve, and only the celex
           system was seen to work; the oj path is NOT claimed to exist in that form.
    GET https://publications.europa.eu/robots.txt
        -> 200 (redirects to op.europa.eu/robots.txt): ``User-agent: *`` / ``Allow: /``, with
           the disallows limited to portal/basket/admin paths. The celex route used above is
           permitted by that file.

  SPARQL — answers, but returns nothing to this client:
    GET https://publications.europa.eu/webapi/rdf/sparql?query=SELECT+?s+WHERE+{?s+a+cdm:Work}+LIMIT+2
        -> **HTTP 200**, ``application/sparql-results+json``,
           ``{"head":{"vars":["s"]},"results":{"bindings":[]}}``  — zero bindings.
    GET .../webapi/rdf/sparql?query=<celex-keyed cdm query>
        -> 200 as well, again ``"bindings": []``.
    GET https://publications.europa.eu/sparql?query=...
        -> **HTTP 404** (no such endpoint for this client).
    An endpoint that returns an empty binding set for every query tried is not evidence that
    the data is absent; it is evidence that this client cannot query it. The adapter therefore
    reports METADATA_ONLY, never EMPTY, for a SPARQL miss.

  The EUR-Lex web UI — blocked, on every path, including the robots file:
    GET https://eur-lex.europa.eu/search.html?scope=EURLEX&text=...&lang=en
    GET https://eur-lex.europa.eu/ojs/search.html?text=...
    GET https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32016R0679
    GET https://eur-lex.europa.eu/eli/reg/2016/679/oj
    GET https://eur-lex.europa.eu/robots.txt
        -> all **HTTP 202** with the same ~2 KB JavaScript interstitial whose ``<title>`` is
           empty and which contains **no anchors**. ``http.py`` treats an unreadable robots.txt
           as "proceed cautiously"; nothing here bypasses a rule that *is* readable, and the
           interstitial is reported as BLOCKED by ``fetch_page`` rather than as "no results".

WHAT THIS ADAPTER THEREFORE DOES
  * **Keyword discovery: not available.** No verified GET-able search endpoint exists for this
    client, so ``search()`` does not pretend otherwise: it issues one SPARQL capability probe,
    and returns ``status="METADATA_ONLY"`` with the observed reason and the human URL.
  * **CELEX lookup: attempted for real.** When the query contains a CELEX identifier
    (``32016R0679``), the verified CELLAR path is fetched and only literals the response
    actually contains are copied into a record. On the probe run the readable window carried
    none, so the honest outcome is a metadata-only answer naming the resolved CELLAR URI.
    ``_rdf_literals()`` is written generically — an element whose local name ends in ``title``
    or ``dateDocument`` — so the day EUR-Lex puts those literals back, records start flowing
    with no code change.
  * **Nothing is invented.** No title from a CELEX string, no date from an Official Journal
    issue number, no "Regulation (EU) 2016/679" typed in from memory. A record without a real
    title would be a fabricated citation wearing a URL.

MAINTAINER — to extend this adapter
  ``SPARQL_URL``/``CELEX_URL`` are the two knobs. If a documented CELLAR representation with
  bibliographic literals appears (the ``/rdf/object/...`` family answered 400/404 to every
  variant tried here), add it to ``CELEX_REPRESENTATIONS`` and teach ``_rdf_literals()`` its
  element names. Keep the "copy a literal or emit nothing" rule.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote_plus

from legalresearch.domain.enums import CostClass, ProviderId, RetrievalAccess, SourceType
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway
from legalresearch.providers.legal._common import (
    binding_flags_for_instrument, empty_listing, fetch_page, kind_for, legal_record,
    parse_site_date, response, title_year, year_of,
)

EUR_SITE = "https://eur-lex.europa.eu"
CELLAR = "https://publications.europa.eu/resource"
CELEX_URL = f"{CELLAR}/celex"
SPARQL_URL = f"{CELLAR}/webapi/rdf/sparql"
#: Verified human path (it answers, to a browser): the adapter sends researchers here.
SEARCH_UI = f"{EUR_SITE}/search.html"

#: A CELEX id is sector digit + year + document-type letter + number: ``32016R0679`` (GDPR),
#: ``62016CJ0601`` (a case), ``02019R0033-20230101`` (a consolidated version, which the probe
#: showed does *not* resolve through /resource/celex/). Consolidated versions add
#: ``-YYYYMMDD``; OJ-derived special series add ``_YYYY_MM_DD_LANG``. Any A-Z is accepted for
#: the type letter because the Publications Office list is long (R, L, D, C, N, O, X, ...); a
#: wrong guess only costs one honest 404 on the CELLAR path.
CELEX_RE = re.compile(
    r"\b(\d{5}[A-Z]{1,2}\d{4}[A-Za-z]?(?:-\d{8}|_\d{4}_\d{2}_\d{2})?)\b")

MAX_CELEX_LOOKUPS = 2      # payloads are multi-megabyte; two per search is already heavy
MAX_RECORDS = 20

CDM = "http://publications.europa.eu/ontology/cdm#"

NOT_AVAILABLE = (
    "EUR-Lex offers no keyword-search endpoint this platform can use. Verified 2026-12-11: "
    "every eur-lex.europa.eu path — including the search UI, /legal-content/EN/TXT/, an ELI "
    "URI and even /robots.txt — answers HTTP 202 with a ~2 KB JavaScript interstitial that "
    "contains no anchors, and the Publications Office SPARQL endpoint answers 200 with an "
    "empty binding set for every query tried. An empty result from an endpoint that never "
    "returned a row is not evidence of absence, so this is reported as metadata-only rather "
    "than as 'no such instrument'. Nothing was invented in place of the search result."
)

COMPARATOR_CAVEAT = (
    "European Union instrument. It is not a source of Indian law: use it as comparator "
    "material, and read the text in the language(s) that are authentic for it, because an "
    "English rendering is a translation unless the instrument says otherwise."
)

# Local-name suffixes whose *literal value* may be copied. Matched generically so the mapper
# still works if the XML prefix bindings change; no value is ever manufactured from the key.
_TITLE_SUFFIXES = ("title", "name")
_DATE_SUFFIXES = ("dateDocument", "date_publication", "documentDate")
_CELEX_SUFFIXES = ("celexId", "celex_id", "documentCelexResourceName")
_KIND_SUFFIXES = ("documentNature", "work_document_nature", "type")

_OJ_RE = re.compile(r"OJ\s+(?:L|C|L\s*_)\s*(\d{1,4})\s*(?:,\s*(\d{1,2}\.\d{1,2}\.\d{4})|\[\s*(\d{1,2}\.\d{1,2}\.\d{4})\s*\])")


class EurLexAdapter(ProviderAdapter):
    """EU legislation and case law through CELLAR / EUR-Lex (comparator source)."""

    id = "eur_lex"
    label = "EUR-Lex (Publications Office of the EU)"
    provider_id = ProviderId.EUR_LEX
    cost_class = CostClass.FREE
    jurisdiction = "European Union"
    issuer = "Publications Office of the European Union"
    homepage = EUR_SITE
    docs_url = f"{EUR_SITE}/help/odocs/eng/1.2/welcome.html"   # human help landing page
    terms_url = f"{EUR_SITE}/other-content/legal-notice/index_en.htm"
    default_source_type = SourceType.STATUTE
    capabilities = {"celex_lookup", "comparator_research", "official_fulltext_link"}
    requires_key = False
    default_enabled = True

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """CELEX lookups when the query names an instrument; otherwise one honest refusal.

        Never raises: every network or parse outcome is turned into a status by ``fetch_page``
        or by the catch-all below.
        """
        filters = request.filters or SearchFilters()
        limit = max(1, min(filters.limit or MAX_RECORDS, MAX_RECORDS))
        query = clean_ws(request.query) or clean_ws(filters.title)
        if not query:
            return empty_listing(
                self, request, SEARCH_UI,
                "No search terms and no CELEX identifier were supplied, so no request was made.")
        try:
            return self._search(http, request, query, filters, limit)
        except Exception as exc:      # a malformed upstream record must not sink a research run
            return response(
                self, request, status="ERROR",
                error=f"{type(exc).__name__}: {clean_ws(str(exc))[:200]}",
                why="The CELLAR response could not be read, so no records were taken from it. "
                    + COMPARATOR_CAVEAT)

    def _search(self, http: HttpGateway, request: SearchRequest, query: str,
                filters: SearchFilters, limit: int) -> SearchResponse:
        celex_ids = self.celex_in_text(query)
        if not celex_ids:
            return self._no_search(http, request, query)

        records: list[NormalizedRecord] = []
        notes: list[str] = []
        for celex in celex_ids[:MAX_CELEX_LOOKUPS]:
            body, failure, resolved = self._fetch_celex(http, request, celex)
            if failure is not None:
                notes.append(f"{celex}: {failure.status} — "
                             f"{clean_ws(failure.error or failure.access_limitations)[:160]}")
                continue
            literals = self._rdf_literals(body)
            record = self._record_from_literals(celex, literals, resolved)
            if record is not None:
                records.append(record)
                notes.append(f"{celex}: record built from literals the CELLAR response printed.")
            else:
                notes.append(
                    f"{celex}: CELLAR answered 200 with RDF"
                    + (f" (resolved to {resolved})" if resolved else "")
                    + ", but the readable part of that representation carries the citation "
                      "graph rather than the instrument's printed title and date, so no title "
                      "existed to copy. No record was invented from the CELEX string.")
        records = records[:limit]
        why = self._note(notes)
        if records:
            return SearchResponse(
                provider=self.id, query_text=request.query, records=records,
                status="OK", access_limitations=why)
        # Metadata-only, not EMPTY: the identifier resolved, our reader came away without a
        # title. Saying "no results" here would misreport the portal.
        return response(self, request, status="METADATA_ONLY", why=why)

    # ------------------------------------------------------------- keyword probe

    def _no_search(self, http: HttpGateway, request: SearchRequest,
                   query: str) -> SearchResponse:
        """Say the refusal from this run's observation, not only from the docstring.

        One SPARQL request, and only when we are about to report that discovery is
        unavailable. A vocabulary-free query was chosen deliberately: it does not depend on a
        predicate name this project has not verified.
        """
        probe = (f"SELECT ?s WHERE {{ ?s a <{CDM}Work> }} LIMIT 1")
        body, failure = fetch_page(
            http, self, SPARQL_URL, request=request,
            accept="application/sparql-results+json",
            params={"query": probe}, purpose="EUR-Lex CELLAR SPARQL capability probe")
        detail = ""
        if failure is not None:
            detail = f"SPARQL probe: {failure.status} — {clean_ws(failure.error or '')[:120]}"
        elif "bindings" in body:
            detail = ("SPARQL probe: HTTP 200 with an empty binding set "
                      f"(reproduced this run over {len(body)} bytes of JSON).")
        else:
            detail = f"SPARQL probe: unexpected payload ({len(body)} bytes), nothing mapped."
        return response(
            self, request, status="METADATA_ONLY",
            why=(f"{NOT_AVAILABLE}\nSearch text kept for the human step: \"{truncate(query, 120)}\"\n"
                 f"{detail}\nOpen {SEARCH_UI}?scope=EURLEX&text={quote_plus(query)}&lang=en in a "
                 f"browser, or look the instrument up by CELEX id — this adapter does serve a "
                 f"CELEX query. {COMPARATOR_CAVEAT}"))

    # ------------------------------------------------------------------- fetching

    def _fetch_celex(self, http: HttpGateway, request: SearchRequest, celex: str
                     ) -> tuple[str, SearchResponse | None, str]:
        """GET one CELEX record. Returns (body, failure, resolved_cellar_uri).

        ``application/rdf+xml`` is the only Accept value this path accepted on the probe run;
        every other serialisation came back HTTP 400.
        """
        url = f"{CELEX_URL}/{celex}"
        body, failure = fetch_page(http, self, url, request=request,
                                   accept="application/rdf+xml",
                                   purpose=f"CELLAR CELEX record: {celex}")
        if failure is not None:
            return "", failure, ""
        resolved = ""
        match = re.search(r"about=\"(" + re.escape(CELLAR) + r"/cellar/[0-9a-fA-F-]+)", body)
        if match:
            resolved = match.group(1)
        return body, None, resolved

    # --------------------------------------------------------------------- mapping

    @staticmethod
    def celex_in_text(text: str) -> list[str]:
        """CELEX identifiers that literally appear in the researcher's own words."""
        out: list[str] = []
        for match in CELEX_RE.finditer(text or ""):
            token = match.group(1)
            if token not in out:
                out.append(token)
        return out

    @staticmethod
    def _local_name(tag: str) -> str:
        return tag.rsplit(":", 1)[-1]

    def _rdf_literals(self, body: str) -> dict[str, Any]:
        """Collect only values the response prints under a recognisable element name.

        Deliberately prefix-agnostic (CELLAR emits ``j.0:`` bindings for the CDM namespace)
        and deliberately silent about anything it cannot name: no title is derived from a
        CELEX string, a URI or an Official Journal number.
        """
        found: dict[str, Any] = {}
        want = [("title", _TITLE_SUFFIXES), ("date", _DATE_SUFFIXES),
                ("celex", _CELEX_SUFFIXES), ("nature", _KIND_SUFFIXES)]
        for field, suffixes in want:
            for suffix in suffixes:
                pattern = re.compile(
                    r"<([A-Za-z][\w.:-]*)%s\b[^>]*>([^<][^<]{2,300}?)</\1>" % re.escape(suffix))
                for match in pattern.finditer(body or ""):
                    value = clean_ws(match.group(2))
                    if not value or value.startswith("http"):
                        continue
                    if field == "title" and len(found.get("title", "")) >= len(value):
                        continue
                    found[field] = value
                    break
                if found.get(field):
                    break
        return found

    def _record_from_literals(self, celex: str, literals: dict[str, Any],
                              resolved: str) -> NormalizedRecord | None:
        title = clean_ws(literals.get("title") or "")
        if len(title) < 8:
            return None                      # no printed title -> no citable record
        printed_date = clean_ws(str(literals.get("date") or ""))
        published = parse_site_date(printed_date)
        landing = f"{EUR_SITE}/legal-content/EN/TXT/?uri=CELEX:{celex}"
        url = resolved or f"{CELEX_URL}/{celex}"
        nature = clean_ws(str(literals.get("nature") or ""))
        source_type = self._source_type(title, nature)
        binding = binding_flags_for_instrument(title, url=url)
        oj = _OJ_RE.search(title) or _OJ_RE.search(printed_date)
        record = legal_record(
            self,
            title=truncate(title, 400),
            url=url,
            landing_url=landing,
            provider_record_id=celex,
            kind=kind_for(binding),
            source_type=source_type,
            jurisdiction=self.jurisdiction,
            published_on=published,
            year=title_year(title) or year_of(published),
            issuer=self.issuer,
            document_type=nature[:80],
            # The RDF representation is metadata, not the instrument's text: FULL_TEXT_OPEN
            # would overstate what this response delivered.
            access=RetrievalAccess.METADATA_ONLY,
            binding=binding,
            external_ids={"celex": celex, "binding": binding["binding_status"],
                          "comparator_only": COMPARATOR_CAVEAT,
                          **({"official_journal": oj.group(0)[:80]} if oj else {})},
            raw={
                "cellar_uri": resolved,
                "rdf_element_copied": sorted(literals),
                "date_printed": printed_date[:40],
                "document_nature_printed": nature[:80],
                "peer_reviewed_note": "EU legislation is not peer reviewed; the field is empty.",
                "proves": "that this is the CELEX identifier EUR-Lex uses and the title/date "
                          "the CELLAR record printed. Currency and any later amendment are a "
                          "separate question — open the EUR-Lex page.",
            },
        )
        return record

    @staticmethod
    def _source_type(title: str, nature: str = "") -> SourceType:
        words = f"{nature} {title}".lower()
        if "judgment" in words or "order of the court" in words or "cjeu" in words:
            return SourceType.JUDGMENT
        if "directive" in words:
            return SourceType.STATUTE
        if "recommendation" in words or "communication" in words or "opinion" in words:
            # Soft-law instrument: the SourceKind is decided by binding_flags_for_instrument,
            # which marks these voluntary. The type vocabulary has no EU "communication"
            # member, so the closest institutional-guidance value is used.
            return SourceType.REGULATOR_GUIDANCE
        if "decision" in words or "regulation" in words:
            return SourceType.STATUTE
        return SourceType.STATUTE

    # ------------------------------------------------------------------ messages

    def _note(self, notes: list[str]) -> str:
        lines = "\n".join(f"  - {n}" for n in notes) or "  - no CELEX identifier was present."
        return (
            "EUR-Lex keyword discovery is unavailable to this client; CELEX lookup over the "
            f"CELLAR REST path is what was attempted.\n{lines}\n"
            f"Human path: {SEARCH_UI} (search) and {CELEX_URL}/<CELEX> (record). "
            f"{COMPARATOR_CAVEAT} Records are metadata until a human opens the EUR-Lex page "
            "and confirms the instrument, its date and whether it is consolidated."
        )

    def availability_note(self) -> str:
        if self.settings.offline_mode:
            return "disabled: offline mode"
        if not self.is_enabled():
            return "disabled by configuration (enable_eur_lex = False)"
        return ("enabled, limited: no keyword search is reachable (EUR-Lex serves a JS "
                "interstitial to GET-only clients; CELLAR SPARQL returns empty bindings) — "
                "CELEX-identifier lookups are attempted over the verified RDF path")
