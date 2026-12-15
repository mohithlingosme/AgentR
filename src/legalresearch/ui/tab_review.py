"""Tab 11 - Peer review: simulated reviewer output, revision checklist, author responses."""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import common


def render_review(session, project) -> None:
    from legalresearch.db import models

    reviews = sorted(common.read_rows(session, models.ResearchReview, project.id, order="id", limit=60),
                     key=lambda r: (r.round_no, r.id), reverse=True)
    st.markdown("### Review passes on record")
    st.caption("These are produced by the platform's own review agent (step S31). No external reviewer has seen "
               "this manuscript, and a recommendation here is not a journal decision.")
    if not reviews:
        common.empty_state(
            "No review pass exists.",
            "S31-peer-review has not run for this project, so there is no reviewer output to show.",
            "Run S31 from Task management or with the button below.",
        )
    else:
        common.show_table([{
            "code": r.code, "round": r.round_no, "reviewer": r.reviewer_role,
            "recommendation": common.status_phrase(r.recommendation),
            "novelty": common.clip(r.novelty_assessment, 70),
            "legal_significance": common.clip(r.legal_significance, 70),
            "methodology": common.clip(r.methodology_assessment, 70),
            "literature_coverage": common.clip(r.literature_coverage, 70),
            "weaknesses": len(r.analytical_weaknesses or []),
            "counterarguments": len(r.counterarguments or []),
            "unsupported": len(r.unsupported_propositions or []),
            "major": len(r.major_revisions or []), "minor": len(r.minor_revisions or []),
            "model": r.model_used or "deterministic", "manuscript_id": r.manuscript_id, "at": r.created_at,
        } for r in reviews], ["code", "round", "reviewer", "recommendation", "novelty", "legal_significance",
                             "methodology", "literature_coverage", "weaknesses", "counterarguments", "unsupported",
                             "major", "minor", "model", "manuscript_id", "at"])
        for r in reviews[:6]:
            _review_card(r)

    _mirror_blocks(session, project)
    _run_blocks(session, project)
    _responses(session, project)


def _review_card(review) -> None:
    with st.expander(f"{review.code} \u00b7 round {review.round_no} \u00b7 {review.reviewer_role} \u00b7 "
                     f"{common.status_phrase(review.recommendation)}", expanded=False):
        st.markdown(common.clip(review.summary, 3000) or "_No summary recorded._")
        for label, value in (
            ("Novelty", review.novelty_assessment), ("Legal significance", review.legal_significance),
            ("Methodology", review.methodology_assessment), ("Literature coverage", review.literature_coverage),
        ):
            if value:
                st.markdown(f"**{label}:** {common.clip(value, 900)}")
        for label, items in (("Analytical weaknesses", review.analytical_weaknesses),
                             ("Counterarguments to expect", review.counterarguments),
                             ("Unsupported propositions", review.unsupported_propositions),
                             ("Major revisions", review.major_revisions),
                             ("Minor revisions", review.minor_revisions)):
            items = items or []
            if items:
                st.markdown(f"**{label} ({len(items)})**")
                common.show_table(items if isinstance(items[0], dict) else [{"item": x} for x in items])
        if review.scores:
            common.show_table([{"score": k, "value": v} for k, v in review.scores.items()], ["score", "value"])
        common.kv_table([("Model used", review.model_used or "none (deterministic rules)"),
                         ("Manuscript id", review.manuscript_id),
                         ("Created", review.created_at)])


def _mirror_blocks(session, project) -> None:
    mirror = common.pipeline_mirror(project)

    critical = mirror.get("S27-argument-map") or {}
    st.markdown("### Critical objections (argument map, step S27)")
    objections = critical.get("objections") or []
    if not objections:
        st.caption("No objections recorded by the argument-map step.")
    else:
        common.show_table(objections, ["id", "severity", "objection", "evidence", "what_would_change_it", "target"]
                          if isinstance(objections[0], dict) else None)
        st.caption("An objection is a challenge to the argument, not a finding of error. Resolving them is the "
                   "revision step's job, and the checklist below is what it produced.")

    revisions = mirror.get("S32-revisions") or {}
    st.markdown("### Revision checklist (step S32)")
    if not revisions:
        st.caption("No revision checklist recorded yet.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Items", revisions.get("items", len(revisions.get("checklist") or [])))
        c2.metric("Blocking", revisions.get("blocking"))
        c3.metric("Recommendation", common.status_phrase(revisions.get("recommendation")))
        c4.metric("Written to", common.clip(revisions.get("path"), 40))
        checklist = revisions.get("checklist") or []
        if checklist:
            common.show_table(checklist, ["no", "source", "severity", "item", "where", "fix"])
            common.download_csv(checklist, ["no", "source", "severity", "item", "where", "fix"],
                                f"revision_checklist_project_{project.id}.csv", "Download checklist (CSV)")
        if revisions.get("note"):
            st.caption(f"Service note: {revisions['note']}")

    review_mirror = mirror.get("S31-peer-review") or {}
    if review_mirror:
        with st.expander("What S31 recorded about its own run", expanded=False):
            common.json_block(review_mirror, collapsed=False, label="Mirrored summary")


