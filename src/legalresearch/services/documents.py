"""Document intake service: store the bytes, extract addressable text, link sources.

CONFIDENTIALITY CONTROL
-----------------------
Every ``Document`` row created here is written with ``is_confidential=True`` and
``external_upload_allowed=False``. Those two flags are the gate for whether any extracted
text may be sent to an external LLM or API: nothing outside this module may forward
document text unless the researcher has explicitly cleared that document (per-document,
not per-project). The defaults are deliberately the restrictive side, because a legal
work product is confidential until the researcher says otherwise -- see
:func:`clear_for_external_upload` for the only sanctioned way to flip it, which records
who/when in the row's metadata.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from sqlalchemy import func, or_, select

from legalresearch.db import models
from legalresearch.domain.enums import ProvenanceKind, RetrievalAccess, SourceKind, SourceType
from legalresearch.domain.timeutils import utc_now
from legalresearch.extraction import bibtex as bibtex_module
from legalresearch.extraction import ris as ris_module
from legalresearch.extraction import text as text_module
from legalresearch.extraction.chunking import format_locator
from legalresearch.extraction.safe_files import UploadRejected, store_upload, validate_upload
from legalresearch.source_access import lifecycle as rights_lifecycle

log = logging.getLogger(__name__)

DEFAULT_PROJECT_TOKEN = "unassigned"
SEARCH_SNIPPET_RADIUS = 140
MAX_EXPORT_BYTES = 4_000_000


@dataclass
class SearchHit:
    """One text hit with a human pinpoint, ready to become a claim's evidence."""

    document_id: int
    chunk_id: int
    ordinal: int
    page: int | None
    locator: str
    pinpoint: str
    snippet: str
    heading: str = ""
    section: str = ""
    source_id: int | None = None
    filename: str = ""
    engine: str = "like"
    rank: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "chunk_id": self.chunk_id,
            "ordinal": self.ordinal,
            "page": self.page,
            "locator": self.locator,
            "pinpoint": self.pinpoint,
            "snippet": self.snippet,
            "heading": self.heading,
            "section": self.section,
            "source_id": self.source_id,
            "filename": self.filename,
            "engine": self.engine,
            "rank": round(self.rank, 4),
        }


@dataclass
class IngestReport:
    """What :func:`ingest_file` did, for the UI to narrate back."""

    document: models.Document | None = None
    reused: bool = False
    extraction: text_module.ExtractionResult | None = None
    sources_created: list[int] = field(default_factory=list)
    sources_matched: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def document_id(self) -> int | None:
        return getattr(self.document, "id", None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "reused": self.reused,
            "extraction": self.extraction.as_dict() if self.extraction else None,
            "sources_created": list(self.sources_created),
            "sources_matched": list(self.sources_matched),
            "warnings": list(self.warnings),
        }


# ------------------------------------------------------------------ ingest


