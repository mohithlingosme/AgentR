"""Originality / overlap assessment view.

Rendered from the Publication tab (spec tab 13), not from tab 9: what this module reports
is a machine reading of the draft against the collected library. The research-gap register
is a separate view — `legalresearch.ui.tab_gaps`.
"""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import approvals, common


def render_originality(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.domain.enums import ApprovalGate
    from legalresearch.originality import engine as orig

    st.markdown("#### Overlap findings")
    reports = sorted(common.read_rows(session, models.OriginalityReport, project.id, order="id", limit=50),
                     key=lambda r: r.id, reverse=True)
    if not reports:
        common.empty_state(
            "No originality assessment has been recorded.",
            "The originality step has not run. Until it does there is nothing to report, and there is no "
            "certificate of originality in this system at all.",
            "Run step S05-originality from Task management, or use the reassess control below.",
        )
    for rep in reports[:4]:
        _report_card(session, project, rep, orig)

    st.markdown("#### Assessment controls")
    st.caption("`originality.engine.assess` compares the project against what the library holds. It can only "
               "produce a calibrated finding; the enum deliberately contains no 'guaranteed original' value, and "
               "the conclusion needs a named human at the ORIGINALITY_CONCLUSION gate. The gap outcome is a "
               "separate word on purpose: `SUPPORTED` needs documented search coverage, closest work on record, "
               "citation expansion, contrary literature and stated limitations, and an unanswered search can never "
               "produce it — a missing result is not a research gap.")
    c1, c2 = st.columns(2)
    top_n = c1.number_input("Closest studies to list", min_value=3, max_value=40, value=12, step=1, key="orig_topn")
    persist = c2.checkbox("Write the result as a new report version", value=True, key="orig_persist")
    if st.button("Re-assess originality now", key="orig_run"):
        result, err = common.attempt("assess", orig.assess, session, project.id,
                                     persist=bool(persist), top_n=int(top_n), default=None)
        if err:
            st.error(f"assess() failed: {err}")
            session.rollback()
        else:
            ok, cerr = common.commit(session)
            if not ok:
                st.error(f"Assessment computed but not saved: {cerr}")
            else:
                st.success(f"Finding: {result.get('finding')} (confidence {result.get('confidence')}); "
                           f"gap outcome: {result.get('novelty_class')}.")
                st.rerun()

    _overlap(session, project, orig)
    gate = ApprovalGate.ORIGINALITY_CONCLUSION
    st.markdown(f"#### `{gate.value}` gate")
    st.markdown(f"State: `{approvals.gate_status(session, project, gate)}`")
    pend = approvals.pending(session, project, [gate])
    if pend:
        for a in pend:
            with st.expander(f"Approval #{a.id} \u00b7 {gate.value}", expanded=True):
                if approvals.render_decision_form(session, a, scope="originality"):
                    st.rerun()
    else:
        st.caption("No pending record. Re-assessing with persistence opens one; so does the pipeline step.")
    st.error("No originality certificate exists in this platform. A finding is a machine reading of the collected "
             "literature, and the search boundary is stated in every report.")
    st.caption("The research-gap register is a different view: it lives in the 'Research-gap assessment' tab, and "
               "this assessment's gap-shaped findings (under-examined authorities, disputed questions) are read from "
               "there.")


def _report_card(session, project, rep, orig) -> None:
    st.markdown(f"##### {rep.code} \u00b7 version {rep.version} \u00b7 {common.status_phrase(rep.finding)}")
    common.kv_table([
        ("Generated", rep.generated_at),
        ("Model note", rep.model_used),
        ("Approval state", str(rep.approval_state)),
        ("Approved by / at", f"{rep.approved_by or 'nobody'} \u00b7 {common.cell(rep.approved_at)}"),
        ("Sample data", common.cell(getattr(rep, "is_sample_data", False))),
    ])
    dims = rep.dimensions or {}
    if dims:
        common.show_table([{"dimension": k, "overlap": common.cell(v)} for k, v in dims.items()],
                          ["dimension", "overlap"])
        st.caption("These are lexical overlap degrees against the records on file, not a judgement of scholarly merit.")
    _novelty_block(rep, orig)
    for key, label in (("closest_studies", "Closest studies"), ("similar_arguments", "Similar arguments"),
                       ("underexamined_authorities", "Authorities the literature barely touches"),
                       ("disputed_questions", "Disputed questions"), ("potential_contribution", "Possible contribution"),
                       ("alternative_formulations", "Alternative formulations"),
                       ("search_limitations", "Search limitations")):
        value = getattr(rep, key, None)
        if not value:
            continue
        with st.expander(f"{label} ({len(value) if isinstance(value, list) else 'recorded'})", expanded=False):
            if isinstance(value, list):
                common.show_table(value if (value and isinstance(value[0], dict)) else [{"item": v} for v in value])
            else:
                st.markdown(common.clip(value, 4000))
    if rep.existing_landscape:
        st.markdown("**Landscape as recorded**")
        st.markdown(common.clip(rep.existing_landscape, 3000))
    if rep.method_notes:
        st.caption(f"Method: {common.clip(rep.method_notes, 600)}")
    st.info(rep.disclaimer or "The stored report carries no disclaimer text.")
    try:
        md = orig.report_markdown(rep)
        st.download_button("Download this report (markdown)", data=md.encode("utf-8"),
                           file_name=f"{rep.code}_v{rep.version}.md", mime="text/markdown",
                           key=f"dl_orig_{rep.id}")
    except Exception as exc:  # noqa: BLE001
        st.error(f"report_markdown failed: {common.exception_text(exc)}")


def _novelty_block(rep, orig) -> None:
    """The gap claim beside the proximity grade (LRAI-PRD-007 TASK-04).

    Two different questions, so two different words: ``finding`` grades how close the corpus looks,
    ``novelty_class`` grades whether the researcher's claimed gap survives it. The legs table is the
    evidence for the second word, which is why it is shown rather than only downloadable.
    """
    outcome = str(getattr(rep, "novelty_class", "") or "")
    if not outcome:
        return
    basis = dict(getattr(rep, "novelty_basis", None) or {})
    st.markdown(f"**Gap outcome:** `{outcome}`")
    if not basis:
        st.caption("`UNCERTAIN` here is the column default, not a derivation: this report was written before "
                   "the gap-outcome vocabulary arrived with schema step 16, so no legs were recorded for it. "
                   "Re-assess to get a graded claim.")
        return
    if basis.get("reason"):
        st.caption(basis["reason"])
    legs = basis.get("legs") or {}
    if legs:
        common.show_table(
            [{"what a gap needs": label.replace("_", " "),
              "on record": "yes" if legs.get(label) else "no"} for label in orig.GAP_LEGS],
            ["what a gap needs", "on record"],
        )
    missing = basis.get("missing_legs") or []
    if missing:
        st.caption("Missing: " + ", ".join(m.replace("_", " ") for m in missing) + ".")
    if basis.get("provisional_until"):
        st.caption(f"Provisional until {basis['provisional_until']}")


def _overlap(session, project, orig) -> None:
    st.markdown("#### Pairwise overlap inside the library")
    rows, err = common.attempt("overlap_with_library", orig.overlap_with_library, session, project.id,
                               limit=40, min_degree=0.34, default=[])
    if err:
        st.error(f"overlap_with_library failed: {err}")
        return
    if not rows:
        st.caption("No pair of records in the library overlaps at the reporting threshold. That is a statement "
                   "about the records held, not about the literature that was never retrieved.")
        return
    common.show_table(rows if isinstance(rows[0], dict) else [{"item": r} for r in rows])
