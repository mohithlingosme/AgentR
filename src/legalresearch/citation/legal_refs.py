"""Statute and case citation pieces, plus commencement-aware status notes.

Two honesty rules drive this module:
  * a citation never invents a reporter abbreviation, court or year the record lacks
    — it emits a bracketed placeholder and reports the gap instead;
  * a citation never implies force an instrument does not have, so NOT_YET_IN_FORCE
    and PARTIALLY_NOTIFIED instruments carry a visible caveat.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from legalresearch.domain.normalise import clean_ws

SUPERSEDED_STATUSES = {"REPEALED", "SUPERSEDED"}
NOT_CURRENT_STATUSES = {"NOT_YET_IN_FORCE", "PARTIALLY_NOTIFIED"}
HEDGES = (
    "repeal", "supersede", "not yet in force", "not yet commenced", "not commenced",
    "no commencement", "commencement", "partially notified", "upon notification",
    "once notified", "when notified", "prospective", "awaiting", "did not then apply",
)

PROVISION_LABELS = {
    "s": "s", "sec": "s", "secs": "ss", "section": "s", "sections": "ss", "ss": "ss",
    "reg": "reg", "regs": "regs", "regulation": "reg", "regulations": "regs",
    "rule": "r", "rules": "rr", "r": "r", "cl": "cl", "clause": "cl", "clauses": "cls",
    "para": "para", "paras": "paras", "paragraph": "para", "paragraphs": "paras",
    "sch": "sch", "sched": "sch", "schedule": "sch", "schedules": "sch",
    "art": "art", "article": "art", "articles": "arts",
}

_WORD = r"(?:ss|sections?|secs?|regulations?|regs?|rules?|clauses?|paragraphs?|paras?|articles?|arts?|schedules?|sch|s)"
SECTION_REF_RE = re.compile(
    rf"(?<![A-Za-z])({_WORD})\.?\s+([0-9]+[A-Za-z0-9()]*(?:\([0-9a-z]+\))?)(?:\s*(?:and|&|,)\s*([0-9]+[A-Za-z]*))?",
    re.IGNORECASE,
)
INDIAN_REPORTER_RE = re.compile(
    r"^\(?(?P<year>\d{4})\)?\s+(?P<volume>\d+)\s+(?P<reporter>[A-Z][A-Za-z.&]{1,14})\s+(?P<page>[0-9]+[A-Za-z]?)"
)
NEUTRAL_LEADING_YEAR_RE = re.compile(r"^(?P<year>(?:1[89]|20)\d{2})\s+(?P<rest>\S.*)$")
_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")


@dataclass
class Gaps(list):
    """Ordered placeholder tokens; `.missing()` both renders and records one."""

    def missing(self, label: str, token: str | None = None) -> str:
        text = token or f"[{label} missing]"
        if text not in self:
            self.append(text)
        return text


def provision_label(ref: str) -> str:
    """Normalise 'Section 10A', 's.10A', '10A' → 's 10A' (OSCOLA punctuation)."""
    text = clean_ws(ref)
    if not text:
        return ""
    match = re.match(rf"^(?P<label>{_WORD})\.?\s*(?P<rest>[0-9].*)$", text, re.IGNORECASE)
    if match:
        key = match.group("label").lower()
        return f"{PROVISION_LABELS.get(key, 's')} {clean_ws(match.group('rest'))}".strip()
    if re.match(r"^[0-9]", text):
        return f"s {text}"
    return text


def provision_number(ref: str) -> str:
    """Bare identifier used for matching against StatutoryProvision.provision_ref."""
    text = clean_ws(ref)
    if not text:
        return ""
    match = re.match(rf"^(?:{_WORD})\.?\s*(?P<rest>[0-9].*)$", text, re.IGNORECASE)
    out = clean_ws(match.group("rest")) if match else text
    return out.replace(" ", "").lower()


def section_refs_in(text: str) -> list[str]:
    """Every section-style pinpoint appearing in a stretch of prose."""
    out: list[str] = []
    for match in SECTION_REF_RE.finditer(text or ""):
        for raw in (match.group(2), match.group(3)):
            if raw:
                number = raw.replace(" ", "").lower()
                if number not in out:
                    out.append(number)
    return out


def ensure_year(name: str, year: object, gaps: Gaps) -> str:
    text = clean_ws(name)
    digits = str(year or "")
    if digits and not _YEAR_RE.search(text):
        return f"{text} {digits}"
    if not digits and not _YEAR_RE.search(text):
        gaps.missing("year")
    return text


def instrument_title(full: str, short: str, source_title: str, prefer: str = "full") -> str:
    """Pick the shortest defensible title the record actually carries."""
    candidates = [clean_ws(x) for x in (full, source_title, short) if clean_ws(x)]
    if prefer == "short":
        candidates = [clean_ws(x) for x in (short, full, source_title) if clean_ws(x)]
    if not candidates:
        return ""
    # A stored citation string may already be the whole citation; keep it intact.
    best = candidates[0]
    for cand in candidates:
        if re.search(r"\b(Act|Rules?|Regulations?|Directions?|Order|Notification|Policy|Framework|Circular)\b", cand):
            best = cand
            break
    return best


@dataclass
class CaseCitation:
    name: str
    year: str = ""
    citation: str = ""
    kind: str = "missing"          # neutral | reporter | court | missing
    court: str = ""
    alternatives: list[str] = field(default_factory=list)
    gaps: Gaps = field(default_factory=Gaps)

    @property
    def has_pinpointable_neutral(self) -> bool:
        return self.kind == "neutral"


def parse_indian_citation(text: str) -> dict | None:
    """Split '(2024) 5 SCC 112' into its parts, or None when it does not parse."""
    match = INDIAN_REPORTER_RE.match(clean_ws(text))
    return match.groupdict() if match else None


def build_case_citation(
    name: str,
    neutral: str = "",
    indian_citations: list | None = None,
    court: str = "",
    year: object = None,
    decided_on: str = "",
) -> CaseCitation:
    """Choose the first citation the record actually carries; never invent one."""
    gaps = Gaps()
    case_name = clean_ws(name) or gaps.missing("case name")
    reports = [clean_ws(c) for c in (indian_citations or []) if clean_ws(c)]
    neutral = clean_ws(neutral)
    resolved_year = str(year or "")
    if not resolved_year:
        for source in (neutral, *reports, decided_on):
            found = _YEAR_RE.search(source)
            if found:
                resolved_year = found.group(1)
                break
    if not resolved_year:
        gaps.missing("year")

    if neutral:
        match = NEUTRAL_LEADING_YEAR_RE.match(neutral)
        text = f"[{match.group('year')}] {match.group('rest')}" if match else neutral
        if not match and not text.startswith("[") and resolved_year:
            if not _YEAR_RE.search(text):
                text = f"[{resolved_year}] {text}"
        return CaseCitation(case_name, resolved_year, text, "neutral", clean_ws(court), reports, gaps)

    if reports:
        return CaseCitation(case_name, resolved_year, reports[0], "reporter", clean_ws(court),
                            reports[1:], gaps)

    if clean_ws(court):
        where = f"({clean_ws(court)}{', ' + clean_ws(decided_on) if decided_on else ''})"
        return CaseCitation(case_name, resolved_year, where, "court", clean_ws(court), [], gaps)

    gaps.missing("citation")
    return CaseCitation(case_name, resolved_year, "[citation missing]", "missing", "", [], gaps)


def case_pinpoint(pinpoint: str, kind: str) -> str:
    """OSCOLA pinpoints a neutral-cited case with square brackets, a reported case with a comma."""
    text = clean_ws(pinpoint)
    if not text:
        return ""
    if re.match(r"^(para|paragraph|¶|p\.?\s*[0-9]+\s*para)", text, re.IGNORECASE) or "para" in text.lower():
        number = re.sub(r"[^0-9]", "", text)
        label = f"[{number}]" if (kind == "neutral" and number) else f"para {number or text}"
        return label if kind == "neutral" else f", {label}"
    if kind == "neutral":
        return f"[{text}]" if re.fullmatch(r"[0-9]+(?:-[0-9]+)?", text) else f", {text}"
    return f", {text}"


def commencement_note(
    legal_status: object,
    *,
    commencement_date: object = None,
    notified_on: object = None,
    commencement_note: str = "",
    today: str = "",
) -> str:
    """A visible caveat when an instrument (or part of it) is not yet operative."""
    status = getattr(legal_status, "value", legal_status)
    status = clean_ws(str(status or "")).upper()
    if status in SUPERSEDED_STATUSES:
        word = "repealed" if status == "REPEALED" else "superseded"
        extra = f" as of {commencement_date}" if commencement_date else ""
        return f"NOTE: this instrument is {word}{extra}; it cannot be cited as current law"
    if status not in NOT_CURRENT_STATUSES:
        return ""
    if status == "PARTIALLY_NOTIFIED":
        note = "partially notified — only the provisions brought into force by a commencement order operate"
    else:
        note = "not yet in force — no commencement order has been located"
    if notified_on:
        note += f"; notified {notified_on}"
    if commencement_date:
        note += f"; commencement recorded as {commencement_date}"
    if clean_ws(commencement_note):
        note += f"; recorded note: {clean_ws(commencement_note)}"
    return f"NOTE: {note} — verify commencement before relying on this as law"


def force_status_ok(legal_status: object, commencement_date: object = None, today: str = "") -> bool:
    """False when the record says the instrument is not (fully) operative."""
    status = clean_ws(str(getattr(legal_status, "value", legal_status) or "")).upper()
    if status in NOT_CURRENT_STATUSES or status in SUPERSEDED_STATUSES:
        return False
    if commencement_date and today and str(commencement_date) > str(today):
        return False
    return True
