"""Shared plumbing for the official legal-source adapters.

Every adapter in this package obeys the same three rules, and this module exists to
make the rules cheap to follow:

1. **Report only what the response literally says.** Titles, dates and URLs come out
   of the payload or they stay empty. A missing publication date is an empty string,
   never a plausible year. ``_guess_*`` helpers therefore refuse to invent: they only
   reformat values the source printed.

2. **A blocked or unparseable page is an answer, not a crash.** ``fetch_page()``
   converts every gateway outcome (robots.txt refusal, HTTP error, empty bot-challenge
   body, malformed markup) into a `SearchResponse` with an honest ``status`` and a
   human-readable ``access_limitations`` note. Nothing in this package catches an
   exception and returns records anyway.

3. **Binding vs voluntary is a human decision.** ``classify_instrument()`` reads the
   document's own title and returns one of BINDING / VOLUNTARY_GUIDANCE / UNDETERMINED,
   and every record carries ``raw["requires_verification"] = True`` plus the reason, so
   a downstream tool cannot mistake a keyword match for a verified authority. The
   classifier never upgrades an UNDETERMINED title to BINDING.

`parse_document_rows()` is the conservative HTML table reader used by the regulator
adapters: it only yields rows when a real header row names both a subject-like column
and a date-like column, so a nav menu or a cookie banner cannot be mistaken for a
document listing. When a site renders its table with JavaScript the reader returns
nothing, and the adapter says so instead of guessing.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlparse

from legalresearch.domain.enums import (
    AuthorityWeight, LegalStatus, RetrievalAccess, SourceKind, SourceType,
)
from legalresearch.domain.normalise import clean_ws, truncate
from legalresearch.providers.base import NormalizedRecord, SearchRequest, SearchResponse
from legalresearch.providers.http import BlockedByBudget, ProviderUnavailable

try:  # BeautifulSoup is a hard dependency of the HTML adapters, degrade gracefully
    from bs4 import BeautifulSoup as _BeautifulSoup
except ImportError:  # pragma: no cover - requirements.txt pins bs4
    _BeautifulSoup = None


# --------------------------------------------------------------------- verification

VERIFICATION_NOTE = (
    "Fetched from the official source but not read against the published instrument; "
    "a human must open official_url and confirm title, date and status before citation."
)

CHALLENGE_MARKERS = (
    "x-amzn-waf-action", "aws waf", "aeb26a36-c81c-4201", "waf-challenge",
    "Reference #18.", "Access Denied", "An Error Occurred While Validating Your Request",
    "Request unsuccessful", "Incident ID",
)
MAINTENANCE_MARKERS = (
    "<title>Maintenance", "under maintenance", "site is under maintenance",
    "temporarily unavailable",
)
ERROR_SHELL_MARKERS = (
    "404 - File or directory not found", "Page not found", "An error occurred while processing",
    "Your request has been blocked", "Unauthorised Access",
)


def soup(html: str):
    """BeautifulSoup over HTML, or None when the payload is unusable."""
    if _BeautifulSoup is None or not (html or "").strip():
        return None
    try:
        return _BeautifulSoup(html, "html.parser")
    except Exception:  # pragma: no cover - malformed upstream markup
        return None


def is_challenge_body(html: str) -> bool:
    """True when the body is a WAF/CDN denial or maintenance interstitial.

    Several government CDNs answer 2xx to a non-browser client with an empty body or an
    "Access Denied" shell. The gateway cannot tell that from a real page (it only sees a
    200), so the adapter has to notice and say so rather than report "no results".
    """
    body = html or ""
    if not body.strip():
        return True
    head = body[:4000]
    lowered = head.lower()
    return any(marker.lower() in lowered for marker in CHALLENGE_MARKERS + MAINTENANCE_MARKERS + ERROR_SHELL_MARKERS)


def title_of(html: str) -> str:
    doc = soup(html)
    if doc is None or doc.title is None:
        return ""
    return clean_ws(doc.title.get_text(" ", strip=True))


def looks_like_js_shell(html: str) -> bool:
    """True when the body is a client-rendered shell with no server-rendered content.

    MeitY and the Supreme Court portal serve a Next.js/Angular shell whose document rows
    are added by JavaScript; a plain GET therefore contains no rows to read.
    """
    body = html or ""
    if not body.strip():
        return True
    return "__NEXT_DATA__" in body or "ng-app" in body.lower() or 'id="root"' in body


# ------------------------------------------------------------------------- dates

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7,
    "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "june": 6, "july": 7,
    "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
}

# Ordered most-specific first. Indian government sites use d/m/Y and "10 March 2021";
# a two-digit first field is treated as the DAY (documented convention, not a guess).
_TEXT_DATE_RE = re.compile(r"\b(\d{1,2})[\s./-]+([A-Za-z]{3,9})\.?,?\s*(\d{4})\b")
_TEXT_DATE_RE2 = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})\b")
_NUM_DATE_RE = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})\b")
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_YEAR_MONTH_RE = re.compile(r"\b([A-Za-z]{3,9})-?(\d{4})\b")
_MONTH_URL_RE = re.compile(r"/(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-/](\d{4})/i")


def _iso(y: int, m: int, d: int) -> str:
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except (ValueError, TypeError):
        return ""


def _month_num(word: str | None) -> int | None:
    """Month number from a printed month token, accepting 3-letter and full forms."""
    token = clean_ws(word).lower().rstrip(".")
    if not token:
        return None
    if token in _MONTHS:
        return _MONTHS[token]
    if len(token) >= 3 and token[:3] in _MONTHS:
        return _MONTHS[token[:3]]
    return None


def parse_site_date(text: str | None) -> str:
    """Pull the first real calendar date out of a listing cell, as ISO yyyy-mm-dd.

    Returns "" when no complete date is present. Never completes a partial date: a bare
    month-and-year is not a publication date, so ``date_rough`` records it separately.
    """
    raw = clean_ws(text)
    if not raw:
        return ""
    m = _ISO_DATE_RE.search(raw)
    if m:
        return _iso(m.group(1), int(m.group(2)), int(m.group(3)))
    m = _TEXT_DATE_RE.search(raw)
    if m and _month_num(m.group(2)):
        return _iso(m.group(3), _month_num(m.group(2)), int(m.group(1)))
    m = _TEXT_DATE_RE2.search(raw)
    if m and _month_num(m.group(1)):
        return _iso(m.group(3), _month_num(m.group(1)), int(m.group(2)))
    m = _NUM_DATE_RE.search(raw)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if a > 12 and b <= 12:
            return _iso(y, b, a)
        if b > 12 and a <= 12:
            return _iso(y, a, b)
        return _iso(y, b, a)  # ambiguous: Indian d/m/Y convention, flagged in raw
    return ""


def date_is_ambiguous(text: str | None) -> bool:
    """True when a numeric date could be d/m or m/d (both fields <= 12)."""
    m = _NUM_DATE_RE.search(clean_ws(text) or "")
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2))
    return a <= 12 and b <= 12


def year_of(value: str | None) -> int | None:
    m = re.search(r"\b(1[89]\d\d|20\d\d)\b", clean_ws(value))
    return int(m.group(1)) if m else None


def title_year(title: str | None) -> int | None:
    """The year an instrument carries in its own name (e.g. "... Regulations, 2008")."""
    m = re.search(r"[,(]?\s*(1[89]\d\d|20\d\d)\s*\)?\.?$", clean_ws(title))
    return int(m.group(1)) if m else None


def url_period(url: str | None) -> str:
    """Some publishers put the listing month in the path: /legal/circulars/mar-2024/."""
    m = _MONTH_URL_RE.search(url or "")
    return f"{m.group(1).lower()}-{m.group(2)}" if m else ""


def rough_date(text: str | None, url: str = "") -> str:
    """A month-year the source printed, when no complete date exists. Never invented.

    Returned as ``YYYY-MM`` so a reader sees immediately that the day is unknown.
    """
    iso = parse_site_date(text)
    if iso:
        return iso[:7]
    m = _YEAR_MONTH_RE.search(clean_ws(text))
    if m and _month_num(m.group(1)):
        return f"{m.group(2)}-{_month_num(m.group(1)):02d}"
    period = url_period(url)
    if period:
        mon, yr = period.split("-")
        if _month_num(mon):
            return f"{yr}-{_month_num(mon):02d}"
    return ""


# ---------------------------------------------------------------- URL utilities

def abs_url(base: str, href: str | None) -> str:
    raw = clean_ws(href)
    if not raw or raw.startswith(("javascript:", "mailto:", "#", "data:")):
        return ""
    joined = urljoin(base or "", raw)
    scheme, sep, rest = joined.partition("://")
    if sep:  # Indian CMSes emit `https://host//uploads/...`; the double slash is noise.
        netloc, slash, path = rest.partition("/")
        joined = f"{scheme}{sep}{netloc}{slash}{re.sub(r'//+', '/', path)}" if slash else joined
    return joined


def same_host(url: str, host: str) -> bool:
    netloc = urlparse(url or "").netloc.lower()
    return netloc == host.lower() or netloc.endswith("." + host.lower())


# A link that leads to a document rather than to a section of the site. Government CMS
# detail pages are mostly `.aspx`/`.jsp` with an id in the query string, so a plain
# extension test would throw away the only usable locator RBI and IBBI publish.
DOCUMENT_HREF_RE = re.compile(
    r"(?:\.(?:pdf|htm|html|xml|txt|aspx|jsp|php|do)(?:[?#]|$))"
    r"|(?:[?&](?:id|did|docid|documentid|fileid|notificationid)=)",
    re.I,
)
PDF_HREF_RE = DOCUMENT_HREF_RE   # historical name kept for callers


def document_links(html: str, base: str, *, pdf_only: bool = True,
                   skip_nav: bool = True) -> list[dict]:
    """Anchors that point at a document, with their anchor text. No ordering games.

    ``skip_nav`` drops anchors sitting in <nav>/<header>/<footer> or in elements whose
    class names the government CMS use for menus, which is what keeps a site's own
    navigation from being returned as search results.
    """
    doc = soup(html)
    out: list[dict] = []
    if doc is None:
        return out
    seen: set[str] = set()
    for a in doc.find_all("a", href=True):
        href = abs_url(base, a["href"])
        text = clean_ws(a.get_text(" ", strip=True))
        if not href or href in seen or not same_host(href, urlparse(base or "").netloc):
            continue
        if pdf_only and not PDF_HREF_RE.search(href):
            continue
        if len(text) < 8:
            continue
        if skip_nav and _in_navigation(a):
            continue
        seen.add(href)
        out.append({"title": text, "url": href})
    return out


_MENU_CLASS_RE = re.compile(
    r"menu|nav|footer|header|breadcrumb|sidebar|banner|carousel|slider|popup|modal", re.I)


def _in_navigation(node) -> bool:
    for parent in list(node.parents) + [node]:
        name = getattr(parent, "name", "") or ""
        if name in ("nav", "footer", "header"):
            return True
        classes = " ".join(parent.get("class") or []) if hasattr(parent, "get") else ""
        ident = (parent.get("id") or "") if hasattr(parent, "get") else ""
        if _MENU_CLASS_RE.search(f"{classes} {ident}"):
            return True
    return False


# ------------------------------------------------------- listing-table extraction

DATE_HEADER_WORDS = ("date", "issued", "notified", "d/d", "orders date", "circulated")
SUBJECT_HEADER_WORDS = ("subject", "title", "name", "description", "particulars", "document",
                        "master direction", "circular name", "order")
REF_HEADER_WORDS = ("circular number", "reference", "ref", "no.", "f. no", "notification no")


def _cell_text(cell) -> str:
    return clean_ws(cell.get_text(" ", strip=True))


def parse_document_rows(html: str, base_url: str, *, limit: int = 25) -> list[dict]:
    """Read `<table>` listings that declare both a subject column and a date column.

    Returns [] when no table qualifies — which the caller reports as EMPTY, never as
    data. Header words must appear in the first row of the table, so a table that is
    really a layout grid produces nothing.
    """
    doc = soup(html)
    out: list[dict] = []
    if doc is None:
        return out
    for table in doc.find_all("table"):
        if _in_navigation(table):
            continue
        rows = table.find_all("tr")
        if len(rows) < 2:
            continue
        header_cells = [_cell_text(c).lower() for c in rows[0].find_all(["td", "th"])]
        if len(header_cells) < 2:
            continue
        date_col = next((i for i, h in enumerate(header_cells)
                         if any(w in h for w in DATE_HEADER_WORDS)), None)
        subject_col = next((i for i, h in enumerate(header_cells)
                            if any(w in h for w in SUBJECT_HEADER_WORDS)
                            and h.strip() not in ("no", "no.", "sr no", "sr. no.", "sr no.")), None)
        if date_col is None or subject_col is None:
            continue
        ref_col = next((i for i, h in enumerate(header_cells)
                        if any(w in h for w in REF_HEADER_WORDS)), None)
        for row in rows[1:]:
            cells = row.find_all(["td", "th"])
            if len(cells) <= max(date_col, subject_col):
                continue
            raw_date = _cell_text(cells[date_col])
            iso = parse_site_date(raw_date)
            if not iso:
                continue
            subject_cell = cells[subject_col]
            title = _cell_text(subject_cell)
            link = ""
            for anchor in subject_cell.find_all("a", href=True):
                cand = abs_url(base_url, anchor["href"])
                if cand and PDF_HREF_RE.search(cand):
                    link = cand
                    break
            if not link:  # fall back to any document anchor in the row
                for anchor in row.find_all("a", href=True):
                    cand = abs_url(base_url, anchor["href"])
                    if cand and PDF_HREF_RE.search(cand):
                        link = cand
                        break
            if len(title) < 6:
                anchors = [clean_ws(a.get_text(" ", strip=True)) for a in subject_cell.find_all("a")]
                title = max(anchors, key=len) if anchors else ""
            if len(title) < 6:
                continue
            ref_no = _cell_text(cells[ref_col]) if ref_col is not None and len(cells) > ref_col else ""
            out.append({
                "title": truncate(title, 400),
                "url": link,
                "landing_url": base_url,
                "date": iso,
                "date_raw": raw_date,
                "ambiguous_date": date_is_ambiguous(raw_date),
                "ref_no": ref_no,
            })
            if len(out) >= limit:
                return out
    return out


def link_rows(html: str, base_url: str, *, limit: int = 25, date_hint: str = "") -> list[dict]:
    """Anchor-text listings (no table): title + URL, with a page-level date hint.

    Used where a ministry publishes documents as a plain list of PDF links. The date is
    taken from ``date_hint`` only when the page itself supplies one; otherwise it stays
    empty, because a listing page's own publication date is not the document's.
    """
    out: list[dict] = []
    for item in document_links(html, base_url)[:limit]:
        out.append({
            "title": truncate(item["title"], 400),
            "url": item["url"],
            "landing_url": base_url,
            "date": parse_site_date(date_hint),
            "date_raw": date_hint or "",
            "ambiguous_date": False,
            "ref_no": "",
        })
    return out


SECTION_HEADING_RE = re.compile(
    r"^\s*(?:section|regulation|paragraph|para|clause|article|rule|order|direction)\s+"
    r"([0-9]+[A-Za-z]?(?:\.[0-9]+)*)\b[:.\-]?\s*([A-Z][^\n]{3,120})$",
    re.I | re.M,
)
NUMBERED_HEADING_RE = re.compile(
    r"^\s*(\d{1,3}(?:\.\d{1,3})?)\s+[-–—.]?\s*([A-Z][A-Za-z ,()/&’'-]{6,110})\s*$", re.M)


def extract_headings(text: str, limit: int = 40) -> list[dict]:
    """Section/regulation headings that the source text itself prints.

    Only lines matching an explicit heading pattern are returned; nothing is inferred
    from paragraph breaks.
    """
    body = text or ""
    found: list[dict] = []
    seen: set[str] = set()
    for rx in (SECTION_HEADING_RE, NUMBERED_HEADING_RE):
        for m in rx.finditer(body):
            ref, heading = clean_ws(m.group(1)), clean_ws(m.group(2))
            if not ref or len(heading) < 6 or not re.search(r"[A-Za-z]{4}", heading):
                continue
            key = f"{ref}|{heading.lower()}"
            if key in seen:
                continue
            seen.add(key)
            found.append({"ref": ref, "heading": truncate(heading, 160),
                          "locator": m.group(0).strip()[:120]})
            if len(found) >= limit:
                return found
    return found


# ------------------------------------------------------ binding-vs-guidance machine

BINDING_WORDS: tuple[str, ...] = (
    "act", "ordinance", "regulation", "regulations", "rules", "direction", "directions",
    "master direction", "master circular", "notification", "order", "circular", "byelaw",
    "bye-law", "scheme of arrangement", "arrangement of sections", "article", "treaty",
    "directive", "decision", "judgment", "judgement", "decree", "ruling", "statute",
)
GUIDANCE_WORDS: tuple[str, ...] = (
    "guidance", "guidance note", "guidance paper", "faq", "faqs", "frequently asked question",
    "discussion paper", "consultation paper", "consultation document", "concept paper",
    "position paper", "framework", "best practice", "practice guide", "handbook",
    "user guide", "clarification", "press release", "speech", "annual report",
    "knowledge product", "instruction manual", "helpdesk", "notice invited",
)
AMBIGUOUS_WORDS: tuple[str, ...] = (
    "guideline", "guidelines", "code", "codes", "standard", "standards", "principles",
    "circular on clarification", "advisory", "recommendation", "recommendations",
)


def classify_instrument(title: str | None, *, url: str = "", extra_text: str = "") -> dict[str, Any]:
    """Classify an official document as binding law, voluntary guidance, or undetermined.

    Deliberately conservative:
      * a title matching a guidance word wins over a binding word, so "Guidance on the
        application of the Regulations" is not filed as binding law;
      * words like "Guidelines"/"Code" are UNDETERMINED, because regulators issue
        binding guidelines under statutory powers and voluntary ones without — the
        enabling provision has to be read;
      * anything unrecognised is UNDETERMINED rather than silently assumed binding.

    A HUMAN makes the final call. This function only reports which words the source
    used, which is why the matched words travel with every record.
    """
    hay = " ".join(part for part in (title, extra_text) if part).lower()
    hits_guidance = [w for w in GUIDANCE_WORDS if w in hay]
    hits_binding = [w for w in BINDING_WORDS if w in hay]
    hits_ambiguous = [w for w in AMBIGUOUS_WORDS if w in hay]

    if hits_guidance and not any(w in hay for w in ("master circular", "master direction")):
        return {
            "binding_status": "VOLUNTARY_GUIDANCE",
            "is_voluntary_guidance": True,
            "is_primary": False,
            "authority_weight": AuthorityWeight.VOLUNTARY_GUIDANCE,
            "matched": hits_guidance,
            "note": "Title identifies non-binding material (guidance/FAQ/paper); it may "
                    "explain binding law but is not itself an authority.",
        }
    if hits_binding:
        return {
            "binding_status": "BINDING",
            "is_voluntary_guidance": False,
            "is_primary": True,
            "authority_weight": None,  # set by the adapter: depends on issuer + hierarchy
            "matched": hits_binding,
            "note": "Title matches binding instrument words; the enabling provision still "
                    "needs a human read before it is cited as law.",
        }
    if hits_ambiguous:
        return {
            "binding_status": "UNDETERMINED",
            "is_voluntary_guidance": False,   # do not assert voluntary either
            "is_primary": True,
            "authority_weight": AuthorityWeight.UNKNOWN,
            "matched": hits_ambiguous,
            "note": "Words like 'guidelines'/'code' can be statutory or voluntary; the "
                    "enabling section must be read before classifying.",
        }
    return {
        "binding_status": "UNDETERMINED",
        "is_voluntary_guidance": False,
        "is_primary": True,
        "authority_weight": AuthorityWeight.UNKNOWN,
        "matched": [],
        "note": "No instrument-type words in the title; binding status not assumed.",
    }


def kind_for(binding: dict[str, Any], *,
             default: SourceKind = SourceKind.PRIMARY_LEGAL_AUTHORITY) -> SourceKind:
    """PRIMARY_LEGAL_AUTHORITY only for what the source presents as law."""
    if binding.get("binding_status") == "VOLUNTARY_GUIDANCE":
        return SourceKind.OFFICIAL_POLICY_DOCUMENT
    return default


def source_type_for(title: str | None, url: str = "", default: SourceType = SourceType.OTHER) -> SourceType:
    """Map a listing title onto a SourceType using only words the source actually printed.

    Ordered so that the most specific reading wins: a "Master Circular" is a regulator
    direction, a "Consultation Paper" is a consultation paper even though it also
    contains the word "guidance".
    """
    hay = f"{clean_ws(title)} {clean_ws(url)}".lower()
    if "consultation" in hay or "discussion paper" in hay:
        return SourceType.CONSULTATION_PAPER
    if "gazette" in hay:
        return SourceType.GAZETTE_NOTIFICATION
    if "judgment" in hay or "judgement" in hay or "reasoning of the court" in hay \
            or "order of the court" in hay:
        return SourceType.JUDGMENT
    if "master circular" in hay or "master direction" in hay or "direction" in hay \
            or "circular" in hay or "notification" in hay or "upep" in hay:
        return SourceType.REGULATOR_DIRECTION
    if "guidance" in hay or "faq" in hay or "framework" in hay or "clarification" in hay \
            or "position paper" in hay or "concept paper" in hay:
        return SourceType.REGULATOR_GUIDANCE
    if "regulation" in hay or "rules" in hay or "byelaw" in hay or "bye-law" in hay \
            or "/uksi/" in hay or "/ukpga/" in hay or "directive" in hay:
        return SourceType.SUBORDINATE_LEGISLATION
    if re.search(r"\b(act|ordinance|statute|consolidated)\b", hay) or "/it-act" in hay:
        return SourceType.STATUTE
    if "report" in hay or "study" in hay:
        return SourceType.REPORT
    return default


# ------------------------------------------------------------- record construction

def legal_record(adapter, *, title: str, url: str, provider_record_id: str,
                 kind: SourceKind = SourceKind.PRIMARY_LEGAL_AUTHORITY,
                 source_type: SourceType = SourceType.OTHER,
                 jurisdiction: str = "", published_on: str = "", year: int | None = None,
                 abstract: str = "", landing_url: str = "", fulltext_url: str = "",
                 access: RetrievalAccess = RetrievalAccess.FULL_TEXT_OPEN,
                 binding: dict | None = None, issuer: str = "",
                 external_ids: dict | None = None, raw: dict | None = None,
                 document_type: str = "", subject_area: str = "") -> NormalizedRecord:
    """Build a NormalizedRecord that always carries the verification obligation.

    ``raw["requires_verification"]=True`` is set unconditionally: no adapter in this
    package may deliver a record that ingest could mistake for verified law.
    ``peer_reviewed`` is left at None (legal sources are not peer reviewed) and is
    re-asserted to None here so a subclass cannot set it by accident.
    """
    binding = binding or classify_instrument(title, url=url)
    payload: dict[str, Any] = dict(
        provider_record_id=provider_record_id,
        title=title,
        kind=kind,
        source_type=source_type,
        jurisdiction=jurisdiction,
        published_on=published_on or "",
        year=year if year is not None else year_of(published_on),
        url=url,
        landing_url=landing_url or url,
        fulltext_url=fulltext_url,
        abstract=truncate(abstract, 1200),
        language="en",
        access=access,
        document_type=document_type or str(source_type.value),
        publisher=issuer,
        venue=issuer,
        subject_area=subject_area,
        external_ids=dict(external_ids or {}),
        is_open_access=True if access is RetrievalAccess.FULL_TEXT_OPEN else None,
        peer_reviewed=None,      # never True for a legal source
        peer_review_basis="",    # the phrase carries no meaning for statutes or circulars
    )
    record = adapter.make_record(**payload)
    record.peer_reviewed = None  # belt and braces after make_record
    record.raw = {
        "requires_verification": True,
        "verification_note": VERIFICATION_NOTE,
        "binding_status": binding["binding_status"],
        "is_voluntary_guidance": binding["is_voluntary_guidance"],
        "is_primary_instrument": binding["is_primary"],
        "classification_basis": binding["note"],
        "classification_matched": binding["matched"],
        "issuer": issuer,
        "retrieved_from": url or landing_url,
        **(raw or {}),
    }
    return record


# ------------------------------------------------------------ honest response shapes

def response(adapter, request: SearchRequest | None, *, status: str, why: str,
             records: list[NormalizedRecord] | None = None, error: str = "",
             total: int | None = None) -> SearchResponse:
    """One place that builds the five permitted statuses, all of them explained."""
    return SearchResponse(
        provider=adapter.id,
        query_text=(request.query if request is not None else ""),
        records=records or [],
        total_available=total,
        status=status,
        error=clean_ws(error)[:300],
        access_limitations=why,
    )


def unsupported(adapter, request: SearchRequest | None, why: str, *,
                status: str = "METADATA_ONLY") -> SearchResponse:
    """Search is not available on this source: say why and give the human the path."""
    return response(adapter, request, status=status, why=why)


def blocked(adapter, request: SearchRequest | None, exc: BlockedByBudget, url: str = "") -> SearchResponse:
    """robots.txt or the cost controller said no. We do not work around either."""
    where = f" for {url}" if url else ""
    return response(
        adapter, request, status="BLOCKED",
        error=f"{type(exc).__name__}: {clean_ws(exc.reason)[:240]}",
        why=(
            f"robots.txt on this host forbids the automated path{where}, and this platform "
            "does not work around robots.txt. Retrieve manually: open the site in a browser, "
            "use its own search box, and register the document with the manual intake form. "
            "No workaround was attempted and no records were invented."
        ),
    )


def unavailable(adapter, request: SearchRequest | None, exc: Exception, url: str = "",
                status: str = "ERROR") -> SearchResponse:
    detail = clean_ws(str(exc))[:300] or type(exc).__name__
    where = f" ({url})" if url else ""
    tls = _tls_chain_detail(detail)
    if tls:
        return response(adapter, request, status=status, error=f"{detail} — {tls}"[:600],
                        why=f"The source could not be reached over TLS{where}. {tls} "
                            "Nothing was invented in its place.")
    return response(
        adapter, request, status=status, error=detail,
        why=(f"The source did not answer{where}: {detail}. Nothing was invented in its "
             "place. Retry later, or fetch the document by hand from the official site."),
    )


#: Indian government portals that present a leaf certificate with no intermediate chain.
_TLS_CHAIN_HINTS = ("CERTIFICATE_VERIFY_FAILED", "unable to get local issuer certificate")


def _tls_chain_detail(text: str) -> str:
    """Say what a certificate failure means, because "did not answer" invites the wrong fix.

    A browser chases the missing intermediate automatically, so the portal looks fine there and
    broken here. The remedy is the operator downloading the document by hand — never switching
    verification off, which is how a research tool becomes a credential leak.
    """
    if not any(hint in text for hint in _TLS_CHAIN_HINTS):
        return ""
    return ("the server presents an incomplete TLS certificate chain, and this platform does not "
            "work around that by disabling verification; open the portal in a browser (which "
            "fetches the missing intermediate itself), download the document, and upload it here")


def robots_disallowed(adapter, request: SearchRequest | None, exc: BlockedByBudget,
                      url: str = "") -> SearchResponse:
    """Alias of :func:`blocked` kept for the earlier call sites in this package."""
    return blocked(adapter, request, exc, url)


def metadata_only(adapter, request: SearchRequest | None, why: str,
                  records: list[NormalizedRecord] | None = None,
                  error: str = "") -> SearchResponse:
    return response(adapter, request, status="METADATA_ONLY", why=why, records=records,
                    error=error)


def empty_listing(adapter, request: SearchRequest | None, url: str, why: str) -> SearchResponse:
    return response(
        adapter, request, status="EMPTY",
        why=f"Fetched {url} but the page contained no parseable listing rows. {why}",
    )


def http_reason(exc: Exception) -> str:
    if isinstance(exc, ProviderUnavailable):
        return clean_ws(exc.detail)[:300]
    if isinstance(exc, BlockedByBudget):
        return clean_ws(exc.reason)[:300]
    return clean_ws(str(exc))[:300]


def fetch_page(http, adapter, url: str, *, purpose: str = "", accept: str = "",
               params: dict | None = None, request: SearchRequest | None = None,
               headers: dict | None = None):
    """GET one page through the gateway, turning every failure into an honest response.

    Returns ``(body, None)`` on success, or ``("", SearchResponse)`` when the caller must
    return that response instead of data. Centralised here so robots.txt blocks, WAF
    challenges, error shells and empty pages are reported the same way by every adapter —
    none of them may treat a challenge page as "no results".

    ``headers`` carries adapter-specific request headers (an Authorization value, for
    instance). The gateway is still the only thing that touches the network, and it masks
    secrets before recording the call.
    """
    sent = dict(headers or {})
    if accept and not any(k.lower() == "accept" for k in sent):
        sent["Accept"] = accept
    headers = sent or None
    try:
        result = http.get(url, provider=adapter.id, headers=headers, params=params,
                          cost_class=adapter.cost_class, purpose=purpose or url[:120])
    except BlockedByBudget as exc:
        return "", blocked(adapter, request, exc, url)
    except (ProviderUnavailable, RuntimeError, ValueError, TypeError) as exc:
        return "", unavailable(adapter, request, exc, url,
                               status="BLOCKED" if _looks_forbidden(exc) else "ERROR")
    body = getattr(result, "body", "") if result is not None else ""
    if isinstance(body, bytes):  # pragma: no cover - defensive
        body = body.decode("utf-8", "replace")
    body = body or ""
    status_code = int(getattr(result, "status_code", 200) or 200)
    if status_code >= 400:
        return "", unavailable(adapter, request, RuntimeError(f"HTTP {status_code} for {url}"),
                               url, status="BLOCKED" if status_code in (401, 403) else "ERROR")
    if is_challenge_body(body):
        return "", unavailable(
            adapter, request,
            RuntimeError("the response was a bot challenge, maintenance interstitial or "
                         "error shell rather than the document listing"),
            url, status="BLOCKED")
    return body, None


def looks_like_forbidden(exc: Exception) -> bool:
    """True when an upstream failure reads as an authentication/ACL refusal (401/403)."""
    text = str(exc)
    return any(code in text for code in ("HTTP 401", "HTTP 403", "403 Forbidden",
                                         "Unauthorised Access", "Unauthorized"))


def _looks_forbidden(exc: Exception) -> bool:
    return looks_like_forbidden(exc)


def legal_status_from_words(title: str | None, *texts: str) -> tuple[LegalStatus, str]:
    """Legal status only when the source's own words state it; otherwise UNKNOWN."""
    hay = " ".join([clean_ws(title)] + [clean_ws(t)[:4000] for t in texts if t]).lower()
    if "repeal" in hay and "not repealed" not in hay:
        return LegalStatus.REPEALED, "the page itself uses 'repealed'"
    if "superseded" in hay or "replaced by" in hay:
        return LegalStatus.SUPERSEDED, "the page itself uses 'superseded'"
    if "not yet in force" in hay:
        return LegalStatus.NOT_YET_IN_FORCE, "the page says commencement is pending"
    if re.search(r"as on |as of |up to (?:the )?(?:date|required)|amended upto|current as at", hay):
        return LegalStatus.IN_FORCE, "the page states a currency date for the consolidated text"
    if "amended" in hay:
        return LegalStatus.AMENDED, "the page mentions amendment without a currency date"
    return LegalStatus.UNKNOWN, "the page states no currency, amendment or repeal status"