def _run_blocks(session, project) -> None:
    st.markdown("### Run a review or revision pass")
    st.caption("Both buttons call `run_pipeline` restricted to one step code, so the review is produced by the "
               "same handler the workflow uses - no separate review path exists in the UI.")
    with st.form("review_run"):
        step = st.selectbox("Step", ["S31-peer-review", "S32-revisions", "S29-citation-integrity", "S27-argument-map"],
                            key="rv_step")
        submitted = st.form_submit_button("Run this step")
    if submitted:
        from legalresearch.orchestration.workflow import WORKFLOW_NAME, build_workflow, run_pipeline

        summary, err = common.attempt("run_pipeline", run_pipeline, session, project.id,
                                      steps=build_workflow(), run_name=WORKFLOW_NAME, max_steps=8,
                                      halt_on_block=False, only=step, actor="researcher", default=None)
        if err:
            st.error(f"Step failed: {err}")
            session.rollback()
            return
        ok, cerr = common.commit(session)
        if not ok:
            st.error(f"Not saved: {cerr}")
            return
        row = next((s for s in (summary.get("steps") or []) if s.get("code") == step), {})
        st.success(f"{step}: {row.get('status', summary.get('run_status'))} \u2014 {common.clip(row.get('headline') or '', 200)}")
        if row.get("error"):
            st.error(f"Error reported: {row['error']}")
        if row.get("llm_fallback"):
            st.caption("This step fell back to deterministic drafting because no LLM backend is configured.")
        st.rerun()


def _responses(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.services import projects as project_svc

    st.markdown("### Your response to an objection")
    decisions = common.read_rows(session, models.ProjectDecision, project.id, order="id", limit=200)
    human = [d for d in decisions if str(d.actor_kind).upper() == "USER"]
    if human:
        common.show_table([{
            "id": d.id, "stage": common.status_phrase(d.stage), "decision": common.clip(d.decision, 110),
            "rationale": common.clip(d.rationale, 110), "decided_by": d.decided_by,
            "blocked_unsupported": common.cell(d.unsupported_conclusion_blocked), "at": d.created_at,
        } for d in human[-25:]], ["id", "stage", "decision", "rationale", "decided_by", "blocked_unsupported", "at"])
    else:
        st.caption("No researcher-authored decision recorded yet. The Director agent's own decisions are logged "
                   "separately with actor_kind=AGENT.")

    with st.form("decision_add"):
        decision = st.text_area("How you answer the objection / what you changed", key="dec_text", height=90)
        rationale = st.text_input("Rationale", key="dec_rationale")
        actor = common.human_actor("decision_add", "Your name")
        submitted = st.form_submit_button("Record decision")
    if not submitted:
        return
    if not (decision.strip() and actor):
        st.error("Both the decision text and your name are needed.")
        return
    try:
        row = models.ProjectDecision(
            project_id=project.id, stage=project.current_stage, decision=decision.strip(),
            rationale=rationale.strip(), decided_by=actor, actor_kind="USER",
        )
        session.add(row)
        session.flush()
        project_svc.audit(session, project.id, "decision.recorded", "project_decision", row.id,
                          after={"by": actor, "chars": len(decision.strip())}, actor=actor, actor_kind="USER")
        ok, err = common.commit(session)
        (st.success if ok else st.error)(f"Recorded decision #{row.id}." if ok else f"Not saved: {err}")
        if ok:
            st.rerun()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        st.error(f"Could not record: {common.exception_text(exc)}")
