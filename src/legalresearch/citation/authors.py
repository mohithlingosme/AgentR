"""Author-name rendering for OSCOLA, Bluebook and APA 7.

`ResearchSource.authors` is a JSON list of free-text names ("Mohit Sharma",
"Sharma, Mohit", or an institutional author such as "Reserve Bank of India").
Nothing here invents an author: an empty list renders as a placeholder token that
the caller records as a gap.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from legalresearch.domain.normalise import clean_ws

PARTICLES = {
    "van", "von", "de", "del", "della", "der", "den", "di", "da", "du", "la", "le",
    "ten", "ter", "dos", "das", "bin", "ibn", "al", "el",
}
HONORIFICS = {"dr", "prof", "professor", "mr", "mrs", "ms", "rev", "hon", "justice"}
SUFFIXES = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "md", "phd", "llm", "mphil"}
INSTITUTION_HINTS = (
    "bank", "ministry", "ministry of", "authority", "commission", "institute",
    "university", "court", "department", "reserve bank", "secretariat", "cabinet",
    "of india", "committee", "working group", "task force", "association", "society",
    "organisation", "organization", "tribunal", "parliament", "niti aayog", "niti",
)

# "et al" threshold per style: authors beyond this count collapse to the first name.
ET_AL_THRESHOLD = {"OSCOLA": 4, "BLUEBOOK": 3, "APA7": 21, "CUSTOM": 4}


@dataclass
class Person:
    surname: str
    given: tuple[str, ...] = ()
    raw: str = ""

    @property
    def full(self) -> str:
        bits = " ".join([*self.given, self.surname]).strip()
        return bits or self.raw

    @property
    def institutional(self) -> bool:
        text = clean_ws(self.raw).lower()
        return bool(text) and not self.given and any(h in text for h in INSTITUTION_HINTS)


def _looks_institutional(text: str) -> bool:
    low = text.lower()
    if len(text.split()) < 2:
        return False
    if any(hint in low for hint in INSTITUTION_HINTS):
        return True
    return bool(re.search(r"\b(limited|ltd|inc|pvt|private|company|company)\b", low))


def parse_person(raw: object) -> Person:
    """Split one author string into surname + given names without losing either."""
    if isinstance(raw, dict):
        given = clean_ws(str(raw.get("given") or ""))
        surname = clean_ws(str(raw.get("family") or raw.get("surname") or ""))
        if given or surname:
            raw_text = " ".join(x for x in (given, surname) if x)
            return Person(surname=surname, given=tuple(given.split()), raw=raw_text)
        raw = raw.get("name") or raw.get("display_name") or raw.get("full_name") or ""
    text = clean_ws(str(raw or ""))
    if not text:
        return Person(surname="", given=(), raw="")
    if _looks_institutional(text):
        # Corporate authors ("Reserve Bank of India") have no surname to invert.
        return Person(surname=text, given=(), raw=text)
    if "," in text:  # catalogue form: "Sharma, Mohit"
        head, tail = (clean_ws(p) for p in text.split(",", 1))
        return Person(surname=head, given=tuple(t for t in tail.split() if t), raw=text)
    bits = text.split()
    while len(bits) > 1 and bits[-1].lower().strip(".") in SUFFIXES:
        bits.pop()
    while len(bits) > 1 and bits[0].lower().strip(".") in HONORIFICS:
        bits.pop(0)
    if not bits:
        return Person(surname="", given=(), raw=text)
    idx = len(bits) - 1
    while idx > 0 and bits[idx - 1].lower() in PARTICLES:
        idx -= 1
    return Person(surname=" ".join(bits[idx:]), given=tuple(bits[:idx]), raw=text)


def parse_people(authors: object) -> list[Person]:
    if authors is None:
        return []
    if isinstance(authors, str):
        chunks = re.split(r"\s*;\s*|\sand\s|,", authors)
    elif isinstance(authors, (list, tuple)):
        chunks = list(authors)
    else:
        chunks = [authors]
    return [p for p in (parse_person(c) for c in chunks) if p.surname or p.raw]


def initials(given: tuple[str, ...], dotted: bool = False) -> str:
    """OSCOLA uses unpunctuated initials ("M K"), APA uses "M. K."."""
    letters: list[str] = []
    for name in given:
        for token in name.split("-"):
            if token:
                letters.append(token[0].upper() + ("." if dotted else ""))
    joined = " ".join(letters) if dotted else " ".join(letters)
    return joined


def _oscola_person(person: Person, inverted: bool) -> str:
    if person.institutional or not person.given:
        return person.full
    head = initials(person.given)
    return (f"{person.surname}, {head}" if inverted else f"{head} {person.surname}").strip(" ,")


def _bluebook_person(person: Person) -> str:
    return person.full


def _apa_person(person: Person) -> str:
    if person.institutional or not person.given:
        return person.full
    head = initials(person.given, dotted=True)
    return f"{person.surname}, {head}"


def author_string(authors: object, style: str = "OSCOLA", *, et_al_limit: int | None = None) -> str:
    """Render an author list the way the given style expects it.

    OSCOLA inverts the first author only and uses "and others" from four names up;
    Bluebook uses an ampersand and "et al." from three names up; APA 7 lists up to
    twenty names and elides the middle of longer lists.
    """
    style_key = _style_key(style)
    people = parse_people(authors)
    if not people:
        return "[authors missing]"
    limit = et_al_limit if et_al_limit is not None else ET_AL_THRESHOLD.get(style_key, 4)

    if style_key == "BLUEBOOK":
        names = [_bluebook_person(p) for p in people]
        if len(names) == 1:
            return names[0]
        if len(names) >= limit:
            return f"{names[0]} et al."
        if len(names) == 2:
            return f"{names[0]} & {names[1]}"
        return ", ".join(names[:-1]) + f" & {names[-1]}"

    if style_key == "APA7":
        names = [_apa_person(p) for p in people]
        if len(names) > limit:
            return ", ".join(names[: limit - 2]) + ", … , " + names[-1]
        if len(names) == 1:
            return names[0]
        return ", ".join(names[:-1]) + f", & {names[-1]}"

    # OSCOLA and custom house styles (custom templates can re-order via their own keys)
    names = [_oscola_person(people[0], inverted=True)]
    rest = [_oscola_person(p, inverted=False) for p in people[1:]]
    if len(rest) >= limit - 1:
        return f"{names[0]} and others"
    if not rest:
        return names[0]
    return ", ".join(names + rest[:-1]) + (f" and {rest[-1]}" if len(rest) > 1 else f" and {rest[0]}")


def in_text_authors(authors: object, style: str = "OSCOLA") -> str:
    """Short author form used by APA-style in-text citations."""
    people = parse_people(authors)
    if not people:
        return "[authors missing]"
    surnames = [p.surname or p.full for p in people]
    if len(surnames) == 1:
        return surnames[0]
    if len(surnames) == 2:
        return f"{surnames[0]} & {surnames[1]}"
    return f"{surnames[0]} et al."


def _style_key(style: str | None) -> str:
    raw = clean_ws(str(style or "OSCOLA")).upper().replace(" ", "")
    if raw in {"APA", "APA7", "APA_7", "APASEVENTH"}:
        return "APA7"
    if raw in {"BLUEBOOK", "BB", "BB21", "BLUEBOOK21"}:
        return "BLUEBOOK"
    if raw in {"CUSTOM", "HOUSE", "TEMPLATE"}:
        return "CUSTOM"
    return "OSCOLA"