def ingest_file(
    session: Any,
    project_id: int,
    filename: str,
    data: bytes,
    source: models.ResearchSource | None = None,
    kind: SourceKind | str | None = None,
    *,
    origin: str = "UPLOAD",
    provenance: ProvenanceKind | str = ProvenanceKind.OFFICIAL_TEXT,
    license_note: str = "",
    extract: bool = True,
    report: IngestReport | None = None,
) -> models.Document:
    """Validate, store, persist and extract one uploaded file.

    Returns the ``Document`` row (extraction status is on it). Raises only
    :class:`UploadRejected`, which carries a machine-readable ``code`` and the reason --
    anything else that can go wrong (corrupt PDF, encrypted file, unsupported format) is
    recorded on the row as ``extraction_status='FAILED'`` plus ``extraction_error``.

    ``kind`` selects the ``SourceKind`` for bibliographic records parsed out of RIS/BibTeX
    files; ``source`` attaches the file to an existing source instead of creating one.
    """
    result = report or IngestReport()
    validated = validate_upload(filename, data)
    if not validated.ok:
        raise UploadRejected(validated.reason or "upload rejected", validated=validated)
    stored = store_upload(project_id, filename, data, validated=validated)

    existing = session.scalar(
        select(models.Document).where(
            models.Document.project_id == int(project_id),
            models.Document.sha256 == stored.sha256,
        )
    )
    if existing is not None:
        result.reused = True
        result.warnings.append(
            f"identical bytes already ingested as document {existing.id} "
            f"({existing.original_filename}); no second copy was created"
        )
        if existing.extraction_status in ("", text_module.STATUS_PENDING, None):
            denial = rights_lifecycle.denial_for_document(session, existing, "extract_text")
            if denial is not None:
                existing.extraction_status = "BLOCKED_RIGHTS"
                existing.extraction_error = (
                    f"{denial['reason']} (source access case {denial['case_code']})"
                )[:2000]
                existing.meta = {**(existing.meta or {}), "rights_blocked": denial}
                result.warnings.append(
                    f"extraction blocked by SARRE for source access case {denial['case_code']}")
                session.flush()
            else:
                result.extraction = text_module.extract_document(session, existing.id)
        result.document = existing
        return existing

    document = models.Document(
        project_id=int(project_id),
        source_id=getattr(source, "id", None),
        original_filename=str(validated.original_filename or stored.safe_name)[:510],
        stored_path=str(stored.relative_path),
        sha256=stored.sha256,
        size_bytes=stored.size_bytes,
        extension=stored.extension[:15],
        mime_type=stored.mime_type[:127],
        media_class=stored.media_class[:31],
        extraction_status=text_module.STATUS_PENDING,
        extraction_error="",
        extractor="",
        text_quality=text_module.QUALITY_UNKNOWN,
        ocr_recommended=False,
        # Confidential by default: these two flags gate any external LLM/API transfer.
        is_confidential=True,
        external_upload_allowed=False,
        origin=(origin or "UPLOAD")[:31],
        provenance=provenance if isinstance(provenance, ProvenanceKind)
        else ProvenanceKind.OFFICIAL_TEXT,
        license_note=license_note or "",
        meta={
            "ingested_at": utc_now().isoformat(),
            "stored_absolute": str(stored.path),
            "storage": {"project_dir": str(stored.project_dir), "sha16": stored.sha16,
                        "already_existed": stored.already_existed},
            "intake_warnings": list(validated.warnings[:40]),
            "sniffed_kind": validated.sniffed_kind,
            "encoding": validated.encoding,
            "encrypted_suspected": validated.encrypted_suspected,
            "filename_was_mangled": validated.filename_was_mangled,
            "confidentiality": "default-deny: is_confidential=True, "
                               "external_upload_allowed=False",
        },
    )
    if source is not None:
        document.source_id = int(source.id)
    session.add(document)
    session.flush()
    result.document = document

    if extract:
        denial = rights_lifecycle.denial_for_document(session, document, "extract_text")
        if denial is not None:
            document.extraction_status = "BLOCKED_RIGHTS"
            document.extraction_error = (
                f"{denial['reason']} (source access case {denial['case_code']})"
            )[:2000]
            document.meta = {**(document.meta or {}), "rights_blocked": denial}
            result.warnings.append(
                f"extraction blocked by SARRE for source access case {denial['case_code']}")
            session.flush()
        else:
            result.extraction = reextract(session, document.id, report=result, kind=kind)
    return document


