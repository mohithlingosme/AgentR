"""Document text extraction: PDF, DOCX, TXT/CSV/MD, RIS and BibTeX -> ``document_chunks``.

One entry point, :func:`extract_document`, dispatches on the stored file's extension and
always returns an :class:`ExtractionResult` -- including for a corrupt, encrypted,
scanned or unsupported file, which is recorded as ``extraction_status`` plus
``extraction_error`` instead of raising into the caller's face.

Addressability is the whole point of this layer:

* **PDF** pages are real (``pymupdf`` per page, 1-based ``page`` numbers) and a chunk's
  locator renders to ``p. 12 ¶ 3``. Font size and weight spot heading lines. A page that
  carries content but almost no text is reported as ``LIKELY_SCANNED`` with
  ``ocr_recommended=True``. **No OCR is attempted** -- there is no OCR dependency in this
  project, so a scanned document is flagged for the researcher instead of inventing text.
* **DOCX** has no reliable page model (the format stores no page breaks; Word computes
  them at view time), so ``page`` stays ``NULL`` and the address is ``para:123`` /
  ``heading:4. Liability``. Emitting a page number here would be a fabricated pinpoint.
* **TXT/MD** chunk on blank-line paragraphs, **CSV** on records (lines).

Canonical text and verbatim quotes: every chunk satisfies
``result.full_text[char_start:char_end] == chunk.text``, where ``full_text`` is the
document linearised with whitespace tidying only (DOCX table rows are joined with
`` | `` because that is the only way a grid becomes text; cell content itself is
untouched). Nothing is spell-corrected or paraphrased, and the stored source file is only
ever read -- extraction never writes back to it.
"""
from __future__ import annotations

import io
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from legalresearch.extraction.chunking import (
    Chunk, build_locator, chunk_text, format_locator, heading_section_number,
    looks_like_heading_line, parse_locator, tidy_text,
)
from legalresearch.extraction.isolated import run_isolated
from legalresearch.extraction.safe_files import (
    docx_active_content, extraction_limits, sniff_kind, upload_root, validate_upload,
)

STATUS_EXTRACTED = "EXTRACTED"
STATUS_PARTIAL = "EXTRACTED_PARTIAL"
STATUS_FAILED = "FAILED"
STATUS_PENDING = "PENDING"

QUALITY_TEXT = "TEXT"
QUALITY_SCANNED = "LIKELY_SCANNED"
QUALITY_MIXED = "MIXED"
QUALITY_EMPTY = "EMPTY"
QUALITY_UNKNOWN = "UNKNOWN"

# A page with content but fewer characters than this is scan-like, not text-like.
THIN_PAGE_CHARS = 40
MIN_ALPHA_DENSITY = 0.30
PDF_MAX_CHARS = 1400
DOCX_MAX_CHARS = 1400
TEXT_MAX_CHARS = 1400
TEXT_OVERLAP = 120
RECORDS_MAX_CHARS = 6000
CHUNK_BATCH = 200

_WS_RUN_RE = re.compile(r"\s+")

try:  # pragma: no cover - availability is environmental
    import pymupdf
except Exception:  # pragma: no cover
    pymupdf = None  # type: ignore[assignment]

try:  # pragma: no cover - availability is environmental
    import docx as _docx
    from docx.table import Table as _DocxTable
except Exception:  # pragma: no cover
    _docx = None  # type: ignore[assignment]
    _DocxTable = None  # type: ignore[assignment]


@dataclass
class _Payload:
    """Internal extraction outcome, before it is written to the ``documents`` row."""

    status: str = STATUS_EXTRACTED
    extractor: str = ""
    chunks: list[Chunk] = field(default_factory=list)
    full_text: str = ""
    page_count: int | None = None
    word_count: int = 0
    text_quality: str = QUALITY_UNKNOWN
    ocr_recommended: bool = False
    is_encrypted: bool = False
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    records: list[dict] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def verify_verbatim(self) -> list[str]:
        """Check the layer's promise: every chunk is an unaltered slice of ``full_text``.

        Returns one string per offending chunk, so an empty list means nothing was
        reworded, spell-corrected or paraphrased between the source and the chunk. A
        chunk whose recorded offsets match its text passes outright; otherwise the text
        has to appear in the canonical body, either byte-exact or after whitespace runs
        are collapsed (linearising a DOCX table can add a space, never a word).
        """
        body = self.full_text or ""
        squeezed = _WS_RUN_RE.sub(" ", body)
        problems: list[str] = []
        for chunk in self.chunks:
            text = chunk.text or ""
            ref = f"chunk {chunk.ordinal} ({chunk.locator or chunk.extractor or 'no locator'})"
            if not text:
                problems.append(f"{ref}: empty text")
                continue
            if (
                chunk.char_start is not None
                and chunk.char_end is not None
                and body[chunk.char_start : chunk.char_end] == text
            ):
                continue
            if text in body:
                continue
            if _WS_RUN_RE.sub(" ", text) in squeezed:
                continue
            problems.append(f"{ref}: not a verbatim slice of full_text")
        return problems


@dataclass
class ExtractionResult:
    """What :func:`extract_document` reports back (mirrors the persisted state)."""

    document_id: int | None
    status: str
    chunks: list[Chunk] = field(default_factory=list)
    extractor: str = ""
    page_count: int | None = None
    word_count: int = 0
    chunk_count: int = 0
    text_quality: str = QUALITY_UNKNOWN
    ocr_recommended: bool = False
    is_encrypted: bool = False
    error: str = ""
    warnings: list[str] = field(default_factory=list)
    records: list[dict] = field(default_factory=list)
    full_text: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == STATUS_EXTRACTED

    def locators(self) -> list[str]:
        return [format_locator(chunk) for chunk in self.chunks]

    def verify_verbatim(self) -> list[str]:
        """Return problem descriptions for chunks that are not exact slices."""
        problems: list[str] = []
        for chunk in self.chunks:
            if chunk.char_start is None or chunk.char_end is None:
                problems.append(f"chunk {chunk.ordinal}: no offsets")
            elif self.full_text[chunk.char_start:chunk.char_end] != chunk.text:
                problems.append(f"chunk {chunk.ordinal}: text != full_text[start:end]")
        return problems

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "status": self.status,
            "extractor": self.extractor,
            "page_count": self.page_count,
            "word_count": self.word_count,
            "chunk_count": self.chunk_count,
            "text_quality": self.text_quality,
            "ocr_recommended": self.ocr_recommended,
            "is_encrypted": self.is_encrypted,
            "error": self.error,
            "warnings": list(self.warnings),
            "records": len(self.records),
        }