def binding_flags_for_instrument(title: str | None, url: str = "") -> dict[str, Any]:
    """classify_instrument() plus the regulator-instrument weight caveat, in one call.

    ``AuthorityWeight`` models courts (BINDING_SUPREME_COURT / BINDING_HIGH_COURT) and
    comparator jurisdictions, but has no member for "binding subordinate legislation of
    a sectoral regulator". Rather than mis-label a Master Direction as Supreme Court
    law, binding regulator instruments are recorded as UNKNOWN weight with the binding
    status kept separately in ``raw["binding_status"]``.
    """
    flags = classify_instrument(title, url=url)
    if flags["binding_status"] == "BINDING":
        flags["authority_weight"] = AuthorityWeight.UNKNOWN
        flags["note"] = (
            "Binding on the regulated entity by its own terms, but AuthorityWeight has no "
            "regulator-instrument member; the enabling provision and applicability must be "
            "read by a human before it is cited."
        )
    return flags


# Backwards-compatible alias: the RBI/SEBI adapters named this `..._for_regulator`.
binding_flags_for_regulator = binding_flags_for_instrument


def ref_record_id(*parts: str) -> str:
    """A provider_record_id built only from identifiers the source actually printed."""
    for part in parts:
        token = clean_ws(part)
        if token:
            return token[:200]
    return ""


