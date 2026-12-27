"""Tests for the extraction / file-intake layer.

Every fixture file (PDF, DOCX) is generated at runtime into ``tmp_path``; nothing here
reads a checked-in binary and nothing here touches the repository's real SQLite file or
upload directory -- the engine is repointed at a temporary database and the upload root is
monkeypatched into ``tmp_path``.
"""
from __future__ import annotations

import io
import os
import struct
import zipfile
from pathlib import Path

import pymupdf
import docx as python_docx
import pytest

from legalresearch.db import models
from legalresearch.db.base import init_schema, session_scope, set_engine_for_url
from legalresearch.extraction import bibtex as bibtex_module
from legalresearch.extraction import isolated as isolated_module
from legalresearch.extraction import ris as ris_module
from legalresearch.extraction import safe_files
from legalresearch.extraction import text as text_module
from legalresearch.extraction.chunking import (
    build_locator, chunk_text, find_locators, format_locator, looks_like_heading_line,
    parse_locator,
)
from legalresearch.extraction.safe_files import (
    UploadRejected, describe, sanitise_filename, store_upload, validate_upload,
)
from legalresearch.extraction.text import (
    QUALITY_SCANNED, QUALITY_TEXT, STATUS_EXTRACTED, STATUS_FAILED, STATUS_PARTIAL,
    extract_document, extract_payload,
)
from legalresearch.services import documents as document_service

# --------------------------------------------------------------------- fixtures


class _FakeSettings:
    """Stand-in for the real settings so uploads land in tmp_path, never in ./data."""

    def __init__(self, root: Path, max_mb: int = 5) -> None:
        self.upload_dir = root
        self.upload_max_mb = max_mb
        self.allow_upload_extensions = (".pdf", ".docx", ".txt", ".csv", ".ris", ".bib")


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    """Redirect the upload root (and its size limit) for every test."""
    monkeypatch.setattr(safe_files, "get_settings", lambda: _FakeSettings(tmp_path / "uploads"))
    yield tmp_path / "uploads"


@pytest.fixture
def session(tmp_path):
    """A session on a throwaway database with the real schema (FTS included)."""
    from legalresearch.db import base as db_base

    saved = (db_base._engine, db_base._SessionFactory)
    engine = set_engine_for_url(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    info = init_schema(engine, with_fts=True)
    assert info["table_count"] > 10
    try:
        with session_scope() as db_session:
            yield db_session
    finally:
        engine.dispose()
        db_base._engine, db_base._SessionFactory = saved


@pytest.fixture
def project(session):
    from legalresearch.services.projects import create_project

    return create_project(session, title="Extraction test project", jurisdiction="India")


# --------------------------------------------------------------- fixture builders

JUDGMENT_PAGES = [
    [
        ("1. Facts and Background", 16, True),
        ("The petitioner filed a writ petition challenging the order dated 12.03.2024 under "
         "Section 10 of the Act as amended from time to time by the legislatures.", 11, False),
        ("Reliance was placed on (2024) 5 SCC 112 and on s. 10A of the Companies Act, 2013 "
         "which deals with the appointment of auditors and their removal.", 11, False),
    ],
    [
        ("2. Submissions", 16, True),
        ("Mr. Amit, learned senior counsel, submitted that the tribunal had no jurisdiction "
         "whatsoever to review the order impugned before this court in the present proceeding.", 11, False),
        ("He cited Rule 3 of the Rules of 2021 and clause (b) of the memorandum of association "
         "as the operative provisions governing the dispute between the parties here.", 11, False),
        ("The counsel for the respondent urged that the limitation period had expired long "
         "before the appeal was preferred and that no condonation application was ever moved.", 11, False),
    ],
    [
        ("3. Order", 16, True),
        ("For the reasons recorded above, and with reference to paragraph 23 of the impugned "
         "order, the petition is allowed with no order as to costs payable by either party.", 11, False),
    ],
]


def make_pdf(path: Path, pages=JUDGMENT_PAGES) -> Path:
    """A real multi-page PDF with typographic headings, written with pymupdf."""
    doc = pymupdf.open()
    for lines in pages:
        page = doc.new_page()
        y = 72.0
        for text, size, bold in lines:
            wrapped, current = [], ""
            for word in text.split():
                current = (current + " " + word).strip()
                if len(current) > 78:
                    wrapped.append(current)
                    current = ""
            if current:
                wrapped.append(current)
            for row in wrapped:
                page.insert_text((54, y), row, fontsize=size,
                                 fontname="Helvetica-Bold" if bold else "Helvetica")
                y += size * 1.5
            y += 18.0
    doc.save(str(path))
    doc.close()
    return path


def make_scanned_pdf(path: Path) -> Path:
    """A page with an image and no text layer: what a scanner produces."""
    doc = pymupdf.open()
    page = doc.new_page()
    pixmap = pymupdf.Pixmap(pymupdf.csGRAY, page.rect)
    page.insert_image(page.rect, pixmap=pixmap)
    doc.save(str(path))
    doc.close()
    return path


def make_encrypted_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), "Privileged advice that must stay in the library.")
    data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                      owner_pw="owner-secret", user_pw="user-secret")
    doc.close()
    path.write_bytes(data)
    return path