# ------------------------------------------------------------------ dispatch entry


def payload_to_dict(payload: _Payload) -> dict[str, Any]:
    """Wire form of an internal payload (JSON-safe; chunks keep ``para``)."""
    chunks = []
    for chunk in payload.chunks:
        item = chunk.as_dict()
        item["para"] = chunk.para
        chunks.append(item)
    return {
        "status": payload.status,
        "extractor": payload.extractor,
        "chunks": chunks,
        "full_text": payload.full_text,
        "page_count": payload.page_count,
        "word_count": payload.word_count,
        "text_quality": payload.text_quality,
        "ocr_recommended": payload.ocr_recommended,
        "is_encrypted": payload.is_encrypted,
        "error": payload.error,
        "warnings": list(payload.warnings),
        "records": list(payload.records),
        "meta": dict(payload.meta),
    }


def payload_from_dict(wire: dict[str, Any]) -> _Payload:
    """Rebuild a payload from the wire form produced inside the isolated worker."""
    payload = _Payload(
        status=str(wire.get("status") or STATUS_FAILED),
        extractor=str(wire.get("extractor") or ""),
        full_text=str(wire.get("full_text") or ""),
        page_count=wire.get("page_count"),
        word_count=int(wire.get("word_count") or 0),
        text_quality=str(wire.get("text_quality") or QUALITY_UNKNOWN),
        ocr_recommended=bool(wire.get("ocr_recommended")),
        is_encrypted=bool(wire.get("is_encrypted")),
        error=str(wire.get("error") or ""),
        warnings=[str(item) for item in (wire.get("warnings") or [])],
        records=list(wire.get("records") or []),
        meta=dict(wire.get("meta") or {}),
    )
    for item in wire.get("chunks") or []:
        if not isinstance(item, dict):
            continue
        payload.chunks.append(Chunk(
            text=str(item.get("text") or ""),
            ordinal=int(item.get("ordinal") or 0),
            page=item.get("page"),
            section=str(item.get("section") or ""),
            heading=str(item.get("heading") or ""),
            locator=str(item.get("locator") or ""),
            char_start=item.get("char_start"),
            char_end=item.get("char_end"),
            extractor=str(item.get("extractor") or ""),
            para=item.get("para"),
        ))
    return payload


def extract_payload(data: bytes, extension: str, *, name: str = "") -> _Payload:
    """Extract from raw bytes under bounded execution. Never raises."""
    ext = (extension or Path(str(name or "")).suffix or "").lower().lstrip(".")
    ext = f".{ext}" if ext else ""
    limits = extraction_limits()
    if limits.get("isolate") and ext in (".pdf", ".docx"):
        available = pymupdf is not None if ext == ".pdf" else _docx is not None
        if available:
            wire = run_isolated(bytes(data or b""), ext, name=name, limits=limits)
            return payload_from_dict(wire)
    return extract_payload_local(data, extension, name=name, limits=limits)


def extract_payload_local(data: bytes, extension: str, *, name: str = "",
                          limits: dict[str, Any] | None = None) -> _Payload:
    """In-process extraction; callers pass limits, the isolated worker runs this."""
    ext = (extension or Path(str(name or "")).suffix or "").lower().lstrip(".")
    ext = f".{ext}" if ext else ""
    limits = dict(limits or {})
    data = bytes(data or b"")
    kind = sniff_kind(data)
    if kind == "empty":
        return _Payload(
            status=STATUS_FAILED, extractor=ext.lstrip("."), text_quality=QUALITY_EMPTY,
            error="the stored file is empty (0 bytes)",
        )
    if kind == "ole":
        return _Payload(
            status=STATUS_FAILED, extractor="", text_quality=QUALITY_UNKNOWN,
            error=(
                "legacy binary Office format (OLE .doc/.rtf container) is not supported by "
                "this build; convert to .docx or PDF-with-text-layer first. Bytes preserved."
            ),
            warnings=[f"sniffed as {kind!r} but stored with extension {ext or '(none)'}"],
        )
    expected = {".pdf": "pdf", ".docx": "docx"}.get(ext)
    if expected and kind not in (expected, "unknown"):
        return _Payload(
            status=STATUS_FAILED, extractor=ext.lstrip("."), text_quality=QUALITY_UNKNOWN,
            error=(
                f"content/extension mismatch: stored as {ext} but the bytes sniff as "
                f"{kind!r}; refusing to guess an extractor"
            ),
        )
    try:
        if ext == ".pdf":
            payload = _extract_pdf(data, limits)
        elif ext == ".docx":
            payload = _extract_docx(data, limits)
        elif ext in (".txt", ".md", ".markdown", ".text"):
            payload = _extract_plain(data, mode="text", limits=limits)
        elif ext == ".csv":
            payload = _extract_plain(data, mode="csv", limits=limits)
        elif ext == ".ris":
            payload = _extract_records(data, "ris", limits=limits)
        elif ext == ".bib":
            payload = _extract_records(data, "bibtex", limits=limits)
        else:
            return _Payload(
                status=STATUS_FAILED,
                extractor="",
                text_quality=QUALITY_UNKNOWN,
                error=f"no extractor for extension {ext or '(none)'}",
            )
    except Exception as exc:  # noqa: BLE001 - a malformed file must never crash intake
        return _Payload(
            status=STATUS_FAILED,
            extractor=ext.lstrip(".") or "unknown",
            text_quality=QUALITY_UNKNOWN,
            error=f"{type(exc).__name__}: extraction failed for {ext or 'unknown'} file: {exc}",
        )
    for ordinal, chunk in enumerate(payload.chunks):  # stable, document-wide numbering
        chunk.ordinal = ordinal
    payload.meta.setdefault("extension", ext)
    return payload


# ----------------------------------------------------------------------------- PDF


