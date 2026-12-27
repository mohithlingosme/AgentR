"""Deterministic extraction of call-for-papers fields from an official page.

No model is called and nothing is inferred beyond a pattern match on the page. Each populated
field carries the sentence it came from in ``evidence``; every required field the page did not
state is listed in ``unknown_fields``. A deadline is only recorded when a date could be parsed
from text near a deadline word — the extractor never fills a plausible date.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from html import unescape
from typing import Any
from urllib.parse import urlparse

try:  # BeautifulSoup is a hard dependency, but extraction must degrade to "nothing found"
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None

MONTHS = {name.lower(): number for number, name in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September",
     "October", "November", "December"], start=1)}
MONTHS.update({name[:3]: number for name, number in list(MONTHS.items())})

TYPES = (
    ("SPECIAL_ISSUE", ("special issue", "special section", "thematic issue")),
    ("WORKSHOP", ("workshop",)),
    ("SYMPOSIUM", ("symposium",)),
    ("CONFERENCE", ("conference", "annual meeting", "colloquium")),
    ("COMPETITION", ("competition", "moot", "essay prize", "student writing", "award")),
    ("EDITED_VOLUME", ("edited volume", "edited collection")),
    ("BOOK_CHAPTER", ("book chapter", "call for chapters", "chapter proposal")),
    ("UNIVERSITY_CALL", ("university", "law school", "faculty", "fellowship")),
    ("LAW_JOURNAL", ("law journal", "law review", "journal", "call for papers")),
)

CITATION_STYLES = ("Bluebook", "OSCOLA", "APA", "Chicago", "MLA", "AGLC", "McGill",
                   "Hart", "Cambridge")

REGION_TERMS = (
    "India", "Singapore", "European Union", "United Kingdom", "England and Wales", "Scotland",
    "United States", "Australia", "Canada", "New Zealand", "South Africa", "Hong Kong",
    "United Arab Emirates", "Brazil", "Germany", "France", "Netherlands", "Switzerland",
    "Japan", "China", "Africa", "Asia", "Global South",
)

CORE_FIELDS = ("title", "organiser", "publisher", "venue", "theme", "deadline_text",
               "eligibility", "word_limit_text", "abstract_limit_text", "keywords",
               "citation_style", "formatting_notes", "ai_policy", "originality_policy",
               "procedure", "fees")

TZ_RE = re.compile(r"\b(IST|GMT|UTC|CET|CEST|BST|EST|EDT|PST|PDT|ET|AEST|SGT|HKT)\b")
DATE_PATTERNS = (
    re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"),
    re.compile(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b"),
    re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\b"),
    re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b"),
)

DEADLINE_CUE = re.compile(
    r"(submissions?\s+(?:are\s+)?(?:deadline|due|close|closes|invited|open)|"
    r"deadline(?:\s+for\s+submissions)?|abstracts?\s+(?:are\s+)?(?:due|by)|"
    r"full\s+papers?\s+(?:are\s+)?(?:due|by)|papers?\s+(?:are\s+)?due|"
    r"closing\s+date|submit\s+(?:by|before)|due\s+(?:date|on|by))", re.I)
NEGATIVE_DEADLINE = re.compile(r"\b(extended|extension|postponed)\b", re.I)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(text or "")).strip()


def _sha(text: str, length: int = 64) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:length]


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def _quote_for(text: str, start: int, end: int, window: int = 320) -> str:
    left = max(0, start - window)
    right = min(len(text), end + window)
    snippet = _clean(text[left:right])
    sentences = _sentences(snippet)
    for sentence in sentences:
        if text[start:end].lower() in sentence.lower():
            return sentence[:400]
    return snippet[:400]


def _search(text: str, pattern: re.Pattern) -> tuple[re.Match | None, str]:
    if not text:
        return None, ""
    match = pattern.search(text)
    if not match:
        return None, ""
    return match, _quote_for(text, match.start(), match.end())


def _field(text: str, pattern: re.Pattern, *, group: int = 1, limit: int = 400) -> str:
    match, _ = _search(text, pattern)
    if not match:
        return ""
    try:
        value = match.group(group)
    except IndexError:
        value = match.group(0)
    return _clean(value)[:limit]


def parse_date(raw: str) -> datetime | None:
    """Parse a date the page actually printed; no relative-date guessing."""
    text = _clean(raw)
    for index, pattern in enumerate(DATE_PATTERNS):
        match = pattern.search(text)
        if not match:
            continue
        try:
            if index == 0:
                return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
            if index == 1:
                month = MONTHS.get(match.group(2).lower()[:3])
                return datetime(int(match.group(3)), month, int(match.group(1))) if month else None
            if index == 2:
                month = MONTHS.get(match.group(1).lower()[:3])
                return datetime(int(match.group(3)), month, int(match.group(2))) if month else None
            return datetime(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        except ValueError:
            continue
    return None


def deadline_status(deadline: datetime | None, page_text: str = "",
                    now: datetime | None = None) -> str:
    if re.search(r"\bcancell?ed\b|\bwithdrawn\b", page_text or "", re.I):
        return "CANCELLED"
    if deadline is None:
        return "UNKNOWN"
    now = now or datetime.utcnow()
    return "OPEN" if deadline >= now else "CLOSED"


def classify_type(title: str, url: str, text: str = "") -> str:
    haystack = f"{title} {url} {text[:2000]}".lower()
    for name, tokens in TYPES:
        if any(token in haystack for token in tokens):
            return name
    return "UNKNOWN"


def _json_ld(soup) -> list[dict]:
    out: list[dict] = []
    for tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            payload = json.loads(tag.string or tag.get_text() or "{}")
        except Exception:
            continue
        for item in payload if isinstance(payload, list) else [payload]:
            if isinstance(item, dict):
                out.append(item)
                graph = item.get("@graph")
                if isinstance(graph, list):
                    out.extend([g for g in graph if isinstance(g, dict)])
    return out


def _from_json_ld(items: list[dict]) -> tuple[dict, dict]:
    fields: dict[str, str] = {}
    evidence: dict[str, dict] = {}
    for item in items:
        name = _clean(str(item.get("name") or ""))
        if name and not fields.get("title"):
            fields["title"] = name
            evidence["title"] = {"quote": name, "json_ld": True}
        organizer = item.get("organizer") or item.get("publisher")
        if isinstance(organizer, dict):
            organizer = organizer.get("name")
        if organizer and not fields.get("organiser"):
            fields["organiser"] = _clean(str(organizer))
            evidence["organiser"] = {"quote": fields["organiser"], "json_ld": True}
        publisher = item.get("publisher")
        if isinstance(publisher, dict):
            publisher = publisher.get("name")
        if publisher and not fields.get("publisher"):
            fields["publisher"] = _clean(str(publisher))
            evidence["publisher"] = {"quote": fields["publisher"], "json_ld": True}
        location = item.get("location")
        if isinstance(location, dict):
            location = location.get("name") or location.get("address")
        if location and not fields.get("venue"):
            fields["venue"] = _clean(str(location))[:300]
            evidence["venue"] = {"quote": fields["venue"], "json_ld": True}
        description = item.get("description")
        if description and not fields.get("theme"):
            fields["theme"] = _clean(str(description))[:1200]
            evidence["theme"] = {"quote": fields["theme"], "json_ld": True}
        deadline = item.get("applicationDeadline") or item.get("submissionDeadline")
        if deadline and not fields.get("deadline_text"):
            fields["deadline_text"] = _clean(str(deadline))
            evidence["deadline"] = {"quote": fields["deadline_text"], "json_ld": True}
    return fields, evidence


def _page_text(soup) -> str:
    for tag in soup(["script", "style", "noscript", "nav", "footer"]):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.body or soup
    return _clean(main.get_text(" ", strip=True))


def _deadline(text: str) -> tuple[datetime | None, str, str]:
    """Return (date, quote, note). Only a date found beside a deadline cue is used."""
    best: tuple[datetime | None, str] = (None, "")
    extended = False
    for match in DEADLINE_CUE.finditer(text):
        quote = _quote_for(text, match.start(), match.end(), window=420)
        found = parse_date(quote)
        if found is None:
            continue
        if NEGATIVE_DEADLINE.search(quote):
            extended = True
        if best[0] is None or found < best[0]:
            best = (found, quote)
    note = "the page says the deadline was extended" if extended else ""
    return best[0], best[1], note


def _sentence_bounds(text: str, start: int, end: int) -> tuple[int, int]:
    left = max(0, start - 240)
    cursor = start
    while cursor > left and text[cursor - 1] not in ".!?\n;":
        cursor -= 1
    right = min(len(text), end + 320)
    stop = end
    while stop < right and text[stop] not in ".!?\n":
        stop += 1
    if stop < len(text):
        stop += 1
    return cursor, stop


def _cited(text: str, pattern: re.Pattern, limit: int = 500) -> tuple[str, str]:
    match = pattern.search(text or "")
    if not match:
        return "", ""
    start, end = _sentence_bounds(text, match.start(), match.end())
    sentence = _clean(text[start:end])
    value = _clean(match.group(1)) if match.lastindex else sentence
    return value[:limit], sentence[:400]


def extract(html: str, url: str, *, source_name: str = "", feed_title: str = "",
            feed_summary: str = "") -> dict:
    """Extract one opportunity from a page. Deterministic, evidence-carrying, never inventive."""
    soup = BeautifulSoup(html or "", "html.parser") if BeautifulSoup else None
    text = _page_text(soup) if soup is not None else _clean(feed_summary)
    ld_fields, evidence = _from_json_ld(_json_ld(soup)) if soup is not None else ({}, {})

    title = ld_fields.get("title", "")
    if soup is not None and not title:
        for selector, attr in (("meta[property='og:title']", "content"),
                               ("meta[name='twitter:title']", "content")):
            tag = soup.select_one(selector)
            if tag and tag.get(attr):
                title = _clean(tag[attr])
                break
    if not title:
        heading = soup.find("h1") if soup is not None else None
        title = _clean(heading.get_text(" ", strip=True) if heading else "")
    if not title:
        page_title = soup.title.get_text(" ", strip=True) if soup is not None and soup.title else ""
        title = _clean(re.split(r"\s+[|\-–]\s+", page_title)[0] if page_title else feed_title)
    if not title:
        title = feed_title
    if title:
        evidence.setdefault("title", {"quote": title, "source_url": url})

    fields: dict[str, Any] = {"title": title,
                              "organiser": ld_fields.get("organiser", ""),
                              "publisher": ld_fields.get("publisher", ""),
                              "venue": ld_fields.get("venue", ""),
                              "theme": ld_fields.get("theme", "")}
    for key in ("organiser", "publisher", "venue", "theme"):
        if not fields[key]:
            patterns = {
                "organiser": re.compile(r"(?:organi[sz]ed|hosted|convened)\s+by\s+([^.;\n]{3,180})", re.I),
                "publisher": re.compile(r"(?:published|publisher)\s*(?:by|:)?\s*([^.;\n]{3,160})", re.I),
                "venue": re.compile(r"(?:venue|location|held\s+at)\s*[:\-]\s*([^.;\n]{3,160})", re.I),
                "theme": re.compile(r"(?:theme|topic|focus)\s*[:\-]\s*([^.;\n]{5,240})", re.I),
            }
            value, quote = _cited(text, patterns[key], limit=260)
            if value:
                fields[key] = value
                evidence[key] = {"quote": quote, "source_url": url}

    deadline, deadline_quote, deadline_note = _deadline(text)
    if deadline is None and fields.get("deadline_text"):
        deadline = parse_date(fields["deadline_text"])
        deadline_quote = fields["deadline_text"]
    tz_match = TZ_RE.search(deadline_quote or text[:4000])
    fields.update({
        "deadline": deadline,
        "deadline_text": deadline_quote or _clean(fields.get("deadline_text", "")),
        "deadline_timezone": tz_match.group(1) if tz_match else "",
    })
    if deadline_quote:
        evidence["deadline"] = {"quote": deadline_quote, "source_url": url}
    if deadline_note:
        evidence["deadline_note"] = {"quote": deadline_note, "source_url": url}

    eligibility = _field(text, re.compile(
        r"(?:eligibility|who\s+(?:may|can)\s+(?:submit|apply)|open\s+to)\s*[:\-]?\s*"
        r"([^.;\n]{5,300})", re.I), limit=300)
    fields["eligibility"] = eligibility
    if eligibility:
        evidence["eligibility"] = {"quote": eligibility, "source_url": url}

    word_text = ""
    word_min = word_max = None
    word_match = re.search(
        r"(?:up\s+to|maximum\s+of|max\.?|not\s+exceed(?:ing)?|between)\s*"
        r"([\d,]+)(?:\s*(?:-|to|and|–)\s*([\d,]+))?\s*words", text, re.I)
    if not word_match:
        word_match = re.search(r"\b([\d,]{3,6})\s*(?:-|–|to)\s*([\d,]{3,6})\s*words\b", text, re.I)
    if word_match:
        numbers = [int(n.replace(",", "")) for n in word_match.groups() if n]
        if numbers:
            word_min = min(numbers)
            word_max = max(numbers)
            word_text = _quote_for(text, word_match.start(), word_match.end(), 120)[:300]
    fields["word_limit_text"] = word_text
    fields["word_limit_min"] = word_min if word_min != word_max else None
    fields["word_limit_max"] = word_max
    if word_text:
        evidence["word_limit"] = {"quote": word_text, "source_url": url}

    abstract_match = re.search(r"\babstract[^.\n]{0,80}?([\d,]+)\s*words?\b", text, re.I)
    fields["abstract_limit_text"] = (
        _quote_for(text, abstract_match.start(), abstract_match.end(), 120)[:300]
        if abstract_match else "")
    if abstract_match:
        evidence["abstract_limit"] = {"quote": fields["abstract_limit_text"], "source_url": url}

    keywords = []
    if soup is not None:
        meta = soup.select_one("meta[name='keywords']")
        if meta and meta.get("content"):
            keywords = [_clean(k) for k in re.split(r"[,;]", meta["content"]) if _clean(k)][:15]
    fields["keywords"] = keywords

    style = next((name for name in CITATION_STYLES if re.search(
        rf"\b{name}\b", text, re.I)), "")
    fields["citation_style"] = style
    if style:
        quote = _quote_for(text, text.lower().find(style.lower()),
                           text.lower().find(style.lower()) + len(style))
        evidence["citation_style"] = {"quote": quote, "source_url": url}

    formatting, formatting_quote = _cited(text, re.compile(
        r"(?:formatting|manuscript\s+format|style\s+guidelines?|word\s+processor|"
        r"font|double[- ]spaced|margins|referencing\s+style)\b[^.]{0,220}", re.I), limit=400)
    fields["formatting_notes"] = formatting
    if formatting:
        evidence["formatting"] = {"quote": formatting_quote, "source_url": url}

    ai, ai_quote = _cited(text, re.compile(
        r"[^.]{0,160}\b(?:artificial\s+intelligence|generative\s+AI|large\s+language\s+models?|"
        r"\bLLMs?\b|ChatGPT)\b[^.]{0,260}", re.I), limit=500)
    fields["ai_policy"] = ai if re.search(
        r"permit|prohibit|disclos|policy|not\s+allowed|must\s+be\s+declared|acceptable", ai, re.I
    ) else ""
    if fields["ai_policy"]:
        evidence["ai_policy"] = {"quote": ai_quote, "source_url": url}

    originality, originality_quote = _cited(text, re.compile(
        r"[^.]{0,160}\b(?:original|unpublished|plagiaris|prior\s+publication|"
        r"simultaneous\s+submission)\b[^.]{0,240}", re.I), limit=500)
    fields["originality_policy"] = originality
    if originality:
        evidence["originality"] = {"quote": originality_quote, "source_url": url}

    procedure, procedure_quote = _cited(text, re.compile(
        r"(?:submit|submission)\s+(?:via|through|using|at|to)\s+[^.;\n]{3,200}|"
        r"(?:ScholarOne|Editorial\s+Manager|EasyChair|OpenReview|HotCRP|"
        r"submission\s+(?:portal|system|platform))[^.;\n]{0,160}", re.I), limit=400)
    fields["procedure"] = procedure
    if procedure:
        evidence["procedure"] = {"quote": procedure_quote, "source_url": url}

    fees, fees_quote = _cited(text, re.compile(
        r"(?:no\s+(?:registration|submission|publication)\s+fee|free\s+of\s+charge|"
        r"article\s+processing\s+charge|\bAPC\b|(?:registration|submission|publication)\s+fee)"
        r"[^.;\n]{0,180}|(?:INR|USD|EUR|GBP|SGD)\s?[\d,]+|[$₹€£]\s?[\d,]+", re.I), limit=300)
    fields["fees"] = fees
    if fees:
        evidence["fees"] = {"quote": fees_quote, "source_url": url}

    subthemes: list[str] = []
    if soup is not None:
        heading = soup.find(lambda tag: tag.name in ("h2", "h3", "h4") and re.search(
            r"topics?|themes?|sub-?themes?|scope|areas?\s+of\s+interest", tag.get_text(), re.I))
        if heading is not None:
            container = heading.find_next(["ul", "ol", "div", "p"]) or heading
            for item in container.find_all("li")[:20]:
                value = _clean(item.get_text(" ", strip=True))
                if 3 <= len(value) <= 240:
                    subthemes.append(value)
            if not subthemes:
                paragraph = _clean(container.get_text(" ", strip=True))
                if 20 <= len(paragraph) <= 1200:
                    subthemes = [_clean(p) for p in re.split(r"[;•]", paragraph) if _clean(p)][:15]
    if subthemes:
        evidence["subthemes"] = {"quote": "; ".join(subthemes)[:400], "source_url": url}

    subject_areas = [term for term in REGION_TERMS if re.search(
        rf"\b{re.escape(term)}\b", text, re.I)]
    if subject_areas:
        first = subject_areas[0]
        index = text.lower().find(first.lower())
        evidence["subject_areas"] = {
            "quote": _quote_for(text, index, index + len(first)), "source_url": url}

    opportunity_type = classify_type(title, url, text)
    if opportunity_type == "UNKNOWN" and fields["publisher"] and "journal" in fields["publisher"].lower():
        opportunity_type = "LAW_JOURNAL"

    fields["subthemes"] = subthemes
    fields["subject_areas"] = subject_areas
    fields["opportunity_type"] = opportunity_type
    fields["url"] = _canonical_url(soup, url)
    fields["source_url"] = url
    fields["source_name"] = source_name
    fields["status"] = deadline_status(deadline, text)

    unknown = [name for name in CORE_FIELDS if not fields.get(name)]
    if opportunity_type == "UNKNOWN":
        unknown.append("opportunity_type")
    populated = len(CORE_FIELDS) - len(unknown)
    extraction_state = "COMPLETE" if populated >= 10 else ("PARTIAL" if populated >= 4 else "MINIMAL")

    normalized_title = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    parsed = urlparse(fields["source_url"])
    fingerprint = _sha(f"{normalized_title}|{parsed.hostname or ''}|{parsed.path or ''}", 32)
    content_hash = _sha(json.dumps({
        "title": normalized_title,
        "deadline": deadline.isoformat() if deadline else "",
        "type": opportunity_type,
        "word_max": word_max,
        "eligibility": eligibility.lower(),
    }, sort_keys=True), 32)

    return {
        **fields,
        "word_limit_min": word_min if word_min != word_max else None,
        "word_limit_max": word_max,
        "source_evidence": evidence,
        "unknown_fields": unknown,
        "extraction_state": extraction_state,
        "fingerprint": fingerprint,
        "content_hash": content_hash,
        "page_text_chars": len(text),
    }


def _canonical_url(soup, fallback: str) -> str:
    if soup is not None:
        tag = soup.select_one("link[rel='canonical']")
        if tag and tag.get("href"):
            return str(tag["href"]).strip()[:2000]
    return (fallback or "").strip()[:2000]


__all__ = ["CITATION_STYLES", "CORE_FIELDS", "classify_type", "deadline_status", "extract",
           "parse_date"]
