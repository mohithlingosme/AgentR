"""Tab 1 - Overview: the project record, thesis state, run state, audit trail."""
from __future__ import annotations

import json

import streamlit as st

from legalresearch.ui import approvals, common


def render_overview(session, project) -> None:
    _record_block(session, project)
    _thesis_block(session, project)
    _controls_block(session, project)
    _run_block(session, project)
    approvals.render_approvals(session, project, title="Approvals waiting on you", scope="overview_list")
    with st.expander("Decided approvals", expanded=False):
        approvals.render_decided(session, project)
    _audit_block(session, project)
    _paths_block(session, project)
    _danger_block(session, project)


def _record_block(session, project) -> None:
    st.markdown("### Project record")
    common.kv_table([
        ("Code", project.code),
        ("Title", project.title),
        ("Short title", project.short_title),
        ("Status", common.status_phrase(project.status)),
        ("Current stage", common.status_phrase(project.current_stage)),
        ("Primary jurisdiction", project.jurisdiction),
        ("Comparator jurisdictions", project.comparator_jurisdictions or []),
        ("Cut-off date", project.cut_off_date),
        ("Keywords", project.keywords or []),
        ("Currency", project.currency),
        ("Budget ceiling", common.money(project.budget_max_inr, project.currency)),
        ("Budget spent (model property)", common.money(project.budget_spent_inr, project.currency)),
        ("Budget remaining (model property)", common.money(project.budget_remaining_inr, project.currency)),
        ("Paid-API ceiling", common.money(project.paid_api_budget_inr, project.currency)),
        ("Paid-API approved for this project", common.cell(project.paid_api_approved)),
        ("Network allowed for this project", common.cell(project.allow_network)),
        ("Stored publication_readiness column", project.publication_readiness),
        ("Seeded/sample project", common.cell(getattr(project, "is_sample_data", False))),
        ("Created", project.created_at),
        ("Updated", project.updated_at),
    ])
    with st.expander("Research problem and abstract as recorded", expanded=False):
        st.markdown(project.research_problem or "_Nothing recorded._")
        if project.abstract:
            st.markdown("---")
            st.markdown(common.clip(project.abstract, 4000))
    overrides = dict(getattr(project, "settings_overrides", None) or {})
    pipeline = overrides.pop("pipeline", None)
    if overrides:
        common.json_block(overrides, label="Other project setting overrides")
    if pipeline:
        with st.expander("Pipeline state mirrored on the project row", expanded=False):
            st.code(common.clip(json.dumps({k: v for k, v in pipeline.items() if k != "steps"}, indent=2, default=str), 4000),
                    language="json")
            st.caption(f"{len((pipeline or {}).get('steps') or {})} step summaries mirrored. Full per-step output is in Task management.")


