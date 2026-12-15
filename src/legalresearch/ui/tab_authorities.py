"""Tab 5 - Legal authorities: what the project holds, and what it may be relied on for."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import approvals, common

BINDING_WEIGHTS = {"BINDING_SUPREME_COURT", "BINDING_HIGH_COURT"}
SOFT_WEIGHTS = {"PERSUASIVE_COORDINATE_BENCH", "PERSUASIVE_OBITER", "FOREIGN_BINDING",
                "FOREIGN_PERSUASIVE", "VOLUNTARY_GUIDANCE"}


def render_authorities(session, project) -> None:
    from legalresearch.legal import statutes as statute_svc

    rows, err = common.attempt("authority_matrix", statute_svc.authority_matrix, session, project.id, default=[])
    st.markdown("### Authority matrix")
    if err:
        st.error(f"`legal.statutes.authority_matrix` could not run: {err}")
        return
    if not rows:
        common.empty_state(
            "No legal authorities on record.",
            "The discovery steps have not produced any statute, regulation, judgment or policy instrument for "
            "this project, and none has been added by hand.",
            "Run the legal-discovery steps in Task management, or upload an official text under Document management.",
        )
        return

    binding = [r for r in rows if str(r.get("binding_weight")) in BINDING_WEIGHTS and r.get("is_primary")]
    soft = [r for r in rows if r not in binding and (str(r.get("binding_weight")) in SOFT_WEIGHTS
                                                     or r.get("is_voluntary_guidance") or not r.get("is_primary"))]
    commentary = [r for r in rows if str(r.get("binding_weight")) in ("COMMENTARY_ONLY", "UNKNOWN")
                  and r not in binding and r not in soft]

    st.markdown(f"#### Binding law ({len(binding)})")
    st.caption("Only primary instruments with a binding weight in the Indian hierarchy appear here. "
               "Everything else is separated below so a commentator is never read as a court.")
    _matrix_table(binding, "binding")
    st.markdown(f"#### Persuasive, foreign and voluntary guidance ({len(soft)})")
    st.warning("Regulatory guidance listed here is voluntary: it is not law, and a foreign binding weight binds "
               "its own jurisdiction, not India.")
    _matrix_table(soft, "persuasive")
    if commentary:
        st.markdown(f"#### Commentary and unclassified ({len(commentary)})")
        st.caption("Secondary material. It may support a descriptive claim; it cannot carry a legal proposition.")
        _matrix_table(commentary, "commentary")

    _unconfirmed(session, project)
    _conflicts(session, project)
    _disputed(session, project)
    _provisions(session, project)
    _verification(session, project, rows)


def _matrix_table(rows: list[dict], group: str) -> None:
    if not rows:
        st.caption("None.")
        return
    table = []
    for r in rows:
        table.append({
            "code": r.get("code"),
            "citation": common.clip(r.get("citation"), 90),
            "kind": r.get("kind"),
            "jurisdiction": r.get("jurisdiction"),
            "issuer": common.clip(r.get("issuer"), 40),
            "year": r.get("year"),
            "primary": common.cell(r.get("is_primary")),
            "weight": r.get("binding_weight"),
            "voluntary": common.cell(r.get("is_voluntary_guidance")),
            "legal_status": r.get("legal_status"),
            "provisions": r.get("provision_count"),
            "text_captured": common.cell(r.get("text_captured")),
            "verification": r.get("verification_status"),
            "disputed": common.cell(r.get("disputed_interpretation")),
            "sample": common.cell(r.get("is_sample_data")),
            "official_url": common.clip(r.get("official_url"), 60),
            "classification_note": common.clip(r.get("classification_note"), 90),
        })
    common.show_table(table, ["code", "citation", "kind", "jurisdiction", "issuer", "year", "primary", "weight",
                              "voluntary", "legal_status", "provisions", "text_captured", "verification",
                              "disputed", "sample", "official_url", "classification_note"])
    common.download_csv(table, list(table[0].keys()), f"legal_authorities_{group}.csv",
                        f"Download {group} authorities (CSV)")


def _unconfirmed(session, project) -> None:
    from legalresearch.legal import statutes as statute_svc

    st.markdown("### Not yet confirmed against an official source")
    rows, err = common.attempt("unconfirmed_authorities", statute_svc.unconfirmed_authorities, session, project.id, default=[])
    if err:
        st.error(f"The unconfirmed-authority check could not run: {err}")
        return
    if not rows:
        st.caption("Nothing is outstanding: every authority on file has enough recorded to be relied on, "
                   "or has been confirmed.")
        return
    common.show_table([{"code": r["code"], "citation": common.clip(r["citation"], 90),
                        "why": "; ".join(r.get("why") or []),
                        "may_be_cited_as_binding": common.cell(r.get("may_be_cited_as_binding"))} for r in rows],
                      ["code", "citation", "why", "may_be_cited_as_binding"])
    st.warning(f"{len(rows)} authority(ies) may not be cited as binding until a human confirms them. The service "
               "returns `may_be_cited_as_binding: False`; the UI cannot change that flag by asserting it.")


def _conflicts(session, project) -> None:
    from legalresearch.legal import statutes as statute_svc

    st.markdown("### Conflicting authorities on the same provision")
    conflicts, err = common.attempt("find_conflicts", statute_svc.find_conflicts, session, project.id, default=[])
    if err:
        st.error(f"Conflict detection could not run: {err}")
        return
    if not conflicts:
        st.caption("No pair of authorities in this project states contradictory positions on the same provision "
                   "according to the recorded propositions.")
        return
    common.show_table(conflicts if isinstance(conflicts[0], dict) else [{"conflict": c} for c in conflicts])
    st.caption("Which authority prevails is a legal judgement. Record the resolution below as a human decision, "
               "or leave the conflict visible in the ledger.")


def _disputed(session, project) -> None:
    from legalresearch.domain.enums import ApprovalGate
    from legalresearch.legal import statutes as statute_svc

    st.markdown("### Disputed interpretations")
    rows, err = common.attempt("disputed_authorities", statute_svc.disputed_authorities, session, project.id, default=[])
    if err:
        st.error(f"Disputed-authority report unavailable: {err}")
        return
    if not rows:
        st.caption("No authority is flagged as carrying a disputed interpretation.")
        return
    common.show_table(rows if isinstance(rows[0], dict) else [{"item": r} for r in rows])
    gate = ApprovalGate.DISPUTED_INTERPRETATION_SETTLED
    st.markdown(f"**Gate `{gate.value}`:** `{approvals.gate_status(session, project, gate)}`")
    pend = approvals.pending(session, project, [gate])
    if pend:
        for a in pend:
            with st.expander(f"Approval #{a.id} · {gate.value}", expanded=True):
                if approvals.render_decision_form(session, a, scope="authorities"):
                    st.rerun()
    elif st.button("Open a disputed-interpretation approval", key="open_disputed"):
        rec, oerr = approvals.open_gate(
            session, project, gate,
            title="Settle the disputed interpretation",
            detail="Disputed authorities: " + ", ".join(str(r.get("code") if isinstance(r, dict) else r) for r in rows[:10]),
            subject_type="legal_authority", payload={"codes": [r.get("code") for r in rows if isinstance(r, dict)]},
        )
        if oerr:
            st.error(f"Gate not opened: {oerr}")
        else:
            ok, cerr = common.commit(session)
            (st.success if ok else st.error)(f"Approval #{rec.id} is PENDING." if ok else cerr)
            if ok:
                st.rerun()
    st.caption("Until this gate is approved by a named human, the manuscript treats the reading as contested.")


def _provisions(session, project) -> None:
    from sqlalchemy import select

    from legalresearch.db import models
    from legalresearch.domain.enums import ProvenanceKind
    from legalresearch.legal import statutes as statute_svc
    from legalresearch.services import projects as project_svc

    st.markdown("### Provision text on record")
    authorities = common.read_rows(session, models.LegalAuthority, project.id, order="code", limit=500)
    if not authorities:
        st.caption("No authority rows.")
        return
    picks = st.multiselect("Authorities to inspect (their provision counts)",
                           [a.id for a in authorities],
                           default=[a.id for a in authorities][:3],
                           format_func=lambda i: next(f"{a.code} · {common.clip(a.full_citation, 70)}"
                                                      for a in authorities if a.id == i),
                           key="prov_authorities")
    for aid in picks:
        auth = next((a for a in authorities if a.id == aid), None)
        if auth is None:
            continue
        provs = list(session.scalars(select(models.StatutoryProvision)
                                     .where(models.StatutoryProvision.authority_id == aid)
                                     .order_by(models.StatutoryProvision.id)).all())
        with st.expander(f"{auth.code} · {common.clip(auth.full_citation, 70)} — {len(provs)} provision(s)",
                         expanded=False):
            common.kv_table([
                ("Jurisdiction / issuer", f"{auth.jurisdiction} · {auth.issuer or '—'}"),
                ("Enacted / notified / commenced", f"{common.cell(auth.enacted_on)} / {common.cell(auth.notified_on)} / {common.cell(auth.commencement_date)}"),
                ("Effective from / repealed / last amended",
                 f"{common.cell(auth.effective_from)} / {common.cell(auth.repealed_on)} / {common.cell(auth.last_amended_on)}"),
                ("Legal status", str(auth.legal_status)),
                ("Version note", common.clip(auth.version_note, 200) or "—"),
                ("Commencement note", common.clip(auth.commencement_note, 200) or "—"),
                ("Official URL", auth.official_url or "—"),
                ("Gazette reference", auth.gazette_ref or "—"),
                ("Proposition supported", common.clip(auth.proposition_supported, 300) or "—"),
                ("Interpretation notes", common.clip(auth.interpretation_notes, 300) or "—"),
                ("Subsequent treatment", common.clip(auth.subsequent_treatment, 300) or "—"),
                ("Verification", f"{auth.verification_status} · by {auth.verified_by or 'nobody'} · basis {common.clip(auth.verification_basis, 120)}"),
                ("Sample data", common.cell(auth.is_sample_data)),
            ])
            if not provs:
                st.caption("No provisions captured. Use the extraction box below with text you have obtained "
                           "from the official source — pasting third-party commentary will be recorded as commentary.")
            else:
                common.show_table([{
                    "ref": p.provision_ref, "heading": common.clip(p.heading, 60),
                    "chars": len(p.text or ""), "locator": p.locator, "page": p.page,
                    "current": common.cell(p.is_current), "repealed": common.cell(p.repealed),
                    "amendment_note": common.clip(p.amendment_note, 60),
                    "equivalent": p.equivalent_provision, "provenance": str(p.provenance),
                    "verification": str(p.verification_status), "sample": common.cell(p.is_sample_data),
                } for p in provs], ["ref", "heading", "chars", "locator", "page", "current", "repealed",
                                    "amendment_note", "equivalent", "provenance", "verification", "sample"])
                ref = st.selectbox(f"Read a provision of {auth.code}", [p.provision_ref for p in provs],
                                   key=f"prov_ref_{aid}")
                text, terr = common.attempt("provision_text", statute_svc.provision_text, session, aid, ref, default="")
                if terr:
                    st.error(f"provision_text failed: {terr}")
                elif text:
                    st.code(text, language="text")
                    st.caption(f"Retrieved through `statutes.provision_text`. Locator as stored: "
                               f"{next((p.locator for p in provs if p.provision_ref == ref) or '—')}")
                else:
                    st.caption("No text stored for that provision.")

    with st.expander("Capture provision text from an official source you have opened", expanded=False):
        st.caption("`statutes.extract_provisions` parses section headings out of text you supply. It records the "
                   "provenance you declare; it does not fetch anything.")
        target = st.selectbox("Authority", [a.id for a in authorities], key="prov_target",
                              format_func=lambda i: next(f"{a.code} · {common.clip(a.full_citation, 70)}"
                                                         for a in authorities if a.id == i))
        doc_ids = {d.id: d for d in common.read_rows(session, models.Document, project.id, order="id", limit=200)}
        from_doc = st.selectbox("Or pull text from an uploaded document", [0] + list(doc_ids),
                                key="prov_doc",
                                format_func=lambda i: "paste manually" if i == 0 else f"{doc_ids[i].original_filename}" if i in doc_ids else str(i))
        pasted = st.text_area("Provision text", key="prov_text", height=160,
                              placeholder="Section 14(1)\n...(official text)...")
        prov_kind = st.selectbox("Provenance of this text", [p.value for p in ProvenanceKind],
                                 index=[p.value for p in ProvenanceKind].index(ProvenanceKind.OFFICIAL_TEXT.value),
                                 key="prov_kind")
        url = st.text_input("Official URL this text came from", key="prov_url")
        actor = common.human_actor(f"prov_{target}", "Your name")
        if st.button("Extract provisions", key="prov_extract"):
            from legalresearch.services import documents as doc_svc

            text = pasted.strip()
            if from_doc:
                text, derr = common.attempt("export_document_text", doc_svc.export_document_text, session,
                                            int(from_doc), default="")
                if derr:
                    st.error(f"Could not read the uploaded document: {derr}")
                    return
                if not text:
                    st.error("That document has no extractable text yet; re-extract it under Document management.")
                    return
            if len(text) < 40:
                st.error("Supply at least a paragraph of text to parse.")
                return
            if not actor:
                st.error("State who is responsible for this capture before it is stored.")
                return
            result, xerr = common.attempt("extract_provisions", statute_svc.extract_provisions, session, int(target),
                                          text, url=url.strip(), provenance=ProvenanceKind.coerce(prov_kind,
                                                                                                    ProvenanceKind.OFFICIAL_TEXT),
                                          default=None)
            if xerr:
                st.error(f"Extraction refused: {xerr}")
                session.rollback()
            else:
                project_svc.audit(session, project.id, "authority.provisions_extracted", "legal_authority",
                                  int(target), after={"count": len(result or []), "by": actor},
                                  actor=actor, actor_kind="USER")
                ok, cerr = common.commit(session)
                (st.success if ok else st.error)(
                    f"Captured {len(result or [])} provision row(s). They remain NOT_VERIFIED until you confirm them."
                    if ok else cerr)
                if ok:
                    st.rerun()


def _verification(session, project, matrix_rows: list[dict]) -> None:
    from legalresearch.db import models
    from legalresearch.domain.enums import LegalStatus, VerificationStatus
    from legalresearch.evidence.ledger import set_source_verification
    from legalresearch.services import projects as project_svc

    st.markdown("### Human confirmation of an authority")
    st.caption("The service layer has no authority-level verification helper: `evidence.ledger` only verifies "
               "`ResearchSource` rows. This form therefore writes `LegalAuthority.verification_status` under your "
               "name, calls `set_source_verification` for the linked source so the ledger's own refusals apply, "
               "and puts both in the audit log.")
    authorities = common.read_rows(session, models.LegalAuthority, project.id, order="code", limit=500)
    if not authorities:
        st.caption("Nothing to verify yet.")
        return
    with st.form("authority_verify"):
        aid = st.selectbox("Authority", [a.id for a in authorities], key="av_target",
                           format_func=lambda i: next(f"{a.code} · {common.clip(a.full_citation, 70)}"
                                                      for a in authorities if a.id == i))
        auth = next(a for a in authorities if a.id == aid)
        st.caption(f"Currently `{auth.verification_status}` (by {auth.verified_by or 'nobody'}). "
                   f"Legal status recorded: `{auth.legal_status}`.")
        c1, c2 = st.columns(2)
        new_status = c1.selectbox("New verification status", [v.value for v in VerificationStatus],
                                  index=[v.value for v in VerificationStatus].index(str(auth.verification_status)),
                                  key="av_status")
        new_legal = c2.selectbox("Legal status as confirmed", [v.value for v in LegalStatus],
                                 index=[v.value for v in LegalStatus].index(str(auth.legal_status)),
                                 key="av_legal")
        basis = st.text_input("What did you check, and where? (official URL / gazette / certified copy)", key="av_basis")
        note = st.text_area("Note", key="av_note", height=70)
        actor = common.human_actor("authority_verify", "Your name (required)")
        submitted = st.form_submit_button("Confirm as this named human")
    if not submitted:
        return
    if not actor:
        st.error("No verification without a named human. Type your name.")
        return
    try:
        before = {"verification_status": str(auth.verification_status), "legal_status": str(auth.legal_status)}
        auth.verification_status = VerificationStatus.coerce(new_status, auth.verification_status)
        auth.legal_status = LegalStatus.coerce(new_legal, auth.legal_status)
        auth.verified_by = actor
        from legalresearch.domain.timeutils import utc_now

        auth.verified_at = utc_now()
        auth.verification_basis = basis.strip() or auth.verification_basis
        auth.notes = (auth.notes + "\n" if auth.notes else "") + (note.strip() or "")
        source = getattr(auth, "source", None)
        refused = ""
        if source is not None:
            _, refused = common.attempt("set_source_verification", set_source_verification, session, source.id,
                                        auth.verification_status, actor=actor, actor_kind="USER",
                                        note=note.strip() or basis.strip(), default=None)
        project_svc.audit(session, project.id, "authority.verification_changed", "legal_authority", auth.id,
                          before=before, after={"verification_status": str(auth.verification_status),
                                                "legal_status": str(auth.legal_status), "by": actor},
                          actor=actor, actor_kind="USER", note=note.strip()[:500])
        ok, cerr = common.commit(session)
        if not ok:
            st.error(f"Not saved: {cerr}")
            session.rollback()
            return
        if refused:
            st.error(f"The ledger refused to move the linked source record: {refused}")
        else:
            st.success(f"{auth.code} recorded as {auth.verification_status} by {actor}.")
        st.rerun()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        st.error(f"Verification refused: {common.exception_text(exc)}")