@dataclass
class _Line:
    text: str
    size: float
    bold: bool
    top: float
    bottom: float
    block: int = -1

    @property
    def height(self) -> float:
        return max(1.0, self.bottom - self.top)


class _Group:
    """A paragraph reconstructed from a page's lines."""

    __slots__ = ("text", "heading", "section")

    def __init__(self, text: str, heading: str = "", section: str = ""):
        self.text = text
        self.heading = heading
        self.section = section


def _extract_pdf(data: bytes, limits: dict[str, Any] | None = None) -> _Payload:
    if pymupdf is None:  # pragma: no cover - reached only without the optional agpl-pdf extra
        return _Payload(
            status=STATUS_FAILED, extractor="pymupdf", text_quality=QUALITY_UNKNOWN,
            error="pymupdf is not importable, so PDF text cannot be extracted",
        )
    limits = dict(limits or {})
    max_pages = int(limits.get("pdf_max_pages", 2000) or 0)
    max_objects = int(limits.get("pdf_max_objects", 200000) or 0)
    time_limit = max(0.05, float(limits.get("time_limit_s", 30.0) or 30.0))
    max_chars = int(limits.get("max_text_chars", 25_000_000) or 0)
    deadline = time.monotonic() + time_limit
    try:
        doc = pymupdf.open(stream=bytes(data), filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        return _Payload(
            status=STATUS_FAILED, extractor="pymupdf", text_quality=QUALITY_UNKNOWN,
            error=f"PDF could not be opened: {type(exc).__name__}: {exc}",
        )
    payload = _Payload(extractor="pymupdf")
    try:
        try:
            needs_pass = bool(getattr(doc, "needs_pass", 0))
            encrypted = bool(getattr(doc, "is_encrypted", False))
        except Exception:  # noqa: BLE001
            needs_pass, encrypted = False, True
        if needs_pass or encrypted:
            # Checked before any page access: get_text() raises on a locked document.
            payload.status = STATUS_FAILED
            payload.is_encrypted = True
            payload.text_quality = QUALITY_UNKNOWN
            payload.page_count = _safe_page_count(doc)
            payload.error = (
                "PDF is password-protected (encrypted); no text was extracted. Supply the "
                "document password or an unprotected copy -- passwords are never stored."
            )
            payload.warnings.append("encrypted PDF: original bytes preserved, extraction skipped")
            payload.meta = {"encrypted": True, "pages_seen": payload.page_count,
                            "ocr_engine": "none (no OCR dependency installed)"}
            return payload

        try:
            object_count = int(doc.xref_length())
        except Exception:  # noqa: BLE001
            object_count = 0
        if max_objects and object_count > max_objects:
            payload.status = STATUS_FAILED
            payload.text_quality = QUALITY_UNKNOWN
            payload.error = (
                f"PDF object limit exceeded: {object_count} objects, limit {max_objects}"
            )
            payload.meta = {"object_count": object_count}
            return payload

        page_count = _safe_page_count(doc)
        payload.page_count = page_count
        if not page_count:
            payload.status = STATUS_FAILED
            payload.text_quality = QUALITY_EMPTY
            payload.error = "PDF reports zero pages"
            payload.meta = {"pages": 0}
            return payload
        if max_pages and page_count > max_pages:
            payload.status = STATUS_FAILED
            payload.text_quality = QUALITY_UNKNOWN
            payload.error = (
                f"PDF page limit exceeded: {page_count} pages, limit {max_pages}"
            )
            payload.meta = {"pages": page_count, "object_count": object_count}
            return payload

        stats: list[dict[str, Any]] = []
        failed_pages: list[int] = []
        pieces: list[str] = []
        base = 0
        chars_seen = 0
        limit_hit = ""
        for number in range(1, page_count + 1):
            if time.monotonic() > deadline:
                limit_hit = (
                    f"processing time limit of {time_limit:g}s exceeded before page {number} "
                    f"of {page_count}; partial text kept"
                )
                payload.warnings.append(limit_hit)
                break
            if max_chars and chars_seen >= max_chars:
                limit_hit = (
                    f"text size limit of {max_chars} characters reached before page {number} "
                    f"of {page_count}; partial text kept"
                )
                payload.warnings.append(limit_hit)
                break
            page_text = ""
            groups: list[_Group] = []
            images = drawings = 0
            try:
                page = doc[number - 1]
                page_text = tidy_text(page.get_text("text"))
                lines = _pdf_lines(page)
                images = _safe_len(page.get_images(full=True))
                drawings = _safe_len(page.get_drawings())
                groups = _group_paragraphs(lines, page_text)
            except Exception as exc:  # noqa: BLE001
                failed_pages.append(number)
                payload.warnings.append(f"page {number}: {type(exc).__name__}: {exc}")
            stats.append({
                "page": number, "chars": len(page_text), "images": images,
                "drawings": drawings, "lines": len(groups),
            })
            # The canonical text is built from the same groups the chunks come from, so
            # chunk offsets are exact rather than "best effort".
            page_body = "\n\n".join(group.text for group in groups)
            if number > 1:
                base += 1
            pieces.append(page_body)
            chars_seen += len(page_body)
            cursor = 0
            for para_no, group in enumerate(groups, start=1):
                if not group.text.strip():
                    continue
                for chunk in chunk_text(
                    group.text, PDF_MAX_CHARS, 0, extractor="pymupdf",
                    page=number, para=para_no, heading=group.heading, section=group.section,
                ):
                    if chunk.char_start is not None:
                        chunk.char_start = base + cursor + chunk.char_start
                        chunk.char_end = base + cursor + chunk.char_end
                    payload.chunks.append(chunk)
                cursor += len(group.text) + 2
            base += len(page_body)
        payload.full_text = "\n".join(pieces)
        payload.word_count = len(payload.full_text.split())
        quality, ocr, note = _judge_quality(stats, payload.full_text)
        payload.text_quality = quality
        payload.ocr_recommended = ocr
        if note:
            payload.warnings.append(note)
        if limit_hit:
            payload.status = STATUS_PARTIAL
            payload.error = limit_hit
            if not stats:
                payload.text_quality = QUALITY_UNKNOWN
                payload.ocr_recommended = False
        elif failed_pages:
            payload.status = STATUS_PARTIAL
            payload.error = f"pages could not be read: {failed_pages[:20]}"
        elif not payload.chunks:
            # The file opened fine; there is simply nothing (or almost nothing) to read.
            # That is a partial extraction, not a failure -- OCR is what would fix it.
            payload.status = STATUS_PARTIAL
            payload.error = note or "no extractable text found in the PDF"
        payload.meta.update({
            "pages": page_count,
            "pages_seen": len(stats),
            "object_count": object_count,
            "page_char_counts": {str(s["page"]): s["chars"] for s in stats},
            "thin_pages": [
                s["page"] for s in stats
                if s["chars"] < THIN_PAGE_CHARS and (s["images"] or s["drawings"] or s["chars"])
            ],
            "ocr_engine": "none (no OCR dependency installed)",
            "offset_basis": "document",
            "page_stats": stats,
        })
        return payload
    finally:
        try:
            doc.close()
        except Exception:  # noqa: BLE001
            pass


def _safe_page_count(doc: Any) -> int:
    try:
        return int(doc.page_count)
    except Exception:  # noqa: BLE001
        return 0


def _safe_len(value: Any) -> int:
    try:
        return len(value)
    except Exception:  # noqa: BLE001
        return 0


def _pdf_lines(page: Any) -> list[_Line]:
    """Lines with font size/weight, so heading detection uses the page's own typography."""
    try:
        raw = page.get_text("dict")
    except Exception:  # noqa: BLE001
        return []
    out: list[_Line] = []
    for block_index, block in enumerate(raw.get("blocks", []) or []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []) or []:
            spans = line.get("spans", []) or []
            text = "".join(str(span.get("text", "")) for span in spans)
            if not text.strip():
                continue
            sizes = [float(span.get("size") or 0) for span in spans if span.get("size")]
            size = max(sizes) if sizes else 0.0
            bold = any(
                (int(span.get("flags", 0)) & 16)
                or "bold" in str(span.get("font", "")).lower()
                or "black" in str(span.get("font", "")).lower()
                for span in spans
            )
            bbox = line.get("bbox") or (0, 0, 0, 0)
            out.append(_Line(text.strip(), size, bold, float(bbox[1]), float(bbox[3]), block_index))
    return out


def _body_size(lines: Iterable[_Line]) -> float:
    """Dominant body font size, weighted by character count (headings must not set it)."""
    weighted: dict[float, int] = {}
    fallback: dict[float, int] = {}
    for line in lines:
        if line.size <= 0:
            continue
        key = round(line.size, 1)
        fallback[key] = fallback.get(key, 0) + 1
        if len(line.text) >= 40:
            weighted[key] = weighted.get(key, 0) + len(line.text)
    pool = weighted or fallback
    if not pool:
        return 0.0
    return max(pool.items(), key=lambda kv: kv[1])[0]


def _is_heading_line(line: _Line, body_size: float) -> bool:
    if len(line.text) > 120 or not line.text.strip() or line.text.endswith((",", ";")):
        return False
    if body_size and line.size >= body_size + max(1.0, body_size * 0.08):
        return True
    if body_size and line.bold and line.size > body_size + 0.4:
        return True
    if body_size and abs(line.size - body_size) <= 0.4 and line.bold:
        return looks_like_heading_line(line.text)
    return False


def _group_paragraphs(lines: list[_Line], page_text: str) -> list[_Group]:
    """Rebuild paragraphs from line geometry: a bigger vertical gap ends a paragraph."""
    if not lines:
        return [_Group(page_text)] if page_text.strip() else []
    body = _body_size(lines)
    groups: list[_Group] = []
    heading = ""
    section = ""
    buffer: list[_Line] = []
    previous: _Line | None = None

    def flush() -> None:
        nonlocal buffer
        if buffer:
            text = "\n".join(line.text for line in buffer).strip()
            if text:
                groups.append(_Group(text, heading, section))
        buffer = []

    for line in lines:
        if _is_heading_line(line, body):
            flush()
            heading = line.text.strip()
            section = heading_section_number(heading) or section
            groups.append(_Group(heading, heading, section))
            previous = line
            continue
        if previous is not None:
            gap = line.top - previous.bottom
            new_block = line.block != previous.block
            if new_block or gap > 1.4 * max(previous.height, line.height):
                flush()
        buffer.append(line)
        previous = line
    flush()
    return groups


def _judge_quality(stats: list[dict[str, Any]], full_text: str) -> tuple[str, bool, str]:
    """TEXT vs LIKELY_SCANNED, plus whether OCR should be recommended."""
    pages = len(stats) or 1
    total = sum(s["chars"] for s in stats)
    letters = sum(1 for ch in full_text if ch.isalpha())
    density = letters / max(1, len(full_text))
    if total == 0:
        if any(s["images"] or s["drawings"] for s in stats):
            return (
                QUALITY_SCANNED, True,
                f"no text layer in a {pages}-page PDF that carries images/drawings; the "
                "file looks scanned and needs OCR (not implemented in this build)",
            )
        return (QUALITY_EMPTY, False, "PDF contains no text and no visible content")
    thin = [
        s for s in stats
        if s["chars"] < THIN_PAGE_CHARS and (s["images"] or s["drawings"] or s["chars"])
    ]
    if len(thin) >= max(1, int(pages * 0.5)):
        return (
            QUALITY_SCANNED, True,
            f"{len(thin)} of {pages} pages carry under {THIN_PAGE_CHARS} characters; the "
            "text is probably incomplete (scan-like pages; OCR not attempted)",
        )
    if thin:
        return (
            QUALITY_MIXED, True,
            f"pages {', '.join(str(s['page']) for s in thin[:10])} are nearly text-less; "
            "coverage is partial (OCR not attempted)",
        )
    if density < MIN_ALPHA_DENSITY:
        return (QUALITY_MIXED, False, f"low alphabetic density ({density:.2f}) in extracted text")
    return (QUALITY_TEXT, False, "")


# ---------------------------------------------------------------------------- DOCX


def _extract_docx(data: bytes, limits: dict[str, Any] | None = None) -> _Payload:
    if _docx is None:  # pragma: no cover
        return _Payload(
            status=STATUS_FAILED, extractor="python-docx",
            error="python-docx is not importable, so DOCX text cannot be extracted",
        )
    limits = dict(limits or {})
    max_blocks = int(limits.get("docx_max_blocks", 20000) or 0)
    time_limit = max(0.05, float(limits.get("time_limit_s", 30.0) or 30.0))
    max_chars = int(limits.get("max_text_chars", 25_000_000) or 0)
    deadline = time.monotonic() + time_limit
    active_content = docx_active_content(bytes(data))
    payload = _Payload(extractor="python-docx")
    if active_content:
        payload.warnings.append(
            "active content present and never executed or fetched: " + ", ".join(active_content)
        )
    try:
        document = _docx.Document(io.BytesIO(bytes(data)))
    except Exception as exc:  # noqa: BLE001 - python-docx raises a zoo of types on bad files
        return _Payload(
            status=STATUS_FAILED, extractor="python-docx",
            error=f"DOCX could not be opened: {type(exc).__name__}: {exc}",
            warnings=list(payload.warnings),
        )
    pieces: list[str] = []
    base = 0
    para_index = 0
    table_index = 0
    heading = ""
    section = ""
    headings: list[dict[str, Any]] = []
    body = getattr(getattr(document, "element", None), "body", None)
    children = list(body.iterchildren()) if body is not None else []
    if max_blocks and len(children) > max_blocks:
        payload.status = STATUS_FAILED
        payload.text_quality = QUALITY_UNKNOWN
        payload.error = f"DOCX block limit exceeded: {len(children)} blocks, limit {max_blocks}"
        payload.meta = {"blocks": len(children), "active_content": active_content}
        return payload
    limit_hit = ""
    for child in children:
        if time.monotonic() > deadline:
            limit_hit = (
                f"processing time limit of {time_limit:g}s exceeded after {para_index} "
                f"paragraphs and {table_index} tables; partial text kept"
            )
            payload.warnings.append(limit_hit)
            break
        if max_chars and base >= max_chars:
            limit_hit = (
                f"text size limit of {max_chars} characters reached after {para_index} "
                "paragraphs; partial text kept"
            )
            payload.warnings.append(limit_hit)
            break
        tag = str(getattr(child, "tag", "")).split("}")[-1]
        if tag == "p":
            para_index += 1
            text = tidy_text(_node_text(child))
            if not text:
                continue
            style_name, level = _para_style(child, document)
            if level or (len(text) <= 90 and looks_like_heading_line(text)):
                heading = text
                section = heading_section_number(text) or section
                headings.append({"para": para_index, "text": text[:500], "level": level,
                                 "style": style_name[:80], "section": section})
            if pieces:
                base += 1
            pieces.append(text)
            for chunk in chunk_text(
                text, DOCX_MAX_CHARS, 0, extractor="python-docx",
                para=para_index, heading=heading, section=section,
            ):
                if chunk.char_start is not None:
                    chunk.char_start += base
                    chunk.char_end = chunk.char_start + len(chunk.text)
                payload.chunks.append(chunk)
            base += len(text)
        elif tag == "tbl":
            table_index += 1
            rows = _table_rows(child, document)
            text = "\n".join(" | ".join(cells) for cells in rows).strip()
            if not text:
                continue
            if pieces:
                base += 1
            pieces.append(text)
            for chunk in chunk_text(text, DOCX_MAX_CHARS, 0, extractor="python-docx"):
                chunk.locator = build_locator(table=table_index,
                                              **parse_locator(chunk.locator))
                if chunk.char_start is not None:
                    chunk.char_start += base
                    chunk.char_end = chunk.char_start + len(chunk.text)
                chunk.heading = heading
                chunk.section = section
                payload.chunks.append(chunk)
            base += len(text)

    payload.full_text = "\n".join(pieces)
    payload.word_count = len(payload.full_text.split())
    letters = sum(1 for ch in payload.full_text if ch.isalpha())
    density = letters / max(1, len(payload.full_text))
    if not payload.chunks:
        payload.status = STATUS_PARTIAL
        payload.text_quality = QUALITY_EMPTY
        payload.error = "DOCX contained no readable paragraphs or tables"
    else:
        payload.text_quality = QUALITY_TEXT if density >= MIN_ALPHA_DENSITY else QUALITY_MIXED
        if density < MIN_ALPHA_DENSITY:
            payload.status = STATUS_PARTIAL
            payload.warnings.append(f"low alphabetic density ({density:.2f}) in DOCX text")
    if limit_hit:
        payload.status = STATUS_PARTIAL
        payload.error = limit_hit
    payload.meta = {
        "paragraph_blocks": para_index,
        "blocks": len(children),
        "tables": table_index,
        "active_content": active_content,
        "headings": headings[:400],
        "heading_count": len(headings),
        "declared_pages": _docx_declared_pages(data),
        "pages": None,
        "page_note": (
            "DOCX carries no page model; page is intentionally NULL and the address is "
            "paragraph/heading based. declared_pages is Word's cached layout count and is "
            "metadata only -- it is never used as a chunk locator."
        ),
        "offset_basis": "document",
    }
    return payload


def _docx_declared_pages(data: bytes) -> int | None:
    """Read ``<Pages>`` from docProps/app.xml if Word recorded it (best effort)."""
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(bytes(data))) as archive:
            xml = archive.read("docProps/app.xml").decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - missing/odd parts are common
        return None
    match = re.search(r"<Pages>\s*(\d+)\s*</Pages>", xml)
    return int(match.group(1)) if match else None