def reextract(
    session: Any,
    document_id: int,
    *,
    report: IngestReport | None = None,
    kind: SourceKind | str | None = None,
    link_records: bool = True,
) -> text_module.ExtractionResult:
    """(Re)run extraction for a stored document and link bibliographic records.

    Idempotent: the document's chunks are replaced wholesale, so re-running after a code
    change or an OCR pass does not duplicate anything.
    """
    document = session.get(models.Document, int(document_id))
    if document is not None:
        rights_lifecycle.assert_document_action(session, document, "extract_text")
    extraction = text_module.extract_document(session, document_id)
    document = session.get(models.Document, int(document_id))
    if document is None:
        return extraction
    if link_records and extraction.records:
        try:
            created, matched = link_records_to_sources(
                session, document, extraction.records, kind=kind
            )
            if report is not None:
                report.sources_created = created
                report.sources_matched = matched
        except Exception as exc:  # noqa: BLE001 - a bad import must not lose the text
            log.warning("source linking failed for document %s: %s", document_id, exc)
            document.meta = {
                **(document.meta or {}),
                "source_link_error": f"{type(exc).__name__}: {exc}"[:400],
            }
            if report is not None:
                report.warnings.append(f"source linking failed: {type(exc).__name__}: {exc}")
    elif extraction.records:
        document.meta = {
            **(document.meta or {}),
            "unlinked_records": len(extraction.records),
        }
    session.flush()
    return extraction


def link_records_to_sources(
    session: Any,
    document: models.Document,
    records: Sequence[dict],
    *,
    kind: SourceKind | str | None = None,
) -> tuple[list[int], list[int]]:
    """Turn parsed RIS/BibTeX records into ``ResearchSource`` rows via the ingest dedupe path.

    Returns ``(created_ids, matched_ids)``. A record with no usable title is skipped and
    counted in metadata rather than inventing a source.
    """
    from legalresearch.providers.base import NormalizedRecord
    from legalresearch.services import ingest as ingest_service

    created: list[int] = []
    matched: list[int] = []
    skipped: list[str] = []
    codes: list[str] = []
    for record in records or ():
        fields = record.get("source_fields") or (
            ris_module.record_to_source_fields(record) if record.get("fields")
            else bibtex_module.entry_to_source_fields(record)
        )
        title = str(fields.get("title") or "").strip()
        if len(title) < 3:
            skipped.append(f"line {record.get('start_line', '?')}: record has no title")
            continue
        raw_meta = dict(fields.get("raw_metadata") or {})
        raw_meta["document_id"] = document.id
        raw_meta["original_filename"] = document.original_filename
        raw_meta["importer"] = raw_meta.get("importer") or document.extension.lstrip(".")
        normalised = NormalizedRecord(
            provider=str(fields.get("provider") or "file_upload")[:48],
            provider_record_id=str(record.get("key") or record.get("ref") or "")[:190],
            title=title,
            kind=_source_kind(kind, fields.get("source_type")),
            source_type=_source_type(fields.get("source_type")),
            authors=list(fields.get("authors") or []),
            year=fields.get("year"),
            venue=str(fields.get("venue") or "")[:500],
            doi=str(fields.get("doi") or ""),
            url=str(fields.get("url") or ""),
            fulltext_url=str(fields.get("fulltext_url") or ""),
            abstract=str(fields.get("abstract") or ""),
            language=str(fields.get("language") or "en"),
            publisher=str(fields.get("publisher") or ""),
            volume=str(raw_meta.get("volume") or ""),
            issue=str(raw_meta.get("issue") or ""),
            pages=str(raw_meta.get("pages") or ""),
            access=_access_for(document),
            external_ids={"doi": fields.get("doi")} if fields.get("doi") else {},
            raw=raw_meta,
        )
        before = _source_exists(session, document.project_id, normalised.key, normalised.doi)
        source, outcome = ingest_service.upsert_record(session, document.project_id, normalised)
        if source is None:
            skipped.append(f"{title[:60]!r}: rejected (no usable title)")
            continue
        (matched if (outcome != "created" or before is not None) else created).append(int(source.id))
        if outcome == "created":
            codes.append(source.code)
        if document.source_id is None:
            document.source_id = int(source.id)
    document.meta = {
        **(document.meta or {}),
        "linked_sources": {
            "created": created, "matched": matched, "codes": codes[:80],
            "skipped": skipped[:40],
        },
    }
    session.flush()
    return created, matched


