"""Manuscript text parsing: citation markers, footnote mappings, citation blocks.

The drafting stage writes inline claim markers of the form `[[CLM-0007]]`, optionally
with a pinpoint (`[[CLM-0007|para 12]]`). Footnote-style markers (`[^3]` resolved by a
`[^3]: CLM-0007 ...` definition) are also understood, because a human editor tends to
convert the inline form into real footnotes and the checker has to keep up.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from legalresearch.domain.normalise import clean_ws

CLAIM_CODE_RE = re.compile(r"\bCLM-(\d{2,6})\b", re.IGNORECASE)
SOURCE_CODE_RE = re.compile(r"\bSRC-([0-9A-Za-z]{2,8})\b", re.IGNORECASE)
INLINE_MARKER_RE = re.compile(r"\[\[\s*(CLM-\d{2,6}|SRC-[0-9A-Za-z]{2,8})\s*(?:[:|]([^\]]*))?\]\]", re.IGNORECASE)
FOOTNOTE_REF_RE = re.compile(r"\[\^([^\]\[]+)\](?!:)")
FOOTNOTE_DEF_RE = re.compile(r"^[ \t]*\[\^([^\]\[]+)\]:[ \t]?(.*)$", re.MULTILINE)

# Strings that show the writer knows an instrument is not (or no longer) operative.
FORCE_HEDGES = (
    "not yet in force", "not yet commenced", "has not been brought into force",
    "no commencement", "upon commencement", "once notified", "when notified",
    "after commencement", "awaiting", "prospective", "would apply", "if and when",
    "partially notified", "not notified", "commencement order", "commencement notification",
)
REPEAL_HEDGES = (
    "repeal", "repealed", "supersede", "superseded", "stood repealed", "replaced by",
    "no longer in force", "recalled", "withdrawn", "expired", "lapsed", "set aside",
    "struck down", "before amendment", "prior to", "formerly", "historic",
)


@dataclass
class Marker:
    """One citation the manuscript makes, and where it is."""

    target: str                 # claim code (CLM-nnnn) or source code (SRC-nnnn)
    kind: str                   # "claim" | "source"
    marker: str                 # "inline" | "footnote" | "bare"
    location: str               # human-readable position, e.g. "line 14"
    pinpoint: str = ""
    footnote_label: str = ""
    context: str = ""           # surrounding text, for issue reporting


@dataclass
class Block:
    """A paragraph-shaped unit of the manuscript used for proximity checks."""

    text: str
    location: str
    kind: str = "paragraph"     # paragraph | footnote | heading | list


def normalize_claim_code(raw: str) -> str:
    match = CLAIM_CODE_RE.search(clean_ws(raw) or "")
    if match:
        return f"CLM-{int(match.group(1)):04d}"
    text = clean_ws(raw).upper()
    return text if text.startswith("CLM-") else ""


def normalize_source_code(raw: str) -> str:
    match = SOURCE_CODE_RE.search(clean_ws(raw) or "")
    return f"SRC-{match.group(1)}" if match else ""


def footnote_definitions(markdown: str) -> dict[str, str]:
    return {clean_ws(label): clean_ws(body) for label, body in FOOTNOTE_DEF_RE.findall(markdown or "")}


def blocks(markdown: str) -> list[Block]:
    """Split markdown into proximity blocks; footnote definitions stay whole."""
    text = (markdown or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[Block] = []
    buffer: list[str] = []
    start = 1

    def flush() -> None:
        nonlocal buffer, start
        body = "\n".join(buffer).strip("\n")
        if clean_ws(body):
            stripped = body.lstrip()
            kind = "footnote" if stripped.startswith("[^") else (
                "heading" if stripped.startswith("#") else
                "list" if re.match(r"^([-*+]|\d+\.)\s", stripped) else "paragraph"
            )
            out.append(Block(clean_ws(body), f"line {start}", kind))
        buffer = []

    for number, line in enumerate(text.split("\n"), start=1):
        if not clean_ws(line):
            if buffer:
                flush()
                start = number + 1
            else:
                start = number + 1
            continue
        if not buffer:
            start = number
        buffer.append(line)
    if buffer:
        flush()
    return out


def extract_markers(markdown: str, blocks_: list[Block] | None = None) -> list[Marker]:
    """Every claim/source citation in the manuscript, inline or via footnotes."""
    text = markdown or ""
    blocks_ = blocks_ if blocks_ is not None else blocks(text)
    defs = footnote_definitions(text)
    markers: list[Marker] = []

    for match in INLINE_MARKER_RE.finditer(text):
        raw, pinpoint = match.group(1), clean_ws(match.group(2) or "")
        is_claim = raw.upper().startswith("CLM")
        markers.append(Marker(
            target=normalize_claim_code(raw) if is_claim else normalize_source_code(raw),
            kind="claim" if is_claim else "source",
            marker="inline", location=_locate(text, match.start()),
            pinpoint=pinpoint, context=_context(text, match.start()),
        ))

    used_labels: set[str] = set()
    for match in FOOTNOTE_REF_RE.finditer(text):
        label = clean_ws(match.group(1))
        used_labels.add(label.lower())
        body = defs.get(label) or defs.get(label.lower()) or ""
        if not body:
            markers.append(Marker(target="", kind="claim", marker="footnote",
                                  location=_locate(text, match.start()),
                                  footnote_label=label, context=f"footnote [^{label}] has no definition"))
            continue
        claim = CLAIM_CODE_RE.search(body)
        source = SOURCE_CODE_RE.search(body)
        target = normalize_claim_code(claim.group(0)) if claim else (
            normalize_source_code(source.group(0)) if source else "")
        kind = "claim" if claim else ("source" if source else "claim")
        pinpoint = _footnote_pinpoint(body)
        markers.append(Marker(target=target, kind=kind, marker="footnote",
                              location=_locate(text, match.start()), footnote_label=label,
                              pinpoint=pinpoint, context=body[:220]))

    for block in blocks_:
        for match in CLAIM_CODE_RE.finditer(block.text):
            if _inside_marker(text, block, match.start()):
                continue
            markers.append(Marker(normalize_claim_code(match.group(0)), "claim", "bare",
                                  block.location, context=block.text[:200]))
    return [m for m in markers if m.target or m.marker == "footnote"]


def _inside_marker(text: str, block: Block, offset: int) -> bool:
    window = text[max(0, text.find(block.text) + offset - 8): text.find(block.text) + offset + 16]
    return "[[" in window or ("]]" in window and "[^" in window)


def _footnote_pinpoint(body: str) -> str:
    match = re.search(r"(?:pinpoint|para|paragraph|¶|section|s|page|p\.?)\s*[:=]?\s*([0-9][0-9A-Za-z()\-. ]{0,20})",
                      body, re.IGNORECASE)
    if match:
        return clean_ws(match.group(0))
    tail = CLAIM_CODE_RE.split(body, maxsplit=1)
    return clean_ws(tail[1])[:80] if len(tail) > 1 else ""


def _locate(text: str, index: int) -> str:
    return f"line {text.count(chr(10), 0, index) + 1}"


def _context(text: str, index: int, span: int = 90) -> str:
    return clean_ws(text[max(0, index - span): index + span])


def cited_codes(markdown: str) -> dict[str, list[Marker]]:
    """Group markers by target code for the checker's convenience."""
    grouped: dict[str, list[Marker]] = {}
    for marker in extract_markers(markdown):
        if marker.target:
            grouped.setdefault(marker.target, []).append(marker)
    return grouped


# Prose that starts a sentence one or two words before the first party ("In Sharma v
# Union of India"). These lead-ins are not part of the cause title.
_CASE_LEADIN = re.compile(
    r"^((?:in|on|by|see|also|cf|the|and|but|or|of|at|para|paras|paragraph|where|when|"
    r"before|after|held)\s+)+",
    re.IGNORECASE,
)


def case_name_candidates(markdown: str) -> list[tuple[str, str]]:
    """`X v Y` phrases written in the manuscript, with their location."""
    pattern = re.compile(
        r"([A-Z\u0900-\u097F][\w&.'’\-\u0900-\u097F ]{2,70}?"
        r"\s+(?:v\.?|vs\.?|versus)\s+[A-Z\u0900-\u097F][\w&.'’\-\u0900-\u097F ]{1,60})"
    )
    out: list[tuple[str, str]] = []
    for match in pattern.finditer(markdown or ""):
        # A sentence often starts one or two words before the first party; the checker
        # compares against the register, so those lead-in words are dropped here.
        name = _CASE_LEADIN.sub("", clean_ws(match.group(1))).strip()
        if name:
            out.append((name, _locate(markdown or "", match.start())))
    return out
