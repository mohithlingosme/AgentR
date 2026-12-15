"""SSRN adapter — deliberately metadata-only, with no invented API.

WHY THERE IS NO SSRN SEARCH
  SSRN (papers.ssrn.com, an Elsevier service) publishes **no free public search or
  metadata API**. There is no documented REST endpoint, no OAI-PMH repository, and no
  bulk export for third parties. Inventing a URL and hoping it parses would produce
  silent wrong answers in a legal-research evidence ledger, so this adapter does not
  pretend. `search()` returns an empty `SearchResponse` with
  `status="UNAVAILABLE"` and an explanation, and issues **zero HTTP requests**.
  `is_enabled()` is additionally gated behind an operator environment flag, so the
  provider is off unless someone explicitly switches it on.

WHAT THIS ADAPTER DOES PROVIDE
  `from_bibliographic_html(html, url)` parses an SSRN abstract page that the
  researcher has opened in their browser and saved locally. SSRN pages carry the
  standard citation meta tags (`citation_title`, `citation_author`,
  `citation_online_date`, `citation_doi`, `citation_keywords`, ...), so the helper
  reads those first, then JSON-LD, then visible text, and finally falls back to the
  page `<title>`. It tolerates missing fields instead of guessing them.

  Honest limitation recorded here rather than hidden in code: this project could not
  fetch a live SSRN page to pin the markup (the CDN answers 403 to non-browser
  clients, which is itself the reason automated discovery is not appropriate). The
  parser is therefore written to degrade gracefully across SSRN's layout revisions,
  and every field it cannot find stays empty rather than being invented.

ACCESS
  SSRN papers are free to read but downloads go through an account, so records are
  `RetrievalAccess.FULL_TEXT_FREE_REGISTERED`, not `FULL_TEXT_OPEN`. They are working
  papers by default, so `peer_reviewed` is False unless the saved page states a
  journal publication, in which case it becomes None — a journal name on a working
  paper page is not proof that this article was reviewed.
"""
from __future__ import annotations

import json
import re

from legalresearch.config import env_bool
from legalresearch.domain.enums import CostClass, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.normalise import (
    clean_ws, extract_doi, is_valid_doi, normalise_doi, normalise_year, truncate,
)
from legalresearch.providers.base import (
    NormalizedRecord, ProviderAdapter, SearchRequest, SearchResponse,
)
from legalresearch.providers.http import HttpGateway

try:                                   # bs4 is a declared project dependency
    from bs4 import BeautifulSoup
except ImportError:                    # pragma: no cover - environment guard
    BeautifulSoup = None

HOMEPAGE = "https://www.ssrn.com"
#: Operator opt-in; unset means the adapter is off. The legacy pre-rename spelling is still read so
#: an existing `.env` keeps working, but new setups should use the `LRP_` name.
ENABLE_FLAG = "LRP_ENABLE_SSRN"
LEGACY_ENABLE_FLAG = "LEXFORGE_ENABLE_SSRN"

NO_API_MESSAGE = (
    "SSRN has no free public API for search or metadata, so nothing can be queried "
    "programmatically. Provide the SSRN abstract-page URL for a paper you already know "
    "about, or save the page and pass its HTML to SsrnAdapter.from_bibliographic_html(). "
    "Discovery for this literature is covered by OpenAlex, Crossref, DOAJ, Semantic "
    "Scholar, arXiv and Internet Archive; SSRN-only items must enter through the "
    "researcher. No request was made."
)

# `papers.cfm?abstract_id=NNN`, the short `ssrn.com/abstract=NNN` link, and the SSRN DOI.
_ABSTRACT_ID_RE = re.compile(r"abstract(?:_id)?=(\d+)|ssrn\.id=(\d+)|/abstract/(\d+)|ssrn\.(\d{5,8})", re.I)
_PAGES_RE = re.compile(r"number of pages\s*:?\s*(\d+)", re.I)
_POSTED_RE = re.compile(r"posted\s*:?\s*([0-9]{1,2}\s+[A-Za-z]{3,9}\s+[0-9]{4}|[A-Za-z]{3,9}\s+[0-9]{1,2},?\s+[0-9]{4}|[0-9]{4})", re.I)
_DOWNLOADS_RE = re.compile(r"(\d[\d,]*)\s+downloads?\b", re.I)