def _source_kind(kind: SourceKind | str | None, source_type: Any) -> SourceKind:
    if kind:
        try:
            return kind if isinstance(kind, SourceKind) else SourceKind(str(kind))
        except ValueError:
            pass
    value = str(getattr(source_type, "value", source_type) or "")
    if value in ("statute", "judgment", "subordinate_legislation", "regulator_direction",
                 "gazette_notification"):
        return SourceKind.PRIMARY_LEGAL_AUTHORITY
    if value in ("report", "consultation_paper"):
        return SourceKind.OFFICIAL_POLICY_DOCUMENT
    if value in ("commentary", "researcher_note"):
        return SourceKind.SECONDARY_COMMENTARY
    return SourceKind.SCHOLARLY_PUBLICATION


def _source_type(value: Any) -> SourceType:
    raw = str(getattr(value, "value", value) or "").strip()
    try:
        return SourceType(raw) if raw else SourceType.OTHER
    except ValueError:
        return SourceType.OTHER


def _access_for(document: models.Document) -> RetrievalAccess:
    """The full text is in the local library, so access is never merely metadata."""
    if document.extraction_status in (text_module.STATUS_EXTRACTED,
                                      text_module.STATUS_PARTIAL):
        return RetrievalAccess.FULL_TEXT_OPEN
    return RetrievalAccess.METADATA_ONLY


def _source_exists(session: Any, project_id: int, dedupe_key: str, doi: str) -> Any:
    try:
        return session.scalar(
            select(models.ResearchSource).where(
                models.ResearchSource.project_id == project_id,
                or_(models.ResearchSource.dedupe_key == dedupe_key,
                   (models.ResearchSource.doi == (doi or "##none##"))),
            )
        )
    except Exception:  # noqa: BLE001 - only used to classify created vs matched
        return None


# ------------------------------------------------------------------ reading back


def get_chunks(session: Any, document_id: int, *, page: int | None = None,
               enforce_rights: bool = True) -> list[models.DocumentChunk]:
    if enforce_rights:
        document = session.get(models.Document, int(document_id))
        if document is not None:
            rights_lifecycle.assert_document_action(session, document, "retrieve_fulltext")
    stmt = select(models.DocumentChunk).where(models.DocumentChunk.document_id == int(document_id))
    if page is not None:
        stmt = stmt.where(models.DocumentChunk.page == int(page))
    return list(session.scalars(stmt.order_by(models.DocumentChunk.ordinal, models.DocumentChunk.id)))


def get_text(
    session: Any,
    document_id: int,
    *,
    page: int | None = None,
    sep: str = "\n",
    max_chars: int = 0,
    enforce_rights: bool = True,
) -> str:
    """Reassemble extracted text from chunks in document order (overlap deduplicated)."""
    chunks = get_chunks(session, document_id, page=page, enforce_rights=enforce_rights)
    body = _reassemble(chunks, sep=sep)
    if not body:
        document = session.get(models.Document, int(document_id))
        return _text_from_disk(document) if document is not None else ""
    return body[:max_chars] if max_chars else body


def _reassemble(chunks: Iterable[models.DocumentChunk], *, sep: str = "\n") -> str:
    parts: list[str] = []
    previous_end: int | None = None
    usable = all(
        chunk.char_start is not None and chunk.char_end is not None for chunk in chunks
    )
    for chunk in chunks:
        text = chunk.text or ""
        if not text:
            continue
        if usable and chunk.char_start is not None and previous_end is not None:
            if chunk.char_start < previous_end:  # overlapping window: keep the new tail
                text = text[previous_end - int(chunk.char_start):]
            elif chunk.char_start > previous_end and parts:
                parts.append(sep)
            previous_end = int(chunk.char_end)
        elif parts:
            parts.append(sep)
        if text:
            parts.append(text)
    return "".join(parts)


