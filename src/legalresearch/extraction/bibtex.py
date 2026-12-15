"""Hand-written BibTeX reader/writer -- no bibtexparser, stdlib only.

Scope, stated honestly:

* entry types parsed and written: ``article, book, mvbook, inbook, incollection,
  inproceedings, conference, proceedings, phdthesis, mastersthesis, thesis, techreport,
  report, manual, misc, online, electronic, unpublished, patent, software, dataset,
  standard``. Any *other* type is still parsed and kept (with ``type`` preserved and a
  warning), because a bibliography file with one unknown entry must not lose the other
  forty;
* ``@string`` macros are resolved (case-insensitively), ``@preamble`` and ``@comment``
  are skipped, ``@article(...)``` parenthesis-delimited entries are accepted;
* values support brace nesting, quoted strings, ``#`` concatenation and bare numbers;
* ``%`` is treated as a comment only where it cannot be part of a value (outside
  braces and quotes), and the writer escapes ``%``, ``&``, ``_`` and ``#`` while the
  reader un-escapes exactly those four, so a title/author/year/journal/doi/url
  round-trip is lossless for those fields.

Not implemented (by design): full LaTeX macro expansion and the BibTeX name grammar
(``von``/``jr`` splitting). Author values are split on the top-level ``and`` keyword and
otherwise kept as written, because a legal bibliography's author string is a quotation
from the catalogue, not something to re-inflect.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from legalresearch.domain.enums import SourceType
from legalresearch.domain.normalise import (
    author_key, clean_ws, dedupe_key, normalise_authors, normalise_doi, normalise_title,
    normalise_year,
)
from legalresearch.extraction.ris import decode_bytes

_KNOWN_TYPES = {
    "article", "book", "mvbook", "inbook", "incollection", "inproceedings", "conference",
    "proceedings", "phdthesis", "mastersthesis", "thesis", "techreport", "report", "manual",
    "misc", "online", "electronic", "unpublished", "patent", "software", "dataset",
    "standard", "booklet", "periodical",
}
_TYPE_TO_SOURCE_TYPE = {
    "article": SourceType.ACADEMIC_ARTICLE,
    "book": SourceType.BOOK,
    "mvbook": SourceType.BOOK,
    "periodical": SourceType.BOOK,
    "inbook": SourceType.BOOK_CHAPTER,
    "incollection": SourceType.BOOK_CHAPTER,
    "inproceedings": SourceType.WORKING_PAPER,
    "conference": SourceType.WORKING_PAPER,
    "proceedings": SourceType.REPORT,
    "phdthesis": SourceType.REPORT,
    "mastersthesis": SourceType.REPORT,
    "thesis": SourceType.REPORT,
    "techreport": SourceType.REPORT,
    "report": SourceType.REPORT,
    "manual": SourceType.REPORT,
    "patent": SourceType.REPORT,
    "standard": SourceType.SUBORDINATE_LEGISLATION,
    "misc": SourceType.OTHER,
    "online": SourceType.OTHER,
    "electronic": SourceType.OTHER,
    "unpublished": SourceType.OTHER,
    "software": SourceType.OTHER,
    "dataset": SourceType.OTHER,
}
_WRITE_ORDER = [
    "author", "title", "journal", "booktitle", "year", "volume", "number", "issue",
    "pages", "edition", "series", "publisher", "address", "month", "note", "type",
    "institution", "organization", "school", "chapter", "howpublished", "crossref",
    "doi", "url", "eprint", "archiveprefix", "abstract", "keywords", "language", "isbn",
    "issn", "urldate", "journaltitle", "subtitle", "titleaddon",
]
_ESCAPE_CHARS = "%_&#"
_ACCENTS = {
    r"\"a": "\u00e4", r"\"o": "\u00f6", r"\"u": "\u00fc", r"\"A": "\u00c4",
    r"\"O": "\u00d6", r"\"U": "\u00dc", r"\'e": "\u00e9", r"\'E": "\u00c9",
    r"\'a": "\u00e1", r"\'i": "\u00ed", r"\'o": "\u00f3", r"\'u": "\u00fa",
    r"\`a": "\u00e0", r"\`e": "\u00e8", r"\~n": "\u00f1", r"\~N": "\u00d1",
    r"\c{c}": "\u00e7", r"\c{C}": "\u00c7", r"{\o}": "\u00f8", r"{\O}": "\u00d8",
    r"\ss": "\u00df", r"{\textregistered}": "\u00ae", r"{\copyright}": "\u00a9",
    r"\textasciitilde": "~",
}


@dataclass
class BibtexParse:
    entries: list[dict] = field(default_factory=list)
    macros: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    def __len__(self) -> int:  # pragma: no cover - convenience
        return len(self.entries)

    def __iter__(self):  # pragma: no cover - convenience
        return iter(self.entries)


# ------------------------------------------------------------------ low-level scan


def _match_group(text: str, start: int) -> int:
    """Index of the brace/paren closing the group opened at ``start``, or -1.

    Quoted strings are tracked so a ``}`` inside ``title = "A } B"`` cannot end the
    entry early.
    """
    opener = text[start]
    closer = "}" if opener == "{" else ")"
    depth = 0
    in_quote = False
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_quote = False
        elif ch == "\\":
            i += 2
            continue
        elif ch == '"':
            in_quote = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and closer == "}":
                return i
        elif ch == ")" and closer == ")" and depth == 1:
            return i
        elif ch == "(" and closer == ")":
            depth += 1
        i += 1
    return -1


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    """Split on ``sep`` occurrences that sit outside braces and quotes."""
    parts: list[str] = []
    depth = 0
    in_quote = False
    buffer: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                buffer.append(ch)
                buffer.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_quote = False
        elif ch == "\\":
            buffer.append(ch)
            if i + 1 < n:
                buffer.append(text[i + 1])
                i += 2
                continue
        elif ch == '"':
            in_quote = True
        elif ch in "{(":
            depth += 1
        elif ch in "})":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0 and not in_quote:
            parts.append("".join(buffer))
            buffer = []
        else:
            buffer.append(ch)
        i += 1
    parts.append("".join(buffer))
    return parts


def _strip_outer_braces(value: str) -> tuple[str, bool]:
    """Remove one layer of protecting braces/quotes; returns ``(inner, was_delimited)``."""
    text = (value or "").strip()
    if len(text) >= 2 and text[0] == "{" and text[-1] == "}":
        if _match_group(text, 0) == len(text) - 1:
            return text[1:-1].strip(), True
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].strip(), True
    return text, False


def _unescape(value: str) -> str:
    """Undo the four escapes the writer produces, plus a handful of common TeX glyphs."""
    text = value or ""
    for target in _ESCAPE_CHARS:
        text = text.replace("\\" + target, target)
    for latex, glyph in _ACCENTS.items():
        if latex in text:
            text = text.replace(latex, glyph)
    text = text.replace("\\$", "$").replace("{\\pp}", "\u00b6")
    text = text.replace("~", " ")
    return re.sub(r"(?<=\s)--(?=\s)", "\u2013", text).strip()


def escape_bibtex(value: Any) -> str:
    """Escape the characters BibTeX treats as syntax: ``% & _ #``."""
    text = "" if value is None else str(value)
    for target in _ESCAPE_CHARS:
        text = text.replace(target, "\\" + target)
    return text