class SsrnAdapter(ProviderAdapter):
    id = "ssrn"
    label = "SSRN"
    cost_class = CostClass.FREE
    homepage = HOMEPAGE
    docs_url = HOMEPAGE          # no API documentation exists to link to
    capabilities: set[str] = set()   # no machine-readable discovery is available
    requires_key = False
    default_enabled = False

    def is_enabled(self) -> bool:
        """Off unless the operator sets LRP_ENABLE_SSRN — no API exists to enable."""
        if not (env_bool(ENABLE_FLAG, False) or env_bool(LEGACY_ENABLE_FLAG, False)):
            return False
        return not self.settings.offline_mode

    def availability_note(self) -> str:
        if not self.is_enabled():
            return (f"disabled by default: SSRN exposes no public API (set {ENABLE_FLAG}=1 only "
                    "for manual, researcher-supplied pages)")
        return "manual intake only: metadata parsed from researcher-saved abstract pages"

    # ------------------------------------------------------------------ search

    def search(self, http: HttpGateway, request: SearchRequest) -> SearchResponse:
        """No endpoint, so no call. The reason is reported instead of a fake result."""
        return SearchResponse(
            provider=self.id,
            query_text=request.query,
            records=[],
            total_available=None,
            status="UNAVAILABLE",
            error="",
            access_limitations=NO_API_MESSAGE,
        )

    def by_doi(self, http: HttpGateway, doi: str) -> NormalizedRecord | None:
        return None

    def fulltext_links(self, http: HttpGateway, record: NormalizedRecord) -> list[str]:
        """Links already present on the manually supplied record; nothing is fetched."""
        links = [record.landing_url, record.url, record.fulltext_url]
        return [x for x in dict.fromkeys(clean_ws(str(link or "")) for link in links) if x]

    # ------------------------------------------------------- manual page intake

    def from_bibliographic_html(self, html: str, url: str = "") -> NormalizedRecord | None:
        """Build a record from one researcher-downloaded SSRN abstract page.

        Returns None when the page carries no identifiable title, because a record
        without a title cannot be deduplicated or cited safely.
        """
        if BeautifulSoup is None:                       # pragma: no cover
            raise RuntimeError("BeautifulSoup (bs4) is required to parse saved SSRN pages")
        if not clean_ws(html):
            return None
        soup = BeautifulSoup(html, "html.parser")

        def meta(name: str) -> str:
            tag = soup.find("meta", attrs={"name": name}) or soup.find("meta", attrs={"property": name})
            return clean_ws(tag.get("content", "")) if tag and tag.get("content") else ""

        title = meta("citation_title")
        authors = [clean_ws(t.get("content", "")) for t in soup.find_all("meta")
                   if (t.get("name") or "").lower() == "citation_author" and t.get("content")]
        doi = normalise_doi(meta("citation_doi"))
        abstract = meta("citation_abstract") or meta("description") or meta("og:description")
        keywords = _split_keywords(meta("citation_keywords") or meta("keywords"))
        venue = meta("citation_journal_title") or meta("citation_series_title")
        pdf_url = meta("citation_pdf_url")
        published = meta("citation_online_date") or meta("citation_publication_date") or meta("citation_date")
        jsonld = self._jsonld(soup)

        if not title:
            title = clean_ws(str(jsonld.get("name") or jsonld.get("headline") or ""))
        if not authors:
            authors = self._ld_authors(jsonld)
        if not abstract:
            block = (soup.find(id=re.compile("abstract", re.I))
                     or soup.find(class_=re.compile("abstract", re.I)))
            abstract = clean_ws(block.get_text(" ", strip=True)) if block else ""
        if not title:
            heading = soup.find("h1") or soup.find("title")
            title = re.sub(r"\s*::\s*SSRN.*$", "", clean_ws(heading.get_text(" ", strip=True)
                                                            if heading else ""), flags=re.I).strip()
        title = clean_ws(title)
        if not title:
            return None

        text = soup.get_text(" ", strip=True)
        pages = _first_group(_PAGES_RE, text)
        downloads = _first_group(_DOWNLOADS_RE, text)
        posted_text = _first_group(_POSTED_RE, text)
        year = normalise_year(published) or normalise_year(posted_text) or normalise_year(
            str(jsonld.get("datePublished", "")))
        abstract_id = self.abstract_id_from_url(url)
        if not doi:
            candidate = extract_doi(text)
            doi = candidate if is_valid_doi(candidate) else ""

        published_on = published.replace("/", "-")[:10] if published else ""
        reviewed: bool | None = False
        basis = ("SSRN is a working-paper and preprint server: placement there is not peer "
                 "review, and no review evidence was found on the supplied page.")
        if venue:
            reviewed = None
            basis = (f"The saved page names a venue ({truncate(venue, 80)}) but does not evidence a "
                     "completed review of this article, so peer review is left unverified.")
        external: dict = {}
        if abstract_id:
            external["ssrn"] = abstract_id
        if pages:
            external["page_count"] = pages
        if downloads:
            external["ssrn_downloads"] = downloads

        return self.make_record(
            provider_record_id=abstract_id or doi or title[:200],
            title=title,
            kind=SourceKind.SCHOLARLY_PUBLICATION,
            source_type=SourceType.ACADEMIC_ARTICLE if venue else SourceType.WORKING_PAPER,
            document_type="journal article" if venue else "SSRN working paper",
            authors=authors,
            year=year,
            published_on=published_on,
            venue=venue or "SSRN",
            venue_type="journal" if venue else "repository",
            doi=doi,
            url=clean_ws(url) or (f"https://papers.ssrn.com/sol3/papers.cfm?abstract_id={abstract_id}"
                                  if abstract_id else ""),
            landing_url=clean_ws(url),
            fulltext_url=pdf_url if pdf_url and abstract_id else "",
            abstract=truncate(abstract, 3000),
            citation_count=None,
            is_open_access=True if pdf_url else None,
            access=RetrievalAccess.FULL_TEXT_FREE_REGISTERED,
            peer_reviewed=reviewed,
            peer_review_basis=basis,
            volume=meta("citation_volume"),
            pages=_pages_range(meta("citation_firstpage"), meta("citation_lastpage"), pages),
            publisher="SSRN (Elsevier)",
            subject_area="; ".join(keywords)[:240],
            external_ids=external,
            raw={"source": "researcher-supplied HTML", "html_chars": len(html), "url": clean_ws(url)},
        )

    @staticmethod
    def abstract_id_from_url(url: str) -> str:
        for pattern in (_ABSTRACT_ID_RE, re.compile(r"/(?:document|abstract)/(\d{5,9})", re.I)):
            match = pattern.search(clean_ws(url))
            if match:
                return next((g for g in match.groups() if g), "")
        return ""

    @staticmethod
    def _jsonld(soup) -> dict:
        """First ScholarlyArticle-ish JSON-LD block, if SSRN served one."""
        for tag in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(tag.string or "{}")
            except (ValueError, TypeError):
                continue
            for node in (data if isinstance(data, list) else [data]):
                if isinstance(node, dict) and node.get("name", node.get("headline", "")):
                    return node
        return {}

    @staticmethod
    def _ld_authors(node: dict) -> list[str]:
        out = []
        for author in node.get("author") or []:
            if isinstance(author, dict) and author.get("name"):
                out.append(clean_ws(str(author["name"])))
            elif isinstance(author, str) and author.strip():
                out.append(clean_ws(author))
        return out


def _split_keywords(raw: str) -> list[str]:
    return [clean_ws(k) for k in re.split(r"[;,]", raw or "") if clean_ws(k)][:12]


def _first_group(pattern: re.Pattern, text: str) -> str:
    match = pattern.search(text or "")
    return clean_ws(match.group(1)) if match else ""


def _pages_range(first: str, last: str, count: str) -> str:
    if first or last:
        return f"{first}-{last}".strip("-")
    return f"1-{count}" if count else ""