def _text_from_disk(document: models.Document | None) -> str:
    """Last-resort read of the original bytes, for a document that was never extracted."""
    if document is None:
        return ""
    try:
        path = text_module.resolve_stored_path(document.stored_path)
        raw = path.read_bytes()
    except (OSError, ValueError):
        return ""
    try:
        text, _ = ris_module.decode_bytes(raw)
    except Exception:  # noqa: BLE001 - binary formats have no text to show
        return ""
    return text_module.tidy_text(text)


def export_document_text(session: Any, document_id: int, *, with_locators: bool = True) -> str:
    """Plain-text dump of a document, with a pinpoint before every chunk by default.

    The locator header is what makes the export citable: a quote lifted from this text can
    be traced back to ``p. 12 ¶ 3`` without opening the database.
    """
    document = session.get(models.Document, int(document_id))
    if document is None:
        return f"[document {document_id} not found]\n"
    rights_lifecycle.assert_document_action(session, document, "export_document")
    header = [
        f"# {document.original_filename or 'document'}",
        f"# document_id={document.id}"
        + (f" source_id={document.source_id}" if document.source_id else ""),
        f"# sha256={document.sha256}",
        f"# {document.size_bytes or 0} bytes | {document.extension or '?'} | "
        f"pages={document.page_count if document.page_count is not None else 'n/a'} | "
        f"words={document.word_count or 0}",
        f"# extraction={document.extraction_status} extractor={document.extractor or 'n/a'} "
        f"quality={document.text_quality} ocr_recommended={bool(document.ocr_recommended)} "
        f"encrypted={bool(document.is_encrypted)}",
    ]
    if document.extraction_error:
        header.append(f"# note: {document.extraction_error}")
    header.append(
        "# CONFIDENTIAL: external upload is not permitted for this document "
        f"(is_confidential={bool(document.is_confidential)}, "
        f"external_upload_allowed={bool(document.external_upload_allowed)})"
    )
    lines = list(header)
    chunks = get_chunks(session, document_id, enforce_rights=False)
    if not chunks:
        body = _text_from_disk(document)
        lines.append("")
        lines.append(body[:MAX_EXPORT_BYTES] or "[no extracted text]")
        return "\n".join(lines) + "\n"
    previous_end: int | None = None
    for chunk in chunks:
        text = chunk.text or ""
        if (chunk.char_start is not None and previous_end is not None
                and chunk.char_start < previous_end):
            text = text[previous_end - int(chunk.char_start):]
        if chunk.char_end is not None:
            previous_end = int(chunk.char_end)
        if not text.strip():
            continue
        lines.append("")
        if with_locators:
            lines.append(f"[{format_locator(chunk)}]")
        lines.append(text)
        if len("\n".join(lines)) > MAX_EXPORT_BYTES:
            lines.append("\n[export truncated at "
                         f"{MAX_EXPORT_BYTES} characters -- use get_text(page=N) to page]")
            break
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ search


def search_in_documents(
    session: Any,
    project_id: int,
    query: str,
    limit: int = 40,
    *,
    document_id: int | None = None,
) -> list[SearchHit]:
    """Full-text search inside a project's uploaded documents.

    Uses the FTS5 ``fts_chunks`` mirror when it is present and has rows for this query,
    otherwise degrades to a LIKE scan so search never silently returns nothing on a
    database built without FTS. Results carry a pinpoint, not just a snippet.
    """
    needle = (query or "").strip()
    if not needle:
        return []
    cap = max(1, min(int(limit or 40), 500))
    hits = _fts_hits(session, int(project_id), needle, cap, document_id=document_id)
    if hits:
        return _filter_tdm_rights(session, hits)
    return _filter_tdm_rights(
        session, _like_hits(session, int(project_id), needle, cap, document_id=document_id))