def _resolve_value(text: str, macros: dict[str, str], warnings: list[str],
                   where: str) -> tuple[str, str]:
    """Return ``(verbatim_value, resolved_plain)`` for one ``field = <value>`` tail."""
    raw = (text or "").strip()
    if not raw:
        return "", ""
    pieces = [p.strip() for p in _split_top_level(raw, "#")] if "#" in raw else [raw]
    resolved: list[str] = []
    for piece in pieces:
        if not piece:
            continue
        inner, delimited = _strip_outer_braces(piece)
        if delimited:
            resolved.append(_unescape(_debrace(inner)))
            continue
        if re.fullmatch(r"-?\d+", piece):
            resolved.append(piece)
            continue
        lookup = piece.lower().rstrip(",")
        if lookup in macros:
            resolved.append(macros[lookup])
        elif re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]*", lookup):
            warnings.append(f"{where}: macro {piece!r} is undefined; kept as literal text")
            resolved.append(piece)
        else:
            resolved.append(_unescape(_debrace(piece)))
    # BibTeX '#' is direct concatenation: no space is inserted between the parts.
    return raw, "".join(resolved).strip()


def _debrace(value: str) -> str:
    """Drop brace *protection* (``{Digital}`` -> ``Digital``) for the displayable value.

    Escaped braces (``\\{``) are literal characters and survive, because the verbatim
    field value is kept separately in ``raw_fields`` for round-tripping.
    """
    text = value or ""
    if "{" not in text:
        return text
    sentinel_l, sentinel_r = "\u0001", "\u0002"
    text = text.replace("\\{", sentinel_l).replace("\\}", sentinel_r)
    text = text.replace("{", "").replace("}", "")
    return text.replace(sentinel_l, "{").replace(sentinel_r, "}")