def _thesis_block(session, project) -> None:
    from legalresearch.domain.enums import ApprovalGate, ApprovalState
    from legalresearch.services import projects as project_svc

    st.markdown("### Working thesis")
    state = str(getattr(project.thesis_state, "value", project.thesis_state) or ApprovalState.NOT_REQUIRED.value)
    st.markdown(f"**Thesis state:** `{state}` · **FINAL_THESIS gate:** `{approvals.gate_status(session, project, ApprovalGate.FINAL_THESIS)}`")
    if project.thesis_approved_by or project.thesis_approved_at:
        gate_row = approvals.decided_row(session, project, ApprovalGate.FINAL_THESIS)
        who = approvals.decider_label(gate_row) if gate_row is not None else (
            f"user #{project.thesis_approved_by}" if project.thesis_approved_by else "—")
        st.caption(f"Approval recorded by {who} at {common.cell(project.thesis_approved_at)}.")
    with st.form("thesis_form"):
        text = st.text_area("Thesis as a hypothesis under test", value=project.thesis_statement or "", height=140,
                            key="ov_thesis",
                            help="Editing a thesis that was already accepted sends it back to PENDING, as the API layer does.")
        saved = st.form_submit_button("Save thesis statement")
    if saved:
        new = text.strip()
        if not new:
            st.error("The thesis statement cannot be saved empty.")
            return
        try:
            changed = new != (project.thesis_statement or "")
            project.thesis_statement = new
            if changed and state == ApprovalState.APPROVED.value:
                project.thesis_state = ApprovalState.PENDING
            project_svc.audit(session, project.id, "project.thesis_updated", "research_project", project.id,
                              before={"state": state}, after={"state": str(project.thesis_state), "chars": len(new)},
                              actor="researcher", actor_kind="USER", note="edited in dashboard")
            ok, err = common.commit(session)
            (st.success if ok else st.error)(
                "Saved. " + ("Editing an accepted thesis reset it to PENDING: it needs a fresh human approval." if changed and state == ApprovalState.APPROVED.value else "")
                if ok else f"Not saved: {err}")
            if ok:
                st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(f"Could not save the thesis: {common.exception_text(exc)}")
            session.rollback()
    if state != ApprovalState.APPROVED.value:
        st.caption("The platform cannot accept its own thesis. Until a named human approves the FINAL_THESIS gate, "
                   "downstream drafting treats this as a hypothesis.")
        pend = [a for a in approvals.pending(session, project, [ApprovalGate.FINAL_THESIS])]
        if pend:
            for a in pend:
                with st.expander(f"Resolve approval #{a.id} (FINAL_THESIS)", expanded=True):
                    approvals.render_decision_form(session, a, scope="overview_thesis")
        else:
            if st.button("Open the FINAL_THESIS gate so I can approve it as a named human", key="open_thesis"):
                rec, err = approvals.open_gate(
                    session, project, ApprovalGate.FINAL_THESIS,
                    title="Accept the working thesis",
                    detail="The researcher accepts this statement as the thesis the manuscript will defend.",
                    subject_type="research_project", subject_id=project.id,
                    payload={"thesis_statement": project.thesis_statement or ""},
                )
                if err:
                    st.error(f"Gate not opened: {err}")
                else:
                    ok, cerr = common.commit(session)
                    (st.success if ok else st.error)(f"Approval #{rec.id} is PENDING." if ok else cerr)
                    if ok:
                        st.rerun()


def _controls_block(session, project) -> None:
    from legalresearch.domain.enums import StageId
    from legalresearch.services import projects as project_svc

    st.markdown("### Stage and network switch")
    c1, c2 = st.columns(2)
    with c1:
        stage_values = [s.value for s in StageId]
        current = str(getattr(project.current_stage, "value", project.current_stage) or StageId.TOPIC_DISCOVERY.value)
        idx = stage_values.index(current) if current in stage_values else 0
        picked = st.selectbox("Current research stage", stage_values, index=idx, key="ov_stage")
        if st.button("Set stage", key="ov_stage_set"):
            _, err = common.attempt("set_stage", project_svc.set_stage, session, project.id, picked,
                                    actor="researcher", default=None)
            if err:
                st.error(f"Stage not changed: {err}")
            else:
                ok, cerr = common.commit(session)
                (st.success if ok else st.error)(f"Stage set to {picked}." if ok else cerr)
                if ok:
                    st.rerun()
    with c2:
        allow = st.checkbox("Allow this project to reach the network at all", value=bool(project.allow_network),
                            key="ov_allow_net",
                            help="Project-level switch the orchestrator respects. It does not enable paid APIs: "
                                 "those need LRP_ALLOW_PAID_APIS, a project paid-API budget and an approval record.")
        if allow != bool(project.allow_network):
            project.allow_network = bool(allow)
            project_svc.audit(session, project.id, "project.network_switch", "research_project", project.id,
                              before={"allow_network": not allow}, after={"allow_network": allow},
                              actor="researcher", actor_kind="USER")
            ok, err = common.commit(session)
            (st.success if ok else st.error)(f"Network for this project: {allow}." if ok else err)
        st.caption(f"Paid-API approval for this project is `{common.cell(project.paid_api_approved)}` with a ceiling of "
                   f"{common.money(project.paid_api_budget_inr, project.currency)}. This dashboard offers no control to raise it: "
                   "it is set by environment and by the PAID_API_SPEND approval gate, never by a UI switch.")


