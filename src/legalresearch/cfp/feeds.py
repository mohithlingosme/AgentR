"""RSS/Atom and page-link discovery without a feed-parsing dependency."""
from __future__ import annotations

import re
from defusedxml import ElementTree as ET
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

CALL_WORDS = re.compile(
    r"call\s+for\s+(?:papers?|chapters?|submissions?|proposals?)|special\s+issue|"
    r"conference|symposium|workshop|essay\s+competition|paper\s+competition|"
    r"edited\s+volume|book\s+chapters?|submission\s+deadline|abstracts?\s+due", re.I)


def looks_like_feed(body: str, content_type: str = "") -> bool:
    head = (body or "").lstrip()[:400].lower()
    return (("<rss" in head) or ("<feed" in head) or ("<rdf:rdf" in head)
            or "xml" in (content_type or "").lower())


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _first_text(element: ET.Element, names: tuple[str, ...]) -> str:
    for child in element.iter():
        if _local(child.tag) in names and (child.text or "").strip():
            return re.sub(r"\s+", " ", child.text or "").strip()
    return ""


def _link(element: ET.Element, base_url: str) -> str:
    for child in element.iter():
        if _local(child.tag) != "link":
            continue
        href = child.attrib.get("href") or (child.text or "")
        href = href.strip()
        if href:
            return urljoin(base_url, href)[:2000]
    for child in element.iter():
        if _local(child.tag) == "guid" and (child.text or "").startswith("http"):
            return child.text.strip()[:2000]
    return ""


def parse_feed(body: str, base_url: str, *, limit: int = 25) -> list[dict]:
    """Items in an RSS/Atom document, with their own title/summary and absolute link."""
    try:
        root = ET.fromstring((body or "").strip())
    except ET.ParseError:
        return []
    items = [element for element in root.iter()
             if _local(element.tag) in ("item", "entry")]
    out: list[dict] = []
    for item in items[:limit]:
        title = _first_text(item, ("title",))
        link = _link(item, base_url)
        if not title or not link:
            continue
        summary = _first_text(item, ("summary", "description", "content", "encoded"))
        published = _first_text(item, ("published", "updated", "pubdate", "date"))
        out.append({"title": title[:500], "link": link, "summary": summary[:4000],
                    "published": published[:80]})
    return out


def page_links(body: str, base_url: str, *, limit: int = 25) -> list[dict]:
    """Links on an index page whose text or href reads like a call."""
    soup = BeautifulSoup(body or "", "html.parser")
    seen: set[str] = set()
    out: list[dict] = []
    for anchor in soup.find_all("a", href=True):
        text = re.sub(r"\s+", " ", anchor.get_text(" ", strip=True))
        href = urljoin(base_url, anchor["href"])
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        if not CALL_WORDS.search(f"{text} {href}"):
            continue
        seen.add(href)
        out.append({"title": text[:500] or href.rsplit("/", 1)[-1], "link": href[:2000],
                    "summary": "", "published": ""})
        if len(out) >= limit:
            break
    return out


def same_host(url: str, base_url: str) -> bool:
    return (urlparse(url).hostname or "") == (urlparse(base_url).hostname or "")


__all__ = ["CALL_WORDS", "looks_like_feed", "page_links", "parse_feed", "same_host"]