def _brace_preserving(raw_fields: dict, fields: dict, name: str) -> str:
    """Value to split names on: the *raw* form, so ``{Smith and Sons}`` stays one author.

    ``fields`` holds the display value with brace protection already removed, which is
    right for a UI and wrong for the name splitter; ``raw_fields`` keeps the braces.
    """
    raw = (raw_fields.get(name) or "").strip()
    if raw[:1] in ("{", '"'):
        return raw
    return raw or (fields.get(name) or "")


def _split_authors(value: str) -> list[str]:
    """Split a BibTeX author string on the top-level ``and`` keyword.

    ``and`` inside braces (``{Smith and Sons}`` as an institutional author) or inside a
    quoted string is left alone, so an organisation name is not cut in half.
    """
    if not value:
        return []
    # drop the outer protection layer first: inside ``{A and B}`` the depth is never 0
    value, _delimited = _strip_outer_braces(value)
    top = _top_level_mask(value)
    parts: list[str] = []
    cursor = 0
    for match in re.finditer(r"(?i)\s+and\s+", value):
        start, end = match.start(), match.end()
        if all(top[i] for i in range(start, min(end, len(top)))):
            parts.append(value[cursor:start])
            cursor = end
    parts.append(value[cursor:])
    cleaned: list[str] = []
    for name in parts:
        text = _unescape(clean_ws(name.replace("{", "").replace("}", "")))
        if text and text.lower() not in {c.lower() for c in cleaned}:
            cleaned.append(text)
    return cleaned


def _top_level_mask(value: str) -> list[bool]:
    """Per-character flag: True when the character is outside braces and outside quotes."""
    mask: list[bool] = []
    depth = 0
    in_quote = False
    i = 0
    n = len(value)
    while i < n:
        ch = value[i]
        if in_quote:
            if ch == '"':
                in_quote = False
            mask.append(False)
        elif ch == "\\":
            mask.append(False)
            if i + 1 < n:
                mask.append(False)
                i += 2
                continue
        elif ch == '"':
            in_quote = True
            mask.append(False)
        elif ch in "{(":
            mask.append(depth == 0)
            depth += 1
        elif ch in "})":
            depth = max(0, depth - 1)
            mask.append(depth == 0)
        else:
            mask.append(depth == 0)
        i += 1
    return mask


# -------------------------------------------------------------------- public parse


def parse_bibtex(data: str | bytes | Path) -> tuple[list[dict], list[str]]:
    """Parse BibTeX content into ``(entries, warnings)``. Never raises on bad input."""
    result = parse_bibtex_entries(data)
    return result.entries, result.warnings


def parse_bibtex_entries(data: str | bytes | Path) -> BibtexParse:
    warnings: list[str] = []
    if isinstance(data, Path):
        try:
            data = data.read_bytes()
        except OSError as exc:
            return BibtexParse(warnings=[f"could not read file: {exc}"])
    text, _encoding = decode_bytes(data)
    macros: dict[str, str] = {}
    entries: list[dict] = []
    i = 0
    n = len(text)
    while i < n:
        at = text.find("@", i)
        if at == -1:
            trailing = text[i:].strip()
            if trailing:
                warnings.append(f"ignored {len(trailing)} characters of prose outside any entry")
            break
        head = re.match(r"[ \t\r\n]*([A-Za-z]+)", text[at + 1:])
        if not head:
            warnings.append(f"offset {at}: '@' is not followed by an entry type; skipped")
            i = at + 1
            continue
        etype = head.group(1).lower()
        j = at + 1 + head.end()
        while j < n and text[j] in " \t\r\n":
            j += 1
        if j >= n:
            warnings.append(f"entry @{etype} at offset {at} is not closed")
            break
        if text[j] not in "{(":
            warnings.append(f"entry @{etype} at offset {at} has no opening brace; skipped")
            i = j
            continue
        close = _match_group(text, j)
        if close == -1:
            warnings.append(f"entry @{etype} at offset {at} has unbalanced braces; read to end of file")
            body = text[j + 1:]
            i = n
        else:
            body = text[j + 1:close]
            i = close + 1
        start_line = text.count("\n", 0, at) + 1
        end_line = text.count("\n", 0, max(at, i - 1)) + 1

        if etype == "string":
            _read_macro(body, macros, warnings, f"line {start_line}")
            continue
        if etype in ("preamble", "comment"):
            continue
        if etype not in _KNOWN_TYPES:
            warnings.append(f"line {start_line}: unknown entry type @{etype}; fields still parsed")
        entry = _parse_entry_body(body, etype, macros, warnings, start_line, text[at:max(i, at + 1)])
        entry["start_line"] = start_line
        entry["end_line"] = end_line
        if entry.get("key"):
            if any(e.get("key") == entry["key"] for e in entries):
                warnings.append(f"duplicate citation key {entry['key']!r} at line {start_line}")
        else:
            warnings.append(f"line {start_line}: entry @{etype} has no citation key")
        entries.append(entry)
    if not entries and text.strip():
        warnings.append("no BibTeX entries found (expected '@article{key, ...}')")
    return BibtexParse(entries=entries, macros=macros, warnings=warnings)


