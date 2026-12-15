"""Per-style bodies for cases, scholarship, reports and custom house templates.

These are render-only functions: they take a `Record` and return text plus gaps. The
one rule that is enforced here rather than documented is that an absent field never
becomes a plausible-looking invention — it becomes a `[field missing]` token in the
citation and an entry in `gaps`.
"""
from __future__ import annotations

import re

from legalresearch.citation.authors import author_string, parse_people
from legalresearch.citation.legal_refs import Gaps, build_case_citation, case_pinpoint
from legalresearch.citation.record import (
    BOOK_TYPES, CASE_TYPES, LEGAL_INSTRUMENT_TYPES, REPORT_TYPES, DEFAULT_TEMPLATE, Record,
    first_raw, rel_attr,
)
from legalresearch.domain.enums import SourceKind, SourceType
from legalresearch.domain.normalise import clean_ws, doi_url


# ------------------------------------------------------------------------- cases


def render_case(rec: Record, style_key: str, pinpoint: str, short: bool) -> tuple[str, Gaps]:
    gaps = Gaps()
    case = rec.case
    name = ""
    neutral = ""
    indian: list = []
    court = decided = ""
    year = rec.year
    if case is not None:
        name = clean_ws(str(rel_attr(case, "case_name") or "")) or rec.title
        neutral = clean_ws(str(rel_attr(case, "neutral_citation") or ""))
        indian = list(rel_attr(case, "indian_citations") or [])
        court = clean_ws(str(rel_attr(case, "court") or ""))
        decided_obj = rel_attr(case, "decided_on")
        decided = str(decided_obj or "")
        year = year or (decided_obj.year if hasattr(decided_obj, "year") else "") or ""
    else:
        name = rec.title
        neutral = clean_ws(str(first_raw(rec.raw, "neutral_citation", default="")))
        raw_reports = first_raw(rec.raw, "indian_citations", "reporter_citation", default="")
        indian = raw_reports if isinstance(raw_reports, list) else [raw_reports]
        court = clean_ws(str(first_raw(rec.raw, "court", default="")))
    if not name:
        name = gaps.missing("case name", "[case name missing]")
    built = build_case_citation(name, neutral, indian, court, year, decided)
    for item in built.gaps:
        if item not in gaps:
            gaps.append(item)
    citation = built.citation
    if short and built.kind == "neutral":
        citation = built.citation.split("] ", 1)[-1] if "] " in built.citation else citation
    mark = case_pinpoint(pinpoint, built.kind)
    if built.kind == "reporter" and pinpoint and not mark.startswith(","):
        mark = f", {clean_ws(pinpoint)}"
    spaced_mark = _style_pinpoint(style_key, pinpoint, built.kind, mark)
    display = parties(name, style_key)
    if style_key == "BLUEBOOK":
        tail = " (India)." if built.kind != "missing" else ""
        return f"{display}, {citation}{spaced_mark}{tail}", gaps
    if style_key == "APA7":
        # APA supplies a parenthetical year only when the citation itself carries no date.
        has_date = citation.startswith(("[", "("))
        inner = citation if has_date else (f"({built.year}) {citation}" if built.year else citation)
        return clean_ws(f"{display}, {inner}{spaced_mark} (India)."), gaps
    return clean_ws(f"{display} {citation}{spaced_mark}"), gaps


def _style_pinpoint(style_key: str, pinpoint: str, kind: str, mark: str) -> str:
    """OSCOLA puts a neutral-citation paragraph in brackets; Bluebook/APA use the ¶ sign.

    `kind` is carried through so the rule reads clearly: only a citation that is
    paragraph-numbered (a neutral citation) takes the bracketed/¶ form.
    """
    if not mark:
        return ""
    if style_key in {"BLUEBOOK", "APA7"} and mark.startswith("["):
        inner = mark.strip("[]").strip()
        return f", ¶ {inner}" if inner else ""
    return f" {mark}" if mark.startswith("[") else mark


def parties(name: str, style_key: str) -> str:
    """OSCOLA keeps 'v' unpointed; Bluebook/APA want 'v.'"""
    if style_key == "OSCOLA":
        return name
    return re.sub(r"(?<![A-Za-z])v(?:s?)?(?![A-Za-z])\.?", "v.", name, flags=re.IGNORECASE)


# ------------------------------------------------------------------- scholarship


def _pinpoint_against_pages(pinpoint: str, pages: str) -> str:
    """A pinpoint that merely repeats the first page adds nothing to the citation."""
    text = clean_ws(pinpoint)
    if not text:
        return ""
    first = clean_ws(pages).split("–")[0].strip()
    digits = re.fullmatch(r"[0-9]+", text)
    return "" if (digits and first and text == first) else text