def _node_text(element: Any) -> str:
    """Paragraph/cell text in document order, including hyperlinked runs, tabs and breaks.

    ``Paragraph.text`` silently drops hyperlink runs, which would lose cited case names, so
    the XML is walked to keep the quote equal to what the author typed.
    """
    parts: list[str] = []
    for node in element.iter():
        tag = str(getattr(node, "tag", "")).split("}")[-1]
        if tag == "t":
            parts.append(node.text or "")
        elif tag == "tab":
            parts.append("\t")
        elif tag in ("br", "cr"):
            parts.append("\n")
    return "".join(parts)


_HEADING_STYLE_RE = re.compile(r"(?i)^\s*heading\s*([1-9])")


def _para_style(element: Any, document: Any) -> tuple[str, int]:
    """``(style name, heading level)``; level 0 means an ordinary paragraph."""
    style_name = ""
    try:
        from docx.text.paragraph import Paragraph

        style = Paragraph(element, document).style
        style_name = str(getattr(style, "name", "") or "")
    except Exception:  # noqa: BLE001
        try:
            style_name = str(getattr(getattr(element, "style", None), "name", "") or "")
        except Exception:  # noqa: BLE001
            style_name = ""
    match = _HEADING_STYLE_RE.match(style_name)
    if match:
        return style_name, int(match.group(1))
    lowered = style_name.strip().lower()
    if lowered == "title":
        return style_name, 1
    if lowered in ("subtitle", "heading 0"):
        return style_name, 2
    for node in element.iter():  # outline level survives without a named style
        if str(getattr(node, "tag", "")).split("}")[-1] == "outlineLvl":
            try:
                return style_name, int(node.get("val", "9")) + 1
            except (TypeError, ValueError):
                break
    return style_name, 0


