"""Zotero adapter: the researcher's own library as a source of records, not of verification.

WHY THIS EXISTS
  §3 of the brief asks for Zotero integration. Zotero is where a legal researcher already keeps the
  things they have read, so the useful direction is *into* the platform: import stored items with
  their DOIs, abstracts and tags, and let the evidence ledger do its normal work on them. Nothing
  here uploads a library anywhere. The other direction — getting this platform's references into
  Zotero — is a file the researcher imports themselves, produced by
  ``legalresearch.extraction.bibtex`` / ``.ris`` through the manuscript export bundle.

TWO TRANSPORTS, BOTH OFF BY DEFAULT
  * **Zotero Web API** — ``https://api.zotero.org``, needs ``LRP_ZOTERO_API_KEY`` and
    ``LRP_ZOTERO_LIBRARY_ID``. A personal library is ``@me`` or the numeric user ID; a group library
    is addressed as ``/groups/{library_id}/items`` when the ID is not numeric.
  * **Zotero desktop API** — ``http://127.0.0.1:23119``, selected by ``LRP_ZOTERO_BASE_URL``. It
    needs no key, answers only while the desktop app is running, and serves the local library
    read-only. Loopback is the reason a key is not required there.

WHAT IS DELIBERATELY NOT CLAIMED
  An item in a library is a record someone *saved*. That is metadata: not full text, not verification
  and not evidence of peer review. So every record comes back ``RetrievalAccess.METADATA_ONLY`` with
  ``fulltext_url`` empty (attachments are child items and this call does not fetch them), and
  ``peer_reviewed`` is ``None`` when the item names a venue, ``False`` when it names none.

  HONEST STATUS OF THIS ADAPTER: it has not been exercised against a live Zotero account or a running
  desktop app — this environment has neither credentials nor the software. The mapping below follows
  the documented JSON shape and is covered offline by ``tests/test_providers_zotero.py``, which
  replays a captured-shaped payload through a fake gateway and proves that an unconfigured adapter
  makes no request at all. Treat a first real run as unverified until records are checked against the
  library they came from.
"""
from __future__ import annotations

import re

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway, ProviderUnavailable

WEB_API = "https://api.zotero.org"
DESKTOP_API = "http://127.0.0.1:23119"
API_VERSION = "3"
MAX_PER_REQUEST = 100

# Zotero's own itemType values, mapped onto this platform's narrower source taxonomy. Zotero's word
# is always preserved in `document_type`, so nothing is lost by mapping e.g. a thesis to OTHER.
_ITEM_TYPES: dict[str, tuple[SourceKind, SourceType]] = {
    "journalArticle": (SourceKind.SCHOLARLY_PUBLICATION, SourceType.ACADEMIC_ARTICLE),
    "conferencePaper": (SourceKind.SCHOLARLY_PUBLICATION, SourceType.ACADEMIC_ARTICLE),
    "magazineArticle": (SourceKind.SECONDARY_COMMENTARY, SourceType.COMMENTARY),
    "newspaperArticle": (SourceKind.SECONDARY_COMMENTARY, SourceType.COMMENTARY),
    "webpage": (SourceKind.SECONDARY_COMMENTARY, SourceType.COMMENTARY),
    "blogPost": (SourceKind.SECONDARY_COMMENTARY, SourceType.COMMENTARY),
    "bookSection": (SourceKind.SCHOLARLY_PUBLICATION, SourceType.BOOK_CHAPTER),
    "book": (SourceKind.SCHOLARLY_PUBLICATION, SourceType.BOOK),
    "thesis": (SourceKind.SCHOLARLY_PUBLICATION, SourceType.OTHER),
    "report": (SourceKind.OFFICIAL_POLICY_DOCUMENT, SourceType.REPORT),
    "statute": (SourceKind.PRIMARY_LEGAL_AUTHORITY, SourceType.STATUTE),
    "bill": (SourceKind.PRIMARY_LEGAL_AUTHORITY, SourceType.STATUTE),
    "case": (SourceKind.PRIMARY_LEGAL_AUTHORITY, SourceType.JUDGMENT),
    "hearing": (SourceKind.PRIMARY_LEGAL_AUTHORITY, SourceType.JUDGMENT),
    "patent": (SourceKind.PRIMARY_LEGAL_AUTHORITY, SourceType.OTHER),
    "preprint": (SourceKind.SCHOLARLY_PUBLICATION, SourceType.PREPRINT),
    "workingPaper": (SourceKind.SCHOLARLY_PUBLICATION, SourceType.WORKING_PAPER),
    "document": (SourceKind.SECONDARY_COMMENTARY, SourceType.OTHER),
}
_UNRECOGNISED = (SourceKind.SECONDARY_COMMENTARY, SourceType.OTHER)