def _run_block(session, project) -> None:
    from legalresearch.db import models

    st.markdown("### Workflow runs")
    runs = common.read_rows(session, models.WorkflowRun, project.id, order="id", limit=25)
    if not runs:
        st.caption("No run has been started for this project. Start one from Task management.")
        return
    rows = [{
        "id": r.id, "name": r.name, "status": common.status_phrase(r.status),
        "current_stage": common.status_phrase(r.current_stage), "started_at": r.started_at,
        "finished_at": r.finished_at, "completed_stages": len(r.completed_stages or []),
        "steps_done": (r.summary or {}).get("steps_done"), "stop_reason": (r.summary or {}).get("stop_reason"),
        "error": common.clip(r.error, 90),
    } for r in sorted(runs, key=lambda x: x.id, reverse=True)]
    common.show_table(rows, ["id", "name", "status", "current_stage", "started_at", "finished_at",
                             "completed_stages", "steps_done", "stop_reason", "error"])
    for r in sorted(runs, key=lambda x: x.id, reverse=True)[:3]:
        with st.expander(f"Run #{r.id} summary ({r.name})", expanded=False):
            common.json_block(r.summary, collapsed=False, label="Summary written by the engine")


def _audit_block(session, project) -> None:
    from legalresearch.db import models

    st.markdown("### Audit log")
    rows = common.read_rows(session, models.AuditLog, project.id, order="id", limit=500)
    rows = sorted(rows, key=lambda a: a.id, reverse=True)[:120]
    if not rows:
        st.caption("Nothing has been audited yet.")
        return
    table = [{"id": a.id, "created_at": a.created_at, "action": a.action, "actor": a.actor,
              "actor_kind": a.actor_kind, "entity_type": a.entity_type, "entity_id": a.entity_id,
              "note": common.clip(a.note, 120)} for a in rows]
    common.show_table(table, ["created_at", "action", "actor", "actor_kind", "entity_type", "entity_id", "note"])
    common.download_csv(table, ["id", "created_at", "action", "actor", "actor_kind", "entity_type", "entity_id", "note"],
                        f"audit_project_{project.id}.csv", "Download audit log (CSV)")


def _paths_block(session, project) -> None:
    s = common.settings()
    st.markdown("### Where files live")
    common.kv_table([
        ("Uploads (only place uploads are written)", common.dir_state(s.upload_dir)),
        ("Exports", common.dir_state(s.export_dir)),
        ("Output directory", common.dir_state(s.output_dir)),
        ("Database", common.safe_path(s.database_path)),
        ("HTTP cache", common.dir_state(s.cache_dir)),
    ])


def _danger_block(session, project) -> None:
    from legalresearch.services import projects as project_svc

    with st.expander("Delete this project (destructive)", expanded=False):
        st.warning(
            "`projects.delete_project` requires the project's own code to be typed. Cascading deletes follow the "
            "database's own rules; uploads already on disk are not rewritten."
        )
        confirm = st.text_input(f"Type the project code ({project.code}) to confirm", key="ov_delete_confirm")
        if st.button("Delete project", key="ov_delete", disabled=confirm.strip() != project.code, type="secondary"):
            result, err = common.attempt("delete_project", project_svc.delete_project, session, project.id,
                                         confirm_code=confirm.strip(), default=None)
            if err:
                st.error(f"Delete refused: {err}")
                session.rollback()
            else:
                ok, cerr = common.commit(session)
                st.session_state.pop(common.PROJECT_KEY, None)
                (st.success if ok else st.error)(f"Deleted. {result}" if ok else cerr)
                if ok:
                    st.rerun()
