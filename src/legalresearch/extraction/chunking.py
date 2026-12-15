"""Sentence-aware chunking, citation-safe boundaries and pinpoint locators.

Two guarantees hold for every chunk this module produces, and the whole evidence
layer depends on them:

1. **Verbatim.** ``chunk.text`` is an exact substring of the canonical document text
   between ``char_start`` and ``char_end``. Nothing here rewrites, expands,
   lower-cases or re-orders quoted language; the only permitted transformation
   (applied *before* slicing, by the caller) is whitespace tidying, see
   :func:`tidy_text`. That is what lets a footnote quote be checked against the
   uploaded file byte-for-byte.
2. **Citations are atomic.** A chunk boundary is never taken inside a statutory
   section reference (``s. 10A``), a law-report citation (``(2024) 5 SCC 112``), a
   paragraph reference (``¶ 23``) or a numbered sub-clause (``2(1)(b)``). A split
   citation is a citation the manuscript checks cannot verify, so those spans are
   protected while packing.

The locator grammar in :func:`build_locator` / :func:`format_locator` is the contract
between extraction and citation checking: extractors store a compact machine form
(``p:12|para:3``) and every human-facing surface renders it to a pinpoint
(``p. 12 ¶ 3``), so a reviewer can always be told *where* a quote came from.

All reference detection here is deliberately *heuristic*: it finds candidate
citations worth protecting and worth citing, it never confirms that a section exists
in any particular Act.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

# ---------------------------------------------------------------- tidy / slicing


_HSPACE_RE = re.compile(r"[ \t\f\v\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+")
_MANY_NL_RE = re.compile(r"\n{3,}")


def tidy_text(text: str | None) -> str:
    """Whitespace-only normalisation. Nothing is reworded, so quotes stay verbatim.

    Runs of horizontal spaces collapse to one space, lines lose leading/trailing
    spaces, and three or more consecutive newlines collapse to two (one paragraph
    break). Letter case, spelling and punctuation are left exactly as the author typed
    them, so a chunk sliced out of tidied text is still a quotable statement.
    """
    if not text:
        return ""
    out = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    out = "\n".join(_HSPACE_RE.sub(" ", line).strip() for line in out.split("\n"))
    out = _MANY_NL_RE.sub("\n\n", out)
    return out.strip()


# --------------------------------------------------------------------- locators

_YEAR = r"(?:1[6-9]\d{2}|20\d{2}|21\d{2})"
_SUB = r"(?:\s*\(\s*[0-9A-Za-z]{1,6}\s*\))*"
_RPT = (
    r"(?:SCC(?:\s+(?:OnLine|Cri|Lab|IC|IB|L&S|Civil|Crim))?|SCR|AIR|IC|ILR|LT|MTJ|MR|MLJ|BLJ"
    r"|MadLJ|BomCR|CrLJ|DelLT|KarLJ|APLJ|KLJ|SLR|CLT|NTC|STC|CIT|TaxLR|EC|ECR|BCLR|FLR"
    r"|All\s+ER|WLR|AC|UKSC|UKPC|NIA|P&amp;CR)"
).replace("P&amp;CR", "P&CR")

# Ordered: an earlier pattern wins when two hits overlap.
_LOCATOR_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("statute_section", re.compile(rf"(?i)\b(?:ss\.|secs?\.)\s*\d+[A-Za-z]?{_SUB}")),
    ("statute_section", re.compile(rf"(?i)\bsections?\s+(?:no\.?\s*)?\d+[A-Za-z]?{_SUB}")),
    ("statute_section", re.compile(rf"(?i)\bs\.\s*\d+[A-Za-z]?{_SUB}")),
    ("statute_section", re.compile(rf"(?:(?<=\W)|^)§{{1,2}}\s*\d+[A-Za-z]?{_SUB}")),
    ("article", re.compile(rf"(?i)\bart(?:icle)?s?\.\s*(?:no\.?\s*)?\d+[A-Za-z]?{_SUB}")),
    ("article", re.compile(rf"(?i)\barticles?\s+(?:no\.?\s*)?\d+[A-Za-z]?{_SUB}")),
    ("rule", re.compile(rf"(?i)\b(?:rule|rules)\s+(?:no\.?\s*)?\d+[A-Za-z]?{_SUB}")),
    ("rule", re.compile(rf"(?i)\br\.\s*(?:no\.?\s*)?\d+[A-Za-z]?{_SUB}")),
    ("schedule", re.compile(rf"(?i)\bsch(?:edule)?\.?\s*\d+[A-Za-z]?{_SUB}")),
    ("paragraph", re.compile(rf"¶{{1,2}}\s*\d+(?:\s*(?:[,–-]\s*\d+)*){_SUB}")),
    (
        "paragraph",
        re.compile(rf"(?i)\b(?:paras?|paragraphs?)\.?\s*(?:no\.?\s*)?\d+(?:\s*(?:[,–-]\s*\d+)*){_SUB}"),
    ),
    (
        "clause",
        re.compile(
            r"(?i)\bsub-?\s?clause\s*\(\s*[0-9A-Za-z]{1,6}\s*\)"
            r"(?:\s*\(\s*[0-9A-Za-z]{1,6}\s*\))*"
        ),
    ),
    (
        "clause",
        re.compile(r"(?i)\b(?:clause|cl\.)\s*(?:no\.?\s*)?\(\s*[0-9A-Za-z]{1,6}\s*\)"),
    ),
    ("case_citation", re.compile(rf"\(\s*{_YEAR}\s*\)\s*\d{{1,3}}\s+{_RPT}\.?\s+\d{{1,6}}")),
    ("case_citation", re.compile(rf"\[\s*{_YEAR}\s*\]\s*\d{{1,3}}\s+{_RPT}\.?\s+\d{{1,6}}")),
    ("case_citation", re.compile(rf"\b{_YEAR}\s*\(\s*\d{{1,2}}\s*\)\s*{_RPT}\.?\s+\d{{1,6}}")),
    ("case_citation", re.compile(rf"\bAIR\s+{_YEAR}\s+[A-Z]{{1,6}}(?:\s+[A-Z]{{1,4}})?\.?\s+\d{{1,6}}")),
    (
        "case_citation",
        re.compile(rf"\b{_YEAR}\s+SCC\s+OnLine\s+[A-Z]{{1,8}}(?:\s+[A-Z]{{1,8}})?\s+\d{{1,7}}"),
    ),
    ("case_citation", re.compile(rf"\b\d{{1,3}}\s+{_RPT}\.?\s+\d{{1,6}}\b")),
    ("page", re.compile(r"(?i)\bpp\.\s*\d+(?:\s*[-–]\s*\d+)?")),
    ("page", re.compile(r"(?i)\bp\.(?!ages?)[ \t]*\d+(?:\s*[-–]\s*\d+)?")),
    ("page", re.compile(r"(?i)\[\s*(?:p\.?|page)\s*\d+(?:\s*[-–]\s*\d+)?\s*\]")),
    ("page", re.compile(r"(?i)\bpage\s*(?:no\.?\s*)?\d+(?:\s*[-–]\s*\d+)?")),
    (
        "act",
        re.compile(rf"(?i)\bthe\s+[A-Z][A-Za-z0-9&'\u2019.\-]{{2,48}}?\s+Act,?\s*(?:,\s*{_YEAR})?"),
    ),
]


@dataclass
class LocatorHit:
    """A citable reference found in text, with the offsets that make it checkable."""

    kind: str
    text: str
    char_start: int
    char_end: int

    @property
    def span(self) -> tuple[int, int]:
        return (self.char_start, self.char_end)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "char_start": self.char_start,
            "char_end": self.char_end,
        }


def find_locators(text: str | None, kinds: Iterable[str] | None = None) -> list[LocatorHit]:
    """Return statutory section refs, paragraph/clause refs, case cites and pages.

    Hits are de-nested (a reference contained in a longer one is dropped) and sorted by
    position, so ``text[hit.char_start:hit.char_end] == hit.text`` holds for every hit
    and callers can render a pinpoint without re-parsing the sentence.
    """
    if not text:
        return []
    wanted = {k.lower() for k in kinds} if kinds else None
    raw: list[tuple[int, int, str]] = []
    for kind, pattern in _LOCATOR_PATTERNS:
        if wanted is not None and kind.lower() not in wanted:
            continue
        for m in pattern.finditer(text):
            full = m.group(0)
            value = full.strip()
            if len(value) < 2:
                continue
            start = m.start() + (len(full) - len(full.lstrip()))
            raw.append((start, start + len(value), kind))
    raw.sort(key=lambda r: (r[0], -(r[1] - r[0])))
    kept: list[tuple[int, int, str]] = []
    for start, end, kind in raw:
        if any(ks <= start and end <= ke for ks, ke, _k in kept):
            continue
        clash = [i for i, (ks, ke, _k) in enumerate(kept) if start < ke and ks < end]
        if clash:
            if any((end - start) <= (kept[i][1] - kept[i][0]) for i in clash):
                continue
            kept = [x for i, x in enumerate(kept) if i not in clash]
        kept.append((start, end, kind))
    kept.sort(key=lambda r: r[0])
    return [
        LocatorHit(kind=kind, text=text[s:e], char_start=s, char_end=e) for s, e, kind in kept
    ]


# Abbreviations that look like sentence ends but are not. Legal prose leans on them.
_ABBREVIATIONS = {
    "s", "ss", "sec", "secs", "section", "art", "arts", "article", "rule", "rules", "r",
    "cl", "cls", "para", "paras", "paragraph", "paragraphs", "pp", "p", "no", "nos",
    "ed", "eds", "edn", "rev", "vs", "viz", "cf", "etc", "al", "e.g", "i.e", "obj",
    "inc", "ltd", "corp", "co", "pvt", "mr", "mrs", "ms", "dr", "prof", "hon", "j", "jj",
    "supra", "infra", "ibid", "op", "cit", "sq", "sqs", "vol", "vols", "pt", "pts",
    "col", "cols", "ch", "chs", "sch", "ref", "fig", "adv", "addl", "exec", "yrs", "yr",
    "mesne", "ratione", "ult", "inst", "envt", "dept", "commr", "secy", "est",
}
_ABBREV_RE = re.compile(r"(?i)(?:(?<=\s)|^|(?<=[\u201c\"\(]))([A-Za-z]{1,8})\.(?=\s|$)")
_INITIAL_PAIR_RE = re.compile(r"\b(?:[A-Z]\.\s){1,3}[A-Z]\.")

_NUM_HEADING_RE = re.compile(r"^\s*\d{1,3}(?:\.\d{1,3})*\.?\s+\S")
_CAPS_RE = re.compile(r"^[^a-z]{2,70}$")
_HEADING_WORD_RE = re.compile(
    r"(?i)^\s*(?:section|article|clause|chapter|part|schedule|annex|heading|preface|abstract|"
    r"conclusion|introduction|references?)\b"
)


def looks_like_heading_line(line: str) -> bool:
    """Structural heading guess used when no font information is available."""
    text = (line or "").strip()
    if not text or len(text) > 140 or len(text.split()) > 18:
        return False
    if text.endswith((",", ";", ":", "\u2014")):
        return False
    if _NUM_HEADING_RE.match(text) and not text.endswith("."):
        return True
    if _CAPS_RE.match(text) and re.search(r"[A-Z]", text) and not text.endswith("."):
        return True
    if _HEADING_WORD_RE.match(text) and len(text) < 100 and (
        not text.endswith(".") or len(text.split()) <= 5
    ):
        return True
    if re.match(r"^\s*(?:[ivxlcdm]+|[A-Z])\.\s+\S", text) and len(text) < 80:
        return True
    return False


def heading_section_number(heading: str | None) -> str:
    """``"4. Liability"`` -> ``"4"``; ``"2.1 Definitions"`` -> ``"2.1"``; else ``""``."""
    text = (heading or "").strip()
    m = re.match(r"^(\d{1,3}(?:\.\d{1,3})*)\.?\s+\S", text)
    if m:
        return m.group(1)
    m = re.match(r"(?i)^section\s+(\d+[A-Za-z]?)", text)
    return m.group(1) if m else ""


def protected_spans(text: str) -> list[tuple[int, int]]:
    """Character ranges a chunk boundary must never be placed inside."""
    spans = [(h.char_start, h.char_end) for h in find_locators(text)]
    # balanced parentheses: sub-clause chains such as 2(1)(b), bracketed short cites
    stack: list[int] = []
    for i, ch in enumerate(text):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            start = stack.pop()
            if i - start <= 80:
                spans.append((start, i + 1))
    # abbreviations ("v.", "No.", "para.") are not sentence ends
    for m in _ABBREV_RE.finditer(text):
        core = m.group(1).lower()
        if core in _ABBREVIATIONS or len(core) == 1:
            spans.append((m.start(1), m.start(1) + len(m.group(1)) + 1))
    for m in _INITIAL_PAIR_RE.finditer(text):
        spans.append((m.start(), m.end()))
    return _merge_spans(spans)


def _merge_spans(spans: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    clean = sorted({(a, b) for a, b in spans if b > a})
    out: list[list[int]] = []
    for a, b in clean:
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _span_protected(a: int, b: int, protected: Sequence[tuple[int, int]]) -> bool:
    return any(pa <= a and b <= pb for pa, pb in protected)


# ------------------------------------------------------------------ sentence split

_TERMINATORS = ".!?\u2026\u201d\u2019"
_SENT_BREAK = re.compile(rf"(?<=[{_TERMINATORS}])(?=\s|\u00b6|\Z)")


def sentence_units(text: str, protected: Sequence[tuple[int, int]] | None = None) -> list[tuple[int, int]]:
    """Contiguous ``(start, end)`` ranges, one per sentence-ish unit.

    The ranges tile the whole string (no character is dropped), which is what lets
    :func:`chunk_text` slice verbatim text out of the original.
    """
    if not text:
        return []
    protected = list(protected) if protected is not None else protected_spans(text)
    cuts = [0]
    for m in _SENT_BREAK.finditer(text):
        pos = m.start()
        if pos <= 0:
            continue
        if any(pa < pos < pb or (pa < pos <= pb) for pa, pb in protected):
            continue
        if not text[:pos].rstrip()[-1:] or text[:pos].rstrip()[-1] not in _TERMINATORS:
            continue
        if _span_protected(cuts[-1], pos, protected):
            continue
        cuts.append(pos)
    cuts.append(len(text))
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b > a]


def split_long_unit(
    text: str, start: int, end: int, max_chars: int, protected: Sequence[tuple[int, int]]
) -> list[tuple[int, int]]:
    """Break an over-long unit at a clause boundary that is not inside a citation."""
    pieces: list[tuple[int, int]] = []
    cursor = start
    while end - cursor > max_chars:
        window_end = min(end, cursor + max_chars)
        floor = cursor + max(16, min(max_chars // 3, max_chars - 1))
        best = -1
        for sep in ("; ", ". ", ", ", "\n", " "):
            idx = text.rfind(sep, floor, window_end)
            if idx == -1:
                continue
            candidate = (cursor, idx + len(sep))
            if not any(pa < candidate[1] < pb for pa, pb in protected):
                best = candidate[1]
                break
        if best == -1:
            # No safe break inside the window: take the first boundary *after* it so the
            # citation stays whole even if this chunk overshoots max_chars.
            nxt = text.find(" ", window_end)
            best = end if nxt == -1 else nxt + 1
        pieces.append((cursor, best))
        cursor = best
    if cursor < end:
        pieces.append((cursor, end))
    return pieces


# ------------------------------------------------------------------------ chunks


@dataclass
class Chunk:
    """One verbatim, addressable slice of a document."""

    text: str
    ordinal: int = 0
    page: int | None = None
    section: str = ""
    heading: str = ""
    locator: str = ""
    char_start: int | None = None
    char_end: int | None = None
    extractor: str = ""
    para: int | None = None

    @property
    def pinpoint(self) -> str:
        return format_locator(self)

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "ordinal": self.ordinal,
            "page": self.page,
            "section": self.section,
            "heading": self.heading,
            "locator": self.locator,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "extractor": self.extractor,
            "pinpoint": self.pinpoint,
        }


def chunk_text(
    text: str,
    max_chars: int = 1200,
    overlap: int = 120,
    *,
    extractor: str = "chunker",
    page: int | None = None,
    heading: str = "",
    section: str = "",
    para: int | None = None,
    locator: str | None = None,
) -> list[Chunk]:
    """Pack ``text`` into <= ``max_chars`` chunks, never splitting a citation.

    ``overlap`` characters of the previous chunk are repeated at the start of the next
    one (snapped back to a sentence boundary) so a search hit near an edge still reads
    as a complete thought. Because of that overlap the char ranges are *not* disjoint;
    each one is still individually verbatim.
    """
    body = text or ""
    limit = max(64, int(max_chars))
    if len(body) <= limit:
        trimmed, a, b = _trim_slice(body, 0, len(body))
        if not trimmed:
            return []
        return [
            Chunk(
                text=trimmed, ordinal=0, page=page, heading=heading, section=section,
                para=para, char_start=a, char_end=b, extractor=extractor,
                locator=locator if locator is not None
                else build_locator(p=page, para=para, sec=section, heading=heading),
            )
        ]
    overlap = max(0, min(int(overlap), limit // 3))
    protected = protected_spans(body)
    units = sentence_units(body, protected) or [(0, len(body))]
    exploded: list[tuple[int, int]] = []
    for a, b in units:
        if b - a > limit:
            exploded.extend(split_long_unit(body, a, b, limit, protected))
        else:
            exploded.append((a, b))
    ranges: list[tuple[int, int]] = []
    cur_start, cur_end = exploded[0]
    for a, b in exploded[1:]:
        if (b - cur_start) > limit:
            ranges.append((cur_start, cur_end))
            start = cur_end
            if overlap:
                target = max(cur_start + 1, cur_end - overlap)
                snapped = [u for u in (e[0] for e in exploded) if cur_start < u <= target]
                if snapped:
                    start = min(max(snapped), b - 1)
            cur_start, cur_end = min(start, b), b
        else:
            cur_end = b
    ranges.append((cur_start, cur_end))
    out: list[Chunk] = []
    for a, b in ranges:
        trimmed, s, e = _trim_slice(body, a, b)
        if not trimmed:
            continue
        base = (locator if locator is not None
                else build_locator(p=page, para=para, sec=section, heading=heading))
        out.append(
            Chunk(
                text=trimmed, ordinal=len(out), page=page, heading=heading,
                section=section, para=para, char_start=s, char_end=e, extractor=extractor,
                locator=build_locator(**parse_locator(base), part=len(out) + 1)
                if len(ranges) > 1 else base,
            )
        )
    return out


def _trim_slice(body: str, a: int, b: int) -> tuple[str, int, int]:
    """Strip surrounding whitespace and shift offsets so the slice still matches."""
    chunk = body[a:b]
    stripped = chunk.strip()
    if not stripped:
        return "", a, a
    start = a + (len(chunk) - len(chunk.lstrip()))
    return stripped, start, start + len(stripped)


# ----------------------------------------------------------------------- locator

LOCATOR_KEYS = ("p", "para", "sec", "heading", "line", "table", "row", "part", "rec", "col")
_LOCATOR_MAX = 96


def build_locator(**parts: Any) -> str:
    """Compact machine locator, e.g. ``p:12|para:3`` or ``heading:4. Liability|para:7``.

    Unknown keys are ignored rather than guessed at, so a caller cannot silently invent
    an address a reviewer cannot resolve. Values are clipped so the string always fits
    the ``document_chunks.locator`` column.
    """
    bits: list[str] = []
    for key in LOCATOR_KEYS:
        if key not in parts:
            continue
        value = parts[key]
        if value is None or value == "":
            continue
        text = str(value).strip().replace("|", "/").replace("\n", " ")
        cap = 44 if key == "heading" else 24
        if len(text) > cap:
            text = text[: cap - 1].rstrip() + "\u2026"
        bits.append(f"{key}:{text}")
    return ("|".join(bits))[:_LOCATOR_MAX]


def parse_locator(locator: str | None) -> dict[str, str]:
    """Inverse of :func:`build_locator` (values stay strings)."""
    out: dict[str, str] = {}
    for bit in (locator or "").split("|"):
        if not bit or ":" not in bit:
            continue
        key, _sep, value = bit.partition(":")
        if key in LOCATOR_KEYS and value:
            out[key] = value
    return out


def _attr(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def format_locator(chunk: Any) -> str:
    """Render a human-citable pinpoint: ``p. 12 ¶ 3`` / ``heading "4. Liability", para 7``.

    Accepts a :class:`Chunk`, a ``document_chunks`` ORM row, or a plain dict using the
    same column names. Falls back to the stored locator string, then to the ordinal, so
    the result is never an empty, unquotable address.
    """
    parts = parse_locator(_attr(chunk, "locator", ""))
    page = _int_or_none(parts.get("p")) or _int_or_none(_attr(chunk, "page"))
    para = _int_or_none(parts.get("para"))
    heading = (parts.get("heading") or _str_or_empty(_attr(chunk, "heading"))).strip()
    section = (parts.get("sec") or _str_or_empty(_attr(chunk, "section"))).strip()
    table = parts.get("table")
    row = _int_or_none(parts.get("row"))
    line = _int_or_none(parts.get("line"))
    record = _int_or_none(parts.get("rec"))
    part = _int_or_none(parts.get("part"))

    details: list[str] = []
    if section:
        details.append(f"section {section}")
    if heading:
        details.append(f'heading "{_clip(heading, 60)}"')
    if table:
        details.append(f"table {table}" + (f", row {row}" if row else ""))
    if line:
        details.append(f"line {line}")
    if record:
        details.append(f"record {record}")

    marker = ""
    if para:
        marker = f"¶ {para}" if page else f"para {para}"
    if part:
        marker = (marker + ", " if marker else "") + f"pt {part}"
    if marker:
        details.append(marker)

    head = f"p. {page}" if page else ""
    tail = ", ".join(d for d in details if d)
    if head and tail:
        return f"{head} {tail}" if tail.startswith("¶") else f"{head}, {tail}"
    if head:
        return head
    if tail:
        return tail
    raw = (_str_or_empty(_attr(chunk, "locator"))).strip()
    if raw:
        return raw
    ordinal = _attr(chunk, "ordinal")
    return f"chunk {_int_or_none(ordinal) + 1}" if _int_or_none(ordinal) is not None else ""


def _int_or_none(value: Any) -> int | None:
    try:
        text = str(value).strip()
        if not text:
            return None
        match = re.search(r"-?\d+", text)
        return int(match.group(0)) if match else None
    except (TypeError, ValueError):
        return None


def _str_or_empty(value: Any) -> str:
    return "" if value is None else str(value)


def _clip(value: str, limit: int) -> str:
    value = (value or "").strip()
    return value if len(value) <= limit else value[: max(1, limit - 1)].rstrip() + "\u2026"


__all__ = [
    "Chunk",
    "LocatorHit",
    "build_locator",
    "chunk_text",
    "find_locators",
    "format_locator",
    "heading_section_number",
    "looks_like_heading_line",
    "parse_locator",
    "protected_spans",
    "sentence_units",
    "tidy_text",
]