#: Creator roles that count as authorship. "editor" and "translator" do not.
_AUTHOR_ROLES = {"author", "contributor"}
_YEAR_RE = re.compile(r"(1[6-9]\d{2}|20\d{2})")


class ZoteroAdapter(ProviderAdapter):
    id = "zotero"
    label = "Zotero"
    cost_class = CostClass.LOCAL
    homepage = "https://www.zotero.org"
    docs_url = "https://www.zotero.org/support/dev/web_api/v3/basics"
    requires_key = False          # the desktop transport needs none; the Web API is gated in is_enabled
    default_enabled = False
    capabilities = {"keyword_search", "title_search", "library_import"}

    # ----------------------------------------------------------------- transport

    @property
    def base_url(self) -> str:
        return clean_ws(str(getattr(self.settings, "zotero_base_url", "") or "")) or WEB_API

    @property
    def is_desktop(self) -> bool:
        return re.match(r"^https?://(127\.0\.0\.1|localhost):23119\b", self.base_url) is not None

    @property
    def library_id(self) -> str:
        return clean_ws(str(getattr(self.settings, "zotero_library_id", "") or ""))

    def _key(self) -> str:
        return clean_ws(str(getattr(self.settings, "zotero_api_key", "") or ""))

    def is_enabled(self) -> bool:
        """Off unless switched on. Desktop answers without a key; the Web API does not."""
        if not bool(getattr(self.settings, "enable_zotero", False)):
            return False
        if self.settings.offline_mode or not self.library_id:
            return False
        return self.is_desktop or bool(self._key())

    def availability_note(self) -> str:
        if not bool(getattr(self.settings, "enable_zotero", False)):
            return "disabled by default: set LRP_ENABLE_ZOTERO to read your own library"
        if self.settings.offline_mode:
            return "disabled: offline mode is on, so no library request will be made"
        if not self.library_id:
            return ("enabled but unusable: LRP_ZOTERO_LIBRARY_ID is not set "
                    "(use @me for a personal library)")
        if not self._key() and not self.is_desktop:
            return ("enabled but unusable: the Web API needs LRP_ZOTERO_API_KEY, or point "
                    "LRP_ZOTERO_BASE_URL at the desktop app on 127.0.0.1:23119")
        if self.is_desktop:
            return "local desktop library, read-only: the Zotero app has to be running"
        return "personal or group library through the Zotero Web API"

    def headers(self) -> dict:
        out = {"Zotero-API-Version": API_VERSION}
        if self._key() and not self.is_desktop:
            out["Zotero-API-Key"] = self._key()
        return out

    def items_url(self) -> str:
        """``@me`` and numeric IDs are user libraries; anything else is a group key."""
        lib = self.library_id
        if lib.startswith("@") or lib.isdigit():
            return f"{self.base_url}/users/{lib}/items"
        return f"{self.base_url}/groups/{lib}/items"

    # -------------------------------------------------------------------- search

    def build_params(self, request: SearchRequest) -> dict:
        filters = request.filters or SearchFilters()
        limit = max(1, min(int(filters.limit or 25), MAX_PER_REQUEST))
        params: dict[str, object] = {"format": "json", "limit": limit}
        query = clean_ws(str(filters.doi or request.query or ""))
        if query:
            params["q"] = query[:300]
        return params

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """Read the researcher's own library. An unconfigured adapter says so and calls nothing."""
        if not self.is_enabled():
            return SearchResponse(provider=self.id, query_text=request.query, records=[],
                                  status="DISABLED", access_limitations=self.availability_note())
        try:
            payload = http.get_json(self.items_url(), provider=self.id,
                                    params=self.build_params(request),
                                    headers=self.headers(), cost_class=self.cost_class,
                                    purpose="zotero library import")
        except ProviderUnavailable as exc:
            return SearchResponse(
                provider=self.id, query_text=request.query, records=[], status="UNAVAILABLE",
                error=str(exc)[:400],
                access_limitations=("the library could not be read and nothing was imported. Check "
                                    "that Zotero is running (desktop) or that the key, library ID "
                                    "and network access are correct (web)."),
            )
        items = payload if isinstance(payload, list) else []
        records = self.records(items, self.to_record)
        return SearchResponse(
            provider=self.id, query_text=request.query, records=records,
            total_available=len(items) or None,
            status="OK" if items else "EMPTY",
            access_limitations=self._limitations(items, records),
        )

    def _limitations(self, items: list, records: list) -> str:
        note = ("Items come from the researcher's own Zotero library. Saving an item is not "
                "verification, the stored abstract is what Zotero holds rather than what a publisher "
                "publishes, and full text is not fetched here: attachments are separate child items.")
        dropped = len(items) - len(records)
        if dropped > 0:
            note += f" {dropped} item(s) had no usable title and were skipped."
        if len(items) >= MAX_PER_REQUEST:
            note += (f" A page holds at most {MAX_PER_REQUEST} items, so this is a page and not the "
                     "whole library.")
        return note

    # -------------------------------------------------------------------- mapping

    def to_record(self, item: dict) -> NormalizedRecord | None:
        if not isinstance(item, dict):
            return None
        data = item.get("data") if isinstance(item.get("data"), dict) else item
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        title = clean_ws(str(data.get("title") or ""))
        if not title:
            return None
        kind, source_type = _ITEM_TYPES.get(str(data.get("itemType") or ""), _UNRECOGNISED)
        date = clean_ws(str(data.get("date") or ""))
        venue = clean_ws(str(data.get("publicationTitle") or data.get("proceedingsTitle")
                            or data.get("bookTitle") or data.get("websiteTitle") or ""))
        key = clean_ws(str(data.get("key") or ""))
        url = clean_ws(str(data.get("url") or ""))
        doi = clean_ws(str(data.get("DOI") or "")) or self._extra_value(data, "DOI")
        num_children = int(meta.get("numChildren") or 0)
        # A venue name on a saved item is not review evidence; no venue means the status is simply
        # unknown, which is why this is None rather than False for journal items.
        basis = (f"The library item names a venue ({truncate(venue, 60)}), which is not evidence that "
                 "this article was peer reviewed." if venue else
                 "The stored item names no venue, so peer review status is unknown.")
        return self.make_record(
            provider_record_id=key or title[:200],
            title=title,
            kind=kind,
            source_type=source_type,
            authors=self._authors(data.get("creators") or []),
            year=self._year(date or str(data.get("dateAdded") or "")),
            published_on=date[:10],
            venue=truncate(venue, 200),
            venue_type="journal" if data.get("publicationTitle") else "",
            doi=doi,
            url=url,
            landing_url=url,
            fulltext_url="",
            abstract=truncate(clean_ws(str(data.get("abstractNote") or "")), 3000),
            language=clean_ws(str(data.get("language") or "en"))[:16],
            access=RetrievalAccess.METADATA_ONLY,
            peer_reviewed=None if venue else False,
            peer_review_basis=basis,
            volume=clean_ws(str(data.get("volume") or ""))[:40],
            issue=clean_ws(str(data.get("issue") or ""))[:40],
            pages=clean_ws(str(data.get("pages") or ""))[:48],
            publisher=truncate(clean_ws(str(data.get("publisher") or data.get("institution") or "")), 200),
            document_type=clean_ws(str(data.get("itemType") or ""))[:48],
            subject_area="; ".join(self._tags(item, data))[:240],
            external_ids={"zotero_key": key, "attachments": str(num_children)},
            raw={"library_link": clean_ws(str(meta.get("uri") or "")) or
                 (f"{WEB_API}/items/{key}" if key else ""),
                 "item_type": str(data.get("itemType") or ""),
                 "date_added": clean_ws(str(data.get("dateAdded") or ""))[:20],
                 "collection_key": clean_ws(str(item.get("collectionKey") or ""))},
        )

    @staticmethod
    def _authors(creators: list) -> list[str]:
        names: list[str] = []
        for person in creators or []:
            if not isinstance(person, dict):
                continue
            if clean_ws(str(person.get("creatorType") or "author")).lower() not in _AUTHOR_ROLES:
                continue
            last = clean_ws(str(person.get("lastName") or ""))
            first = clean_ws(str(person.get("firstName") or ""))
            if last or first:
                names.append(f"{last}, {first}".strip().strip(","))
            elif clean_ws(str(person.get("name") or "")):
                names.append(clean_ws(str(person["name"])))
        return [n for n in names if n][:40]

    @staticmethod
    def _tags(item: dict, data: dict) -> list[str]:
        rows = item.get("tags") if isinstance(item.get("tags"), list) else data.get("tags") or []
        out: list[str] = []
        for tag in rows or []:
            if isinstance(tag, dict) and clean_ws(str(tag.get("tag") or "")):
                out.append(clean_ws(str(tag["tag"])))
            elif isinstance(tag, str) and tag.strip():
                out.append(clean_ws(tag))
        return out[:20]

    @staticmethod
    def _extra_value(data: dict, wanted: str) -> str:
        """Older imports keep some fields in a free-text `extra` blob rather than a named field."""
        extra = clean_ws(str(data.get("extra") or ""))
        match = re.search(rf"^\s*{wanted}\s*:\s*(.+)$", extra, re.I | re.M)
        return match.group(1).strip() if match else ""

    @staticmethod
    def _year(text: str) -> int | None:
        match = _YEAR_RE.search(text or "")
        return int(match.group(1)) if match else None