def _table_rows(element: Any, document: Any) -> list[list[str]]:
    rows: list[list[str]] = []
    try:
        table = _DocxTable(element, document)
        for row in table.rows:
            rows.append([tidy_text(_node_text(cell._tc)) for cell in row.cells])
        if rows:
            return rows
    except Exception:  # noqa: BLE001 - merged/odd cells can upset python-docx
        pass
    try:
        for tr in element.iter():
            if str(getattr(tr, "tag", "")).split("}")[-1] != "tr":
                continue
            cells = [
                tidy_text(_node_text(tc))
                for tc in tr
                if str(getattr(tc, "tag", "")).split("}")[-1] == "tc"
            ]
            if any(cells):
                rows.append(cells)
    except Exception:  # noqa: BLE001
        return rows
    return rows


# --------------------------------------------------------------------- TXT/CSV/MD


def _extract_plain(data: bytes, mode: str = "text", limits: dict[str, Any] | None = None) -> _Payload:
    from legalresearch.extraction.ris import decode_bytes

    limits = dict(limits or {})
    max_chars = int(limits.get("max_text_chars", 25_000_000) or 0)
    time_limit = max(0.05, float(limits.get("time_limit_s", 30.0) or 30.0))
    deadline = time.monotonic() + time_limit
    raw_text, encoding = decode_bytes(bytes(data))
    payload = _Payload(extractor=f"plain-{mode}")
    unified = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    truncated = False
    if max_chars and len(unified) > max_chars:
        unified = unified[:max_chars]
        truncated = True
    pages = unified.split("\x0c")
    paged = len(pages) > 1  # form feeds are the only page truth plain text can offer
    base = 0
    para_index = 0
    pieces: list[str] = []
    limit_hit = ""
    for page_no, raw_page in enumerate(pages, start=1):
        if time.monotonic() > deadline:
            limit_hit = (
                f"processing time limit of {time_limit:g}s exceeded at page {page_no} of "
                f"{len(pages)}; partial text kept"
            )
            payload.warnings.append(limit_hit)
            break
        page = tidy_text(raw_page)
        if pieces:
            base += 1
        pieces.append(page)
        for start, end in _split_blocks(page, mode):
            body = page[start:end]
            if not body.strip():
                continue
            para_index += 1
            heading = _heading_of(body)
            section = heading_section_number(heading.lstrip("#").strip()) if heading else ""
            locator = build_locator(
                p=page_no if paged else None,
                line=_nth_line(page, start) if mode == "csv" else None,
                para=None if mode == "csv" else para_index,
            )
            chunks = chunk_text(
                body, TEXT_MAX_CHARS, TEXT_OVERLAP if mode != "csv" else 0,
                extractor=f"plain-{mode}",
                page=page_no if paged else None,
                heading=heading, section=section, locator=locator,
            )
            for chunk in chunks:
                chunk.para = None if mode == "csv" else para_index
                if chunk.char_start is not None:
                    chunk.char_start += base + start
                    chunk.char_end = chunk.char_start + len(chunk.text)
                payload.chunks.append(chunk)
        base += len(page)
    payload.full_text = "\n".join(pieces)
    payload.word_count = len(payload.full_text.split())
    payload.page_count = len(pages) if paged else None
    letters = sum(1 for ch in payload.full_text if ch.isalpha())
    density = letters / max(1, len(payload.full_text))
    if not payload.chunks:
        payload.status = STATUS_FAILED
        payload.text_quality = QUALITY_EMPTY
        payload.error = "no text paragraphs could be read from the file"
    elif density < MIN_ALPHA_DENSITY:
        payload.status = STATUS_PARTIAL
        payload.text_quality = QUALITY_MIXED
        payload.warnings.append(f"low alphabetic density ({density:.2f})")
    else:
        payload.text_quality = QUALITY_TEXT
    if truncated:
        limit_hit = limit_hit or (
            f"text size limit of {max_chars} characters reached; the tail was not extracted"
        )
        payload.warnings.append(f"file exceeded the {max_chars} character extraction cap")
    if limit_hit:
        payload.status = STATUS_PARTIAL
        payload.error = limit_hit
    payload.meta.update({
        "encoding": encoding,
        "paragraphs": para_index,
        "csv_rows": para_index if mode == "csv" else 0,
        "form_feed_pages": len(pages) if paged else 0,
        "truncated": truncated,
        "offset_basis": "document",
    })
    return payload


