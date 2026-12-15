"""Statutes, subordinate legislation and regulator instruments.

An instrument citation says three things and no more than three: which instrument,
which provision, and (when the record says so) whether it is actually in force. The
force qualifier is part of the citation, not a footnote: a not-yet-commenced section
rendered without it reads as current law, which is false.
"""
from __future__ import annotations

import re

from legalresearch.citation.legal_refs import (
    Gaps, ensure_year, instrument_title, provision_label,
)
from legalresearch.citation.record import Record, first_raw, rel_attr
from legalresearch.domain.enums import SourceType
from legalresearch.domain.normalise import clean_ws

_LABEL_STRIP_RE = re.compile(
    r"^(?:ss|sections?|secs?|regs?|regulations?|rr?|rules?|cls?|clauses?|"
    r"paras?|paragraphs?|sch|schedules?|arts?|articles?|s)\.?\s*"
)
_SPELLINGS = {
    "s": "section", "ss": "sections", "sec": "section", "reg": "regulation", "r": "rule",
    "cl": "clause", "para": "paragraph", "sch": "schedule", "art": "article",
}


def render_instrument(rec: Record, style_key: str, pinpoint: str, short: bool) -> tuple[str, Gaps]:
    gaps = Gaps()
    authority = rec.authority
    if authority is None:
        return instrument_from_record_fields(rec, style_key, pinpoint, gaps), gaps
    text, extra = instrument_text(authority, rec, style_key, None, pinpoint, gaps, short=short)
    for item in extra:
        if item not in gaps:
            gaps.append(item)
    return text, gaps


def instrument_text(
    authority, rec: Record, style_key: str, provision, pinpoint: str, gaps: Gaps, short: bool = False
) -> tuple[str, Gaps]:
    """Citation for a `LegalAuthority`, with the commencement caveat when one applies."""
    from legalresearch.citation.legal_refs import commencement_note

    source_title = rec.title or clean_ws(str(rel_attr(authority, "full_citation") or ""))
    full = clean_ws(str(rel_attr(authority, "full_citation") or ""))
    short_cite = clean_ws(str(rel_attr(authority, "short_citation") or ""))
    year = rel_attr(authority, "instrument_year") or rec.year or ""
    title = instrument_title(full, short_cite, source_title, prefer="short" if short else "full")
    if not title:
        title = gaps.missing("instrument", "[instrument name missing]")
    name = ensure_year(title, year, gaps)
    ref = ""
    if provision is not None:
        ref = provision_label(clean_ws(str(rel_attr(provision, "provision_ref") or "")))
    ref = ref or provision_label(clean_ws(pinpoint)) or provision_from_record(rec)
    body = instrument_style(style_key, name, ref, authority, rec, gaps)
    note = commencement_note(
        rel_attr(authority, "legal_status"),
        commencement_date=rel_attr(authority, "commencement_date"),
        notified_on=rel_attr(authority, "notified_on"),
        commencement_note=clean_ws(str(rel_attr(authority, "commencement_note") or "")),
    )
    if note:
        body = f"{body} {note}"
    return body, gaps


def provision_from_record(rec: Record) -> str:
    ref = clean_ws(str(first_raw(rec.raw, "provision_ref", "section", default="")))
    return provision_label(ref) if ref else ""


def instrument_style(style_key: str, name: str, ref: str, authority, rec: Record, gaps: Gaps) -> str:
    jurisdiction = clean_ws(str(rel_attr(authority, "jurisdiction") or rec.jurisdiction or "India")) or "India"
    label = clean_ws(ref)
    number = strip_label(label)
    if style_key == "BLUEBOOK":
        base = f"{bluebook_name(name, authority)} § {number}" if number else bluebook_name(name, authority)
        extra = gazette_fragment(authority, gaps)
        return f"{clean_ws(base)}{extra} ({jurisdiction})."
    if style_key == "APA7":
        spelled = spelled_label(label)
        base = f"{name}, {spelled}" if spelled else name
        return clean_ws(base) + f" ({jurisdiction})."
    base = f"{name}, {label}" if label else name
    extra = ""
    if is_subordinate(rec):
        extra = gazette_fragment(authority, gaps, oscola=True)
        base = f"{base}{extra}"
    issuer = clean_ws(str(rel_attr(authority, "issuer") or ""))
    if issuer and is_regulator(rec) and issuer not in base.lower():
        base = f"{base} ({issuer})"
    return base


def strip_label(label: str) -> str:
    return _LABEL_STRIP_RE.sub("", label or "").strip()


def spelled_label(label: str) -> str:
    number = strip_label(label)
    if not number:
        return ""
    head = (label or "").split(" ")[0].lower().rstrip(".")
    return f"{_SPELLINGS.get(head, 'section')} {number}"


def bluebook_name(name: str, authority) -> str:
    """'IT Act 2000' → 'IT Act, 2000': Bluebook puts a comma before the regnal year."""
    year = clean_ws(str(rel_attr(authority, "instrument_year") or ""))
    if year and name.endswith(year) and not name[:-len(year)].rstrip().endswith(","):
        return f"{name[:-len(year)].rstrip()}, {year}"
    return name


def is_subordinate(rec: Record) -> bool:
    stype = rec.source_type or clean_ws(str(first_raw(rec.raw, "source_type", default="")))
    return stype in {str(SourceType.SUBORDINATE_LEGISLATION), str(SourceType.GAZETTE_NOTIFICATION)}


def is_regulator(rec: Record) -> bool:
    stype = rec.source_type or clean_ws(str(first_raw(rec.raw, "source_type", default="")))
    return stype in {str(SourceType.REGULATOR_DIRECTION), str(SourceType.REGULATOR_GUIDANCE)}


def gazette_fragment(authority, gaps: Gaps, oscola: bool = False) -> str:
    gazette = clean_ws(str(rel_attr(authority, "gazette_ref") or ""))
    if not gazette:
        gaps.append("gazette reference not recorded")
        return ""
    return f", {gazette}" if oscola else f" (Gazette: {gazette})"


def instrument_from_record_fields(rec: Record, style_key: str, pinpoint: str, gaps: Gaps) -> str:
    """Fallback when no LegalAuthority row is attached (metadata-only records)."""
    name = ensure_year(rec.title or gaps.missing("instrument", "[instrument name missing]"), rec.year, gaps)
    label = provision_label(pinpoint) or provision_from_record(rec)
    jurisdiction = rec.jurisdiction or "India"
    number = strip_label(label)
    if style_key == "BLUEBOOK":
        return f"{name} § {number} ({jurisdiction})." if number else f"{name} ({jurisdiction})."
    if style_key == "APA7":
        spelled = spelled_label(label)
        return f"{name}, {spelled} ({jurisdiction})." if spelled else f"{name} ({jurisdiction})."
    return f"{name}, {label}" if label else name
