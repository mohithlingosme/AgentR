"""Internet Archive adapter — open-access texts only, and never around a lock.

Endpoints, both from the official developer docs
(https://archive.org/developers/):

  GET https://archive.org/advancedsearch.php
      Solr-style search. Docs: https://archive.org/developers/advanced-search.html
      params used, all documented: `q`, `fl[]` (repeatable), `page`, `rows`,
      `output=json`, `sort[]`.
  GET https://archive.org/metadata/{identifier}
      Item file manifest. Docs: https://archive.org/developers/metadata-api.html
      returns `server`, `dir`, `files[]` (name/format/size), `metadata{}`.

  File downloads use the documented `https://archive.org/download/{identifier}/{file}`
  form. Only the *link* is recorded by this adapter — no item body is fetched.

NEVER BYPASS A LENDING OR ACCESS RESTRICTION
  An item is treated as restricted when its metadata says so
  (`access-restricted-item`, `access_restricted_item`), when it belongs to a
  controlled-digital-lending collection (`lendinglibrary`, `printdisabled`,
  `inlibrary`), or when no openly downloadable file is present. In those cases the
  record is returned with `RetrievalAccess.PAYWALLED`, `fulltext_url` stays empty,
  `resolve_text_file()` stops immediately, and no further request is made for that
  item. Access-restricted means we stop — not that we look for another door.

WHAT IS NOT IMPLEMENTED, AND WHY
  * No citation discovery: Internet Archive is a general repository with no reference
    or citation graph, so `citation_discovery` is absent from `capabilities` and
    `referenced_works()` / `citing_works()` are not offered.
  * No peer-review claim is possible from an archive item, so `peer_reviewed` is
    always None with a basis saying so.
  * No OCR/text extraction and no loan, checkout or token handling of any kind.
"""
from __future__ import annotations

import re
from urllib.parse import quote

from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import clean_ws, extract_doi, normalise_year, truncate
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchFilters, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway, ProviderUnavailable

SEARCH_URL = "https://archive.org/advancedsearch.php"      # see module docstring
METADATA_URL = "https://archive.org/metadata/"             # + {identifier}
DOWNLOAD_URL = "https://archive.org/download/"             # + {identifier}/{file}

MAX_ROWS = 200            # documented ceiling for `rows` on advancedsearch.php
_FIELDS = [
    "identifier", "title", "creator", "description", "date", "year", "publisher",
    "subject", "mediatype", "collection", "licenseurl", "access-restricted-item",
    "downloads", "language", "format",
]
# Files worth offering as readable text, best first. Format strings are the ones the
# metadata API reports (https://archive.org/developers/metadata-api.html).
_TEXT_FORMATS = [
    "Abbyy GZ", "Text PDF", "PDF", "DjVu", "EPUB", "Plain Text", "Text",
    "GREPIL", "OCR", "Full Text", "XML",
]
_RESTRICTED_COLLECTIONS = {"lendinglibrary", "printdisabled", "inlibrary", "restricted"}
_TRUEISH = {"true", "1", "yes"}
# A vanished item (404) is a normal "nothing there"; 429/5xx must still surface.
_NOT_FOUND_RE = re.compile(r"HTTP 40[49]|not found", re.I)


def _as_list(value: object) -> list:
    if value is None or value == "":
        return []
    return value if isinstance(value, (list, tuple)) else [value]


def _text(value: object) -> str:
    parts = [clean_ws(str(v)) for v in _as_list(value) if clean_ws(str(v or ""))]
    return "; ".join(dict.fromkeys(parts))


def is_access_restricted(metadata: dict) -> bool:
    """True when the item says it is not openly downloadable."""
    if not isinstance(metadata, dict):
        return True
    for key in ("access-restricted-item", "access_restricted_item", "restricted",
                "noaccess"):
        if clean_ws(str(metadata.get(key, ""))).lower() in _TRUEISH:
            return True
    collections = {clean_ws(str(c)).lower() for c in _as_list(metadata.get("collection"))}
    return bool(collections & _RESTRICTED_COLLECTIONS)


