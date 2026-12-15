"""Tab 7 - Comparative research: recorded comparisons, their depth, and comparator choice."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import common


def render_comparative(session, project) -> None:
    from legalresearch.legal import comparative as comp_svc

    rows, err = common.attempt("comparative.matrix", comp_svc.matrix, session, project.id, default=[])
    st.markdown("### Comparison matrix")
    if err:
        st.error(f"`legal.comparative.matrix` could not run: {err}")
        return
    if not rows:
        common.empty_state(
            "No comparative analysis recorded.",
            "The comparator steps have not run, or the pipeline found no defensible comparator for the topic. "
            "A comparison row requires a stated rationale and a named Indian counterpart, so none has been invented here.",
            "Run the comparator steps in Task management, or record one below.",
        )
        return

    table = []
    for r in rows:
        depth = r.get("depth") or {}
        table.append({
            "code": r.get("code"),
            "jurisdiction": r.get("jurisdiction"),
            "instrument": common.clip(r.get("instrument"), 60),
            "topic": common.clip(r.get("topic"), 40),
            "indian_counterpart": common.clip(r.get("functional_equivalent"), 40),
            "rationale": common.clip(r.get("selection_rationale"), 80),
            "depth_score": depth.get("depth_score"),
            "verdict": common.clip(depth.get("verdict"), 60),
            "missing_components": ", ".join(depth.get("gaps") or []) or "—",
            "divergences": len(r.get("divergences") or []),
            "convergences": len(r.get("convergences") or []),
            "transferability": r.get("transferability_score"),
            "binding_in_india": common.cell(r.get("binding_in_india")),
            "verification": r.get("verification_status"),
            "sample": common.cell(r.get("is_sample_data")),
            "official_url": common.clip(r.get("official_url"), 45),
        })
    common.show_table(table, ["code", "jurisdiction", "instrument", "indian_counterpart", "rationale",
                              "depth_score", "verdict", "missing_components", "divergences", "convergences",
                              "transferability", "verification", "binding_in_india", "sample", "official_url"])
    common.download_csv(table, list(table[0].keys()), f"comparative_project_{project.id}.csv", "Download comparisons (CSV)")
    st.warning("Foreign instruments listed here bind their own jurisdiction. `binding_in_india` is reported as "
               "false by the service for every row.")

    _depth_detail(session, project)
    _profiles(session, project, rows)
    _record_form(session, project)


def _depth_detail(session, project) -> None:
    from legalresearch.legal import comparative as comp_svc

    st.markdown("### Depth grading")
    st.caption("`depth_check` writes its grade onto the rows when `persist=True`. This page calls it with "
               "`persist=False` so viewing it does not mutate the ledger; the pipeline step persists the same grade.")
    reports, err = common.attempt("depth_check", comp_svc.depth_check, session, project.id, persist=False, default=[])
    if err:
        st.error(f"depth_check failed: {err}")
        return
    if not reports:
        st.caption("Nothing to grade.")
        return
    common.show_table([{
        "code": r.get("code"), "jurisdiction": r.get("jurisdiction"), "depth_score": r.get("depth_score"),
        "verdict": common.clip(r.get("verdict"), 70),
        "gaps": ", ".join(r.get("gaps") or []) or "—",
        "note": common.clip(r.get("assessment"), 90),
    } for r in reports], ["code", "jurisdiction", "depth_score", "verdict", "gaps", "note"])
    for r in reports:
        with st.expander(f"{r.get('code')} · {r.get('jurisdiction')} · {r.get('depth_score')}", expanded=False):
            comps = r.get("components") or {}
            common.show_table([{"component": k, "value": (v or {}).get("value"),
                                "what_was_read": (v or {}).get("read")} for k, v in comps.items()],
                              ["component", "value", "what_was_read"])
            st.caption(r.get("assessment") or "")


def _profiles(session, project, rows: list[dict]) -> None:
    from legalresearch.legal import comparative as comp_svc

    st.markdown("### Comparator jurisdictions")
    jurisdictions = sorted({r.get("jurisdiction") for r in rows if r.get("jurisdiction")})
    for jur in jurisdictions:
        prof = comp_svc.profile(jur)
        common.show_table([{
            "jurisdiction": prof.get("jurisdiction"), "legal_system": prof.get("legal_system"),
            "shared_with_india": prof.get("shared_with_india"), "caveat": common.clip(prof.get("caveat"), 160),
        }], ["jurisdiction", "legal_system", "shared_with_india", "caveat"])
        if not prof.get("providers"):
            st.caption(f"No official-source adapter is configured for {jur}: the comparison rests on whatever text "
                       "you supplied by hand.")

    topic = st.text_input("Suggest defensible comparators for a topic", key="cmp_topic",
                          value=common.clip(project.research_problem or project.title, 90))
    if topic.strip() and st.button("Rank comparator candidates", key="cmp_candidates"):
        cands, cerr = common.attempt("candidate_jurisdictions", comp_svc.candidate_jurisdictions, session,
                                     project.id, topic.strip(), limit=5, default=[])
        if cerr:
            st.error(f"candidate_jurisdictions failed: {cerr}")
        elif not cands:
            st.caption("The library holds no material that would support a defensible comparator for that topic.")
        else:
            common.show_table(cands)
            st.caption("A shortlist of defensible comparators, not a recommendation: you still have to say why the "
                       "foreign rule addresses the Indian problem.")


def _record_form(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.legal import comparative as comp_svc
    from legalresearch.services import projects as project_svc

    st.markdown("### Record a comparison by hand")
    st.caption("`comparative.record_analysis` refuses a row without a jurisdiction, a foreign instrument, a "
               "selection rationale and a named Indian counterpart. It marks the row NOT_VERIFIED.")
    authorities = common.read_rows(session, models.LegalAuthority, project.id, order="code", limit=500)
    questions = common.read_rows(session, models.ResearchQuestion, project.id, order="code", limit=100)
    with st.form("cmp_record"):
        c1, c2 = st.columns(2)
        jur = c1.text_input("Jurisdiction", key="cmp_jur", value="United Kingdom")
        instrument = c2.text_input("Foreign instrument", key="cmp_inst", placeholder="e.g. Data Protection Act 2018 (UK)")
        topic = st.text_input("Topic", key="cmp_topic2", value=common.clip(project.title, 80))
        rationale = st.text_area("Why this comparator answers the Indian question", key="cmp_rationale", height=80)
        counterpart = st.text_input("Indian counterpart relied on", key="cmp_counterpart",
                                    placeholder="e.g. DPDP Act, 2023 s. 4")
        c3, c4 = st.columns(2)
        auth_id = c3.selectbox("Linked authority row (optional)", [0] + [a.id for a in authorities], key="cmp_auth",
                               format_func=lambda i: "none" if i == 0 else
                               next(f"{a.code} · {common.clip(a.full_citation, 60)}" for a in authorities if a.id == i))
        qcode = c4.selectbox("Research question", [""] + [q.code for q in questions], key="cmp_q",
                             format_func=lambda c: "unlinked" if not c else c)
        actor = common.human_actor("cmp_record", "Your name")
        submitted = st.form_submit_button("Record comparison")
    if not submitted:
        return
    if not actor:
        st.error("Say who is making the comparison before it is recorded.")
        return
    try:
        authority = next((a for a in authorities if a.id == auth_id), None) if auth_id else None
        row, err2 = common.attempt(
            "record_analysis", comp_svc.record_analysis, session, project.id,
            jurisdiction=jur.strip(), instrument=instrument.strip(), rationale=rationale.strip(),
            indian_counterpart=counterpart.strip(), topic=topic.strip(), authority=authority,
            research_question_code=qcode, default=None)
        if err2:
            st.error(f"Refused by the service: {err2}")
            session.rollback()
            return
        session.flush()
        project_svc.audit(session, project.id, "comparative.recorded", "comparative_analysis", row.id,
                          after={"code": row.code, "jurisdiction": row.jurisdiction, "by": actor},
                          actor=actor, actor_kind="USER")
        ok, cerr = common.commit(session)
        (st.success if ok else st.error)(f"Recorded {row.code} · {row.jurisdiction}. Depth grade is visible above."
                                         if ok else f"Not saved: {cerr}")
        if ok:
            st.rerun()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        st.error(f"Could not record the comparison: {common.exception_text(exc)}")
