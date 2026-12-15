"""High Court discovery on the courts' own portals — one verified portal, honestly declared.

The product brief lists High Courts as a source, and a High Court decision is binding
authority in its State, so the gap this module fills is real. What it does *not* do is
pretend that twenty-five court websites behave like one API. There is no national High Court
search API: each court runs its own site, most of them behind a WebForms/JSF judgment search
that needs a postback, and several refuse cookie-less clients. So this adapter reads the one
server-rendered judgment table that was actually observed to work from this workstation, and
for every other court it says so and hands the researcher the portal to search by hand.

WHAT THIS PROBE ACTUALLY SAW (2026-12-11, this workstation, project User-Agent)

  GET https://delhihighcourt.nic.in/robots.txt
      -> 404 (an Apache "not found" page). No robots file is published, so the gateway's
         robots gate treats the site as unrestricted. Nothing here was fetched from a
         disallowed path, because there is no disallowed path on record.
  GET https://delhihighcourt.nic.in/
      -> 200 after redirect to https://delhihighcourt.nic.in/web/ (103 KB). The navigation
         carries `/web/judgement/fetch-data` labelled "View All" and `/web/cause-lists`.
  GET https://delhihighcourt.nic.in/web/judgement/fetch-data
      -> **200, 265 KB, `<title>Latest Judgments | High Court of Delhi</title>`, one
         `<table>`, 462 `.pdf` references.** Header row prints
         `Sr No | Case No | Judgment Date | Petitioner | Respondent | Download`, and each
         Download cell links to `https://delhihighcourt.nic.in/app/showFileJudgment/<file>.pdf`
         — same official host, real judgment text, no login. This is the verified path.
         Two properties of that page govern the mapping below:
           (a) the *title* of a decision is the Petitioner/Respondent pair the table prints,
               not the file name. `NAC11122026CRLA132023_193046.pdf` looks like a case number
               and is not one a human should have to decode, so a row with no party names is
               dropped and counted rather than titled from its slug;
           (b) the page is a *recent-judgments listing*, not a search index. Most topic
               queries will legitimately match nothing, and that outcome is reported as
               "the rows we read did not contain these words", never as "no such judgment
               exists".
  GET https://www.bombayhighcourt.com/
      -> redirect to `ww38.bombayhighcourt.com`, then a TLS handshake failure. Not readable
         from here; no listing URL is claimed for it.
  GET https://www.maduraihighcourt.gov.in/
      -> connection failure (host unreachable from this network). Same treatment.

So `COURTS` carries exactly one entry with `verified_listing=True`, and the two failed hosts
are recorded as candidates with no listing URL. Adding a court is a data edit here or in
`config/official_high_courts.yaml` — after opening the page once in a browser to confirm the
path, because a guessed listing URL produces a 404 that reads like "no judgments here".

WHAT A RECORD FROM HERE PROVES: that this High Court publishes a judgment PDF with these
party names at this URL. What it does not prove: the holding, the bench strength, whether the
decision has been later doubted, overruled, or referred, or whether the linked file is the
corrected version. All of that is read by a person, recorded by the case-analysis layer, and
guarded by the verification stage this adapter cannot reach.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from legalresearch.domain.enums import AuthorityWeight, CostClass, ProviderId, SourceType
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import NormalizedRecord, SearchFilters, SearchRequest, SearchResponse
from legalresearch.providers.legal._common import (
    legal_record, response, unavailable,
)
from legalresearch.providers.legal.regulators import HtmlIndexAdapter

#: Court code -> portal. `listing_urls` are only filled in where a page was read live.
COURTS: dict[str, dict[str, Any]] = {
    "delhi": {
        "name": "High Court of Delhi",
        "homepage": "https://delhihighcourt.nic.in",
        "listing_urls": ("https://delhihighcourt.nic.in/web/judgement/fetch-data",),
        "page_param": "",
        "verified_listing": True,
        "note": "Server-rendered 'Latest Judgments' table: Case No, Judgment Date, "
                "Petitioner, Respondent, and a direct PDF link on the court's own host.",
    },
    "bombay": {
        "name": "Bombay High Court",
        "homepage": "https://www.bombayhighcourt.com",
        "listing_urls": (),
        "verified_listing": False,
        "note": "Probe 2026-12-11: the host redirected to ww38.bombayhighcourt.com and the "
                "TLS handshake failed from this network. No listing URL is claimed.",
    },
    "madras": {
        "name": "Madras High Court",
        "homepage": "https://www.maduraihighcourt.gov.in",
        "listing_urls": (),
        "verified_listing": False,
        "note": "Probe 2026-12-11: the host was unreachable from this network. No listing "
                "URL is claimed. The court's own judgment-search site is separate and "
                "postback-driven.",
    },
}

CONFIG_PATH = "config/official_high_courts.yaml"
_ROW_TITLE_MIN = 12          # "Ramesh v. State" is a title; "Click" is not
_PARTY_SPLIT = re.compile(r"\s+(?:&|and|vs\.?|versus)\s+", re.I)


def _load_configured_portals() -> dict[str, dict[str, Any]]:
    """Merge researcher-edited portals over the built-in table.

    The YAML is authoritative for the courts it names, so a maintainer can add a court after
    checking its portal without editing code. A malformed file is not fatal: the built-in
    table still works, and the reason is reported through `status()`.
    """
    merged = {code: dict(data) for code, data in COURTS.items()}
    root = Path.cwd()
    for base in (root, root / "src"):
        path = base / CONFIG_PATH
        if not path.exists():
            continue
        try:
            payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # a broken file must not take discovery down
            merged.setdefault("_config_error", {})["reason"] = f"{type(exc).__name__}: {exc}"[:200]
            break
        for entry in payload.get("courts") or []:
            code = clean_ws(str(entry.get("code", ""))).lower()
            if not code:
                continue
            row = merged.setdefault(code, {})
            row.update({
                "name": clean_ws(str(entry.get("name", ""))) or row.get("name", code),
                "homepage": clean_ws(str(entry.get("homepage", ""))) or row.get("homepage", ""),
                "listing_urls": tuple(clean_ws(str(u)) for u in (entry.get("listing_urls") or [])
                                      if clean_ws(str(u))),
                "page_param": clean_ws(str(entry.get("page_param", ""))),
                "verified_listing": bool(entry.get("verified_listing")),
                "note": clean_ws(str(entry.get("note", ""))) or "researcher-declared portal",
            })
        break
    return merged


class HighCourtAdapter(HtmlIndexAdapter):
    """Judgment discovery on an Indian High Court's own portal (one court per call)."""

    id = "high_court"
    label = "Indian High Courts (official portals)"
    provider_id = ProviderId.HIGH_COURT
    cost_class = CostClass.FREE
    homepage = "https://delhihighcourt.nic.in"
    docs_url = "https://delhihighcourt.nic.in/web/judgement/fetch-data"
    terms_url = "https://delhihighcourt.nic.in/web/disclaimer"
    issuer = "High Court of Delhi"
    jurisdiction = "India"
    default_source_type = SourceType.JUDGMENT
    capabilities = {"listing_browse", "title_search", "official_fulltext_link"}
    requires_key = False
    default_enabled = True
    max_pages = 1
    max_docs = 40

    # --------------------------------------------------------------- court choice

    @property
    def portals(self) -> dict[str, dict[str, Any]]:
        if not hasattr(self, "_portals"):
            self._portals = _load_configured_portals()
        return self._portals

    def _config_error(self) -> str:
        return (self.portals.get("_config_error") or {}).get("reason", "")

    def pick_court(self, request: SearchRequest | None = None) -> tuple[str, dict[str, Any]]:
        """Resolve which court this call means, from the filters or the query's own words.

        No fuzzy guess between courts: an ambiguous request goes to the default court and says
        so in the response, rather than quietly searching a court nobody asked for.
        """
        filters = getattr(request, "filters", None) or SearchFilters()
        wanted = " ".join(clean_ws(str(v)) for v in
                          (filters.jurisdiction, filters.subject, getattr(request, "query", "")))
        lowered = wanted.lower()
        codes = {c: str(d.get("name", c)).lower() for c, d in self.portals.items()
                 if not c.startswith("_")}
        named = [code for code, name in codes.items() if code in lowered or name in lowered]
        # "delhi" also appears inside "High Court of Delhi"; prefer the longest name match so a
        # query naming two courts records the more specific one first.
        named.sort(key=lambda c: -len(codes[c]))
        configured = clean_ws(str(getattr(self.settings, "high_court_default", "delhi"))).lower()
        code = named[0] if named else (configured if configured in codes else "delhi")
        return code, self.portals[code]

    def _pages_to_read(self, query: str):
        code, portal = self.pick_court(self._active_request)
        self._active_code, self._active_portal = code, portal
        self.issuer = str(portal.get("name") or self.label)
        for url in portal.get("listing_urls") or ():
            params: dict[str, Any] = {}
            if portal.get("page_param"):
                params[str(portal["page_param"])] = 1
            yield url, params

    # -------------------------------------------------------------------- search

    def search(self, http, request: SearchRequest) -> SearchResponse:
        self._active_request = request
        code, portal = self.pick_court(request)
        if not portal.get("listing_urls"):
            return self._unconfigured(request, code, portal)
        try:
            return self._search(http, request, clean_ws(request.query),
                                request.filters or SearchFilters(),
                                max(1, min((request.filters or SearchFilters()).limit or 25,
                                           self.max_docs)))
        except Exception as exc:  # a malformed portal page must not sink a research run
            return unavailable(self, request, f"{type(exc).__name__}: {exc}",
                               portal.get("homepage") or self.homepage)

    def _unconfigured(self, request: SearchRequest | None, code: str,
                      portal: dict[str, Any]) -> SearchResponse:
        return response(
            self, request, status="METADATA_ONLY", error="",
            why=(f"No verified listing URL is recorded for the {portal.get('name', code)}. "
                 f"{portal.get('note', '')} This platform fetches with GET only and will not "
                 "guess a path through a court's judgment-search form. Add the page to "
                 f"{CONFIG_PATH} (code: {code}, listing_urls: [...]) after opening it once to "
                 "confirm it, or register the judgment through manual intake: search the "
                 f"portal at {portal.get('homepage', code)} and paste the document URL."))

    # ----------------------------------------------------------------- row -> record

    def record_from_row(self, row: dict, query: str = "") -> NormalizedRecord | None:
        portal = getattr(self, "_active_portal", None) or {}
        court = clean_ws(str(portal.get("name") or self.issuer)) or self.label
        url = clean_ws(row.get("url"))
        parties = clean_ws(row.get("title"))
        if not url.startswith("http") or len(parties) < _ROW_TITLE_MIN:
            return None
        published = clean_ws(row.get("date"))
        case_no = clean_ws(row.get("ref_no"))
        # The table prints two party cells; a one-sided row is not a case name.
        if not _PARTY_SPLIT.search(parties):
            return None
        binding = {
            "binding_status": "BINDING",
            "authority_weight": AuthorityWeight.BINDING_HIGH_COURT,
            "is_voluntary_guidance": False,
            "is_primary": True,
            "matched": ["published by a High Court"],
            "note": (
                f"Published by the {court} on its own portal, so it is binding on the courts "
                "and tribunals subordinate to it in that State. The listing row does not state "
                "the bench, whether it is a division-bench decision, whether it has been "
                "followed, distinguished or overruled, or whether the linked PDF is the "
                "corrected version; observations by a co-ordinate bench bind nobody beyond the "
                "parties. Read the PDF, then record the treatment."
            ),
        }
        record = legal_record(
            self,
            title=truncate(parties, 400),
            url=url,
            landing_url=clean_ws(row.get("landing_url")) or (portal.get("listing_urls") or [""])[0],
            fulltext_url=url if re.search(r"\.pdf(?:[?#]|$)", url, re.I) else "",
            provider_record_id=case_no or url,
            source_type=SourceType.JUDGMENT,
            jurisdiction="India",
            published_on=published if re.match(r"^\d{4}-\d{2}-\d{2}$", published) else "",
            year=None,
            issuer=court,
            binding=binding,
            external_ids={"court": court, "case_no": truncate(case_no, 120)} if case_no
            else {"court": court},
            raw={
                "proves": f"that the {court} publishes a judgment PDF at this URL under these "
                          "party names. No holding, ratio, bench strength or later treatment "
                          "was read.",
                "court": court,
                "court_code": getattr(self, "_active_code", ""),
                "portal_verified": bool(portal.get("verified_listing")),
                "listing_is_a_search": False,
                "date_raw": clean_ws(row.get("date_raw"))[:40],
                "ambiguous_date": bool(row.get("ambiguous_date")),
                "case_no_printed": case_no,
                "filename": url.rsplit("/", 1)[-1][:120],
                "year_read_from": "listing row only; not inferred from the file name",
                "query_used": truncate(query, 120),
            },
        )
        record.venue = court
        record.year = None          # no judgment year in a file slug; leave it for the reader
        return record

    def classify(self, title: str, url: str = "", row: dict | None = None) -> dict[str, Any]:
        portal = getattr(self, "_active_portal", None) or {}
        court = clean_ws(str(portal.get("name") or self.issuer)) or self.label
        return {
            "binding_status": "BINDING",
            "authority_weight": AuthorityWeight.BINDING_HIGH_COURT,
            "is_voluntary_guidance": False,
            "is_primary": True,
            "matched": ["published by a High Court"],
            "note": f"Recorded as a {court} decision from its own portal; the weight of an "
                    "individual decision still depends on its bench and later treatment.",
        }

    # ------------------------------------------------------------- honest reporting

    def _no_rows_reason(self) -> str:
        portal = getattr(self, "_active_portal", None) or {}
        return (
            f"The {portal.get('name', 'court')} listing was read and no row carried both a "
            "party-name title and a document link in the shape this reader trusts "
            "(Sr No | Case No | Judgment Date | Petitioner | Respondent | Download)."
        )

    def _limitations_note(self, fetched: int, rows: int, kept: int) -> str:
        portal = getattr(self, "_active_portal", None) or {}
        return " ".join([
            f"{fetched} listing page(s) read from {portal.get('name', 'the portal')}, "
            f"{rows} rows found, {kept} records returned.",
            "This is a recent-judgments listing, not a search index: an empty result means "
            "these words were not on the pages read, not that the court has no such judgment.",
            "Judgment PDFs were linked, not opened: no holding, ratio or later treatment was "
            "read, and every record stays unverified until a human opens its URL.",
            (portal.get("note") or ""),
        ]).strip()

    def manual_locator(self, request: SearchRequest | None = None) -> dict[str, str]:
        code, portal = self.pick_court(request)
        return {
            "court_code": code,
            "court": str(portal.get("name", code)),
            "portal": str(portal.get("homepage", "")),
            "listing_urls": ", ".join(portal.get("listing_urls") or ()) or "none verified",
            "note": "For a named judgment, use the court's own judgment search (usually a "
                    "postback form) and register the document by URL through manual intake.",
            "national_portal": "https://judgments.ecourts.gov.in/",
        }

    def status(self) -> dict:
        data = super().status()
        verified = sorted(c for c, d in self.portals.items()
                          if not c.startswith("_") and d.get("listing_urls"))
        unverified = sorted(c for c, d in self.portals.items()
                            if not c.startswith("_") and not d.get("listing_urls"))
        data.update({
            "default_court": clean_ws(str(getattr(self.settings, "high_court_default", "delhi"))),
            "verified_portals": verified,
            "portals_without_a_verified_listing": unverified,
            "config_file": CONFIG_PATH,
            "config_error": self._config_error(),
            "note": "One court portal was read live from this network; the others report "
                    "METADATA_ONLY rather than guessing a judgment-search URL.",
        })
        return data


def configured_courts() -> list[str]:
    """Court codes a caller may ask for, for dropdowns and CLI help."""
    portals = _load_configured_portals()
    return sorted(c for c in portals if not c.startswith("_"))
