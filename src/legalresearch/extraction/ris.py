"""Hand-written RIS reader/writer (no third-party bibliography dependency).

RIS is line-oriented and every exporter mutates it slightly, so the parser is
permissive by design and *records* what it could not understand instead of raising: a
malformed reference file must still yield the usable records. ``parse_ris`` therefore
returns ``(records, warnings)``.

Rules implemented:

* a record opens with ``TY  - XXXX`` and closes with ``ER  -`` (``EN`` is accepted as
  an alias used by some EndNote exports); a record that runs into the next ``TY`` or
  into end-of-file is flushed and flagged;
* a line that does not start with a two-character tag at column 0 continues the value
  of the previous field, which is how multi-line abstracts and notes are exported;
* both CRLF and LF (and a leading UTF-8 BOM) are handled;
* tag values are kept **verbatim** in ``record["fields"]`` -- the convenience keys
  (title/doi/abstract) are normalised, the raw text is not, so a quotation lifted from
  an RIS abstract is still the author's own wording.

Known gap, stated plainly: continuation lines must be indented by the writer and are
only recognised at column 0 by the reader. A file that indents its tags (some legacy
EndNote exports do) is read as one long continuation of the previous field.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from legalresearch.domain.normalise import (
    author_key, clean_ws, dedupe_key, normalise_authors, normalise_doi, normalise_title,
    normalise_year,
)
from legalresearch.domain.enums import SourceType

# Two letters/digits, optional space, a single dash, then a space (or nothing for ER).
_TAG_RE = re.compile(r"^(?P<tag>[A-Za-z][A-Za-z0-9])[ \t]*-(?P<rest>[ \t].*|)$")

SINGLE: dict[str, str] = {
    "TY": "type",
    "TI": "title",
    "T1": "primary_title",
    "ST": "short_title",
    "TT": "journal_record_title",
    "T2": "secondary_title",
    "JO": "journal",
    "JF": "journal_full",
    "PY": "publication_year",
    "Y1": "primary_date",
    "Y2": "access_date",
    "DA": "date",
    "VL": "volume",
    "IS": "issue",
    "SP": "start_page",
    "EP": "end_page",
    "PG": "page_count",
    "DO": "doi",
    "SN": "isbn_issn",
    "LA": "language",
    "PB": "publisher",
    "CY": "place",
    "ET": "edition",
    "AB": "abstract",
    "N2": "abstract_note",
    "ID": "record_id",
    "AV": "archive",
    "RP": "reprint_status",
    "AN": "accession_number",
    "C1": "chain_file",
    "U1": "custom1",
    "U2": "custom2",
    "U3": "custom3",
    "OP": "alternate_title",
    "N1": "notes",
}
MULTI: dict[str, str] = {
    "AU": "authors",
    "A2": "secondary_authors",
    "A3": "series_authors",
    "ED": "editors",
    "KW": "keywords",
    "UR": "urls",
    "L1": "local_files",
    "L2": "local_related_files",
    "DR": "related_records",
    "DK": "doi_linking",
}
END_TAGS = {"ER", "EN"}

WRITE_ORDER = [
    "TY", "AU", "A2", "A3", "ED", "T1", "TI", "ST", "TT", "T2", "JO", "JF", "PY", "Y1",
    "Y2", "DA", "ET", "LA", "PB", "CY", "VL", "IS", "SP", "EP", "PG", "SN", "DO", "UR",
    "L1", "L2", "AB", "N2", "KW", "C1", "N1", "U1", "U2", "U3", "AN", "AV", "ID", "OP",
    "RP", "DR", "DK",
]

_TY_TO_SOURCE_TYPE = {
    "JOUR": SourceType.ACADEMIC_ARTICLE,
    "JFULL": SourceType.ACADEMIC_ARTICLE,
    "PERIODICAL": SourceType.ACADEMIC_ARTICLE,
    "NEWSPAPER": SourceType.OTHER,
    "MAGAZINE": SourceType.OTHER,
    "BOOK": SourceType.BOOK,
    "BCST": SourceType.BOOK,
    "MONK": SourceType.BOOK,
    "CHAP": SourceType.BOOK_CHAPTER,
    "INST": SourceType.BOOK_CHAPTER,
    "CONF": SourceType.WORKING_PAPER,
    "CPAPER": SourceType.WORKING_PAPER,
    "PAMP": SourceType.WORKING_PAPER,
    "RPRT": SourceType.REPORT,
    "RRPT": SourceType.REPORT,
    "ABST": SourceType.REPORT,
    "THES": SourceType.REPORT,
    "DISS": SourceType.REPORT,
    "PAT": SourceType.REPORT,
    "GOV": SourceType.REPORT,
    "STAT": SourceType.STATUTE,
    "STATUTE": SourceType.STATUTE,
    "LEGIS": SourceType.SUBORDINATE_LEGISLATION,
    "HEARING": SourceType.LEGISLATIVE_HISTORY,
    "CASE": SourceType.JUDGMENT,
    "JUDICAL": SourceType.JUDGMENT,
    "JCASE": SourceType.JUDGMENT,
    "ORDINANCE": SourceType.STATUTE,
    "ELEC": SourceType.OTHER,
    "WEBPAGE": SourceType.OTHER,
    "ICOM": SourceType.OTHER,
    "GEN": SourceType.OTHER,
}


@dataclass
class RisParse:
    """Result of one parse: the records that survived, plus everything odd we saw."""

    records: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def __len__(self) -> int:  # pragma: no cover - convenience
        return len(self.records)

    def __iter__(self):  # pragma: no cover - convenience
        return iter(self.records)


def decode_bytes(data: bytes) -> tuple[str, str]:
    """Best-effort text decode. Returns ``(text, encoding_label)``; never raises."""
    if isinstance(data, str):
        return data, "str"
    raw = bytes(data or b"")
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replaced)"


def _new_record(start_line: int) -> dict[str, Any]:
    return {
        "type": "",
        "fields": {},
        "authors": [],
        "secondary_authors": [],
        "editors": [],
        "keywords": [],
        "urls": [],
        "local_files": [],
        "local_related_files": [],
        "notes": [],
        "start_line": start_line,
        "end_line": start_line,
        "terminated": False,
    }


def parse_ris(data: str | bytes | Path) -> tuple[list[dict], list[str]]:
    """Parse RIS content into ``(records, warnings)``.

    Accepts ``str``, ``bytes`` or a path. Malformed input yields warnings, never an
    exception.
    """
    result = parse_ris_records(data)
    return result.records, result.warnings


def parse_ris_records(data: str | bytes | Path) -> RisParse:
    warnings: list[str] = []
    if isinstance(data, Path):
        try:
            data = data.read_bytes()
        except OSError as exc:
            return RisParse(records=[], warnings=[f"could not read file: {exc}"])
    text, encoding = decode_bytes(data)
    records: list[dict] = []
    current: dict | None = None
    open_field: tuple[str, str] | None = None  # (tag, key) a continuation line appends to

    lines = re.split(r"\r\n|\r|\n", text)
    for index, line in enumerate(lines, start=1):
        if not line.strip():
            if current is not None and open_field is not None:
                # a blank line inside a field is part of the paragraph structure
                tag, key = open_field
                current["fields"].setdefault(tag, [])
                if current["fields"][tag]:
                    current["fields"][tag][-1] = current["fields"][tag][-1] + "\n"
            continue
        match = _TAG_RE.match(line)
        if match is None or line[:1] in (" ", "\t"):
            if current is not None and open_field is not None:
                tag, key = open_field
                bucket = current["fields"].setdefault(tag, [""])
                # the writer indents continuations; the indent is layout, not content
                carry = line.strip()
                bucket[-1] = f"{bucket[-1]}\n{carry}" if bucket[-1] else carry
                current["end_line"] = index
                continue
            warnings.append(f"line {index}: text outside any RIS record ignored: {line[:60]!r}")
            continue

        tag = match.group("tag")
        if tag != tag.upper():
            warnings.append(f"line {index}: lower-case tag {tag!r} treated as {tag.upper()!r}")
        tag = tag.upper()
        value = match.group("rest").strip()
        if tag in END_TAGS:
            if current is None:
                warnings.append(f"line {index}: {tag} without a matching TY")
                continue
            current["end_line"] = index
            current["terminated"] = True
            records.append(_finalise(current, index, warnings))
            current = None
            open_field = None
            continue
        if tag == "TY":
            if current is not None:
                warnings.append(
                    f"line {index}: record opened at line {current['start_line']} "
                    "was not closed with ER"
                )
                current["terminated"] = False
                records.append(_finalise(current, index - 1, warnings))
            current = _new_record(index)
            open_field = None
        if current is None:
            warnings.append(f"line {index}: tag {tag} appears before any TY record; ignored")
            continue
        bucket = current["fields"].setdefault(tag, [])
        bucket.append(value)
        current["end_line"] = index
        open_field = (tag, _field_key(tag))

    if current is not None:
        warnings.append(
            f"record starting line {current['start_line']} is missing ER; flushed at end of file"
        )
        current["terminated"] = False
        records.append(_finalise(current, len(lines), warnings))

    for position, record in enumerate(records, start=1):
        record["index"] = position
        if not record.get("type"):
            warnings.append(f"record {position} has no TY (type) tag")
        if not record.get("title"):
            warnings.append(f"record {position} has no title (TI/T1)")
    if not records and text.strip():
        warnings.append("no RIS records found (expected lines like 'TY  - JOUR')")
    for record in records:
        record["encoding"] = encoding
    return RisParse(records=records, warnings=warnings)


def _field_key(tag: str) -> str:
    return SINGLE.get(tag) or MULTI.get(tag) or tag.lower()


def _finalise(record: dict, end_line: int, warnings: list[str]) -> dict:
    fields: dict[str, list[str]] = record["fields"]
    tags = set(fields)
    unknown = sorted(t for t in tags if t not in SINGLE and t not in MULTI and t not in END_TAGS)
    for tag in unknown:
        warnings.append(
            f"line ~{record['start_line']}: unrecognised RIS tag {tag!r} kept as "
            f"{tag.lower()!r} field"
        )

    def first(*tags: str) -> str:
        for candidate in tags:
            for value in fields.get(candidate, []):
                if value.strip():
                    return value.strip()
        return ""

    record["type"] = clean_ws(first("TY")).upper()
    # RIS spec: T1 is the primary title, TI the plain/translated one. Prefer T1 when an
    # exporter filled both, but keep both verbatim in ``fields`` so the writer round-trips.
    record["title"] = first("T1", "TI", "ST", "TT")
    record["title_tag"] = "T1" if first("T1") else ("TI" if first("TI") else "")
    record["translated_title"] = first("TI") if first("T1") and first("TI") != first("T1") else ""
    record["short_title"] = first("ST")
    record["secondary_title"] = first("T2")
    record["journal"] = first("JO", "JF", "T2", "TT")
    record["journal_full"] = first("JF")
    record["volume"] = first("VL")
    record["issue"] = first("IS")
    record["start_page"] = first("SP")
    record["end_page"] = first("EP")
    record["pages"] = _join_pages(first("SP"), first("EP"))
    record["abstract"] = first("AB", "N2")
    record["language"] = first("LA")
    record["publisher"] = first("PB")
    record["place"] = first("CY")
    record["edition"] = first("ET")
    record["isbn_issn"] = first("SN")
    record["record_id"] = first("ID")
    record["doi_raw"] = first("DO", "DK")
    record["doi"] = normalise_doi(first("DO", "DK"))
    record["year_raw"] = first("PY", "Y1", "DA")
    record["year"] = normalise_year(record["year_raw"])
    record["access_date"] = first("Y2")
    record["urls"] = [v for v in fields.get("UR", []) if v.strip()]
    record["url"] = record["urls"][0] if record["urls"] else first("UR", "L2")
    record["local_files"] = [v for v in fields.get("L1", []) if v.strip()]
    record["local_related_files"] = [v for v in fields.get("L2", []) if v.strip()]
    record["notes"] = [v for v in fields.get("N1", []) if v.strip()]
    record["keywords"] = _split_keywords([v for v in fields.get("KW", []) if v.strip()])
    record["authors"] = _clean_list(fields.get("AU", []))
    record["secondary_authors"] = _clean_list(fields.get("A2", []))
    record["editors"] = _clean_list(fields.get("ED", []))
    record["author_string"] = "; ".join(record["authors"])
    record["author_key"] = author_key(record["authors"])
    record["normalised_title"] = normalise_title(record["title"])
    record["dedupe_key"] = dedupe_key(
        doi=record["doi"], title=record["title"], url=record["url"]
    )
    record["source_type"] = _TY_TO_SOURCE_TYPE.get(record["type"], SourceType.OTHER).value
    record["end_line"] = end_line
    return record


def _clean_list(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        text = clean_ws(value)
        if text and text not in out:
            out.append(text)
    return out


def _split_keywords(values: list[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        for part in re.split(r"\s*;\s*", value or ""):
            text = clean_ws(part)
            if text and text.lower() not in {o.lower() for o in out}:
                out.append(text)
    return out


def _join_pages(start: str, end: str) -> str:
    start, end = clean_ws(start), clean_ws(end)
    if start and end and start != end:
        return f"{start}-{end}"
    return start or end


# ------------------------------------------------------------------------ writer


def write_ris(records: Iterable[dict], line_end: str = "\n") -> str:
    """Serialise records back to RIS. Round-trips what :func:`parse_ris` read.

    Prefers the verbatim ``record["fields"]`` tag map so the tags an exporter used
    survive; a hand-built dict with only convenience keys is still written correctly.
    Multi-line values are emitted as indented continuation lines, which the reader
    re-joins.
    """
    lines: list[str] = []
    for record in records or []:
        pairs = _record_to_tag_pairs(record)
        for tag, value in pairs:
            for position, chunk in enumerate(_split_lines(value)):
                if position == 0:
                    lines.append(f"{tag}  - {chunk}" if chunk else f"{tag}  - ")
                else:
                    lines.append(f"  {chunk}")
        lines.append("ER  - ")
    return line_end.join(lines) + (line_end if lines else "")


def _split_lines(value: Any) -> list[str]:
    text = "" if value is None else str(value)
    parts = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [p.rstrip() for p in parts] if len(parts) > 1 else [text.strip()]


def _record_to_tag_pairs(record: dict) -> list[tuple[str, str]]:
    fields = record.get("fields")
    pairs: list[tuple[str, str]] = []
    if isinstance(fields, dict) and fields:
        seen: set[str] = set()
        for tag in WRITE_ORDER:
            for value in fields.get(tag, []) or []:
                pairs.append((tag, value))
            seen.add(tag)
        for tag in sorted(fields):
            if tag in seen or tag in END_TAGS:
                continue
            for value in fields.get(tag, []) or []:
                pairs.append((tag.upper(), value))
        if pairs and pairs[0][0] != "TY":
            pairs.insert(0, ("TY", str(record.get("type") or "GEN")))
        elif not pairs:
            pairs.append(("TY", str(record.get("type") or "GEN")))
        return pairs
    # convenience-keys-only fallback
    rec_type = str(record.get("type") or record.get("ris_type") or "GEN").upper()
    pairs.append(("TY", rec_type))
    for author in record.get("authors") or []:
        pairs.append(("AU", author))
    if record.get("title"):
        pairs.append(("TI", record["title"]))
    if record.get("primary_title"):
        pairs.append(("T1", record["primary_title"]))
    if record.get("secondary_title"):
        pairs.append(("T2", record["secondary_title"]))
    if record.get("journal"):
        pairs.append(("JO", record["journal"]))
    if record.get("journal_full"):
        pairs.append(("JF", record["journal_full"]))
    if record.get("year_raw") or record.get("year"):
        year = str(record.get("year_raw") or record.get("year"))
        pairs.append(("PY", year))
        pairs.append(("Y1", year))
    for key, tag in (
        ("volume", "VL"), ("issue", "IS"), ("start_page", "SP"), ("end_page", "EP"),
        ("publisher", "PB"), ("place", "CY"), ("edition", "ET"), ("language", "LA"),
        ("isbn_issn", "SN"), ("abstract", "AB"), ("doi", "DO"), ("url", "UR"),
        ("access_date", "Y2"), ("record_id", "ID"),
    ):
        if record.get(key):
            pairs.append((tag, str(record[key])))
    for path in record.get("local_files") or []:
        pairs.append(("L1", path))
    for path in record.get("local_related_files") or []:
        pairs.append(("L2", path))
    for note in record.get("notes") or []:
        pairs.append(("N1", note))
    for editor in record.get("editors") or []:
        pairs.append(("ED", editor))
    for person in record.get("secondary_authors") or []:
        pairs.append(("A2", person))
    for keyword in record.get("keywords") or []:
        pairs.append(("KW", keyword))
    for tag, key in (("U1", "custom1"), ("U2", "custom2"), ("C1", "chain_file"),
                     ("AN", "accession_number"), ("AV", "archive"), ("OP", "alternate_title")):
        if record.get(key):
            pairs.append((tag, str(record[key])))
    return pairs


# --------------------------------------------------------------- source mapping


def record_to_source_fields(record: dict) -> dict[str, Any]:
    """Map one RIS record onto ``ResearchSource`` column names (no DB imports here).

    ``fulltext_url`` is filled from an ``L1``/``L2`` local path only when that path is
    actually on disk, so an RIS file describing someone else's folder does not create a
    phantom accessible copy.
    """
    urls = [u for u in (record.get("urls") or _url_list(record)) if u]
    local = [p for p in (record.get("local_files") or []) if p]
    fulltext = next((p for p in local if Path(p).exists()), "")
    venue = clean_ws(record.get("journal") or record.get("secondary_title") or "")
    return {
        "title": clean_ws(record.get("title")) or "(untitled RIS record)",
        "normalised_title": record.get("normalised_title") or normalise_title(record.get("title")),
        "authors": record.get("authors") or normalise_authors(record.get("author_string")),
        "author_key": record.get("author_key") or author_key(record.get("authors")),
        "year": record.get("year"),
        "doi": record.get("doi") or normalise_doi(record.get("doi_raw")),
        "url": record.get("url") or (urls[0] if urls else ""),
        "fulltext_url": fulltext,
        "language": (clean_ws(record.get("language")) or "en")[:16],
        "venue": venue[:512],
        "abstract": record.get("abstract") or "",
        "publisher": clean_ws(record.get("publisher"))[:256],
        "source_type": record.get("source_type") or SourceType.OTHER.value,
        "dedupe_key": record.get("dedupe_key") or dedupe_key(
            doi=record.get("doi"), title=record.get("title")
        ),
        "provider": "file_upload",
        "notes": "\n".join(n for n in (record.get("notes") or []) if n),
        "raw_metadata": {
            "importer": "ris",
            "type": record.get("type", ""),
            "fields": record.get("fields", {}),
            "volume": record.get("volume", ""),
            "issue": record.get("issue", ""),
            "pages": record.get("pages", ""),
            "publisher": record.get("publisher", ""),
            "edition": record.get("edition", ""),
            "keywords": record.get("keywords", []),
            "year_raw": record.get("year_raw", ""),
            "secondary_authors": record.get("secondary_authors", []),
            "editors": record.get("editors", []),
        },
    }


def _url_list(record: dict) -> list[str]:
    fields = record.get("fields") or {}
    values = list(fields.get("UR") or [])
    if record.get("url"):
        values.append(record["url"])
    return [v for v in values if v]


def read_ris_file(path: str | Path) -> tuple[list[dict], list[str]]:
    """Convenience wrapper: read and parse an RIS file from disk."""
    try:
        return parse_ris(Path(path))
    except OSError as exc:
        return [], [f"could not read {path}: {exc}"]


__all__ = [
    "RisParse",
    "decode_bytes",
    "parse_ris",
    "parse_ris_records",
    "read_ris_file",
    "record_to_source_fields",
    "write_ris",
]
