"""Word export.

python-docx can create headings, runs, styles and lists — but it cannot create real
Word footnotes (footnote parts are not part of its public API). Rather than pretend,
the export writes numbered **endnotes** in a clearly labelled "Notes" section and
returns a `formatting_note` saying so, because a journal that asked for footnotes has
to be told that a conversion step remains.
"""
from __future__ import annotations

from pathlib import Path

from legalresearch.manuscript.mdparse import Node, inline_runs, parse_blocks

FORMATTING_NOTE = (
    "Citations are exported as numbered ENDNOTES in the 'Notes' section, not as Word "
    "footnotes: the DOCX writer cannot create real footnote parts. Select the Notes "
    "section in Word and use References ▸ Convert to Footnotes before submission."
)

STYLE_NAMES = {"i": "italic", "b": "bold", "code": "code"}


def add_markdown_runs(paragraph, text: str) -> None:
    """Write markdown inline markup as real runs, with note tokens as superscript [n]."""
    for run in inline_runs(text):
        piece = paragraph.add_run(f"[{run.text}]" if run.style == "note" else run.text)
        if run.style == "i":
            piece.italic = True
        elif run.style == "b":
            piece.bold = True
        elif run.style == "code":
            piece.font.name = "Consolas"
        elif run.style == "note":
            piece.font.superscript = True


def _add_node(doc, node: Node) -> None:
    if node.kind == "heading":
        doc.add_heading(node.text, level=min(max(node.level, 1), 6))
        return
    if node.kind == "rule":
        doc.add_paragraph("— — —")
        return
    if node.kind == "code":
        para = doc.add_paragraph()
        for line in node.lines:
            run = para.add_run(f"{line}\n")
            run.font.name = "Consolas"
            run.font.size = run.font.size or 9
        return
    style = {"bullet": "List Bullet", "numbered": "List Number"}.get(node.kind)
    para = doc.add_paragraph(style=style) if style else doc.add_paragraph()
    add_markdown_runs(para, node.text)


def write_docx(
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
    """Build the .docx at `path`; return warnings about what the file cannot do."""
    from docx import Document

    warnings: list[str] = []
    doc = Document()
    if title:
        doc.add_heading(title, level=1)
    if keywords:
        para = doc.add_paragraph()
        para.add_run("Keywords: ").bold = True
        para.add_run(", ".join(keywords))
    if abstract:
        head = doc.add_heading("Abstract", level=2)
        add_markdown_runs(doc.add_paragraph(), abstract)
        del head
    for node in parse_blocks(body_markdown):
        _add_node(doc, node)

    if notes:
        doc.add_heading("Notes", level=1)
        for note in notes:
            para = doc.add_paragraph()
            para.add_run(f"{note['n']}. ").bold = True
            add_markdown_runs(para, note["text"])
    else:
        warnings.append("no resolvable notes were found; the manuscript has no citation markers")

    if bibliography:
        doc.add_heading("Bibliography", level=1)
        for category, entries in bibliography:
            doc.add_heading(category, level=2)
            for entry in entries:
                para = doc.add_paragraph(style="List Bullet")
                add_markdown_runs(para, entry.get("text", ""))
                if entry.get("gaps"):
                    gap_para = doc.add_paragraph()
                    run = gap_para.add_run("Missing metadata: " + ", ".join(entry["gaps"]))
                    run.italic = True
                    run.font.size = run.font.size
    if closing_note:
        doc.add_heading("A note on what this document does not establish", level=2)
        for line in closing_note.split("\n"):
            if line.strip():
                doc.add_paragraph(line.strip())
    if not body_markdown.strip():
        warnings.append("the manuscript body is empty; the DOCX contains only front matter")

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    warnings.append(FORMATTING_NOTE)
    return warnings