def _filter_tdm_rights(session: Any, hits: list[SearchHit]) -> list[SearchHit]:
    """Drop hits whose document's linked SARRE case does not permit TDM on the indexed text."""
    allowed: dict[int, bool] = {}
    out: list[SearchHit] = []
    for hit in hits:
        document_id = int(hit.document_id)
        if document_id not in allowed:
            document = session.get(models.Document, document_id)
            if document is None or not rights_lifecycle.linked_cases(session, document):
                allowed[document_id] = True
            else:
                allowed[document_id] = (
                    rights_lifecycle.denial_for_document(session, document, "tdm_analysis") is None)
        if allowed[document_id]:
            out.append(hit)
    return out


def _fts_hits(
    session: Any, project_id: int, query: str, limit: int, *, document_id: int | None = None
) -> list[SearchHit]:
    """FTS5 search on the session's own connection (sees uncommitted chunks too)."""
    try:
        from sqlalchemy import text as sql_text

        from legalresearch.db import fts

        bind = session.get_bind()
        if getattr(bind.dialect, "name", "") != "sqlite":
            return []
        match = fts.safe_match(query) if hasattr(fts, "safe_match") else fts._safe_match(query)
        if not match:
            return []
        conn = session.connection()
        sql = (
            "SELECT chunk_id, document_id, locator, bm25(fts_chunks) AS rank"
            " FROM fts_chunks WHERE fts_chunks MATCH :q AND project_id=:p"
        )
        params: dict[str, Any] = {"q": match, "p": project_id, "l": limit}
        if document_id:
            sql += " AND document_id=:d"
            params["d"] = int(document_id)
        sql += " ORDER BY rank LIMIT :l"
        rows = conn.execute(sql_text(sql), params).fetchall()
    except Exception as exc:  # noqa: BLE001 - no FTS table, bad syntax, ...
        log.debug("fts chunk search unavailable (%s); falling back to LIKE", exc)
        return []
    if not rows:
        return []
    by_id = {int(row[0]): (int(row[1]), row[2] or "", float(row[3])) for row in rows}
    order = [int(row[0]) for row in rows]
    chunks = list(session.scalars(
        select(models.DocumentChunk).where(models.DocumentChunk.id.in_(by_id))
    ))
    filenames = _filename_map(session, {chunk.document_id for chunk in chunks})
    hits: list[SearchHit] = []
    for chunk in chunks:
        _, locator, rank = by_id.get(chunk.id, (chunk.document_id, chunk.locator, 0.0))
        hits.append(_hit(chunk, query, locator=locator or chunk.locator, rank=rank,
                         engine="fts", filenames=filenames))
    hits.sort(key=lambda hit: (order.index(hit.chunk_id) if hit.chunk_id in order else 999,
                               hit.rank))
    return hits[:limit]


def _like_hits(
    session: Any, project_id: int, query: str, limit: int, *, document_id: int | None = None
) -> list[SearchHit]:
    stmt = (
        select(models.DocumentChunk)
        .join(models.Document, models.Document.id == models.DocumentChunk.document_id)
        .where(models.Document.project_id == project_id)
    )
    if document_id:
        stmt = stmt.where(models.DocumentChunk.document_id == int(document_id))
    needle, escaped = _like_pattern(query)
    stmt = stmt.where(models.DocumentChunk.text.like(f"%{escaped}%", escape="\\")).limit(limit * 4)
    chunks = list(session.scalars(stmt))
    if not chunks and " " in query:
        # no phrase match: accept a chunk holding every word, in any order, so a citation
        # split across a chunk boundary is still found. Requiring all of them is what
        # keeps a query for absent text from returning unrelated paragraphs.
        words = [w for w in re.split(r"\W+", query) if len(w) >= 3][:6]
        if words:
            clauses = [models.DocumentChunk.text.like(f"%{_like_pattern(w)[1]}%", escape="\\")
                       for w in words]
            stmt2 = (
                select(models.DocumentChunk)
                .join(models.Document, models.Document.id == models.DocumentChunk.document_id)
                .where(models.Document.project_id == project_id, *clauses)
                .limit(limit * 4)
            )
            if document_id:
                stmt2 = stmt2.where(models.DocumentChunk.document_id == int(document_id))
            chunks = list(session.scalars(stmt2))
    filenames = _filename_map(session, {chunk.document_id for chunk in chunks})
    terms = [term for term in re.split(r"\W+", query) if len(term) >= 3] or [query]
    scored: list[SearchHit] = []
    for chunk in chunks:
        text = chunk.text or ""
        rank = float(sum(text.lower().count(term.lower()) for term in terms))
        scored.append(_hit(chunk, query, locator=chunk.locator, rank=rank,
                           engine="like", filenames=filenames))
    scored.sort(key=lambda hit: (-hit.rank, hit.document_id, hit.ordinal))
    return scored[:limit]