def make_docx(path: Path) -> Path:
    doc = python_docx.Document()
    doc.add_heading("Arbitration Agreement Review", 0)
    doc.add_heading("2.1 Scope of the Clause", level=2)
    doc.add_paragraph("The clause covers all disputes arising out of or in relation to the "
                      "agreement, including tortious claims.")
    doc.add_paragraph("Section 11 of the Act governs the appointment of arbitrators.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Issue"
    table.cell(0, 1).text = "Position"
    table.cell(1, 0).text = "Seat"
    table.cell(1, 1).text = "Mumbai"
    doc.add_heading("3. Seat and Law", level=1)
    doc.add_paragraph("Seat is Mumbai, therefore Part I of the Act applies to the proceeding.")
    doc.save(str(path))
    return path


RIS_TEXT = "\r\n".join([
    "TY  - JOUR",
    "TI  - Data Fiduciaries and the Duty of Care",
    "AU  - Kapoor, R.",
    "AU  - Sen, A.",
    "PY  - 2024",
    "JO  - Journal of Data Law",
    "VL  - 7",
    "IS  - 2",
    "SP  - 11",
    "EP  - 20",
    "DO  - 10.5555/dld.2024.0007",
    "UR  - https://example.org/dld/7",
    "KW  - privacy",
    "KW  - fiduciary duty",
    "N2  - An examination of the statutory duty owed by data",
    "    fiduciaries, with reference to section 8(5) of the Act.",
    "L1  - https://example.org/dld/7.pdf",
    "ER  - ",
    "",
    "TY  - BOOK",
    "TI  - Law of Evidence",
    "AU  - Singh, P.",
    "PY  - 2019",
    "PB  - Eastern Law House",
    "ER  - ",
    "",
])

RIS_MESSY = "\r\n".join([
    "This file was exported by a very old reference manager",
    "TY  - JOUR",
    "TI  - A Solitary Article",
    "AU  - Only, A.",
    "PY  - 2020",
    "ZZ - unknown tag preserved",
    "ER  - ",
    "TY  - CPART",
    "TI  - A record that forgot to close",
    "AU  - Forgotten, E.",
])

BIB_TEXT = "\n".join([
    "@string{jdl = \"Journal of Data Law\"}",
    "@comment{this file exercises the macro and brace paths}",
    "@article{kapoor2024fiduciaries,",
    "  author = {Kapoor, R. and Sen, A.},",
    "  title  = {The {Digital} Personal Data Act, 2023: consent \\& architecture},",
    "  journal = jdl # \", series two\",",
    "  year   = {2024},",
    "  volume = {7},",
    "  number = {2},",
    "  pages  = {11--20},",
    "  doi    = {10.5555/dld.2024.0007},",
    "  url    = {https://example.org/dld/7},",
    "  abstract = {Brace {nested {deeply}} inside \\% escapes and 100 \\% coverage},",
    "}",
    "@phdthesis{sen2021,",
    "  author = {Sen, A.},",
    "  title = {Sub-license Structures},",
    "  school = {National Law School},",
    "  year = {2021},",
    "  type = {PhD thesis}",
    "}",
    "@misc{broken2022,",
    "  title = {Unbalanced braces here",
    "  year = {2022}",
    "}",
])


# ------------------------------------------------------------------ safe_files


def test_extension_magic_mismatch_is_rejected(tmp_path):
    pdf_bytes = make_pdf(tmp_path / "real.pdf").read_bytes()
    docx_bytes = make_docx(tmp_path / "real.docx").read_bytes()

    zip_named_pdf = validate_upload("judgment.pdf", docx_bytes)
    assert zip_named_pdf.ok is False and zip_named_pdf.code == "MAGIC_MISMATCH"

    text_named_pdf = validate_upload("notes.pdf", b"%PDF-1.7\nnot really a pdf body\n")
    assert text_named_pdf.ok is False or text_named_pdf.sniffed_kind == "pdf"

    pdf_named_text = validate_upload("contract.txt", pdf_bytes)
    assert pdf_named_text.ok is False and pdf_named_text.code == "MAGIC_MISMATCH"

    exe = validate_upload("payload.exe", b"MZ\x90\x00binary")
    assert exe.ok is False and exe.code == "EXT_NOT_ALLOWED"

    empty = validate_upload("blank.pdf", b"")
    assert empty.ok is False and empty.code == "EMPTY_FILE"


def test_traversal_filename_is_neutralised(isolated_storage, project, session):
    for nasty in ("../../etc/passwd.pdf", r"..\..\Windows\system32\evil.pdf",
                  "CON.pdf", "/tmp/abs/paper.pdf", "....//....//x.pdf"):
        verdict = validate_upload(nasty, b"%PDF-1.4\ntraversal probe\n")
        assert verdict.ok, verdict.reason
        assert "/" not in verdict.safe_name and "\\" not in verdict.safe_name
        assert ".." not in verdict.safe_name
        assert verdict.filename_was_mangled

    stored = store_upload(project.id, "../../etc/passwd.pdf", b"%PDF-1.4\ntraversal probe\n")
    root = isolated_storage.resolve()
    target = Path(stored.path).resolve()
    assert target.is_relative_to(root), target
    assert target.parent == (root / f"project-{project.id}").resolve()
    assert ".." not in target.name and "/" not in target.name
    assert target.name.endswith("_passwd.pdf")
    assert Path(stored.path).read_bytes().startswith(b"%PDF-1.4")
    bare = sanitise_filename("../../x.pdf")
    assert bare == "x.pdf" and Path(bare).name == bare
    assert Path(sanitise_filename("CON.pdf")).name == "_CON.pdf"


def test_oversized_upload_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(safe_files, "get_settings",
                        lambda: _FakeSettings(tmp_path / "uploads", max_mb=1))
    big = b"%PDF-1.4\n" + b"x" * (1024 * 1024 + 64)
    verdict = validate_upload("huge.pdf", big)
    assert verdict.ok is False and verdict.code == "TOO_LARGE"
    with pytest.raises(UploadRejected) as excinfo:
        store_upload(1, "huge.pdf", big)
    assert excinfo.value.validated.code == "TOO_LARGE"


def test_store_upload_is_content_addressed_and_idempotent(isolated_storage, project):
    payload = b"%PDF-1.4\nfirst document bytes\n"
    first = store_upload(project.id, "a.pdf", payload)
    second = store_upload(project.id, "a.pdf", payload)
    assert first.sha256 == second.sha256 and len(first.sha256) == 64
    assert second.already_existed is True
    assert Path(first.path).name.startswith(first.sha16 + "_")
    assert first.size_bytes == len(payload)
    assert first.relative_path.startswith(f"project-{project.id}/")
    info = describe(first.path)
    assert info["exists"] and info["sha256"] == first.sha256
    assert describe(isolated_storage / "nope.pdf")["exists"] is False


def test_zip_bomb_style_docx_is_flagged(tmp_path, monkeypatch):
    import zipfile

    bomb = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml",
                         '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        # Above safe_files.ZIP_UNCOMPRESSED_LIMIT (5 MB), so the ratio arm of the guard applies.
        archive.writestr("word/document.xml", "<w:document/>" + "A" * 8_000_000)
    verdict = validate_upload("bomb.docx", bomb.read_bytes())
    assert verdict.ok is False and verdict.code in ("ZIP_BOMB", "CORRUPT_ARCHIVE")


# ------------------------------------------------------------------- chunking


def test_chunking_never_splits_a_citation():
    sentences = (
        "The court considered Section 10 of the Act. "
        "It then turned to (2024) 5 SCC 112 which is directly in point. "
        "Counsel relied on s. 10A of the Companies Act, 2013 instead. "
        "Paragraph 23 of the impugned order was set aside. "
        "Clause (b) of the memorandum was not pleaded in the replication. "
        "See also AIR 2010 SC 1234 and 2023 SCC OnLine SC 123 for the same proposition. "
    ) * 4
    chunks = chunk_text(sentences, 300, 40)
    assert chunks, "no chunks produced"
    citations = ["Section 10", "(2024) 5 SCC 112", "s. 10A", "AIR 2010 SC 1234",
                 "2023 SCC OnLine SC 123", "clause (b)"]
    for chunk in chunks:
        assert len(chunk.text) <= 300
        assert sentences[chunk.char_start:chunk.char_end] == chunk.text
        for cite in citations:
            for cut in range(2, len(cite)):
                assert not chunk.text.endswith(cite[:cut]), (
                    f"chunk boundary fell inside {cite!r} (ends with {cite[:cut]!r})"
                )
    for cite in citations:
        # Case-insensitive: the fixture prints "Clause (b)" at a sentence start.
        assert any(cite.lower() in chunk.text.lower() for chunk in chunks), f"{cite!r} vanished"


def test_find_locators_finds_statutory_and_case_references():
    text = ("Under Section 10 of the Act, and s. 10A(2) thereof, see (2024) 5 SCC 112; "
            "paragraph 23 (¶ 23) and clause (b) of Rule 3 apply on p. 45 of the report.")
    hits = find_locators(text)
    kinds = {hit.kind for hit in hits}
    assert {"statute_section", "case_citation", "paragraph", "clause"} <= kinds
    found = {hit.text for hit in hits}
    for needle in ("s. 10A", "(2024) 5 SCC 112", "¶ 23", "Section 10"):
        assert any(needle in value for value in found), f"{needle!r} not found in {found}"
    for hit in hits:
        assert text[hit.char_start:hit.char_end] == hit.text  # verbatim spans only


def test_format_locator_renders_pinpoints():
    assert format_locator({"locator": build_locator(p=12, para=3)}) == "p. 12 ¶ 3"
    rendered = format_locator({"locator": "heading:4. Liability|para:7"})
    assert rendered.startswith('heading "4. Liability"') and "7" in rendered
    assert parse_locator("p:2|para:5|part:2") == {"p": "2", "para": "5", "part": "2"}
    assert format_locator(None) == ""


# -------------------------------------------------------------------- PDF/DOCX


def test_pdf_page_numbers_are_accurate_and_pages_are_addressed(tmp_path):
    result = extract_payload(make_pdf(tmp_path / "j.pdf").read_bytes(), ".pdf")
    assert result.status == STATUS_EXTRACTED, result.error
    assert result.page_count == 3
    assert result.text_quality == QUALITY_TEXT
    assert result.ocr_recommended is False
    pages = {chunk.page for chunk in result.chunks}
    assert pages == {1, 2, 3}
    assert all(chunk.page == 2 for chunk in result.chunks if "Mr. Amit" in chunk.text)
    assert any("(2024) 5 SCC 112" in chunk.text for chunk in result.chunks if chunk.page == 1)
    assert all(format_locator(chunk).startswith("p. ") for chunk in result.chunks)
    assert result.verify_verbatim() == []
    ordinals = [chunk.ordinal for chunk in result.chunks]
    assert ordinals == sorted(ordinals) and len(set(ordinals)) == len(ordinals)


def test_pdf_headings_are_detected_from_typography(tmp_path):
    result = extract_payload(make_pdf(tmp_path / "h.pdf").read_bytes(), ".pdf")
    headings = {chunk.heading for chunk in result.chunks if chunk.heading}
    assert {"1. Facts and Background", "2. Submissions", "3. Order"} <= headings
    assert {chunk.section for chunk in result.chunks if chunk.section} == {"1", "2", "3"}
    heading_chunk = next(chunk for chunk in result.chunks
                         if chunk.text.startswith("3. Order"))
    assert heading_chunk.page == 3


def test_textless_pdf_is_reported_as_scanned_not_extracted(tmp_path):
    result = extract_payload(make_scanned_pdf(tmp_path / "scan.pdf").read_bytes(), ".pdf")
    assert result.text_quality == QUALITY_SCANNED
    assert result.ocr_recommended is True
    assert result.status == STATUS_PARTIAL  # the file opened; there is simply no text layer
    assert result.chunks == []
    assert "OCR" in result.error or "scanned" in result.error.lower()
    assert not result.full_text.strip()


def test_encrypted_pdf_is_handled_without_crashing(tmp_path):
    result = extract_payload(make_encrypted_pdf(tmp_path / "secret.pdf").read_bytes(), ".pdf")
    assert result.status == STATUS_FAILED
    assert result.is_encrypted is True
    assert result.chunks == []
    assert "password" in result.error.lower() or "encrypt" in result.error.lower()
    assert "password" in result.error.lower() or "encrypt" in result.error.lower()
    assert "never stored" in result.error.lower()


def test_corrupt_and_unsupported_payloads_degrade_gracefully(tmp_path):
    for payload, label in [
        (b"not a pdf at all", ".pdf"),
        (b"PK\x03\x04garbage", ".docx"),
        (b"#!/bin/sh\necho hi\n", ".sh"),
        (b"", ".txt"),
        (b"\x00\x01\x02\x03", ".pdf"),
    ]:
        result = extract_payload(payload, label)
        assert result.status == STATUS_FAILED, (label, result.status)
        assert result.error, label
        assert result.chunks == []


def test_docx_headings_captured_and_pages_are_not_invented(tmp_path):
    result = extract_payload(make_docx(tmp_path / "memo.docx").read_bytes(), ".docx")
    assert result.status == STATUS_EXTRACTED, result.error
    assert result.page_count is None
    assert all(chunk.page is None for chunk in result.chunks)  # never lie about pages
    assert "para:" in result.chunks[0].locator
    headings = {chunk.heading for chunk in result.chunks if chunk.heading}
    assert {"Arbitration Agreement Review", "2.1 Scope of the Clause", "3. Seat and Law"} <= headings
    assert any("Section 11" in chunk.text for chunk in result.chunks)
    tables = [chunk for chunk in result.chunks if "table:" in chunk.locator]
    assert tables and "Mumbai" in tables[0].text
    assert result.meta["declared_pages"] in (None, 1)
    assert result.verify_verbatim() == []


def test_plain_text_csv_and_markdown_locators():
    text_doc = "\n".join([
        "MEMORANDUM OF UNDERSTANDING", "",
        "The tenant shall pay rent on the first day of each calendar month.", "",
        "All other terms of the lease remain unchanged.", "\x0c",
        "SCHEDULE B", "", "Clause 5 is repealed by s. 10A of the Act.", "",
    ])
    result = extract_payload(text_doc.encode(), ".txt")
    assert result.status == STATUS_EXTRACTED
    assert result.page_count == 2  # only real page breaks (form feeds) produce pages
    assert {chunk.page for chunk in result.chunks} == {1, 2}
    assert all("para:" in chunk.locator for chunk in result.chunks)
    assert result.verify_verbatim() == []
    assert any("s. 10A" in chunk.text for chunk in result.chunks if chunk.page == 2)

    csv_rows = extract_payload(
        b"date,party,amount\n2024-01-05,Alpha Ltd,100\n2024-02-11,Beta,250\n", ".csv")
    assert [chunk.locator for chunk in csv_rows.chunks] == ["line:1", "line:2", "line:3"]
    assert csv_rows.verify_verbatim() == []

    markdown = extract_payload(b"# Heading One\n\nBody text about para. 4.\n", ".md")
    assert markdown.chunks[0].heading == "Heading One"
    assert looks_like_heading_line("4. Liability") and not looks_like_heading_line(
        "Section 11 of the Act governs the appointment of arbitrators, and nothing else.")


def test_ris_round_trip_preserves_authors_year_and_doi():
    parsed = ris_module.parse_ris_records(RIS_TEXT)
    assert len(parsed.records) == 2, parsed.warnings
    first = parsed.records[0]
    assert first["authors"] == ["Kapoor, R.", "Sen, A."]
    assert first["year"] == 2024
    assert first["doi"] == "10.5555/dld.2024.0007"
    assert first["title"].startswith("Data Fiduciaries")
    assert "section 8(5)" in first["abstract"].replace("\n", " ")

    written = ris_module.write_ris(parsed.records)
    again = ris_module.parse_ris_records(written)
    assert len(again.records) == 2, again.warnings
    for before, after in zip(parsed.records, again.records):
        assert before["authors"] == after["authors"]
        assert before["year"] == after["year"]
        assert before["doi"] == after["doi"]
        assert before["title"] == after["title"]
        assert before["abstract"] == after["abstract"]
    assert parsed.warnings == []


def test_ris_malformed_input_yields_warnings_not_exceptions():
    records, warnings = ris_module.parse_ris(RIS_MESSY)
    assert len(records) == 2
    assert warnings, "malformed lines must be reported"
    assert any("ZZ" in w or "unknown" in w.lower() for w in warnings)
    assert any("ER" in w or "missing" in w.lower() for w in warnings)
    assert records[1]["title"] == "A record that forgot to close"
    clean, dirty = ris_module.parse_ris("complete garbage\n\x00\x01\nmore garbage")
    assert clean == []
    assert dirty and isinstance(dirty[0], str)


def test_bibtex_nested_braces_macros_and_escapes():
    parsed = bibtex_module.parse_bibtex_entries(BIB_TEXT)
    assert len(parsed.entries) == 3, parsed.warnings
    article = parsed.entries[0]
    assert article["type"] == "article"
    assert article["authors"] == ["Kapoor, R.", "Sen, A."]
    assert article["title"] == "The Digital Personal Data Act, 2023: consent & architecture"
    assert article["journal"].startswith("Journal of Data Law")
    assert "100 % coverage" in article["abstract"]
    assert article["year"] == 2024
    thesis = parsed.entries[1]
    assert thesis["type"] == "phdthesis" and thesis["year"] == 2021
    assert parsed.warnings, "the unbalanced @misc entry should be reported"


def test_bibtex_round_trip_preserves_citation_fields():
    parsed = bibtex_module.parse_bibtex_entries(BIB_TEXT)
    written = bibtex_module.write_bibtex(parsed.entries, macros=parsed.macros)
    again = bibtex_module.parse_bibtex_entries(written)
    assert len(again.entries) >= 2
    for before, after in zip(parsed.entries[:2], again.entries[:2]):
        for key in ("title", "year", "doi", "url"):
            assert (before.get(key) or "") == (after.get(key) or ""), key
        assert before["authors"] == after["authors"]
    assert again.entries[0]["journal"].startswith("Journal of Data Law")
    assert "\\&" in written or "&" in written


# ----------------------------------------------------------------- ingest service


def test_ingest_file_end_to_end_for_ris_import(session, project, tmp_path):
    payload = RIS_TEXT.encode("utf-8")
    document = document_service.ingest_file(session, project.id, "refs.ris", payload)
    session.flush()

    assert document.id
    assert document.extraction_status == STATUS_EXTRACTED
    assert document.extension == ".ris"
    assert document.size_bytes == len(payload)
    assert document.sha256 and len(document.sha256) == 64
    assert document.media_class == "RIS"
    chunks = document_service.get_chunks(session, document.id)
    assert len(chunks) == 2
    assert [chunk.locator for chunk in chunks] == ["rec:1", "rec:2"]
    assert all(chunk.text in document_service.get_text(session, document.id) for chunk in chunks)
    # the bibliographic records became real sources through the normal dedupe path
    sources = list(session.scalars(
        select_sources().where(models.ResearchSource.project_id == project.id)))
    titles = {source.title for source in sources}
    assert "Data Fiduciaries and the Duty of Care" in titles
    assert "Law of Evidence" in titles
    Kapoor = next(source for source in sources
                  if source.title.startswith("Data Fiduciaries"))
    assert Kapoor.authors == ["Kapoor, R.", "Sen, A."]
    assert Kapoor.year == 2024
    assert Kapoor.doi == "10.5555/dld.2024.0007"
    assert document.source_id == Kapoor.id or document.source_id in {s.id for s in sources}
    assert Kapoor.code.startswith("SRC-")
    hits = document_service.search_in_documents(session, project.id, "fiduciaries")
    assert hits and hits[0].document_id == document.id
    assert hits[0].pinpoint


def select_sources():
    return __import__("sqlalchemy").select(models.ResearchSource)


def test_ingest_file_stores_pdf_and_docx_with_pinpoints(session, project, tmp_path):
    pdf = make_pdf(tmp_path / "judgment.pdf")
    document = document_service.ingest_file(session, project.id, "Judgment (1).pdf",
                                            pdf.read_bytes())
    assert document.extraction_status == STATUS_EXTRACTED
    assert document.page_count == 3
    assert document.word_count > 60
    assert document.extractor == "pymupdf"
    rows = document_service.get_chunks(session, document.id)
    assert rows and rows[0].page == 1
    assert any(row.heading == "2. Submissions" and row.page == 2 for row in rows)
    export = document_service.export_document_text(session, document.id)
    assert "[p. 2" in export and "CONFIDENTIAL" in export

    docx_document = document_service.ingest_file(
        session, project.id, "memo.docx", make_docx(tmp_path / "memo.docx").read_bytes())
    assert docx_document.extraction_status == STATUS_EXTRACTED
    assert docx_document.page_count is None
    assert all(row.page is None for row in document_service.get_chunks(session, docx_document.id))
    assert docx_document.media_class == "DOCX"


def test_documents_default_to_confidential_and_no_external_upload(session, project, tmp_path):
    document = document_service.ingest_file(
        session, project.id, "notes.txt", b"Researcher notes about the hearing.\n")
    assert document.is_confidential is True
    assert document.external_upload_allowed is False
    assert "confidentiality" in (document.meta or {})
    cleared = document_service.clear_for_external_upload(
        session, document.id, allowed=True, actor="mohit", reason="public judgment")
    assert cleared.external_upload_allowed is True and cleared.is_confidential is False
    assert cleared.meta["confidentiality_log"][-1]["actor"] == "mohit"


def test_duplicate_bytes_reuse_one_document_row(session, project, tmp_path):
    payload = make_pdf(tmp_path / "dup.pdf").read_bytes()
    first = document_service.ingest_file(session, project.id, "a.pdf", payload)
    report = document_service.IngestReport()
    second = document_service.ingest_file(session, project.id, "b.pdf", payload, report=report)
    assert first.id == second.id
    assert report.reused is True
    assert session.query(models.Document).filter(
        models.Document.project_id == project.id).count() == 1


def test_ingest_rejects_bad_upload_with_typed_error(session, project):
    with pytest.raises(UploadRejected) as excinfo:
        document_service.ingest_file(session, project.id, "virus.exe", b"MZ\x90\x00junk")
    assert excinfo.value.validated.code == "EXT_NOT_ALLOWED"
    assert session.query(models.Document).count() == 0


def test_extract_document_records_failure_for_missing_file(session, project):
    document = models.Document(
        project_id=project.id, original_filename="ghost.pdf",
        stored_path=f"project-{project.id}/0000000000000000_ghost.pdf",
        sha256="0" * 64, extension=".pdf", is_confidential=True,
        external_upload_allowed=False,
    )
    session.add(document)
    session.flush()
    result = extract_document(session, document.id)
    assert result.status == STATUS_FAILED
    assert "read" in result.error.lower()
    session.flush()
    assert document.extraction_status == STATUS_FAILED
    assert document.extraction_error
    # a document id that does not exist must not raise either
    assert extract_document(session, 999999).status == STATUS_FAILED


def test_reextract_is_idempotent_and_keeps_ordinals_stable(session, project, tmp_path):
    document = document_service.ingest_file(
        session, project.id, "judgment.pdf", make_pdf(tmp_path / "j2.pdf").read_bytes())
    before = [(chunk.ordinal, chunk.page, chunk.locator, chunk.text)
              for chunk in document_service.get_chunks(session, document.id)]
    result = document_service.reextract(session, document.id)
    after = [(chunk.ordinal, chunk.page, chunk.locator, chunk.text)
             for chunk in document_service.get_chunks(session, document.id)]
    assert result.status == STATUS_EXTRACTED
    assert before == after
    assert [ordinal for ordinal, *_ in after] == list(range(len(after)))


def test_search_and_get_text_round_trip(session, project, tmp_path):
    document = document_service.ingest_file(
        session, project.id, "order.pdf", make_pdf(tmp_path / "order.pdf").read_bytes())
    session.commit()

    hits = document_service.search_in_documents(session, project.id, "limitation period")
    assert hits, "expected a hit for a phrase that is in the document"
    hit = hits[0]
    assert hit.engine in ("fts", "like")
    assert hit.page in (2, 3)
    assert hit.pinpoint.startswith("p. ")
    assert "limitation" in hit.snippet.lower()

    page_two = document_service.get_text(session, document.id, page=2)
    assert "tribunal" in page_two.lower()
    whole = document_service.get_text(session, document.id)
    assert len(whole) > len(page_two)

    assert document_service.search_in_documents(session, project.id, "") == []
    assert document_service.search_in_documents(session, project.id, "zzqxx not present") == []
    stats = document_service.document_stats(session, project.id)
    assert stats["documents"] == 1 and stats["chunks"] >= 6
    assert document_service.needs_attention(session, project.id) == []


def test_scanned_document_survives_the_whole_pipeline(session, project, tmp_path):
    document = document_service.ingest_file(
        session, project.id, "scan.pdf", make_scanned_pdf(tmp_path / "scan.pdf").read_bytes())
    assert document.extraction_status == STATUS_PARTIAL
    assert document.text_quality == QUALITY_SCANNED
    assert document.ocr_recommended is True
    assert document.extraction_error
    assert document_service.get_chunks(session, document.id) == []
    attention = document_service.needs_attention(session, project.id)
    assert attention and attention[0]["ocr_recommended"] is True
    # the original bytes are untouched: extraction only ever read the file
    stored = Path(safe_files.upload_root() / document.stored_path)
    assert stored.read_bytes() == (tmp_path / "scan.pdf").read_bytes()
    export = document_service.export_document_text(session, document.id)
    assert "quality=LIKELY_SCANNED" in export


def test_bibtex_ingest_creates_sources_with_metadata(session, project):
    document = document_service.ingest_file(session, project.id, "refs.bib",
                                            BIB_TEXT.encode("utf-8"))
    assert document.extension == ".bib"
    assert document.extraction_status == STATUS_EXTRACTED
    sources = list(session.scalars(select_sources().where(
        models.ResearchSource.project_id == project.id)))
    titles = {source.title for source in sources}
    assert any("Digital Personal Data Act" in title for title in titles), titles
    article = next(source for source in sources if "Digital" in source.title)
    assert article.authors == ["Kapoor, R.", "Sen, A."]
    assert article.year == 2024
    assert article.doi == "10.5555/dld.2024.0007"
    assert article.paper is not None, "a scholarly source should get its paper row"
    assert article.paper.volume == "7"


def test_delete_document_keeps_bytes_by_default(session, project, tmp_path):
    payload = make_pdf(tmp_path / "del.pdf").read_bytes()
    document = document_service.ingest_file(session, project.id, "del.pdf", payload)
    stored = Path(safe_files.upload_root() / document.stored_path)
    assert stored.exists()
    assert document_service.delete_document(session, document.id) is True
    assert stored.exists(), "the source bytes are evidence; deleting the row must not delete them"
    assert document_service.get_chunks(session, document.id) == []


# ------------------------------------------------------- SEC-004 hostile uploads


def _docx_with_active_content(tmp_path: Path) -> Path:
    base_bytes = make_docx(tmp_path / "base_active.docx").read_bytes()
    out = tmp_path / "active.docx"
    external = (
        '<Relationship Id="rId999" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
        'attachedTemplate" Target="http://example.invalid/t.dotm" TargetMode="External"/>'
    )
    with zipfile.ZipFile(io.BytesIO(base_bytes)) as src, \
            zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        rels_written = False
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "word/_rels/document.xml.rels":
                text = data.decode("utf-8").replace("</Relationships>", external + "</Relationships>")
                data = text.encode("utf-8")
                rels_written = True
            dst.writestr(info, data)
        if not rels_written:
            dst.writestr(
                "word/_rels/document.xml.rels",
                '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                'package/2006/relationships">' + external + "</Relationships>",
            )
        dst.writestr("word/vbaProject.bin", b"OLE-MACRO-STUB")
        dst.writestr("word/embeddings/oleObject1.bin", b"EMBEDDED-STUB")
    return out


def _patch_central_file_size(raw: bytes, suffix: str, new_size: int) -> bytes:
    buf = bytearray(raw)
    position = 0
    while True:
        index = buf.find(b"PK\x01\x02", position)
        if index < 0:
            raise AssertionError("central directory entry not found")
        name_len = struct.unpack_from("<H", buf, index + 28)[0]
        extra_len = struct.unpack_from("<H", buf, index + 30)[0]
        comment_len = struct.unpack_from("<H", buf, index + 32)[0]
        name = bytes(buf[index + 46:index + 46 + name_len]).decode("utf-8", "replace")
        if name.endswith(suffix):
            struct.pack_into("<I", buf, index + 24, new_size)
            return bytes(buf)
        position = index + 46 + name_len + extra_len + comment_len


def test_archive_entries_with_traversal_symlinks_nesting_and_macros_are_controlled(tmp_path):
    def zip_docx(extra: list[tuple[str, bytes, int]]):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml",
                             '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                             'package/2006/content-types"/>')
            archive.writestr("word/document.xml", "<w:document/>")
            for name, data, attr in extra:
                info = zipfile.ZipInfo(name)
                info.external_attr = attr
                archive.writestr(info, data)
        return buf.getvalue()

    traversal = validate_upload("a.docx", zip_docx([("../evil.txt", b"x", 0)]))
    assert traversal.ok is False and traversal.code == "ARCHIVE_UNSAFE_PATH"

    symlink = validate_upload("b.docx", zip_docx([("word/link.xml", b"x", 0o120777 << 16)]))
    assert symlink.ok is False and symlink.code == "ARCHIVE_SYMLINK"

    deep_name = "word/" + "a/" * 14 + "deep.xml"
    nested = validate_upload("c.docx", zip_docx([(deep_name, b"x", 0)]))
    assert nested.ok is False and nested.code == "ARCHIVE_NESTING"

    active = _docx_with_active_content(tmp_path)
    verdict = validate_upload("active.docx", active.read_bytes())
    assert verdict.ok is True, verdict.reason
    assert any(label.startswith("vba_macro_part:") for label in verdict.active_content)
    assert any(label.startswith("embedded_object:") for label in verdict.active_content)
    assert any(label.startswith("external_relationship:") for label in verdict.active_content)
    assert any("never executed" in warning for warning in verdict.warnings)
    extracted = text_module.extract_payload(active.read_bytes(), ".docx")
    assert extracted.status in (STATUS_EXTRACTED, STATUS_PARTIAL)
    assert extracted.chunks, "active parts must not prevent reading ordinary document text"
    assert any(label.startswith("vba_macro_part:") for label in extracted.meta["active_content"])
    assert any("never executed" in warning for warning in extracted.warnings)


def test_deceptive_zip_headers_are_caught_by_the_streaming_probe(tmp_path):
    bomb = tmp_path / "liar.docx"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml",
                         '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                         'package/2006/content-types"/>')
        archive.writestr("word/document.xml", "<w:document/>" + "A" * 8_000_000)
    patched = _patch_central_file_size(bomb.read_bytes(), "word/document.xml", 100)
    verdict = validate_upload("liar.docx", patched)
    assert verdict.ok is False and verdict.code in ("ZIP_BOMB", "CORRUPT_ARCHIVE"), verdict.code


def test_pdf_and_docx_size_page_object_block_and_time_limits(tmp_path, monkeypatch):
    base = dict(safe_files.DEFAULT_EXTRACTION_LIMITS)
    base["isolate"] = False

    monkeypatch.setattr(text_module, "extraction_limits",
                        lambda: {**base, "pdf_max_pages": 2})
    pages = text_module.extract_payload(make_pdf(tmp_path / "pages.pdf").read_bytes(), ".pdf")
    assert pages.status == STATUS_FAILED and "page limit" in pages.error.lower()

    monkeypatch.setattr(text_module, "extraction_limits",
                        lambda: {**base, "pdf_max_objects": 1})
    objects = text_module.extract_payload(make_pdf(tmp_path / "obj.pdf").read_bytes(), ".pdf")
    assert objects.status == STATUS_FAILED and "object limit" in objects.error.lower()

    monkeypatch.setattr(text_module, "extraction_limits",
                        lambda: {**base, "docx_max_blocks": 2})
    blocks = text_module.extract_payload(make_docx(tmp_path / "blocks.docx").read_bytes(), ".docx")
    assert blocks.status == STATUS_FAILED and "block limit" in blocks.error.lower()

    monkeypatch.setattr(text_module, "extraction_limits",
                        lambda: {**base, "time_limit_s": 5.0})
    calls = {"count": 0}

    def fake_monotonic() -> float:
        calls["count"] += 1
        return 0.0 if calls["count"] == 1 else 10_000.0

    monkeypatch.setattr(text_module.time, "monotonic", fake_monotonic)
    timed = text_module.extract_payload(make_pdf(tmp_path / "slow.pdf").read_bytes(), ".pdf")
    assert timed.status == STATUS_PARTIAL and "time limit" in timed.error.lower()
    assert timed.chunks == []


def test_isolated_parser_timeout_and_crash_are_contained(tmp_path, monkeypatch):
    timed = isolated_module.run_isolated(
        make_pdf(tmp_path / "tiny.pdf").read_bytes(), ".pdf",
        limits={"time_limit_s": 0.05, "kill_grace_s": 0.0})
    assert timed["status"] == STATUS_FAILED
    assert "time limit" in timed["error"].lower()

    class FakeCompleted:
        returncode = 9
        stdout = b""
        stderr = b"boom\n"

    monkeypatch.setattr(isolated_module.subprocess, "run",
                        lambda *args, **kwargs: FakeCompleted())
    crashed = isolated_module.run_isolated(b"%PDF-1.4\n", ".pdf", limits={})
    assert crashed["status"] == STATUS_FAILED
    assert "crashed" in crashed["error"].lower() and "exit code 9" in crashed["error"]

    class BadOutput:
        returncode = 0
        stdout = b"not json"
        stderr = b""

    monkeypatch.setattr(isolated_module.subprocess, "run",
                        lambda *args, **kwargs: BadOutput())
    unreadable = isolated_module.run_isolated(b"%PDF-1.4\n", ".pdf", limits={})
    assert unreadable["status"] == STATUS_FAILED and "unreadable" in unreadable["error"].lower()


def test_malformed_pdfs_degrade_to_visible_failures(tmp_path):
    payloads = [
        b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog",
        b"%PDF-1.4\n" + b"\x00\xff\x13\x37" * 512,
        b"%PDF-\n%%EOF\n",
    ]
    for index, payload in enumerate(payloads):
        result = text_module.extract_payload(payload, ".pdf")
        assert result.status in (STATUS_FAILED, STATUS_PARTIAL), result.status
        assert result.error, f"case {index} must explain why it failed"
        assert result.verify_verbatim() == []


def test_stored_path_cannot_escape_upload_root_even_from_tampered_rows(
        session, project, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("TOP SECRET VICTIM CONTENT", encoding="utf-8")
    with pytest.raises(ValueError):
        text_module.resolve_stored_path("../victim.txt")
    with pytest.raises(ValueError):
        text_module.resolve_stored_path(str(victim))
    with pytest.raises(ValueError):
        text_module.resolve_stored_path("bad\x00name.txt")

    document = models.Document(
        project_id=project.id, original_filename="victim.txt",
        stored_path=str(victim), sha256="a" * 64, extension=".txt",
        is_confidential=True, external_upload_allowed=False,
    )
    session.add(document)
    session.flush()
    result = extract_document(session, document.id)
    assert result.status == STATUS_FAILED
    assert "TOP SECRET" not in result.full_text
    assert "TOP SECRET" not in " ".join(chunk.text for chunk in result.chunks)
    assert document_service.delete_document(session, document.id, keep_file=False) is True
    assert victim.exists(), "a tampered stored_path must never delete a file outside uploads"

    assert safe_files.project_token("CON").startswith("_")
    token = safe_files.project_token("../../escape")
    assert "/" not in token and "\\" not in token and ".." not in token

    link = safe_files.upload_root() / "escape-link.txt"
    safe_files.upload_root().mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(victim, link)
    except (OSError, NotImplementedError):
        pass
    else:
        with pytest.raises(ValueError):
            text_module.resolve_stored_path("escape-link.txt")


def test_interrupted_write_failed_extraction_and_tampering_are_retryable(
        session, project, tmp_path, monkeypatch):
    payload = make_pdf(tmp_path / "retry.pdf").read_bytes()

    def broken_replace(*args, **kwargs):
        raise OSError("simulated disk full during replace")

    monkeypatch.setattr(safe_files.os, "replace", broken_replace)
    with pytest.raises(OSError):
        safe_files.store_upload(project.id, "retry.pdf", payload)
    project_dir = safe_files.upload_root() / f"project-{project.id}"
    assert not list(project_dir.glob("*")) if project_dir.exists() else True
    monkeypatch.undo()
    stored = safe_files.store_upload(project.id, "retry.pdf", payload)
    assert Path(stored.path).read_bytes() == payload

    monkeypatch.setattr(safe_files, "get_settings",
                        lambda: _FakeSettings(tmp_path / "uploads"))
    document = document_service.ingest_file(session, project.id, "retry.pdf", payload)
    session.commit()
    assert document.extraction_status == STATUS_EXTRACTED

    original_replace = text_module._replace_chunks

    def crash_replace(*args, **kwargs):
        raise RuntimeError("simulated crash while replacing chunks")

    monkeypatch.setattr(text_module, "_replace_chunks", crash_replace)
    failed = document_service.reextract(session, document.id)
    assert failed.status == STATUS_FAILED
    assert "persistence failed" in failed.error.lower()
    monkeypatch.setattr(text_module, "_replace_chunks", original_replace)
    recovered = document_service.reextract(session, document.id)
    assert recovered.status == STATUS_EXTRACTED, recovered.error
    assert document_service.get_chunks(session, document.id), "retry must rebuild the chunks"

    stored_file = Path(safe_files.upload_root() / document.stored_path)
    stored_file.write_bytes(b"MZ\x90\x00tampered-after-validation")
    tampered = document_service.reextract(session, document.id)
    assert tampered.status == STATUS_FAILED
    assert "revalidation" in tampered.error.lower()