def _nth_line(page: str, offset: int) -> int:
    """1-based line number of ``offset`` inside a tidied page."""
    return page.count("\n", 0, max(0, offset)) + 1


def _split_blocks(page: str, mode: str) -> list[tuple[int, int]]:
    """Blank-line paragraphs (text/markdown) or one block per line (csv)."""
    if mode == "csv":
        out: list[tuple[int, int]] = []
        cursor = 0
        for line in page.split("\n"):
            out.append((cursor, cursor + len(line)))
            cursor += len(line) + 1
        return out
    positions = [m.start() for m in re.finditer(r"\n[ \t]*\n", page)]
    bounds = [0, *positions, len(page)]
    return [(a, b) for a, b in zip(bounds, bounds[1:])]


def _heading_of(block: str) -> str:
    """Heading text for a one-line block (markdown markers removed)."""
    if not _block_is_heading(block):
        return ""
    return block.strip().split("\n", 1)[0].lstrip("#").strip()[:500]


def _block_is_heading(block: str) -> bool:
    lines = [ln for ln in block.split("\n") if ln.strip()]
    if len(lines) != 1:
        return False
    line = lines[0].strip()
    if line.startswith("#"):
        return len(line) <= 120
    return looks_like_heading_line(line)


# ------------------------------------------------------------- RIS / BibTeX files