def _like_pattern(query: str) -> tuple[str, str]:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return query, escaped


def _hit(
    chunk: models.DocumentChunk, query: str, *, locator: str, rank: float, engine: str,
    filenames: dict[int, str],
) -> SearchHit:
    return SearchHit(
        document_id=int(chunk.document_id),
        chunk_id=int(chunk.id),
        ordinal=int(chunk.ordinal or 0),
        page=chunk.page,
        locator=locator or chunk.locator or "",
        pinpoint=format_locator({"locator": locator or chunk.locator, "page": chunk.page,
                                 "heading": chunk.heading, "section": chunk.section}),
        snippet=_snippet(chunk.text or "", query),
        heading=chunk.heading or "",
        section=chunk.section or "",
        source_id=chunk.source_id,
        filename=filenames.get(chunk.document_id, ""),
        engine=engine,
        rank=rank,
    )


def _filename_map(session: Any, document_ids: Iterable[int]) -> dict[int, str]:
    ids = [int(value) for value in document_ids if value]
    if not ids:
        return {}
    rows = session.execute(
        select(models.Document.id, models.Document.original_filename).where(
            models.Document.id.in_(ids)
        )
    ).all()
    return {int(row[0]): (row[1] or "") for row in rows}


def _snippet(text: str, query: str, radius: int = SEARCH_SNIPPET_RADIUS) -> str:
    """A window around the first match, so the researcher sees why the hit ranked."""
    body = text or ""
    terms = [term for term in re.split(r"\W+", query or "") if len(term) >= 3]
    position = -1
    for term in [query, *terms]:
        found = body.lower().find(term.lower().strip())
        if found >= 0 and (position < 0 or found < position):
            position = found
    if position < 0:
        return re.sub(r"\s+", " ", body[:radius * 2]).strip()[: radius * 2]
    start = max(0, position - radius)
    end = min(len(body), position + radius)
    prefix = "…" if start else ""
    suffix = "…" if end < len(body) else ""
    return prefix + re.sub(r"\s+", " ", body[start:end]).strip() + suffix


# ------------------------------------------------------------------ listings


def document_stats(session: Any, project_id: int) -> dict[str, Any]:
    """Counts the intake screen shows: how much is stored and how much is readable."""
    rows = session.execute(
        select(
            models.Document.extraction_status, func.count(models.Document.id),
            func.coalesce(func.sum(models.Document.size_bytes), 0),
            func.coalesce(func.sum(models.Document.word_count), 0),
        ).where(models.Document.project_id == int(project_id)).group_by(
            models.Document.extraction_status
        )
    ).all()
    by_status = {str(row[0] or "PENDING"): {"documents": int(row[1]), "bytes": int(row[2]),
                                            "words": int(row[3])} for row in rows}
    chunk_count = int(session.scalar(
        select(func.count(models.DocumentChunk.id))
        .join(models.Document, models.Document.id == models.DocumentChunk.document_id)
        .where(models.Document.project_id == int(project_id))
    ) or 0)
    ocr_needed = int(session.scalar(
        select(func.count(models.Document.id)).where(
            models.Document.project_id == int(project_id),
            models.Document.ocr_recommended.is_(True),
        )
    ) or 0)
    return {
        "project_id": int(project_id),
        "by_status": by_status,
        "documents": sum(entry["documents"] for entry in by_status.values()),
        "bytes": sum(entry["bytes"] for entry in by_status.values()),
        "words": sum(entry["words"] for entry in by_status.values()),
        "chunks": chunk_count,
        "ocr_recommended": ocr_needed,
    }