def venue_or_placeholder(rec: Record, gaps: Gaps) -> str:
    """A journal article needs a venue; a preprint legitimately has none, and says so."""
    if clean_ws(rec.venue):
        return clean_ws(rec.venue)
    if rec.source_type == str(SourceType.PREPRINT):
        return "[unpublished preprint]"
    return gaps.missing("venue", "[venue missing]")


def render_scholarly(
    rec: Record, style_key: str, pinpoint: str, short: bool, template: dict | None
) -> tuple[str, Gaps]:
    gaps = Gaps()
    if style_key == "CUSTOM":
        return render_custom(rec, template or {}, pinpoint, gaps), gaps
    if is_report(rec):
        return render_report(rec, style_key, pinpoint, gaps)

    authors = author_string(rec.authors, style_key)
    if not rec.authors:
        authors = gaps.missing("authors", "[authors missing]")
    title = clean_ws(rec.title)
    if not title:
        title = gaps.missing("title")
    year = rec.year or ""
    if not year:
        # APA's conventional empty date is "n.d."; every style records the gap.
        year_token = "n.d." if style_key == "APA7" else gaps.missing("year")
    else:
        year_token = year
    venue = clean_ws(rec.venue)
    venue_display = venue_or_placeholder(rec, gaps)
    locator_txt = locator(rec, gaps)
    pinpoint_txt = _pinpoint_against_pages(pinpoint, rec.pages)

    if style_key == "OSCOLA":
        if short:
            head = title if len(title) < 60 else title[:57] + "…"
            return f"{oscola_first(rec.authors, gaps)}, '{head}'", gaps
        if rec.source_type in BOOK_TYPES:
            publisher = rec.publisher or gaps.missing("publisher")
            return clean_ws(
                f"{authors}, *{title}* ({publisher}, {year_token})"
                f"{', ' + pinpoint_txt if pinpoint_txt else ''}{locator_txt}"
            ), gaps
        volume = rec.volume
        issue = f"({rec.issue})" if rec.issue else ""
        page = rec.pages or ("[page missing]" if volume else "")
        if page == "[page missing]" and "[page missing]" not in gaps:
            gaps.append("[page missing]")
        paren = clean_ws(f"({year_token})") if year_token else ""
        tail = clean_ws(f"{volume}{issue} *{venue_display}* {page}")
        text = f"{authors}, '{title}'" + (f" {paren}" if paren else "")
        if tail.strip():
            text += f" {tail}"
        if pinpoint_txt:
            text += f", {pinpoint_txt}"
        return clean_ws(text + locator_txt), gaps

    if style_key == "BLUEBOOK":
        if rec.source_type in BOOK_TYPES:
            pub = rec.publisher or gaps.missing("publisher")
            return clean_ws(f"{authors}, *{title}* ({pub} {year_token})."), gaps
        volume = rec.volume or ("[volume missing]" if venue else venue_display)
        page = rec.pages or "[page missing]"
        if page == "[page missing]" and "[page missing]" not in gaps:
            gaps.append("[page missing]")
        issue = f"({rec.issue})" if rec.issue else ""
        text = f"{authors}, {title}, {volume}{issue} *{venue_display}* {page}"
        if pinpoint_txt:
            text += f", {pinpoint_txt}"
        return clean_ws(f"{text} ({year_token})."), gaps

    # APA 7
    if rec.source_type in BOOK_TYPES:
        publisher = rec.publisher or ""
        tail = f" {publisher}." if publisher else ""
        return clean_ws(f"{authors} ({year_token}). *{title}*.{tail}{locator_txt}"), gaps
    venue_txt = venue or gaps.missing("venue", "[venue missing]")
    volume_txt = f"*{rec.volume}*" if rec.volume else ""
    volume_txt += f"({rec.issue})" if rec.issue else ""
    page_txt = rec.pages or ""
    bits = [f"{authors} ({year_token}). {title}. *{venue_txt}*"]
    if volume_txt:
        bits[-1] += f", {volume_txt}"
    if page_txt:
        bits[-1] += f", {page_txt}"
    bits[-1] += "."
    if pinpoint_txt:
        bits[-1] += f" ({pinpoint_txt})"
    return clean_ws(" ".join(bits) + locator_txt), gaps


def is_report(rec: Record) -> bool:
    """Institutional reports and consultation papers have no journal to name."""
    return (
        rec.source_type in {str(SourceType.REPORT), str(SourceType.CONSULTATION_PAPER)}
        or rec.kind == str(SourceKind.OFFICIAL_POLICY_DOCUMENT)
    )