def _extract_records(data: bytes, flavour: str,
                     limits: dict[str, Any] | None = None) -> _Payload:
    from legalresearch.extraction import bibtex as bibtex_module
    from legalresearch.extraction import ris as ris_module
    from legalresearch.extraction.ris import decode_bytes

    limits = dict(limits or {})
    max_chars = int(limits.get("max_text_chars", 25_000_000) or 0)
    raw_text, encoding = decode_bytes(bytes(data))
    canonical = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    truncated = False
    if max_chars and len(canonical) > max_chars:
        canonical = canonical[:max_chars]
        truncated = True
    payload = _Payload(extractor=flavour, full_text=canonical)
    payload.meta = {"encoding": encoding, "offset_basis": "document", "flavour": flavour}
    if flavour == "ris":
        parsed = ris_module.parse_ris_records(canonical)
        to_fields = ris_module.record_to_source_fields
    else:
        parsed = bibtex_module.parse_bibtex_entries(canonical)
        to_fields = bibtex_module.entry_to_source_fields
    records, warnings = parsed.records if flavour == "ris" else parsed.entries, parsed.warnings
    payload.records = records
    payload.warnings.extend(f"parse: {w}" for w in warnings[:40])
    offsets = _line_offsets(canonical.split("\n"))
    for position, record in enumerate(records, start=1):
        start = offsets.get(int(record.get("start_line", 1) or 1), 0)
        end_line = int(record.get("end_line", record.get("start_line", 1)) or 1)
        end = offsets.get(end_line + 1, len(canonical))
        body = canonical[start:end].rstrip()
        if not body:
            continue
        for chunk in chunk_text(
            body, RECORDS_MAX_CHARS, 0, extractor=flavour,
            locator=build_locator(rec=position),
            heading=str(record.get("title") or "")[:500],
        ):
            if chunk.char_start is not None:
                chunk.char_start += start
                chunk.char_end += start
            payload.chunks.append(chunk)
        record["source_fields"] = to_fields(record)
    payload.word_count = len(canonical.split())
    if not records:
        payload.status = STATUS_PARTIAL
        payload.text_quality = QUALITY_EMPTY if not canonical.strip() else QUALITY_MIXED
        payload.error = f"no {flavour.upper()} records could be parsed" + (
            f" ({warnings[0]})" if warnings else ""
        )
    else:
        payload.text_quality = QUALITY_TEXT
        payload.meta["record_count"] = len(records)
    if truncated:
        payload.meta["truncated"] = True
        payload.warnings.append(
            f"file exceeded the {max_chars} character extraction cap; the tail was not parsed"
        )
        if records:
            payload.status = STATUS_PARTIAL
            payload.error = f"text truncated at {max_chars} characters"
    payload.meta["offset_basis"] = "document"
    return payload


def _line_offsets(lines: list[str]) -> dict[int, int]:
    """1-based line number -> character offset, plus one past the final line."""
    offsets: dict[int, int] = {1: 0}
    cursor = 0
    for index, line in enumerate(lines, start=1):
        cursor += len(line) + 1
        offsets[index + 1] = cursor
    return offsets


# --------------------------------------------------------------------- DB linkage


def resolve_stored_path(stored_path: str | Path) -> Path:
    """Absolute path for ``Document.stored_path`` confined to the upload root.

    Relative values resolve under ``upload_dir``; absolute values are accepted only when
    the resolved target (symlinks followed) is still inside the upload root. Anything else
    raises ``ValueError`` so a tampered database row cannot make extraction read arbitrary
    files or escape through ``..`` or a symlink.
    """
    raw = str(stored_path or "")
    if "\x00" in raw:
        raise ValueError("stored path contains a NUL byte")
    root = upload_root().resolve()
    candidate = Path(raw)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    if resolved == root or root not in resolved.parents:
        raise ValueError("stored path resolves outside the upload root")
    return resolved


def extract_document(session: Any, document_id: int, *, persist: bool = True) -> ExtractionResult:
    """Extract one stored ``Document`` into ``document_chunks`` and update its status.

    Never raises: an unreadable file, an unsupported type or a database problem is written
    to the row (``FAILED`` + ``extraction_error``) and reported in the result. The
    document's existing chunks are replaced, so re-running is idempotent.
    """
    from legalresearch.db import models

    document: Any = None
    try:
        document = session.get(models.Document, int(document_id))
    except Exception as exc:  # noqa: BLE001
        return ExtractionResult(
            document_id=int(document_id or 0), status=STATUS_FAILED,
            error=f"document lookup failed: {type(exc).__name__}: {exc}",
        )
    if document is None:
        return ExtractionResult(
            document_id=int(document_id or 0), status=STATUS_FAILED,
            error=f"document {document_id} not found",
        )
    try:
        path = resolve_stored_path(document.stored_path)
        data = path.read_bytes()
    except (OSError, ValueError) as exc:
        payload = _Payload(
            status=STATUS_FAILED, extractor=document.extension or "",
            text_quality=QUALITY_UNKNOWN,
            error=f"stored file could not be read: {type(exc).__name__}: {exc}",
        )
        return _apply(session, document, payload, persist=persist)
    check_name = str(document.original_filename or "").replace("\\", "/")
    if not Path(check_name).suffix:
        check_name = f"document{document.extension or path.suffix}"
    revalidated = validate_upload(check_name, data)
    if not revalidated.ok:
        payload = _Payload(
            status=STATUS_FAILED, extractor=document.extension or "",
            text_quality=QUALITY_UNKNOWN,
            error=(
                f"stored bytes failed revalidation ({revalidated.code}): "
                f"{revalidated.reason}; refusing to extract"
            ),
        )
        payload.meta = {"revalidation_code": revalidated.code}
        return _apply(session, document, payload, persist=persist)
    payload = extract_payload(
        data, document.extension or path.suffix,
        name=document.original_filename or path.name,
    )
    payload.meta.setdefault("stored_path", str(path))
    if revalidated.active_content:
        payload.meta["active_content"] = list(revalidated.active_content)
    return _apply(session, document, payload, persist=persist)