class InternetArchiveAdapter(ProviderAdapter):
    id = "internet_archive"
    label = "Internet Archive"
    cost_class = CostClass.FREE
    homepage = "https://archive.org"
    docs_url = "https://archive.org/developers/"
    requires_key = False
    capabilities = {"keyword_search", "title_search", "author_search", "doi_lookup"}

    # ------------------------------------------------------------------ search

    def build_params(self, request: SearchRequest) -> dict:
        filters = request.filters or SearchFilters()
        clauses: list[str] = []
        # Archive.org is Solr: a value already in quotes must not be wrapped again
        # (`""phrase""` is not a phrase query), so surrounding quotes are stripped first.
        def quoted(value: object) -> str:
            return clean_ws(str(value or "")).strip('"').strip()

        if filters.doi:
            clauses.append(f'doi:"{quoted(filters.doi)}"')
        if filters.title:
            clauses.append(f'title:"{quoted(filters.title)}"')
        if filters.author:
            clauses.append(f'creator:"{quoted(filters.author)}"')
        query = quoted(request.query)
        if query:
            if any(op in query.upper() for op in (" AND ", " OR ", " NOT ")) or ":" in query:
                clauses.append(f"({query})")   # researcher-written Solr syntax, passed through
            else:
                clauses.append(f'description:("{query}") OR title:("{query}")')
        year_from = int(filters.year_from) if filters.year_from else 1500
        year_to = int(filters.year_to) if filters.year_to else 2100
        clauses.append(f"year:[{year_from} TO {year_to}]")
        if filters.open_access_only:
            clauses.append("licenseurl:*")
        params: dict = {
            "q": " AND ".join(c for c in clauses if c),
            "page": 1,
            "rows": max(1, min(int(filters.limit or 25), MAX_ROWS)),
            "output": "json",
            # `fl[]` is repeatable; the gateway urlencodes list values (doseq=True).
            "fl[]": list(_FIELDS),
        }
        params["sort[]"] = ["downloads desc"] if (filters.sort or "").lower() in {
            "citations", "citation_count", "downloads"} else ["score desc"]
        return params

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        params = self.build_params(request)
        if not params.get("q"):
            return SearchResponse(provider=self.id, query_text=request.query, records=[],
                                  status="EMPTY", access_limitations="Nothing to search for.")
        payload = http.get_json(SEARCH_URL, provider=self.id, params=params,
                                cost_class=self.cost_class, purpose="open-access text search")
        response = payload.get("response") if isinstance(payload, dict) else None
        docs = response.get("docs") if isinstance(response, dict) else None
        records = self.records(docs or [], self.to_record)
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=records,
            total_available=response.get("numFound") if isinstance(response, dict) else None,
            status="OK" if isinstance(docs, list) else "EMPTY",
            access_limitations=self._limitations(records),
        )

    def _limitations(self, records: list[NormalizedRecord]) -> str:
        restricted = sum(1 for r in records if r.access is RetrievalAccess.PAYWALLED)
        note = ("Internet Archive is a general repository, not a legal or scholarly index: "
                "items must be checked against the original publication before use. Only "
                "openly downloadable files are offered; controlled-lending items are reported "
                "as PAYWALLED and are never fetched around the restriction.")
        if restricted:
            note += f" {restricted} of {len(records)} records on this page are access-restricted."
        return note

    # ------------------------------------------------------------------ mapping

    def to_record(self, doc: dict) -> NormalizedRecord | None:
        if not isinstance(doc, dict):
            return None
        identifier = clean_ws(doc.get("identifier"))
        title = _text(doc.get("title"))
        if not identifier or not title:
            return None
        restricted = clean_ws(str(doc.get("access-restricted-item", ""))).lower() in _TRUEISH
        license_url = _text(doc.get("licenseurl"))
        mediatype = clean_ws(str(_text(doc.get("mediatype")) or "")).lower()
        subjects = _text(doc.get("subject"))
        downloads = doc.get("downloads")
        external: dict = {"identifier": identifier}
        if license_url:
            external["licenseurl"] = license_url
        doi = extract_doi(subjects) or extract_doi(_text(doc.get("description")))
        year = normalise_year(_text(doc.get("date"))) or normalise_year(doc.get("year"))

        return self.make_record(
            provider_record_id=identifier,
            title=title,
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=_SOURCE_TYPES.get(mediatype, SourceType.OTHER),
            document_type=mediatype or "item",
            authors=[a for a in (_text(doc.get("creator")),) if a],
            year=year,
            published_on=_text(doc.get("date"))[:10],
            venue=_text(doc.get("publisher")) or "Internet Archive",
            venue_type="repository",
            doi=doi,
            url=f"https://archive.org/details/{identifier}",
            landing_url=f"https://archive.org/details/{identifier}",
            fulltext_url="",
            abstract=truncate(_text(doc.get("description")), 3000),
            language=clean_ws(_text(doc.get("language")))[:2] or "en",
            citation_count=None,
            is_open_access=False if restricted else (True if license_url else None),
            access=RetrievalAccess.PAYWALLED if restricted else (
                RetrievalAccess.FULL_TEXT_OPEN if license_url else RetrievalAccess.METADATA_ONLY),
            peer_reviewed=None,
            peer_review_basis=("An Internet Archive item carries no peer-review statement; the "
                               "underlying publication must be checked separately."),
            publisher=_text(doc.get("publisher")),
            subject_area=truncate(subjects, 240),
            external_ids={**external, "downloads": downloads} if isinstance(downloads, int) else external,
            raw=doc,
        )

    # ------------------------------------------------------- readable-text lookup

    def resolve_text_file(self, http: HttpGateway, record: NormalizedRecord) -> tuple[RetrievalAccess, list[str]]:
        """Ask the metadata endpoint for a readable file; stop if the item is restricted.

        Returns (access, links). Restricted items come back as (PAYWALLED, []) with no
        second request and no attempt to reach the file by another route.
        """
        identifier = clean_ws(record.external_ids.get("identifier") or record.provider_record_id)
        if not identifier:
            return record.access, []
        if record.access is RetrievalAccess.PAYWALLED:
            return RetrievalAccess.PAYWALLED, []
        try:
            payload = http.get_json(f"{METADATA_URL}{quote(identifier, safe='')}", provider=self.id,
                                    cost_class=self.cost_class, purpose="item file manifest")
        except ProviderUnavailable as exc:
            if not _NOT_FOUND_RE.search(exc.detail or ""):
                raise
            return record.access, []
        if not isinstance(payload, dict):
            return record.access, []
        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
        if is_access_restricted(metadata) or is_access_restricted(payload):
            return RetrievalAccess.PAYWALLED, []
        links = self._readable_files(payload, identifier)
        if not links:
            return RetrievalAccess.METADATA_ONLY, []
        return RetrievalAccess.FULL_TEXT_OPEN, links

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        _access, links = self.resolve_text_file(http, record)
        return links

    @staticmethod
    def _readable_files(payload: dict, identifier: str) -> list[str]:
        """Prefer an openly downloadable text-ish file over a raw scan."""
        files = [f for f in (payload.get("files") or []) if isinstance(f, dict)]
        named = []
        for fmt in _TEXT_FORMATS:
            for item in files:
                name = clean_ws(item.get("name"))
                if not name or clean_ws(item.get("format")).lower() != fmt.lower():
                    continue
                if clean_ws(item.get("mimetype") or "").lower() in {"application/octet-stream"}:
                    continue
                named.append(name)
        for item in files:                      # *_djvu.txt / .txt by name as a fallback
            name = clean_ws(item.get("name"))
            if name.lower().endswith(("_djvu.txt", ".txt")) and name not in named:
                named.append(name)
        return [f"{DOWNLOAD_URL}{_encode_path(identifier, name)}"
                for name in dict.fromkeys(named)][:5]


def _encode_path(identifier: str, filename: str) -> str:
    """`identifier/some dir/file.txt` -> percent-encoded path segments."""
    return "/".join(quote(part, safe="") for part in ([identifier] + filename.split("/")))


_SOURCE_TYPES = {
    "texts": SourceType.BOOK,
    "text": SourceType.BOOK,
    "web": SourceType.COMMENTARY,
    "audio": SourceType.OTHER,
    "image": SourceType.OTHER,
    "movie": SourceType.OTHER,
    "data": SourceType.OTHER,
    "software": SourceType.OTHER,
    "collection": SourceType.OTHER,
}
