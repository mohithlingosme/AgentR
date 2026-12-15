"""The rendering view of a source record.

Rendering must never reach for the database. `Record` is a flat snapshot of the
fields a citation is allowed to use, taken from a `ResearchSource` row plus its
`AcademicPaper` / `LegalAuthority` / `Case` children when they are loaded.

`CitationText` is what every renderer returns: the formatted string *plus* the list
of metadata the record was missing. A missing field is rendered as a bracketed
placeholder token, never as invented metadata.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from legalresearch.domain.enums import SourceType
from legalresearch.domain.normalise import clean_ws

SUPPORTED_STYLES = ("OSCOLA", "BLUEBOOK", "APA7", "CUSTOM")

LEGAL_INSTRUMENT_TYPES = {
    str(SourceType.STATUTE), str(SourceType.SUBORDINATE_LEGISLATION),
    str(SourceType.REGULATOR_DIRECTION), str(SourceType.REGULATOR_GUIDANCE),
    str(SourceType.GAZETTE_NOTIFICATION), str(SourceType.LEGISLATIVE_HISTORY),
}
CASE_TYPES = {str(SourceType.JUDGMENT)}
BOOK_TYPES = {str(SourceType.BOOK), str(SourceType.BOOK_CHAPTER)}
REPORT_TYPES = {
    str(SourceType.REPORT), str(SourceType.WORKING_PAPER), str(SourceType.PREPRINT),
    str(SourceType.CONSULTATION_PAPER), str(SourceType.COMMENTARY),
}

# Template placeholders a house style may use, and the default article template.
TEMPLATE_KEYS = (
    "authors", "editors", "title", "short_title", "year", "venue", "volume", "issue",
    "pages", "publisher", "doi", "url", "pinpoint", "court", "citation", "jurisdiction",
    "kind", "source_type",
)
DEFAULT_TEMPLATE = "{authors}, '{title}' ({year}) {volume}({issue}) *{venue}* {pages}<{doi}>"


@dataclass
class CitationText:
    """Rendered citation plus an honest account of what the record was missing."""

    text: str
    style: str = "OSCOLA"
    gaps: list[str] = field(default_factory=list)
    source_code: str = ""

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "style": self.style,
            "gaps": list(self.gaps),
            "source_code": self.source_code,
        }

    @property
    def complete(self) -> bool:
        return not self.gaps

    def __str__(self) -> str:  # pragma: no cover - convenience
        return self.text


def normalise_style(style: str | None) -> str:
    raw = clean_ws(str(style or "OSCOLA")).upper().replace(" ", "")
    if raw in {"APA", "APA7", "APA_7", "APA8TH", "APASEVENTH"}:
        return "APA7"
    if raw in {"BLUEBOOK", "BB", "BB21", "BLUEBOOK21", "BLUEBOOK20"}:
        return "BLUEBOOK"
    if raw in {"CUSTOM", "HOUSE", "TEMPLATE"}:
        return "CUSTOM"
    return "OSCOLA"


@dataclass
class Record:
    """The subset of a source row that citation rendering is allowed to see."""

    code: str = ""
    kind: str = ""
    source_type: str = ""
    title: str = ""
    authors: list = field(default_factory=list)
    year: str = ""
    venue: str = ""
    volume: str = ""
    issue: str = ""
    pages: str = ""
    publisher: str = ""
    doi: str = ""
    url: str = ""
    jurisdiction: str = ""
    authority: object = None
    case: object = None
    raw: dict = field(default_factory=dict)


def rel_attr(obj, name):
    """Read a relationship without exploding on detached/transient test objects."""
    try:
        return getattr(obj, name, None)
    except Exception:  # detached, transient or unflushed instances
        return None


def first_raw(rec_dict: dict, *keys, default=""):
    for key in keys:
        value = rec_dict.get(key)
        if clean_ws(str(value or "")):
            return value
    return default


def record_from_source(source) -> Record:
    """Snapshot a `ResearchSource` (plus its paper/authority/case rows) for rendering."""
    paper = rel_attr(source, "paper")
    authority = rel_attr(source, "legal_authority")
    case = rel_attr(authority, "case") if authority is not None else None
    raw = dict(source.raw_metadata or {}) if isinstance(getattr(source, "raw_metadata", None), dict) else {}
    flat: dict = {}
    for value in raw.values():
        if isinstance(value, dict):
            for key, item in value.items():
                flat.setdefault(key, item)
    pages = ""
    if paper is not None:
        first = clean_ws(str(rel_attr(paper, "first_page") or ""))
        last = clean_ws(str(rel_attr(paper, "last_page") or ""))
        pages = f"{first}–{last}" if first and last and last != first else first
    year = getattr(source, "year", None) or first_raw(flat, "year", "publication_year", default="")
    return Record(
        code=clean_ws(str(getattr(source, "code", "") or "")),
        kind=str(getattr(source, "kind", "") or ""),
        source_type=str(getattr(source, "source_type", "") or ""),
        title=clean_ws(str(getattr(source, "title", "") or "")),
        authors=list(getattr(source, "authors", None) or []),
        year=str(year or ""),
        venue=clean_ws(str(getattr(source, "venue", "") or first_raw(flat, "venue", "journal", default=""))),
        volume=clean_ws(str(first_raw(flat, "volume") or rel_attr(paper, "volume") or "")),
        issue=clean_ws(str(first_raw(flat, "issue") or rel_attr(paper, "issue") or "")),
        pages=pages or clean_ws(str(first_raw(flat, "pages", "first_page", default=""))),
        publisher=clean_ws(str(rel_attr(paper, "publisher") or first_raw(flat, "publisher", default=""))),
        doi=clean_ws(str(getattr(source, "doi", "") or "")),
        url=clean_ws(str(getattr(source, "url", "") or getattr(source, "landing_url", "") or "")),
        jurisdiction=clean_ws(str(getattr(source, "jurisdiction", "") or "")),
        authority=authority,
        case=case,
        raw=flat,
    )