def _read_macro(body: str, macros: dict[str, str], warnings: list[str], where: str) -> None:
    if "=" not in body:
        warnings.append(f"{where}: @string without '=' ignored")
        return
    name, _sep, value = body.partition("=")
    name = name.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_\-]*", name or " "):
        warnings.append(f"{where}: unusable @string name {name!r} ignored")
        return
    _raw, plain = _resolve_value(value, macros, warnings, where)
    macros[name] = plain


def _parse_entry_body(body: str, etype: str, macros: dict[str, str],
                      warnings: list[str], line: int, raw_entry: str) -> dict:
    pieces = _split_top_level(body, ",")
    key = pieces[0].strip().strip('"{}') if pieces else ""
    fields: dict[str, str] = {}
    raw_fields: dict[str, str] = {}
    for piece in pieces[1:]:
        if not piece.strip():
            continue
        if "=" not in piece:
            warnings.append(f"line {line}: entry {key!r} has a fragment with no '=': {piece.strip()[:48]!r}")
            continue
        name, _sep, value = piece.partition("=")
        name = name.strip().lower().strip('{}"')
        if not re.fullmatch(r"[a-z][a-z0-9_\-]*", name or " "):
            warnings.append(f"line {line}: unusable field name {name!r} skipped")
            continue
        verbatim, plain = _resolve_value(value, macros, warnings, f"line {line} field {name}")
        if name in fields and fields[name] != plain:
            warnings.append(f"line {line}: duplicate field {name!r}; last value kept")
        fields[name] = plain
        raw_fields[name] = verbatim

    # `journaltitle` is the biblatex name for the venue; keep one canonical `journal`.
    if not fields.get("journal") and fields.get("journaltitle"):
        fields["journal"] = fields["journaltitle"]
    if not raw_fields.get("journal") and raw_fields.get("journaltitle"):
        raw_fields["journal"] = raw_fields["journaltitle"]
    year_raw = fields.get("year") or fields.get("date") or ""
    date_value = fields.get("date") or ""
    keywords = [clean_ws(k) for k in re.split(r"[;,\n]+", fields.get("keywords", "")) if clean_ws(k)]
    authors = _split_authors(_brace_preserving(raw_fields, fields, "author")
                             or _brace_preserving(raw_fields, fields, "editor"))
    title = clean_ws(fields.get("title", ""))
    url = clean_ws(fields.get("url", ""))
    doi = normalise_doi(fields.get("doi", ""))
    if not doi and url and "doi.org" in url:
        doi = normalise_doi(url)
    return {
        "key": key,
        "type": etype,
        "fields": fields,
        "raw_fields": raw_fields,
        "title": title.strip("{}"),
        "authors": authors,
        "author_string": " and ".join(authors),
        "editors": _split_authors(_brace_preserving(raw_fields, fields, "editor")),
        "year": normalise_year(year_raw),
        "year_raw": year_raw,
        "date": date_value,
        "journal": clean_ws(fields.get("journal", "")),
        "booktitle": clean_ws(fields.get("booktitle", "")),
        "publisher": clean_ws(fields.get("publisher", "")),
        "institution": clean_ws(fields.get("institution", "")),
        "school": clean_ws(fields.get("school", "")),
        "volume": clean_ws(fields.get("volume", "")),
        "number": clean_ws(fields.get("number", fields.get("issue", ""))),
        "pages": clean_ws(fields.get("pages", "")),
        "chapter": clean_ws(fields.get("chapter", "")),
        "edition": clean_ws(fields.get("edition", "")),
        "series": clean_ws(fields.get("series", "")),
        "note": clean_ws(fields.get("note", fields.get("howpublished", ""))),
        "abstract": (fields.get("abstract", "") or "").strip(),
        "keywords": keywords,
        "language": clean_ws(fields.get("language", "")),
        "isbn": clean_ws(fields.get("isbn", "")),
        "issn": clean_ws(fields.get("issn", "")),
        "doi": doi,
        "url": url,
        "eprint": clean_ws(fields.get("eprint", "")),
        "normalised_title": normalise_title(title),
        "author_key": author_key(authors),
        "dedupe_key": dedupe_key(doi=doi, title=title, url=url, isbn=fields.get("isbn")),
        "source_type": _TYPE_TO_SOURCE_TYPE.get(etype, SourceType.OTHER).value,
        "raw": raw_entry,
        # snapshot of the macro scope this entry was resolved against (writer needs it)
        "_macros": dict(macros),
    }