# ------------------------------------------------------ client-side keyword narrowing

_STOP = {"the", "of", "and", "for", "in", "on", "to", "a", "an", "or", "guidelines",
         "circulars", "regulations", "master"}


def matches_query(row: dict, query: str) -> bool:
    """Does this listing row contain the searcher's own words?

    Used only where a source has no server-side keyword search: the adapter reads the
    rows the page actually publishes and keeps the ones whose printed title/ref/url
    contain the query terms. An empty query keeps everything. Phrases in quotes must
    appear verbatim. This never reorders or re-scores on anything but those words, and
    the response says the filtering happened client-side.
    """
    text = " ".join(clean_ws(str(row.get(k) or "")) for k in ("title", "ref_no", "url", "subject"))
    hay = text.lower()
    phrases = re.findall(r'"([^"]+)"', query or "")
    for phrase in phrases:
        if clean_ws(phrase).lower() not in hay:
            return False
    terms = [t.strip('",.()').lower() for t in re.split(r"\s+(?:AND|OR|NOT)\s+|\s+", query or "") if t.strip('",.()')]
    terms = [t for t in terms if t not in _STOP and not t.startswith('"')]
    if phrases and not terms:
        return True
    if not terms:
        return True
    return any(term in hay for term in terms)


def narrow_rows(rows: list[dict], query: str, limit: int) -> list[dict]:
    return [r for r in rows if matches_query(r, query)][: max(1, min(limit, MAX_UPSTREAM_DOCS))]


MAX_UPSTREAM_DOCS = 40   # a single search may never fetch/return more than this