def _apply(session: Any, document: Any, payload: _Payload, *, persist: bool = True) -> ExtractionResult:
    result = ExtractionResult(
        document_id=int(getattr(document, "id", 0) or 0),
        status=payload.status,
        chunks=payload.chunks,
        extractor=payload.extractor[:48],
        page_count=payload.page_count,
        word_count=payload.word_count,
        chunk_count=len(payload.chunks),
        text_quality=payload.text_quality,
        ocr_recommended=payload.ocr_recommended,
        is_encrypted=payload.is_encrypted,
        error=payload.error,
        warnings=list(payload.warnings),
        records=payload.records,
        full_text=payload.full_text,
        meta=payload.meta,
    )
    if not persist:
        return result
    try:
        document.extraction_status = payload.status
        document.extraction_error = (payload.error or "")[:4000]
        document.extractor = payload.extractor[:48]
        if payload.page_count is not None:
            document.page_count = payload.page_count
        document.word_count = payload.word_count or len(payload.full_text.split())
        document.text_quality = payload.text_quality
        document.ocr_recommended = bool(payload.ocr_recommended)
        if payload.is_encrypted:
            document.is_encrypted = True
        merged = dict(document.meta or {})
        merged.update(payload.meta)
        merged["last_extraction"] = {
            "status": payload.status,
            "chunks": len(payload.chunks),
            "warnings": payload.warnings[:20],
            "extractor": payload.extractor,
        }
        document.meta = merged
        _replace_chunks(session, document, payload.chunks)
        session.flush()
    except Exception as exc:  # noqa: BLE001
        result.status = STATUS_FAILED
        result.error = f"{result.error} | persistence failed: {type(exc).__name__}: {exc}".strip(" |")
        try:
            session.rollback()
            document.extraction_status = STATUS_FAILED
            document.extraction_error = result.error[:4000]
            document.meta = {**(document.meta or {}), "chunk_write_error": str(exc)[:500]}
            session.commit()
        except Exception:  # noqa: BLE001
            pass
    return result


def _replace_chunks(session: Any, document: Any, chunks: list[Chunk]) -> None:
    """Delete then re-insert the document's chunks in batches, then refresh the FTS mirror."""
    from sqlalchemy import delete

    from legalresearch.db import models

    session.execute(delete(models.DocumentChunk).where(
        models.DocumentChunk.document_id == document.id
    ))
    session.flush()
    pairs: list[tuple[Chunk, Any]] = []
    for ordinal, chunk in enumerate(chunks):
        chunk.ordinal = ordinal
        row = models.DocumentChunk(
            document_id=document.id,
            source_id=getattr(document, "source_id", None),
            ordinal=ordinal,
            page=chunk.page,
            section=(chunk.section or "")[:255],
            locator=(chunk.locator or format_locator(chunk))[:95],
            heading=(chunk.heading or "")[:511],
            text=chunk.text,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
            extractor=(chunk.extractor or document.extractor or "")[:47],
        )
        session.add(row)
        pairs.append((chunk, row))
        if len(pairs) >= CHUNK_BATCH:
            session.flush()  # assigns primary keys for this batch
            for chunk_row, row in pairs:
                chunk_row._row_id = row.id
            pairs = []
    session.flush()
    for chunk_row, row in pairs:
        chunk_row._row_id = row.id
    _index_fts(session, document, chunks)


def _index_fts(session: Any, document: Any, chunks: list[Chunk]) -> None:
    """Mirror chunks into the optional FTS5 table; a missing FTS index is not an error.

    Everything runs on the session's own connection so the write stays inside the caller's
    transaction (opening a second connection here would deadlock SQLite).
    """
    if not chunks:
        return
    try:
        from sqlalchemy import text as sql_text

        bind = session.get_bind()
        if getattr(bind.dialect, "name", "") != "sqlite":
            return  # the FTS5 mirror is a SQLite feature (see legalresearch.db.fts)
        conn = session.connection()
        try:
            conn.execute(sql_text("SELECT count(*) FROM fts_chunks LIMIT 1"))
        except Exception:  # noqa: BLE001 - schema created without the optional FTS mirror
            return
        conn.execute(sql_text("DELETE FROM fts_chunks WHERE document_id=:d"), {"d": document.id})
        rowid = int(conn.execute(sql_text(
            "SELECT COALESCE(MAX(rowid),0)+1 FROM ("
            "SELECT rowid FROM fts_sources UNION ALL SELECT rowid FROM fts_claims"
            " UNION ALL SELECT rowid FROM fts_chunks)"
        )).scalar() or 1)
        conn.execute(
            sql_text(
                "INSERT INTO fts_chunks(rowid, text, locator, chunk_id, document_id, project_id)"
                " VALUES (:r,:t,:l,:cid,:did,:pid)"
            ),
            [
                {
                    "r": rowid + position,
                    "t": chunk.text[:200000],
                    "l": (chunk.locator or "")[:95],
                    "cid": int(chunk._row_id),
                    "did": document.id,
                    "pid": document.project_id,
                }
                for position, chunk in enumerate(chunks)
                if getattr(chunk, "_row_id", None) is not None
            ],
        )
    except Exception as exc:  # noqa: BLE001
        try:
            document.meta = {
                **(document.meta or {}),
                "fts_index_error": f"{type(exc).__name__}: {exc}"[:300],
            }
        except Exception:  # noqa: BLE001
            pass


__all__ = [
    "Chunk",
    "ExtractionResult",
    "QUALITY_EMPTY",
    "QUALITY_MIXED",
    "QUALITY_SCANNED",
    "QUALITY_TEXT",
    "QUALITY_UNKNOWN",
    "STATUS_EXTRACTED",
    "STATUS_FAILED",
    "STATUS_PARTIAL",
    "STATUS_PENDING",
    "THIN_PAGE_CHARS",
    "extract_document",
    "extract_payload",
    "format_locator",
    "parse_locator",
    "format_locator",
    "payload_from_dict",
    "payload_to_dict",
    "parse_locator",
    "resolve_stored_path",
]