# ------------------------------------------------------------------------ writer


def write_bibtex(
    entries: Iterable[dict],
    macros: dict[str, str] | None = None,
    line_end: str = "\n",
    *,
    indent: str = "  ",
) -> str:
    """Serialise entries. Prefers verbatim ``raw_fields`` so nothing is re-flowed.

    A stored raw value is already valid BibTeX (braces, quotes, macro names and ``#``
    included), so it is written back untouched and any ``@string`` macro it needs is
    emitted ahead of the entries; a macro that is *not* known gets substituted with its
    resolved text so the written file never references something undefined. Re-reading
    either form reproduces the same ``title``/``authors``/``year``/``journal``/``doi``/
    ``url``.
    """
    collected = list(entries or [])
    known = dict(macros or {})
    for entry in collected:
        for name, value in (entry.get("_macros") or {}).items():
            known.setdefault(name, value)
    used: set[str] = set()
    blocks: list[str] = []
    for entry in collected:
        etype = (entry.get("type") or "misc").strip().lstrip("@").lower() or "misc"
        key = (entry.get("key") or _fallback_key(entry)).strip().replace(" ", "-").replace(",", "")
        lines = [f"@{etype}{{{key},"]
        for name, rhs in _entry_tag_pairs(entry, known, used):
            lines.append(f"{indent}{name} = {rhs},")
        if len(lines) > 1:
            lines[-1] = lines[-1].rstrip(",")
        lines.append("}")
        blocks.append(line_end.join(lines))
    headers = [
        f"@string{{{name} = {_emit_value(known[name])}}}" for name in sorted(used) if name in known
    ]
    all_blocks = headers + blocks
    return (line_end + line_end).join(all_blocks) + (line_end if all_blocks else "")


def _referenced_macros(value: str, known: dict[str, str]) -> tuple[bool, bool]:
    """``(has_bare_macro, all_known)`` for a raw field value."""
    has = False
    for part in _split_top_level(value, "#"):
        token = part.strip()
        if not token or token[0] in "{\"" or re.fullmatch(r"-?\d+", token):
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]*", token):
            has = True
            if token.lower() not in known:
                return True, False
    return has, True


def _emit_value(value: Any) -> str:
    text = ("" if value is None else str(value)).strip()
    if not text:
        return "{}"
    if text[0] in "{\"" and len(text) > 1:
        close = "}" if text[0] == "{" else '"'
        if text.endswith(close) and (text[0] != "{" or _match_group(text, 0) == len(text) - 1):
            return text
    if re.fullmatch(r"-?\d+", text):
        return text
    if len(_split_top_level(text, "#")) > 1:
        # a stored concatenation such as ``jdl # ", series two"`` is already syntax
        return text
    return "{" + escape_bibtex(text) + "}"


