"""Markdown reading for the export writers.

The manuscript body is markdown, so the exporters need three things from it: block
structure (headings, lists, paragraphs), inline runs (italic/bold/code plus the note
tokens inserted by `legalresearch.manuscript.references`), and a plain-text view. No
external markdown library is used and nothing here writes files.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from legalresearch.domain.normalise import clean_ws

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET_RE = re.compile(r"^\s*[-*+]\s+(.*)$")
NUMBERED_RE = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
RULE_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
NOTE_TOKEN_RE = re.compile(r"\[\[NOTE:(\d+)\]\]")
CODE_FENCE_RE = re.compile(r"^\s*```")

_TOKEN_SPLIT = re.compile(r"(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`|\[\[NOTE:\d+\]\])")


@dataclass
class Node:
    """One markdown block."""

    kind: str                      # heading | paragraph | bullet | numbered | rule | code
    text: str = ""
    level: int = 0
    ordinal: str = ""
    lines: list[str] = field(default_factory=list)


@dataclass
class Run:
    """One inline span: style is '', 'i', 'b', 'code' or 'note'."""

    text: str
    style: str = ""


def parse_blocks(markdown: str) -> list[Node]:
    """Split markdown into blocks, keeping fenced code intact."""
    nodes: list[Node] = []
    paragraph: list[str] = []
    fence: list[str] = []
    in_fence = False

    def flush() -> None:
        if paragraph:
            nodes.append(Node("paragraph", clean_ws(" ".join(paragraph))))
            paragraph.clear()

    for raw in (markdown or "").replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        if CODE_FENCE_RE.match(line):
            if in_fence:
                nodes.append(Node("code", lines=list(fence)))
                fence = []
                in_fence = False
            else:
                flush()
                in_fence = True
            continue
        if in_fence:
            fence.append(raw)
            continue
        if not line.strip():
            flush()
            continue
        heading = HEADING_RE.match(line)
        if heading:
            flush()
            nodes.append(Node("heading", heading.group(2).strip(), level=len(heading.group(1))))
            continue
        if RULE_RE.match(line):
            flush()
            nodes.append(Node("rule"))
            continue
        bullet = BULLET_RE.match(line)
        if bullet:
            flush()
            nodes.append(Node("bullet", bullet.group(1).strip()))
            continue
        numbered = NUMBERED_RE.match(line)
        if numbered:
            flush()
            nodes.append(Node("numbered", numbered.group(2).strip(), ordinal=numbered.group(1)))
            continue
        paragraph.append(line)
    flush()
    if in_fence and fence:
        nodes.append(Node("code", lines=fence))
    return nodes


def inline_runs(text: str) -> list[Run]:
    """Turn markdown inline markup into styled runs, including `[[NOTE:n]]` tokens."""
    runs: list[Run] = []
    for piece in _TOKEN_SPLIT.split(clean_ws(text)):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**"):
            runs.append(Run(piece[2:-2], "b"))
        elif piece.startswith("*") and piece.endswith("*") and len(piece) > 2:
            runs.append(Run(piece[1:-1], "i"))
        elif piece.startswith("`") and piece.endswith("`"):
            runs.append(Run(piece[1:-1], "code"))
        elif piece.startswith("[[NOTE:"):
            runs.append(Run(NOTE_TOKEN_RE.match(piece).group(1), "note"))
        else:
            runs.append(Run(piece))
    return runs


def plain_text(text: str) -> str:
    """Markdown-light string with markup removed, note numbers kept as [n]."""
    out = NOTE_TOKEN_RE.sub(lambda m: f"[{m.group(1)}]", text or "")
    out = re.sub(r"\*\*([^*]+)\*\*", r"\1", out)
    out = re.sub(r"\*([^*]+)\*", r"\1", out)
    out = out.replace("`", "")
    return clean_ws(out)


def as_markdown(markdown: str) -> str:
    """The body with note tokens rendered as markdown footnote references."""
    return NOTE_TOKEN_RE.sub(lambda m: f"[^{m.group(1)}]", markdown or "")


def strip_inline_markup(text: str) -> str:
    return plain_text(text)


def html_escape(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def inline_html(text: str, note_href: str = "note-{}") -> str:
    """Inline markdown → HTML with real `<em>`/`<strong>` and linked note superters."""
    parts: list[str] = []
    for run in inline_runs(text):
        if run.style == "i":
            parts.append(f"<em>{html_escape(run.text)}</em>")
        elif run.style == "b":
            parts.append(f"<strong>{html_escape(run.text)}</strong>")
        elif run.style == "code":
            parts.append(f"<code>{html_escape(run.text)}</code>")
        elif run.style == "note":
            href = note_href.format(run.text)
            parts.append(f'<sup class="note-ref" id="ref-{run.text}"><a href="#{href}">[{run.text}]</a></sup>')
        else:
            parts.append(html_escape(run.text))
    return "".join(parts)


def heading_id(text: str, taken: set[str]) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", plain_text(text).lower()).strip("-") or "section"
    base, n = slug, 2
    while slug in taken:
        slug = f"{base}-{n}"
        n += 1
    taken.add(slug)
    return slug


def count_words(text: str) -> int:
    return len(plain_text(NOTE_TOKEN_RE.sub(" ", text or "")).split())