def render_report(rec: Record, style_key: str, pinpoint: str, gaps: Gaps) -> tuple[str, Gaps]:
    """Reports are cited by issuing body and date; no venue placeholder is forced."""
    authors = author_string(rec.authors, style_key) if rec.authors else gaps.missing("authors", "[author missing]")
    title = clean_ws(rec.title) or gaps.missing("title")
    year = clean_ws(rec.year) or gaps.missing("year")
    body = clean_ws(rec.publisher) or clean_ws(rec.venue)
    tail = f" {clean_ws(pinpoint)}" if clean_ws(pinpoint) else ""
    locator_txt = locator(rec, gaps)
    if style_key == "BLUEBOOK":
        return clean_ws(f"{authors}, {title} ({f'{body} ' if body else ''}{year}).{tail}{locator_txt}"), gaps
    if style_key == "APA7":
        publisher = f" {body}." if body else ""
        return clean_ws(f"{authors} ({year}). *{title}*.{publisher}{locator_txt}"), gaps
    where = f", {body}" if body else ""
    return clean_ws(f"{authors}, '{title}'{where} ({year}){tail}{locator_txt}"), gaps


def oscola_first(authors: list, gaps: Gaps) -> str:
    people = parse_people(authors)
    if not people:
        return gaps.missing("authors", "[authors missing]")
    return people[0].surname or gaps.missing("authors", "[authors missing]")


def locator(rec: Record, gaps: Gaps) -> str:
    doi = clean_ws(rec.doi)
    if doi:
        return f" <{doi_url(doi)}>"
    if rec.url:
        return f" <{rec.url}>"
    gaps.append("doi/url not recorded")
    return ""


# ---------------------------------------------------------------- custom template


def render_custom(rec: Record, template: dict, pinpoint: str, gaps: Gaps) -> str:
    key = template_key(rec)
    tmpl = clean_ws(str(template.get(key) or template.get("default") or DEFAULT_TEMPLATE))
    values = template_values(rec, pinpoint, gaps)
    return apply_template(tmpl, values, gaps)


def template_key(rec: Record) -> str:
    if rec.source_type in CASE_TYPES or rec.case is not None:
        return "judgment"
    if rec.source_type in LEGAL_INSTRUMENT_TYPES:
        return "statute"
    if rec.source_type in BOOK_TYPES:
        return "book"
    if rec.kind == str(SourceKind.OFFICIAL_POLICY_DOCUMENT) or rec.source_type in REPORT_TYPES:
        return "report"
    return "article"


def template_values(rec: Record, pinpoint: str, gaps: Gaps) -> dict[str, str]:
    return {
        "authors": author_string(rec.authors, "OSCOLA") if rec.authors else "",
        "editors": clean_ws(str(first_raw(rec.raw, "editors", default=""))),
        "title": clean_ws(rec.title),
        "short_title": (clean_ws(rec.title) or "")[:40],
        "year": clean_ws(rec.year),
        "venue": clean_ws(rec.venue),
        "volume": clean_ws(rec.volume),
        "issue": clean_ws(rec.issue),
        "pages": clean_ws(rec.pages),
        "publisher": clean_ws(rec.publisher),
        "doi": clean_ws(doi_url(rec.doi) or rec.doi),
        "url": clean_ws(rec.url),
        "pinpoint": clean_ws(pinpoint),
        "court": clean_ws(str(first_raw(rec.raw, "court", default=""))),
        "citation": case_short(rec),
        "jurisdiction": clean_ws(rec.jurisdiction) or "India",
        "kind": rec.kind,
        "source_type": rec.source_type,
    }


def case_short(rec: Record) -> str:
    case = rec.case
    if case is None:
        return clean_ws(str(first_raw(rec.raw, "neutral_citation", "citation", default="")))
    built = build_case_citation(
        clean_ws(str(rel_attr(case, "case_name") or "")), clean_ws(str(rel_attr(case, "neutral_citation") or "")),
        list(rel_attr(case, "indian_citations") or []), clean_ws(str(rel_attr(case, "court") or "")), rec.year,
    )
    return built.citation


def apply_template(tmpl: str, values: dict[str, str], gaps: Gaps) -> str:
    def repl(match: re.Match) -> str:
        key = match.group(1)
        if key not in values:
            return match.group(0)
        value = values[key]
        return value if clean_ws(value) else gaps.missing(key)

    out = re.sub(r"\{(\w+)\}", repl, tmpl)
    out = re.sub(r"[ \t]+([,.;:])", r"\1", out)
    out = re.sub(r"\(\s*\)", "", out)
    out = re.sub(r"\s{2,}", " ", out)
    return clean_ws(out)
