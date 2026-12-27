"""Plain, paginated PDF export using PyMuPDF (optional AGPL extra, never a default dependency).

This is a readable rendering, not a typeset journal submission. Citations stay as numbered
endnotes; unresolved markers remain visible. The writer states its limits: built-in fonts
cover Latin-1, so characters outside it are replaced with '?' and reported as a warning
rather than silently dropped.
"""
from __future__ import annotations

import re
from pathlib import Path

FORMATTING_NOTE = (
    "PDF is a plain paginated rendering with numbered endnotes. It carries no journal "
    "house style and does not convert notes into true footnotes; use the DOCX for that "
    "conversion before submission."
)

_MARKUP = re.compile(r"(\*\*|__|\*|_|`)")


def _plain(line: str) -> str:
    line = _MARKUP.sub("", line)
    line = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", line)
    return line.rstrip()


def _wrap(text: str, width: float, font: str, size: float, measure) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if measure(candidate, fontname=font, fontsize=size) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
        while measure(word, fontname=font, fontsize=size) > width and len(word) > 1:
            cut = max(1, int(len(word) * width / max(
                measure(word, fontname=font, fontsize=size), 1)))
            lines.append(word[:cut])
            word = word[cut:]
        current = word
    if current:
        lines.append(current)
    return lines


def write_pdf(
    path: str | Path,
    *,
    title: str = "",
    abstract: str = "",
    keywords: list[str] | None = None,
    body_markdown: str = "",
    notes: list[dict] | None = None,
    bibliography: list[tuple[str, list[dict]]] | None = None,
    closing_note: str = "",
) -> list[str]:
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - exercised only without the optional extra
        raise RuntimeError(
            "PDF export needs the optional PyMuPDF extra (AGPL). It is not installed by default; "
            "an operator who accepts the AGPL licence can install `pip install .[agpl-pdf]`. "
            "DOCX and Markdown export remain available without it."
        ) from exc

    warnings: list[str] = []
    page_width, page_height = 595.0, 842.0
    margin = 56.0
    text_width = page_width - 2 * margin
    doc = pymupdf.open()
    page = doc.new_page(width=page_width, height=page_height)
    y = margin + 12

    def new_page() -> None:
        nonlocal page, y
        page = doc.new_page(width=page_width, height=page_height)
        y = margin + 12

    def emit(text: str, *, size: float = 10.0, font: str = "helv",
             gap: float = 4.0, indent: float = 0.0) -> None:
        nonlocal y
        safe = text
        try:
            safe.encode("latin-1")
        except UnicodeEncodeError:
            safe = safe.encode("latin-1", "replace").decode("latin-1")
            if not any("Non-Latin characters" in item for item in warnings):
                warnings.append("Non-Latin characters were replaced with '?' in the PDF "
                                "because the built-in font is Latin-1")
        for line in _wrap(_plain(safe), text_width - indent, font, size,
                          pymupdf.get_text_length):
            if y + size > page_height - margin:
                new_page()
            page.insert_text((margin + indent, y), line, fontsize=size, fontname=font)
            y += size * 1.4
        y += gap

    if title:
        emit(title, size=16, font="hebo", gap=10)
    if keywords:
        emit("Keywords: " + ", ".join(keywords), size=9, gap=8)
    if abstract:
        emit("Abstract", size=12, font="hebo", gap=6)
        emit(abstract, gap=12)
    in_code = False
    for raw in (body_markdown or "").splitlines():
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if not stripped:
            y += 6
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading and not in_code:
            level = len(heading.group(1))
            emit(heading.group(2), size=14 if level <= 2 else 11.5,
                 font="hebo", gap=5)
        elif stripped.startswith(("- ", "* ")):
            emit("- " + stripped[2:], gap=2, indent=12)
        else:
            emit(stripped, gap=2)
    if notes:
        emit("Notes", size=12, font="hebo", gap=6)
        for note in notes:
            number = note.get("n") or note.get("number") or note.get("index") or ""
            text = str(note.get("text") or note.get("citation") or "").strip()
            emit(f"{number}. {text}".strip(), size=9, gap=2)
    if bibliography:
        emit("Bibliography", size=12, font="hebo", gap=6)
        for category, items in bibliography:
            emit(category, size=10, font="hebo", gap=3)
            for item in items:
                emit("- " + str(item.get("text") or ""), size=9, gap=1, indent=10)
    if closing_note:
        emit(closing_note, size=8, gap=2)
    doc.save(str(path))
    doc.close()
    return warnings
