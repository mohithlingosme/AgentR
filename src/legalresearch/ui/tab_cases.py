"""Tab 6 - Case-law analysis: ratio separated from obiter, treatment, conflicts."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import common


def render_cases(session, project) -> None:
    from legalresearch.legal import cases as case_svc

    rows, err = common.attempt("cases.matrix", case_svc.matrix, session, project.id, default=[])
    st.markdown("### Case-law matrix")
    if err:
        st.error(f"`legal.cases.matrix` could not run: {err}")
        return
    if not rows:
        common.empty_state(
            "No judgments analysed.",
            "No `Case` rows exist for this project: judgments have not been discovered, or have been recorded as "
            "authorities without an analysis pass.",
            "Run the case-law steps in Task management, or upload a judgment under Document management.",
        )
        return

    table = []
    for r in rows:
        table.append({
            "code": r.get("code"),
            "case": common.clip(r.get("case_name"), 70),
            "citation": common.clip(r.get("neutral_citation"), 40),
            "indian_citations": r.get("indian_citations"),
            "court": common.clip(r.get("court"), 34),
            "level": r.get("court_level"),
            "bench": r.get("bench_strength"),
            "decided": r.get("decided_on"),
            "ratio": "recorded" if common.truthy(r.get("ratio_decidendi")) else r.get("ratio_decidendi"),
            "obiter_items": len(r.get("obiter_dicta") or []),
            "holdings": len(r.get("holdings") or []),
            "outcome": common.clip(r.get("outcome"), 40),
            "provisions": r.get("provisions_discussed"),
            "treatment": r.get("judicial_treatment"),
            "binding_weight": r.get("binding_weight"),
            "analysis": r.get("analysis_source"),
            "full_text": common.cell(r.get("full_text_available")),
            "verification": r.get("verification_status"),
            "authority_verified": r.get("authority_verification_status"),
            "sample": common.cell(r.get("is_sample_data")),
            "url": common.clip(r.get("source_url"), 50),
        })
    common.show_table(table, ["code", "case", "citation", "court", "level", "bench", "decided", "ratio",
                              "obiter_items", "holdings", "outcome", "treatment", "binding_weight", "analysis",
                              "full_text", "verification", "authority_verified", "sample", "provisions", "url"])
    common.download_csv(table, list(table[0].keys()), f"case_law_project_{project.id}.csv", "Download case matrix (CSV)")
    metadata_only = [r["code"] for r in table if r["analysis"] == "metadata_only"]
    if metadata_only:
        st.warning(f"{len(metadata_only)} case(s) are analysed from bibliographic metadata only "
                   f"({', '.join(metadata_only[:8])}). No ratio can be claimed from a citation record.")
    unanalysed = [r["code"] for r in table if not common.truthy(r["ratio"])]
    if unanalysed:
        st.caption(f"Ratio not analysed for: {', '.join(unanalysed[:10])}.")

    _conflicts(session, project)
    _detail(session, project, rows)
    _treatment_scan(session, project)
    _case_verification(session, project)


def _conflicts(session, project) -> None:
    from legalresearch.legal import cases as case_svc

    st.markdown("### Conflict and treatment report")
    report, err = common.attempt("conflict_report", case_svc.conflict_report, session, project.id, default={})
    if err:
        st.error(f"conflict_report failed: {err}")
        return
    if not report:
        st.caption("No report returned.")
        return
    st.caption(report.get("reading") or "")
    provision_conflicts = report.get("provision_conflicts") or []
    negative = report.get("recorded_negative_treatment") or []
    st.markdown(f"**Same provision, opposite outcomes: {len(provision_conflicts)}**")
    if provision_conflicts:
        common.show_table(provision_conflicts)
    else:
        st.caption("None found among the provisions this project holds.")
    st.markdown(f"**Recorded as overruled / per incuriam: {len(negative)}**")
    if negative:
        common.show_table(negative, ["case", "case_name", "treatment", "overruled_by",
                                     "verification_status", "official_url"])
        st.error("An overruled authority cannot be relied on as good law. This is a flag for a human reader, "
                 "not a legal conclusion: the platform does not decide whether a later bench truly overruled it.")
    st.markdown(f"**Requires human resolution:** {common.cell(report.get('requires_human_resolution'))}")


def _detail(session, project, matrix_rows: list[dict]) -> None:
    from legalresearch.db import models

    st.markdown("### Judgment by judgment")
    cases = common.read_rows(session, models.Case, project.id, order="id", limit=200)
    if not cases:
        st.caption("No case rows.")
        return
    for case in cases[:25]:
        ref = next((r["code"] for r in matrix_rows if r.get("case_name") == case.case_name), f"CASE-{case.id}")
        with st.expander(f"{ref} · {common.clip(case.case_name, 80)} ({common.cell(case.decided_on)})", expanded=False):
            common.kv_table([
                ("Court / level", f"{case.court} · {case.court_level}"),
                ("Bench strength", case.bench_strength),
                ("Judges", case.judges or []),
                ("Neutral citation", case.neutral_citation or "—"),
                ("Indian citations", case.indian_citations or []),
                ("Docket", case.docket_no or "—"),
                ("Appealed from", case.appeal_from or "—"),
                ("Binding weight", str(case.binding_weight)),
                ("Judicial treatment", str(case.judicial_treatment)),
                ("Treated as good law", common.cell(case.treated_as_good_law)),
                ("Verification", f"{case.verification_status} · by {case.verified_by or 'nobody'}"),
                ("Analysis provenance", case.analysis_provenance or {}),
                ("Sample data", common.cell(case.is_sample_data)),
            ])
            st.markdown("**Issues framed by the court (as recorded)**")
            st.markdown("\n".join(f"- {common.clip(i, 300)}" for i in (case.issues or [])) or "_none recorded_")
            st.markdown("**Ratio decidendi**")
            st.markdown(case.ratio_decidendi or "_NOT ANALYSED — no holding has been extracted from the text._")
            st.markdown("**Obiter dicta (kept separate from the ratio)**")
            st.markdown("\n".join(f"- {common.clip(o, 300)}" for o in (case.obiter_dicta or [])) or "_none recorded_")
            st.markdown("**Holdings**")
            st.markdown("\n".join(f"- {common.clip(h, 300)}" for h in (case.holdings or [])) or "_none recorded_")
            st.markdown("**Outcome** " + (case.outcome or "—"))
            st.markdown("**Statutes / provisions considered**")
            common.show_table([{"statutes": case.statutes_considered or [],
                                "provisions": case.provisions_discussed or []}])
            st.markdown("**Key paragraphs (locators)**")
            common.show_table(case.key_paragraphs if isinstance(case.key_paragraphs, list) and case.key_paragraphs
                              and isinstance(case.key_paragraphs[0], dict) else [{"locator": x} for x in (case.key_paragraphs or [])])
            st.markdown("**Later treatment recorded here**")
            common.show_table([{"followed_by": case.followed_by or [], "distinguished_by": case.distinguished_by or [],
                                "overruled_by": case.overruled_by or [],
                                "conflict_candidates": case.conflict_candidates or [],
                                "conflict_note": common.clip(case.conflict_note, 200)}])
            source = getattr(case.authority, "source", None) if case.authority else None
            if source is not None:
                text, terr = common.attempt("captured_text", _captured_text, session, source.id, default="")
                if terr:
                    st.error(f"Captured text unavailable: {terr}")
                elif text:
                    st.markdown(f"**Captured judgment text** — {len(text)} characters, {common.clip(source.full_text_status, 40)}")
                    st.code(common.clip(text, 6000), language="text")
                    st.caption("Shown verbatim from stored chunks with their locators so the analysis can be checked "
                               "against the text.")
                else:
                    st.caption("No full text captured for this judgment: the analysis above is metadata-level.")
            else:
                st.caption("No linked source record: this case row has no trail back to a captured text.")


def _captured_text(session, source_id: int, max_chunks: int = 80) -> str:
    from legalresearch.legal import cases as case_svc

    return case_svc.captured_text(session, source_id, max_chunks=max_chunks)


def _treatment_scan(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.legal import cases as case_svc
    from legalresearch.services import documents as doc_svc

    st.markdown("### Treatment signals in a document you have uploaded")
    docs = common.read_rows(session, models.Document, project.id, order="id", limit=200)
    if not docs:
        st.caption("No documents uploaded for this project, so there is no text to scan for treatment mentions.")
        return
    with st.form("treatment_scan"):
        did = st.selectbox("Document", [d.id for d in docs], key="ts_doc",
                           format_func=lambda i: next(f"{d.original_filename} ({d.extraction_status})"
                                                      for d in docs if d.id == i))
        st.caption("This reads stored chunks only. No network call is made.")
        go = st.form_submit_button("Scan for sentences that mention a known case with a treatment word")
    if go:
        text, terr = common.attempt("get_text", doc_svc.get_text, session, int(did), default="")
        if terr:
            st.error(f"Could not read the document: {terr}")
            return
        if not (text or "").strip():
            st.error("That document has no extracted text. Re-extract it under Document management.")
            return
        hits, herr = common.attempt("treatment_signals", case_svc.treatment_signals, session, project.id, text,
                                   default=[])
        if herr:
            st.error(f"treatment_signals failed: {herr}")
            return
        if not hits:
            st.caption("No sentence in this document mentions a case in this project with a treatment word.")
            return
        common.show_table(hits)
        st.caption("These are pointers for a human reader. Whether a later bench overruled or merely distinguished "
                   "an earlier one has to be decided by reading the reasoning.")


def _case_verification(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.domain.enums import VerificationStatus
    from legalresearch.domain.timeutils import utc_now
    from legalresearch.services import projects as project_svc

    st.markdown("### Human confirmation of a judgment analysis")
    st.caption("`legal.cases` offers no verification writer, so this form records your status against the `Case` "
               "row itself (verified_by / verified_at / verification_note) and into the audit log. It never marks "
               "anything verified without your name.")
    cases = common.read_rows(session, models.Case, project.id, order="id", limit=200)
    if not cases:
        st.caption("No case rows to confirm.")
        return
    with st.form("case_verify"):
        cid = st.selectbox("Judgment", [c.id for c in cases], key="cv_target",
                           format_func=lambda i: next(f"{common.clip(c.case_name, 70)} ({common.cell(c.decided_on)})"
                                                      for c in cases if c.id == i))
        case = next(c for c in cases if c.id == cid)
        status = st.selectbox("Verification status", [v.value for v in VerificationStatus],
                              index=[v.value for v in VerificationStatus].index(str(case.verification_status)),
                              key="cv_status")
        good_law = st.selectbox("Treated as good law?", ["unchanged", "yes", "no", "unknown"], key="cv_goodlaw")
        note = st.text_area("What you read and why", key="cv_note", height=80,
                            value=case.verification_note or "")
        actor = common.human_actor("case_verify", "Your name (required)")
        submitted = st.form_submit_button("Record my reading")
    if not submitted:
        return
    if not actor:
        st.error("A named human is required.")
        return
    try:
        before = {"verification_status": str(case.verification_status), "treated_as_good_law": case.treated_as_good_law}
        case.verification_status = VerificationStatus.coerce(status, case.verification_status)
        case.verification_note = note.strip()
        case.verified_by = actor
        case.verified_at = utc_now()
        if good_law == "yes":
            case.treated_as_good_law = True
        elif good_law == "no":
            case.treated_as_good_law = False
        elif good_law == "unknown":
            case.treated_as_good_law = None
        project_svc.audit(session, project.id, "case.verification_changed", "case", case.id, before=before,
                          after={"verification_status": str(case.verification_status),
                                 "treated_as_good_law": case.treated_as_good_law, "by": actor},
                          actor=actor, actor_kind="USER", note=note.strip()[:500])
        ok, cerr = common.commit(session)
        (st.success if ok else st.error)(f"Recorded on {common.clip(case.case_name, 50)}." if ok else f"Not saved: {cerr}")
        if ok:
            st.rerun()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        st.error(f"Could not record the reading: {common.exception_text(exc)}")
