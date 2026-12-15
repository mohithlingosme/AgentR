"""Public citation formatting: OSCOLA, Bluebook (21st, academic form), APA 7, custom.

This module is the entry point; the work is split across
`record` (the flat record snapshot + `CitationText`), `instruments` (statutes and
regulatory instruments) and `renderers` (cases, scholarship, reports, house templates).

Nothing here queries the database, touches the network, or invents metadata. When the
record is missing something the reader would need, the citation carries a bracketed
placeholder token and the same thing appears in `CitationText.gaps`.
"""
from __future__ import annotations

from legalresearch.citation.authors import author_string
from legalresearch.citation.instruments import instrument_text, render_instrument
from legalresearch.citation.legal_refs import Gaps
from legalresearch.citation.record import (
    DEFAULT_TEMPLATE, SUPPORTED_STYLES, TEMPLATE_KEYS, CitationText, Record,
    CASE_TYPES, LEGAL_INSTRUMENT_TYPES, record_from_source,
)
from legalresearch.citation.record import normalise_style
from legalresearch.citation.renderers import render_case, render_scholarly
from legalresearch.domain.normalise import clean_ws

__all__ = [
    "CitationText", "DEFAULT_TEMPLATE", "Record", "SUPPORTED_STYLES", "TEMPLATE_KEYS",
    "author_string", "format_authority_row", "format_source", "normalise_style",
    "record_from_source",
]


def format_source(
    source,
    style: str = "OSCOLA",
    pinpoint: str = "",
    ibid: bool = False,
    short: bool = False,
    custom_template: dict | None = None,
) -> CitationText:
    """Render one `ResearchSource` in the requested style.

    `pinpoint` is a page, paragraph or provision reference supplied by the caller
    (usually from the evidence ledger). `short` asks for the style's short form and
    `ibid` for its repeated-reference form. A `custom_template` dict of field
    templates switches the style to CUSTOM so a journal's house rules can be applied
    without touching code.
    """
    style_key = normalise_style(style)
    if custom_template and style_key != "CUSTOM":
        style_key = "CUSTOM"
    rec = record_from_source(source)
    gaps = Gaps()

    if ibid:
        return CitationText(_ibid_text(style_key, pinpoint), style_key, list(gaps), rec.code)

    stype = rec.source_type
    is_case = stype in CASE_TYPES or rec.case is not None or stype == "judgment"
    if is_case:
        text, inner = render_case(rec, style_key, pinpoint, short)
    elif stype in LEGAL_INSTRUMENT_TYPES or (rec.authority is not None and rec.case is None):
        text, inner = render_instrument(rec, style_key, pinpoint, short)
    else:
        text, inner = render_scholarly(rec, style_key, pinpoint, short, custom_template or {})
    gaps.extend(g for g in inner if g not in gaps)
    return CitationText(clean_ws(text), style_key, list(gaps), rec.code)


def _ibid_text(style_key: str, pinpoint: str) -> str:
    word = {"BLUEBOOK": "Id", "APA7": "Ibid", "CUSTOM": "Ibid"}.get(style_key, "Ibid")
    tail = f", {clean_ws(pinpoint)}" if clean_ws(pinpoint) else ""
    return f"{word}{tail}."


def format_authority_row(
    authority,
    provision=None,
    pinpoint: str = "",
    style: str = "OSCOLA",
    source=None,
) -> CitationText:
    """Statutory/regulatory citation row built from a `LegalAuthority` (+ provision).

    The commencement-aware note is appended whenever the instrument is recorded as
    NOT_YET_IN_FORCE or PARTIALLY_NOTIFIED, so a citation cannot imply a force the
    instrument does not have.
    """
    style_key = normalise_style(style)
    gaps = Gaps()
    rec = record_from_source(source) if source is not None else Record()
    text, inner = instrument_text(authority, rec, style_key, provision, pinpoint, gaps)
    gaps.extend(g for g in inner if g not in gaps)
    code = clean_ws(str(getattr(authority, "code", "") or rec.code))
    return CitationText(text, style_key, list(gaps), code)