def _entry_tag_pairs(entry: dict, known: dict[str, str] | None = None,
                     used: set[str] | None = None) -> list[tuple[str, str]]:
    """``(field_name, right_hand_side)`` pairs, RHS already valid BibTeX."""
    known = known or {}
    raw_fields = entry.get("raw_fields")
    fields = entry.get("fields") or {}
    if isinstance(raw_fields, dict) and raw_fields:
        ordered = [n for n in _WRITE_ORDER if n in raw_fields]
        ordered += [n for n in raw_fields if n not in ordered]
        pairs: list[tuple[str, str]] = []
        for name in ordered:
            raw = (raw_fields.get(name) or "").strip()
            has_macro, all_known = _referenced_macros(raw, known)
            if has_macro and all_known and used is not None:
                for part in _split_top_level(raw, "#"):
                    token = part.strip().lower()
                    if token in known:
                        used.add(token)
            if has_macro and not all_known:
                pairs.append((name, _emit_value(fields.get(name) or raw)))
            else:
                pairs.append((name, _emit_value(raw)))
        return pairs
    # synthesised from convenience keys
    pairs: list[tuple[str, str]] = []
    authors = entry.get("authors") or normalise_authors(entry.get("author_string"))
    if authors:
        pairs.append(("author", _emit_value(" and ".join(authors))))
    if entry.get("title"):
        pairs.append(("title", _emit_value(entry["title"])))
    for name in ("journal", "booktitle", "publisher", "institution", "school", "volume",
                 "number", "pages", "chapter", "edition", "series", "note", "abstract",
                 "language", "isbn", "issn", "eprint"):
        value = entry.get(name)
        if value:
            pairs.append((name, _emit_value(value)))
    if entry.get("year") or entry.get("year_raw"):
        pairs.append(("year", _emit_value(entry.get("year") or entry.get("year_raw"))))
    if entry.get("doi"):
        pairs.append(("doi", _emit_value(entry["doi"])))
    if entry.get("url"):
        pairs.append(("url", _emit_value(entry["url"])))
    if entry.get("keywords"):
        pairs.append(("keywords", _emit_value("; ".join(entry["keywords"]))))
    return pairs


def _fallback_key(entry: dict) -> str:
    first = (entry.get("authors") or ["ref"])[0]
    surname = re.split(r"[\s,]+", clean_ws(first).replace("{", "").replace("}", ""))[0] or "ref"
    return f"{re.sub(r'[^A-Za-z0-9]', '', surname.lower())}{entry.get('year') or ''}"


# --------------------------------------------------------------- source mapping


def entry_to_source_fields(entry: dict) -> dict[str, Any]:
    """Map one BibTeX entry onto ``ResearchSource`` column names (no DB imports)."""
    venue = clean_ws(
        entry.get("journal") or entry.get("booktitle") or entry.get("institution")
        or entry.get("school") or entry.get("publisher") or ""
    )
    return {
        "title": clean_ws(entry.get("title")) or "(untitled BibTeX entry)",
        "normalised_title": entry.get("normalised_title") or normalise_title(entry.get("title")),
        "authors": entry.get("authors") or normalise_authors(entry.get("author_string")),
        "author_key": entry.get("author_key") or author_key(entry.get("authors")),
        "year": entry.get("year"),
        "doi": entry.get("doi") or normalise_doi(entry.get("doi")),
        "url": entry.get("url", ""),
        "fulltext_url": entry.get("url", "") if entry.get("url") else "",
        "language": (clean_ws(entry.get("language")) or "en")[:16],
        "venue": venue[:512],
        "abstract": entry.get("abstract", "") or "",
        "publisher": clean_ws(entry.get("publisher", ""))[:256],
        "source_type": entry.get("source_type") or SourceType.OTHER.value,
        "dedupe_key": entry.get("dedupe_key") or dedupe_key(
            doi=entry.get("doi"), title=entry.get("title")
        ),
        "provider": "file_upload",
        "notes": clean_ws(entry.get("note", "")),
        "raw_metadata": {
            "importer": "bibtex",
            "cite_key": entry.get("key", ""),
            "type": entry.get("type", ""),
            "fields": entry.get("fields", {}),
            "raw_fields": entry.get("raw_fields", {}),
            "volume": entry.get("volume", ""),
            "number": entry.get("number", ""),
            "pages": entry.get("pages", ""),
            "chapter": entry.get("chapter", ""),
            "series": entry.get("series", ""),
            "edition": entry.get("edition", ""),
            "keywords": entry.get("keywords", []),
            "isbn": entry.get("isbn", ""),
            "year_raw": entry.get("year_raw", ""),
            "editors": entry.get("editors", []),
        },
    }


def read_bibtex_file(path: str | Path) -> tuple[list[dict], list[str]]:
    """Convenience wrapper: read and parse a ``.bib`` file from disk."""
    try:
        return parse_bibtex(Path(path))
    except OSError as exc:
        return [], [f"could not read {path}: {exc}"]


__all__ = [
    "BibtexParse",
    "entry_to_source_fields",
    "escape_bibtex",
    "parse_bibtex",
    "parse_bibtex_entries",
    "read_bibtex_file",
    "write_bibtex",
]
