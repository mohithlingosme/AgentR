"""Document management: uploads, extraction state, in-library search, consent flags.

Reachable two ways: as the "Document management" page in `app.py`, and from the sidebar
of any view. Nothing here contacts a provider — the files come off the researcher's own
disk, and the only network-shaped thing in the module is the confidentiality flag, which
gates whether another component may send extracted text somewhere else.

Two honesty rules are load-bearing in this view:
  * every document enters confidential (`is_confidential=True`,
    `external_upload_allowed=False`); clearing that is a named human act with a reason,
    and clearing it never transmits anything by itself;
  * deleting a row does not delete the bytes by default — the uploaded file is evidence.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

from legalresearch.ui import approvals, common

_FALLBACK_TYPES = ("pdf", "docx", "txt", "csv", "ris", "bib")
_INTAKE_KEY = "_lrp_last_intake"


def _uploader_types() -> list[str]:
    """The configured upload allowlist, as `st.file_uploader` wants it (no dots)."""
    raw = getattr(common.settings(), "allow_upload_extensions", None) or _FALLBACK_TYPES
    out: list[str] = []
    for item in raw:
        text = str(item).strip().lower().lstrip(".")
        if text and text not in out:
            out.append(text)
    return out or list(_FALLBACK_TYPES)


def render_documents(session, project) -> None:
    st.subheader("Document management")
    st.caption(
        "PDF, DOCX, TXT, CSV, RIS and BibTeX are accepted, subject to the configured allowlist. "
        "The original bytes are always preserved under `settings.upload_dir`; extraction writes "
        "addressable chunks beside them so every quote can carry a pinpoint."
    )
    if project is None:
        common.empty_state(
            "No project selected.",
            "Documents belong to a project, so nothing can be stored or listed without one. No "
            "unfiled holding area exists, because a source with no project has no citation context.",
            "Sidebar ‣ New project ‣ Create project, or pick an existing project above.",
        )
        return

    with common.guard("Upload"):
        _upload_block(session, project)
    with common.guard("Intake report"):
        _intake_report(session)
    with common.guard("Library state"):
        _stats_block(session, project)
    documents = _listing(session, project)
    with common.guard("Search"):
        _search_block(session, project, documents)
    with common.guard("Text viewer"):
        _viewer_block(session, project, documents)
    with common.guard("Confidentiality"):
        _consent_block(session, project, documents)
    with common.guard("Re-extract and remove"):
        _housekeeping_block(session, project, documents)


# --------------------------------------------------------------------------- upload


def _upload_block(session, project) -> None:
    from legalresearch.services import documents as doc_svc

    s = common.settings()
    types = _uploader_types()
    st.markdown("### Upload")
    st.caption(
        f"Accepted: {', '.join('.' + t for t in types)} · ceiling {s.upload_max_mb} MB per file · "
        f"stored under `{s.upload_dir}`. Magic bytes are sniffed and must agree with the extension, "
        "so a renamed executable is refused rather than half-read."
    )
    files = st.file_uploader(
        "Add source files", type=types, accept_multiple_files=True, key="doc_upload",
        help="Nothing is sent anywhere: the bytes stay on this machine. Each file is stored once — "
             "a byte-identical repeat reuses the existing document row.",
    )
    if not files:
        st.caption("No file chosen. The views below show what is already in the library.")
        return

    st.markdown(f"Chosen: {', '.join(common.clip(getattr(f, 'name', f), 60) for f in files[:12])}")
    kind = st.selectbox(
        "Treat bibliographic records in these files as",
        ["(auto-detect)", "scholarly_publication", "primary_legal_authority",
         "official_policy_document", "secondary_commentary"],
        key="doc_kind",
        help="Only affects RIS/BibTeX imports: it sets the SourceKind of the records parsed out of "
             "them. Titles, years and DOIs are taken from the file, never invented.",
    )

    if not st.button("Ingest chosen files", key="doc_ingest", type="primary",
                     help="Calls services.documents.ingest_file for each chosen file, then commits."):
        st.caption("Nothing has been written yet — the chosen files are held in the browser until you press ingest.")
        return

    results: list[dict[str, Any]] = []
    for handle in files:
        name = str(getattr(handle, "name", handle) or "upload")
        try:
            data = handle.getvalue() if hasattr(handle, "getvalue") else handle.read()
        except Exception as exc:  # noqa: BLE001
            results.append({"filename": name, "ok": False, "code": "READ_FAILED",
                            "detail": f"the chosen file could not be read: {common.exception_text(exc)}"})
            continue
        report = doc_svc.IngestReport()
        try:
            document = doc_svc.ingest_file(
                session, project.id, name, data or b"", report=report,
                kind=None if kind.startswith("(") else kind,
            )
        except doc_svc.UploadRejected as exc:
            validated = getattr(exc, "validated", None)
            results.append({
                "filename": name, "ok": False,
                "code": getattr(validated, "code", "") or "REJECTED",
                "detail": str(exc),
            })
            continue
        except Exception as exc:  # noqa: BLE001 - one bad file must not lose the others
            results.append({"filename": name, "ok": False, "code": type(exc).__name__,
                            "detail": common.exception_text(exc)})
            session.rollback()
            continue
        extraction = report.extraction
        results.append({
            "filename": name, "ok": True,
            "code": "",
            "document_id": getattr(document, "id", None),
            "reused": bool(report.reused),
            "status": getattr(extraction, "status", document.extraction_status),
            "detail": "; ".join(report.warnings[:4]) or "stored and extracted",
        })

    ok, err = common.commit(session)
    if not ok:
        for row in results:
            row["detail"] = f"{row['detail']} | commit failed: {err}".strip(" |")
            row["ok"] = False

    from legalresearch.services import projects as project_svc

    common.attempt("audit", project_svc.audit, session, project.id, "ui.documents_ingested",
                   "document", "", after={"files": len(results),
                                          "accepted": sum(1 for r in results if r["ok"]),
                                          "transmitted": False},
                   actor="researcher", actor_kind="USER")
    common.commit(session)
    st.session_state[_INTAKE_KEY] = results
    st.rerun()


def _intake_report(session) -> None:
    results = st.session_state.get(_INTAKE_KEY) or []
    if not results:
        return
    st.markdown("### Last ingest")
    rows = [{
        "filename": common.clip(r.get("filename"), 60), "stored": common.cell(r.get("ok")),
        "document_id": r.get("document_id") or "—", "reused existing": common.cell(r.get("reused")),
        "extraction": r.get("status") or "—", "code": r.get("code") or "—",
        "detail": common.clip(r.get("detail"), 200),
    } for r in results]
    common.show_table(rows, ["filename", "stored", "document_id", "reused existing", "extraction",
                             "code", "detail"])
    refused = [r for r in results if not r.get("ok")]
    if refused:
        st.warning(f"{len(refused)} file(s) were refused. Nothing partial was written for them; the reason is "
                   "the service's own, verbatim above.")
    else:
        st.caption("Every chosen file either became a document row or matched a byte-identical existing one.")
    if st.button("Dismiss this ingest report", key="doc_intake_dismiss"):
        st.session_state.pop(_INTAKE_KEY, None)
        st.rerun()


# --------------------------------------------------------------------------- state


def _stats_block(session, project) -> None:
    from legalresearch.services import documents as doc_svc

    stats, err = common.attempt("document_stats", doc_svc.document_stats, session, project.id, default={})
    if err:
        st.error(f"document_stats failed: {err}")
        return
    attention, aerr = common.attempt("needs_attention", doc_svc.needs_attention, session, project.id, default=[])
    st.markdown("### Library state")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Documents", stats.get("documents", 0))
    c2.metric("Chunks", stats.get("chunks", 0))
    c3.metric("Words extracted", f"{stats.get('words', 0):,}")
    c4.metric("Bytes stored", f"{(stats.get('bytes', 0) or 0) / 1024:,.0f} KiB")
    c5.metric("Flagged for attention", len(attention or []) if not aerr else "—",
              delta="OCR / failed / encrypted" if attention else "none", delta_color="off")
    by_status = stats.get("by_status") or {}
    if by_status:
        common.show_table(
            [{"extraction_status": k, "documents": v.get("documents"), "bytes": v.get("bytes"),
              "words": v.get("words")} for k, v in sorted(by_status.items())],
            ["extraction_status", "documents", "bytes", "words"])
    else:
        st.caption("No document has been stored for this project yet, so there is nothing to count.")
    if aerr:
        st.error(f"needs_attention failed: {aerr}")
    elif attention:
        st.markdown("**Documents the extraction layer itself flagged**")
        common.show_table(attention, ["document_id", "filename", "status", "quality", "ocr_recommended",
                                     "encrypted", "error"])
        st.caption("These are the service's own flags: a scanned PDF stays `LIKELY_SCANNED` until an OCR pass "
                   "writes text, and an empty extraction is reported as empty rather than quoted from.")
    st.caption(f"Storage path in force: `{common.settings().upload_dir}`")


def _listing(session, project):
    from legalresearch.db import models

    st.markdown("### Stored documents")
    documents = sorted(common.read_rows(session, models.Document, project.id, order="id", limit=400),
                       key=lambda d: d.id, reverse=True)
    if not documents:
        common.empty_state(
            "No document is stored for this project.",
            "Search, pinpoints and the full-text views below have nothing to work on. RIS/BibTeX imports "
            "also create source records, so an empty list here means no file has been ingested at all.",
            "Choose files under Upload and press 'Ingest chosen files'.",
            "A pipeline run that downloads an authority's text also lands in this list, marked with its origin.",
        )
        return documents
    rows = []
    for d in documents:
        meta = d.meta or {}
        rows.append({
            "id": d.id,
            "filename": common.clip(d.original_filename, 55),
            "ext": d.extension,
            "size_kib": round((d.size_bytes or 0) / 1024, 1),
            "pages": d.page_count if d.page_count is not None else "n/a",
            "words": d.word_count or 0,
            "chunks": len(d.chunks or []),
            "extraction": d.extraction_status,
            "quality": d.text_quality,
            "extractor": d.extractor or "—",
            "ocr": common.cell(d.ocr_recommended),
            "encrypted": common.cell(d.is_encrypted),
            "confidential": common.cell(d.is_confidential),
            "external upload": common.cell(d.external_upload_allowed),
            "origin": d.origin,
            "provenance": str(getattr(d.provenance, "value", d.provenance)),
            "source_id": d.source_id or "—",
            "intake warnings": len(meta.get("intake_warnings") or []),
            "records parsed": len(meta.get("linked_sources", {}).get("codes", []))
                              if isinstance(meta.get("linked_sources"), dict) else 0,
        })
    common.show_table(rows, ["id", "filename", "ext", "size_kib", "pages", "words", "chunks", "extraction",
                             "quality", "ocr", "encrypted", "confidential", "external upload", "origin",
                             "provenance", "source_id", "intake warnings", "records parsed"])
    common.download_csv(rows, [k for k in rows[0] if k != "intake warnings"],
                        f"documents_project_{project.id}.csv", "Download the document register (CSV)")
    st.caption("`pages` is n/a for formats with no page concept. `confidential` / `external upload` are the "
               "service's default-deny flags, not a UI guess. Failed extractions keep their error text below.")
    failed = [d for d in documents if d.extraction_error]
    if failed:
        with st.expander(f"Extraction errors on file ({len(failed)})", expanded=False):
            common.show_table([{"document_id": d.id, "filename": common.clip(d.original_filename, 50),
                                "status": d.extraction_status,
                                "error": common.clip(d.extraction_error, 300)} for d in failed],
                              ["document_id", "filename", "status", "error"])
    return documents


# --------------------------------------------------------------------------- search


def _search_block(session, project, documents) -> None:
    from legalresearch.services import documents as doc_svc

    st.markdown("### Search inside the uploaded text")
    if not documents:
        st.caption("Nothing to search yet: the library holds no document for this project.")
        return
    c1, c2, c3 = st.columns([3, 1, 2])
    query = c1.text_input("Phrase or words", key="doc_query",
                          placeholder="e.g. limitation period", label_visibility="collapsed")
    limit = c2.number_input("Hits", min_value=5, max_value=200, value=40, step=5, key="doc_limit")
    options = [0] + [d.id for d in documents]
    scope = c3.selectbox("Scope", options, key="doc_scope",
                         format_func=lambda i: "all documents" if i == 0 else
                         f"#{i} · {common.clip(next(d.original_filename for d in documents if d.id == i), 40)}")
    if not query.strip():
        st.caption("Type a phrase. Search is scoped to this project's stored documents only — it is not a web search "
                   "and it will not fetch anything that is not already on disk.")
        return

    hits, err = common.attempt("search_in_documents", doc_svc.search_in_documents, session, project.id,
                              query.strip(), int(limit), document_id=(scope or None), default=[])
    if err:
        st.error(f"search_in_documents failed: {err}")
        return
    if not hits:
        st.info(f"No stored document contains {query.strip()!r}. That is an absence in the library, not proof that "
                "the proposition is untrue: the text may simply never have been uploaded.")
        st.caption("The service tried the FTS5 index and then a literal scan, including an all-words-in-any-order "
                   "pass when the phrase itself was absent.")
        return
    rows = [{
        "document_id": h.document_id,
        "filename": common.clip(h.filename, 40),
        "pinpoint": h.pinpoint or "—",
        "page": h.page if h.page is not None else "—",
        "chunk": h.ordinal,
        "heading": common.clip(h.heading, 40) or "—",
        "source_id": h.source_id or "—",
        "engine": h.engine,
        "snippet": common.clip(h.snippet, 220),
    } for h in hits]
    common.show_table(rows, ["document_id", "filename", "pinpoint", "page", "chunk", "heading",
                             "source_id", "engine", "snippet"])
    common.download_csv(rows, ["document_id", "filename", "pinpoint", "page", "chunk", "heading",
                              "source_id", "engine", "snippet"],
                        f"document_hits_{project.id}.csv", "Download these hits (CSV)")
    engines = sorted({h.engine for h in hits})
    st.caption(
        f"Engine(s) used: {', '.join(engines)}. "
        + ("`fts` means the FTS5 index ranked these; " if "fts" in engines else "")
        + ("`like` means a literal substring scan was needed (no FTS rows for this query), so ranking is "
           "term-frequency over the stored chunk text, not relevance." if "like" in engines else "")
    )
    st.caption("A hit is a located string in a file you supplied. It becomes citable evidence only when you attach "
               "it to a claim in the Evidence ledger tab.")
    for h in hits[:8]:
        with st.expander(f"{common.clip(h.filename, 45)} · {h.pinpoint or 'no locator'}", expanded=False):
            st.markdown(f"**Pinpoint:** `{h.pinpoint or '—'}` · chunk {h.ordinal} · document #{h.document_id}")
            st.code(h.snippet or "—", language="text")


# --------------------------------------------------------------------------- viewer


def _viewer_block(session, project, documents) -> None:
    from legalresearch.services import documents as doc_svc

    st.markdown("### Read a document with pinpoints")
    if not documents:
        st.caption("No document to open.")
        return
    doc_id = st.selectbox(
        "Document", [d.id for d in documents], key="doc_view_id",
        format_func=lambda i: f"#{i} · {common.clip(next(d.original_filename for d in documents if d.id == i), 60)}",
    )
    document = next((d for d in documents if d.id == doc_id), None)
    if document is None:  # pragma: no cover - selectbox cannot produce this
        st.caption("That document is not in the current register; re-open the page.")
        return
    common.kv_table([
        ("Stored at", common.safe_path(document.stored_path)),
        ("sha256", document.sha256),
        ("Size / pages / words", f"{document.size_bytes or 0} bytes · "
                                 f"{document.page_count if document.page_count is not None else 'n/a'} page(s) · "
                                 f"{document.word_count or 0} words"),
        ("Extraction", f"{document.extraction_status} · {document.extractor or 'no extractor'} · "
                       f"quality {document.text_quality}"),
        ("Linked source", document.source_id or "—"),
        ("Confidential / external upload", f"{common.cell(document.is_confidential)} / "
                                           f"{common.cell(document.external_upload_allowed)}"),
        ("License note", common.clip(document.license_note, 200) or "—"),
    ])

    pages = sorted({c.page for c in (document.chunks or []) if c.page is not None})
    page = st.selectbox("Page", [None] + pages, key="doc_view_page",
                        format_func=lambda p: "whole document" if p is None else f"page {p}",
                        help="Only page-addressable formats (PDF, DOCX) carry page numbers; a text or CSV file "
                             "shows the whole document because it has no pages.")
    chunks = doc_svc.get_chunks(session, document.id, page=page)
    if not chunks:
        st.info("No extracted chunks for this selection. The extraction either failed or produced nothing — the "
                "error text above is the service's own. Nothing is quoted from a file it could not read.")
    else:
        st.markdown(f"**{len(chunks)} chunk(s), each with the locator the extractor recorded**")
        common.show_table([{
            "ordinal": c.ordinal, "pinpoint": c.locator or "—",
            "page": c.page if c.page is not None else "—",
            "section": common.clip(c.section, 30) or "—",
            "heading": common.clip(c.heading, 40) or "—",
            "chars": len(c.text or ""),
            "source_id": c.source_id or "—",
        } for c in chunks[:200]], ["ordinal", "pinpoint", "page", "section", "heading", "chars", "source_id"])
        if len(chunks) > 200:
            st.caption(f"{len(chunks) - 200} further chunk(s) not listed; they are still in the text below.")
        for c in chunks[:25]:
            with st.expander(f"[{c.locator or f'chunk {c.ordinal}'}] {common.clip(c.text, 70)}", expanded=False):
                st.code(c.text or "—", language="text")
                st.caption(f"Characters {c.char_start}–{c.char_end} of the extracted stream, exactly as stored.")

    body, berr = common.attempt("get_text", doc_svc.get_text, session, document.id, page=page, max_chars=200000,
                               default="")
    if berr:
        st.error(f"get_text failed: {berr}")
    elif not body:
        st.caption("No readable text was produced for this selection.")
    else:
        with st.expander("Assembled text (chunk order, overlap deduplicated)", expanded=False):
            st.code(body[:120000], language="text")
            st.caption("This is the extracted stream reassembled in document order. Formatting is not preserved; "
                       "the locator table above is what a citation points at.")

    exported, eerr = common.attempt("export_document_text", doc_svc.export_document_text, session, document.id,
                                    with_locators=True, default="")
    if eerr:
        st.error(f"export_document_text failed: {eerr}")
    elif exported:
        st.download_button(
            "Download the text with a pinpoint before every chunk",
            data=exported.encode("utf-8"),
            file_name=f"document_{document.id}_{Path(str(document.original_filename)).stem}.txt",
            mime="text/plain", key=f"dl_doc_{document.id}",
            help="The export header states the hash, extraction state and the confidentiality flags, so a quote "
                 "taken from the file can be traced without opening the database.",
        )
    meta = document.meta or {}
    common.json_block({"origin": document.origin, "provenance": str(getattr(document.provenance, "value",
                                                                            document.provenance)),
                       "ingest": {k: meta.get(k) for k in ("ingested_at", "sniffed_kind", "encoding",
                                                           "encrypted_suspected", "filename_was_mangled",
                                                           "intake_warnings")},
                       "linked_sources": meta.get("linked_sources"),
                       "source_link_error": meta.get("source_link_error"),
                       "confidentiality_log": meta.get("confidentiality_log")},
                      label="Stored metadata for this document")


# --------------------------------------------------------------------------- consent


def _consent_block(session, project, documents) -> None:
    from legalresearch.domain.enums import ApprovalGate
    from legalresearch.services import documents as doc_svc

    st.markdown("### External-upload consent")
    st.caption("Every document is stored confidential. Clearing the flag is the only way anything here may be "
               "considered for transfer to an external model or API, it is per document, it needs your name, and "
               "it changes a recorded state only — no text leaves this machine from this page.")
    if not documents:
        st.caption("Nothing stored, so nothing to clear.")
        return
    cleared = [d for d in documents if d.external_upload_allowed]
    c1, c2, c3 = st.columns(3)
    c1.metric("Documents", len(documents))
    c2.metric("Cleared for external upload", len(cleared))
    c3.metric("Still confidential", len(documents) - len(cleared))
    if cleared:
        st.warning("Cleared by: " + "; ".join(
            f"#{d.id} {common.clip(d.original_filename, 30)} ({common.clip(((d.meta or {}).get('confidentiality_log') or [{}])[-1].get('actor'), 30)})"
            for d in cleared[:6]))

    gate = ApprovalGate.EXTERNAL_MODEL_UPLOAD
    st.markdown(f"`{gate.value}` gate: `{approvals.gate_status(session, project, gate)}` — an approval here is a "
                "separate human decision about the project; the per-document flag above is what gates the file.")

    with st.form("doc_consent_form"):
        doc_id = st.selectbox(
            "Document", [d.id for d in documents], key="consent_doc",
            format_func=lambda i: f"#{i} · {common.clip(next(d.original_filename for d in documents if d.id == i), 55)}",
        )
        current = next((d for d in documents if d.id == doc_id), None)
        st.caption(f"Current state: is_confidential={common.cell(current.is_confidential)}, "
                   f"external_upload_allowed={common.cell(current.external_upload_allowed)}.")
        decision = st.radio("Record this document as", ["still confidential (default)",
                                                       "cleared for external upload"],
                            index=0, horizontal=True, key="consent_decision")
        reason = st.text_area("Why (stored with the decision)", key="consent_reason", height=80,
                              placeholder="e.g. this is a published judgment, freely available on the court site.")
        actor = common.human_actor("doc_consent", "Your name (the human taking responsibility)")
        submitted = st.form_submit_button("Record the consent decision",
                                          help="Calls services.documents.clear_for_external_upload with your name.")
    if submitted:
        if not actor:
            st.error("No name, no change. The confidentiality flag only moves when a person is recorded against it.")
            return
        allowed = decision.startswith("cleared")
        if allowed and not reason.strip():
            st.error("Clearing a document for external upload needs a stated reason — that is the whole point of "
                     "recording it.")
            return
        row, err = common.attempt("clear_for_external_upload", doc_svc.clear_for_external_upload, session,
                                  int(doc_id), allowed=bool(allowed), actor=actor, reason=reason.strip(),
                                  default=None)
        if err:
            st.error(f"The service refused: {err}")
            session.rollback()
            return
        if row is None:
            st.error("That document no longer exists; nothing was changed.")
            return
        from legalresearch.services import projects as project_svc

        common.attempt("audit", project_svc.audit, session, project.id,
                       "document.external_upload_consent", "document", row.id,
                       after={"external_upload_allowed": bool(row.external_upload_allowed),
                              "transmitted": False, "reason": common.clip(reason, 200)},
                       actor=actor, actor_kind="USER")
        ok, cerr = common.commit(session)
        (st.success if ok else st.error)(
            f"#{row.id} recorded as {'cleared' if row.external_upload_allowed else 'confidential'} by {actor}. "
            "No transfer has happened." if ok else f"Decision not persisted: {cerr}")
        if ok:
            st.rerun()


# --------------------------------------------------------------------------- housekeeping


def _housekeeping_block(session, project, documents) -> None:
    from legalresearch.services import documents as doc_svc

    st.markdown("### Re-extract or remove")
    if not documents:
        st.caption("Nothing stored.")
        return
    c1, c2 = st.columns(2)
    with c1:
        target = st.selectbox(
            "Document", [d.id for d in documents], key="house_doc",
            format_func=lambda i: f"#{i} · {common.clip(next(d.original_filename for d in documents if d.id == i), 45)}",
        )
        if st.button("Re-run extraction", key="doc_reextract",
                     help="services.documents.reextract replaces this document's chunks wholesale; the bytes are "
                          "untouched, so a failed or pre-OCR pass can be redone safely."):
            report = doc_svc.IngestReport()
            result, err = common.attempt("reextract", doc_svc.reextract, session, int(target), report=report,
                                        default=None)
            if err:
                st.error(f"reextract failed: {err}")
                session.rollback()
            else:
                ok, cerr = common.commit(session)
                st.success(f"Status now {getattr(result, 'status', '?')} · "
                           f"{getattr(result, 'chunk_count', 0)} chunk(s) · "
                           f"{getattr(result, 'word_count', 0)} words.")
                for w in (report.warnings or [])[:6]:
                    st.caption(f"warning: {w}")
                if not ok:
                    st.error(f"Re-extracted but not saved: {cerr}")
                else:
                    st.rerun()
    with c2:
        row = next((d for d in documents if d.id == target), None)
        st.caption(f"Removing deletes the row and its chunks. The stored file is kept unless you untick the box — "
                   f"current bytes: `{Path(str(row.stored_path)).name if row else '—'}`.")
        keep_file = st.checkbox("Keep the original file on disk", value=True, key="doc_keep_file",
                                help="The source document is evidence: a re-extraction is always possible from the "
                                     "bytes, and never possible from a mutated copy.")
        confirm = st.text_input(f"Type the document id ({target}) to delete it", key="doc_delete_confirm")
        if st.button("Delete this document row", key="doc_delete",
                     disabled=str(confirm).strip() != str(target)):
            removed, err = common.attempt("delete_document", doc_svc.delete_document, session, int(target),
                                         keep_file=bool(keep_file), default=False)
            if err:
                st.error(f"delete_document failed: {err}")
                session.rollback()
            elif not removed:
                st.error("No such document row; nothing was deleted.")
            else:
                from legalresearch.services import projects as project_svc

                common.attempt("audit", project_svc.audit, session, project.id, "ui.document_deleted", "document",
                               int(target), after={"kept_file": bool(keep_file), "bytes_deleted": not keep_file},
                               actor="researcher", actor_kind="USER")
                common.commit(session)
                st.warning(f"Document #{target} removed. Original bytes "
                           f"{'kept on disk' if keep_file else 'deleted from the upload directory'}.")

    linked = [d for d in documents if d.source_id]
    unlinked = [d for d in documents if not d.source_id]
    if unlinked:
        st.markdown("**Documents not yet attached to a source record**")
        common.show_table([{"id": d.id, "filename": common.clip(d.original_filename, 55),
                            "extraction": d.extraction_status} for d in unlinked[:40]],
                          ["id", "filename", "extraction"])
        st.caption(f"{len(unlinked)} of {len(documents)}. A file can be read and searched without a source row; "
                   "it just does not appear in the bibliography until you link or import one.")
    elif linked:
        st.caption(f"All {len(documents)} stored document(s) are attached to a source record.")


__all__ = ["render_documents"]