def needs_attention(session: Any, project_id: int) -> list[dict[str, Any]]:
    """Documents whose extraction failed, is partial, or looks scanned."""
    rows = session.scalars(
        select(models.Document).where(
            models.Document.project_id == int(project_id),
            or_(
                models.Document.extraction_status.in_(
                    [text_module.STATUS_FAILED, text_module.STATUS_PARTIAL]
                ),
                models.Document.ocr_recommended.is_(True),
                models.Document.is_encrypted.is_(True),
            ),
        ).order_by(models.Document.id.desc()).limit(200)
    )
    return [
        {
            "document_id": document.id,
            "filename": document.original_filename,
            "status": document.extraction_status,
            "quality": document.text_quality,
            "ocr_recommended": bool(document.ocr_recommended),
            "encrypted": bool(document.is_encrypted),
            "error": (document.extraction_error or "")[:400],
        }
        for document in rows
    ]


def clear_for_external_upload(
    session: Any, document_id: int, *, allowed: bool, actor: str = "researcher",
    reason: str = "",
) -> models.Document | None:
    """The only sanctioned way to change the confidentiality gate, with an audit trail."""
    document = session.get(models.Document, int(document_id))
    if document is None:
        return None
    document.external_upload_allowed = bool(allowed)
    document.is_confidential = not bool(allowed)
    history = list((document.meta or {}).get("confidentiality_log") or [])
    history.append({
        "at": utc_now().isoformat(), "actor": actor[:64],
        "external_upload_allowed": bool(allowed), "reason": reason[:500],
    })
    document.meta = {**(document.meta or {}), "confidentiality_log": history[-50:]}
    session.flush()
    return document


def delete_document(session: Any, document_id: int, *, keep_file: bool = True) -> bool:
    """Drop the row (and its chunks). The stored bytes are kept unless ``keep_file=False``.

    Keeping the original file is the default because the source document is evidence; the
    bytes can be re-extracted, a mutated one cannot.
    """
    document = session.get(models.Document, int(document_id))
    if document is None:
        return False
    try:
        path: Path | None = text_module.resolve_stored_path(document.stored_path)
    except ValueError:
        path = None

    session.delete(document)
    session.flush()
    try:
        bind = session.get_bind()
        if getattr(bind.dialect, "name", "") == "sqlite":
            conn = session.connection()
            conn.execute(
                __import__("sqlalchemy").text("DELETE FROM fts_chunks WHERE document_id=:d"),
                {"d": int(document_id)},
            )
    except Exception:  # noqa: BLE001 - FTS mirror is optional
        pass
    if not keep_file and path is not None:
        try:
            if path.exists() and _is_under_upload_dir(path):
                path.unlink()
        except OSError as exc:
            log.warning("could not delete stored file %s: %s", path, exc)
    return True


def _is_under_upload_dir(path: Path) -> bool:
    try:
        from legalresearch.extraction.safe_files import upload_root

        return upload_root().resolve() in path.resolve().parents
    except Exception:  # noqa: BLE001
        return False


__all__ = [
    "IngestReport",
    "SearchHit",
    "UploadRejected",
    "clear_for_external_upload",
    "delete_document",
    "document_stats",
    "export_document_text",
    "get_chunks",
    "get_text",
    "ingest_file",
    "link_records_to_sources",
    "needs_attention",
    "reextract",
    "search_in_documents",
]
