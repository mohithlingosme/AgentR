"""Tab 3 - Task management: the 47-step workflow, its stored state, and run controls.

The declared step list comes from `orchestration.workflow.build_workflow()` /
`workflow_overview()`; status, attempts, errors and outputs come from the
`ResearchTask` rows the orchestrator writes. Nothing here re-implements the engine:
`run_pipeline` is called with the workflow's own defaults.
"""
from __future__ import annotations

import streamlit as st

from legalresearch.ui import approvals, common

KIND_LABEL = {
    "DETERMINISTIC": "deterministic",
    "LLM_ANALYTICAL": "LLM analytical",
    "EXTERNAL_FETCH": "external fetch (network)",
    "HUMAN_APPROVAL": "human approval gate",
}


def render_tasks(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.orchestration.workflow import build_workflow, gates_in_workflow, workflow_overview

    declared, err = common.attempt("workflow_overview", workflow_overview, default=[])
    if err or not declared:
        st.error(f"The workflow definition could not be read: {err or 'empty overview'}")
        st.caption("Falling back to whatever task rows already exist in the database.")

    tasks = {t.code: t for t in common.read_rows(session, models.ResearchTask, project.id, order="code", limit=400)}
    steps = build_workflow() if not err else []
    deps = {s.code: list(s.depends_on or []) for s in steps}
    gate_state = {g["gate"]: approvals.gate_status(session, project, g["gate"]) for g in gates_in_workflow()}

    _run_controls(session, project, tasks, len(declared))

    st.markdown(f"### Workflow: {len(declared)} declared steps")
    if declared:
        rows = []
        for d in declared:
            task = tasks.get(d["code"])
            rows.append(_merged(d, task, deps.get(d["code"], []), gate_state))
        _apply_derived(session, project, rows, tasks, gate_state)
        chosen = st.multiselect("Filter by status", sorted({r["status"] for r in rows}),
                                key="task_status_filter",
                                help="Empty selection shows every step.")
        shown = [r for r in rows if not chosen or r["status"] in chosen]
        common.show_table(shown, ["code", "name", "stage", "kind", "status", "attempts", "depends_on",
                                  "cost_class", "estimated_cost_inr", "actual_cost_inr", "gate",
                                  "gate_state", "next_ready", "blocker", "headline", "last_error"])
        common.download_csv(rows, ["code", "name", "stage", "kind", "status", "attempts", "depends_on",
                                   "cost_class", "estimated_cost_inr", "actual_cost_inr", "gate", "gate_state",
                                   "next_ready", "blocker", "headline", "last_error"],
                            f"workflow_steps_project_{project.id}.csv", "Download the step table (CSV)")
        st.caption("`next_ready` and `blocker` are derived here from the stored `depends_on` edges and task statuses "
                   "so the page stays read-only; the engine recomputes them when it actually runs.")
        st.markdown("#### Step detail")
        codes = [d["code"] for d in declared]
        pick = st.selectbox("Inspect a step", codes, index=_first_index(rows, "RUNNING") or _first_index(rows, "WAITING_APPROVAL") or 0,
                            format_func=lambda c: f"{c} · {common.clip(next((d['name'] for d in declared if d['code'] == c), c), 60)}",
                            key="task_inspect")
        _step_detail(session, project, pick, declared, tasks)
    else:
        common.show_table([_task_only(t) for t in tasks.values()], ["code", "name", "stage", "kind", "status",
                                                                    "attempts", "last_error"])

    _gates_table(gates_in_workflow(), gate_state)
    _runs_table(session, project)
    _checkpoints(session, project)


def _merged(declared: dict, task, deps: list[str], gate_state: dict[str, str]) -> dict:
    status = str(getattr(task, "status", "PLANNED") or "PLANNED") if task is not None else "PLANNED"
    next_ready, blocker = "", ""
    gate = str(declared.get("gate") or "") or ""
    mirror = {}
    return {
        "code": declared["code"],
        "name": common.clip(declared["name"], 90),
        "stage": common.status_phrase(declared["stage"]),
        "kind": KIND_LABEL.get(str(declared["kind"]), str(declared["kind"])),
        "status": common.status_phrase(status) if task is not None else "Planned",
        "attempts": getattr(task, "attempts", 0) if task is not None else 0,
        "depends_on": ", ".join(deps) or "—",
        "cost_class": str(declared["cost_class"]),
        "estimated_cost_inr": round(float(getattr(task, "estimated_cost_inr", 0.0) or declared.get("estimated_cost_inr", 0.0) or 0.0), 4) if task is not None else declared.get("estimated_cost_inr", 0.0),
        "actual_cost_inr": round(float(getattr(task, "actual_cost_inr", 0.0) or 0.0), 4) if task is not None else None,
        "gate": gate or "—",
        "gate_state": gate_state.get(gate, "—") if gate else "—",
        "next_ready": next_ready,
        "blocker": blocker or common.clip(getattr(task, "last_error", "") or "", 90),
        "headline": common.clip(_headline(task, mirror), 110),
        "last_error": common.clip(getattr(task, "last_error", "") or "", 110),
        "_task": task,
        "_declared": declared,
        "_deps": deps,
    }


def _headline(task, mirror: dict) -> str:
    if task is None:
        return mirror.get("headline", "")
    payload = getattr(task, "output_payload", None) or {}
    for key in ("headline", "summary", "message", "result", "note"):
        val = payload.get(key)
        if val:
            return str(val)
    if mirror.get("headline"):
        return str(mirror["headline"])
    return ""


def _task_only(task) -> dict:
    return {"code": task.code, "name": common.clip(task.name, 80), "stage": common.status_phrase(task.stage),
            "kind": KIND_LABEL.get(str(task.kind), str(task.kind)), "status": common.status_phrase(task.status),
            "attempts": task.attempts, "last_error": common.clip(task.last_error, 100)}


def _first_index(rows: list[dict], status: str) -> int:
    for i, r in enumerate(rows):
        if r["status"] == common.status_phrase(status):
            return i
    return 0


def _apply_derived(session, project, rows: list[dict], tasks: dict, gate_state: dict) -> None:
    """(next_ready, blocker) for display only - the engine remains the authority at run time."""
    from legalresearch.services import projects as project_svc

    statuses = {r["code"]: (str(tasks[r["code"]].status) if r["code"] in tasks else "PENDING") for r in rows}
    approved = {}
    for gate in gate_state:
        try:
            approved[gate] = bool(project_svc.is_approved(session, project.id, gate))
        except Exception:  # noqa: BLE001
            approved[gate] = False
    for r in rows:
        code = r["code"]
        if statuses.get(code) in ("COMPLETED", "SKIPPED"):
            r["next_ready"], r["blocker"] = "", ""
            continue
        unmet = [d for d in r["_deps"] if statuses.get(d) not in ("COMPLETED", "SKIPPED")]
        if unmet:
            r["blocker"] = "waiting on " + ", ".join(unmet[:6])
        elif r["gate"] != "—" and not approved.get(r["gate"], False):
            r["blocker"] = f"gate {r['gate']} is {r['gate_state']}"
        if statuses.get(code, "PENDING") in ("PENDING", "PLANNED") and not r["blocker"]:
            r["next_ready"] = "yes"
        if not r["blocker"] and statuses.get(code) in ("FAILED", "BLOCKED", "BUDGET_HALTED", "WAITING_APPROVAL"):
            r["blocker"] = common.status_phrase(statuses.get(code))
        if not r["next_ready"] and statuses.get(code) == "COMPLETED":
            r["next_ready"] = "done"


def _step_detail(session, project, code: str, declared: list[dict], tasks: dict) -> None:
    d = next((x for x in declared if x["code"] == code), None)
    if d is None:
        st.caption("Step not in the declared workflow.")
        return
    common.kv_table([
        ("Code", d["code"]),
        ("Name", d["name"]),
        ("Stage", common.status_phrase(d["stage"])),
        ("Kind", KIND_LABEL.get(str(d["kind"]), str(d["kind"]))),
        ("Agent", d["agent"] or "—"),
        ("Handler", d["handler"] or "—"),
        ("Depends on", ", ".join(d["depends_on"] or []) or "—"),
        ("Cost class", d["cost_class"]),
        ("Requires approval", common.cell(d["requires_approval"])),
        ("Gate", d.get("gate") or "—"),
        ("Optional", common.cell(d["optional"])),
    ])
    st.markdown(f"_{d.get('description') or 'No description recorded in the workflow definition.'}_")
    task = tasks.get(code)
    if task is None:
        st.info("No task row for this step yet: the workflow has not been planned for this project. "
                "Starting a run materialises it.")
    else:
        common.kv_table([
            ("Status", common.status_phrase(task.status)),
            ("Attempts", f"{task.attempts} of {task.max_attempts}"),
            ("Started", task.started_at),
            ("Finished", task.finished_at),
            ("Estimated cost", common.money(task.estimated_cost_inr, project.currency)),
            ("Actual cost", common.money(task.actual_cost_inr, project.currency)),
            ("Resumable", common.cell(task.resumable)),
            ("Idempotency key", common.clip(task.idempotency_key, 60)),
            ("Notes", common.clip(task.notes, 200)),
            ("Last error", common.clip(task.last_error, 400) or "—"),
        ])
        if task.error_log:
            with st.expander("Error log entries", expanded=False):
                common.show_table(task.error_log if isinstance(task.error_log, list) else [{"log": task.error_log}])
        common.json_block(task.input_payload, label="input_payload (what the step is asked to do)")
        common.json_block(task.output_payload, collapsed=False, label="output_payload (what the step returned)")
        mirror = common.pipeline_mirror_row(project, code)
        if mirror:
            common.json_block(mirror, label="Summary mirrored onto the project row")
    if d["requires_approval"]:
        gate = str(d.get("gate") or "")
        st.markdown(f"**This step is a human gate.** Gate: `{gate}` · state: `{approvals.gate_status(session, project, gate)}`")
        pend = approvals.pending(session, project, [gate]) if gate else []
        if pend:
            for a in pend:
                with st.expander(f"Approval #{a.id} · {gate}", expanded=True):
                    approvals.render_decision_form(session, a, scope="tasks_step")
        else:
            st.caption("No pending record for this gate. It has either been decided, or it is opened by the run "
                       "when the engine reaches the step.")
    if str(d["kind"]) == "EXTERNAL_FETCH":
        s = common.settings()
        st.caption("This step reaches an external provider when it runs. It is only ever executed from the run "
                   f"controls above, never while the page renders. Offline mode: {common.cell(s.offline_mode)}; "
                   f"paid APIs allowed by environment: {common.cell(s.allow_paid_apis)}.")


def _run_controls(session, project, tasks: dict[str, object], declared_count: int) -> None:
    from legalresearch.domain.enums import ApprovalGate

    s = common.settings()
    st.markdown("### Run controls")
    done = sum(1 for t in tasks.values() if str(t.status) == "COMPLETED")
    waiting = sum(1 for t in tasks.values() if str(t.status) == "WAITING_APPROVAL")
    failed = sum(1 for t in tasks.values() if str(t.status) == "FAILED")
    blocked = sum(1 for t in tasks.values() if str(t.status) == "BLOCKED")
    halted = sum(1 for t in tasks.values() if str(t.status) == "BUDGET_HALTED")
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Steps declared", declared_count)
    c2.metric("Completed", done)
    c3.metric("Waiting on approval", waiting, delta=None)
    c4.metric("Failed", failed, delta_color="inverse")
    c5.metric("Blocked", blocked)
    c6.metric("Budget-halted", halted, delta_color="inverse")

    halt = st.checkbox(
        "halt_on_block (stop the run at the first blocked step)", value=False, key="task_halt",
        help="Left off by default, as the workflow is designed: an unapproved gate parks its own branch "
             "while the rest of the research continues.",
    )
    max_steps = st.number_input("max_steps for this invocation", min_value=1, max_value=400, value=60, step=10,
                                key="task_max_steps")
    only = st.text_input("Run only one step code (optional)", key="task_only",
                         placeholder="e.g. S06 or A01 — leave empty for the whole ready queue")

    if s.offline_mode:
        st.info("Offline mode is set: every EXTERNAL_FETCH step will be reported as blocked by the cost "
                "controller's own `offline_mode` decision. Deterministic steps still run.")

    paid_allowed = bool(s.allow_paid_apis)
    if paid_allowed:
        gate_state = approvals.gate_status(session, project, ApprovalGate.PAID_API_SPEND)
        st.warning(
            f"`LRP_ALLOW_PAID_APIS` is set, and this project's paid-API ceiling is "
            f"{common.money(project.paid_api_budget_inr, project.currency)}. The UI will not start a run until "
            f"the `{ApprovalGate.PAID_API_SPEND.value}` approval is APPROVED (current state: {gate_state}). "
            "Setting the variable is not consent from a named human."
        )
        if gate_state != "APPROVED":
            with st.expander("Open / resolve the PAID_API_SPEND approval", expanded=True):
                pend = approvals.pending(session, project, [ApprovalGate.PAID_API_SPEND])
                if not pend:
                    if st.button("Request PAID_API_SPEND approval", key="req_paid"):
                        rec, err = approvals.open_gate(
                            session, project, ApprovalGate.PAID_API_SPEND,
                            title="Allow paid API spend for this run",
                            detail="Operator has switched paid providers on at the environment level.",
                            estimated_cost_inr=float(project.paid_api_budget_inr or 0.0),
                            subject_type="research_project", subject_id=project.id,
                        )
                        if err:
                            st.error(f"Could not open the gate: {err}")
                        else:
                            ok, cerr = common.commit(session)
                            (st.success if ok else st.error)(f"Approval #{rec.id} is PENDING." if ok else cerr)
                            if ok:
                                st.rerun()
                else:
                    for a in pend:
                        approvals.render_decision_form(session, a, scope="tasks_budget")

    b1, b2, b3 = st.columns(3)
    run_next = b1.button("Run the next ready step", key="run_next", type="primary")
    run_all = b2.button("Run until a gate or the budget stops it", key="run_all")
    run_plan = b3.button("Preview the plan (no execution)", key="run_plan")

    if run_plan:
        from legalresearch.ui import costs as costs_mod

        st.markdown("**Providers this workflow would touch, and what `precheck` says about them**")
        costs_mod.render_cost_preview(session, project)

    if run_next or run_all:
        if paid_allowed and approvals.gate_status(session, project, ApprovalGate.PAID_API_SPEND) != "APPROVED":
            st.error("Run refused: paid APIs are enabled at the environment level but no named human has approved "
                     f"the {ApprovalGate.PAID_API_SPEND.value} gate.")
            return
        from legalresearch.orchestration.workflow import WORKFLOW_NAME, build_workflow, run_pipeline

        steps, err = common.attempt("build_workflow", build_workflow, default=None)
        if err or steps is None:
            st.error(f"Could not build the workflow: {err or 'unknown error'}")
            return
        with st.spinner("Running steps (this is the only place the pipeline is invoked):"):
            summary, rerr = common.attempt(
                "run_pipeline", run_pipeline, session, project.id,
                steps=steps, run_name=WORKFLOW_NAME, max_steps=int(max_steps),
                halt_on_block=bool(halt), only=only.strip(), actor="researcher", default=None,
            )
        if rerr:
            st.error(f"The run raised: {rerr}")
            try:
                session.rollback()
            except Exception:  # noqa: BLE001
                pass
            return
        ok, cerr = common.commit(session)
        if not ok:
            st.error(f"The run finished but could not be committed: {cerr}")
            return
        st.success(f"Run finished: {summary.get('run_status')} · {summary.get('steps_done')}/"
                   f"{summary.get('steps_total')} steps · stop reason: {summary.get('stop_reason') or 'queue empty'}")
        if summary.get("blocked"):
            st.markdown("**Steps the engine reports as blocked**")
            common.show_table(summary["blocked"], ["code", "status", "reason", "kind", "gate", "optional"])
        common.json_block({"run": summary.get("run"), "notes": summary.get("notes")}, label="Run notes")
        st.rerun()


def _gates_table(gates: list[dict], gate_state: dict[str, str]) -> None:
    st.markdown("### Human gates inside the workflow")
    if not gates:
        st.caption("None declared.")
        return
    rows = [{"step": g["code"], "gate": g["gate"], "purpose": common.clip(g["name"], 70),
             "stage": common.status_phrase(g["stage"]), "blocks": ", ".join(g["blocks"] or []) or "—",
             "state": gate_state.get(g["gate"], "UNKNOWN")} for g in gates]
    common.show_table(rows, ["step", "gate", "purpose", "stage", "state", "blocks"])
    st.caption("A gate is a leaf step: the run continues past it with the branch parked, and the artefact stays "
               "marked unaccepted until a named human decides.")


def _runs_table(session, project) -> None:
    from legalresearch.db import models

    st.markdown("### Recent runs")
    runs = common.read_rows(session, models.WorkflowRun, project.id, order="id", limit=20)
    if not runs:
        st.caption("No run recorded yet.")
        return
    rows = [{"id": r.id, "name": r.name, "status": common.status_phrase(r.status),
             "stage": common.status_phrase(r.current_stage), "started": r.started_at, "finished": r.finished_at,
             "steps_done": (r.summary or {}).get("steps_done"), "stop_reason": common.clip((r.summary or {}).get("stop_reason"), 90),
             "error": common.clip(r.error, 90)} for r in sorted(runs, key=lambda x: x.id, reverse=True)]
    common.show_table(rows, ["id", "name", "status", "stage", "started", "finished", "steps_done", "stop_reason", "error"])


def _checkpoints(session, project) -> None:
    from legalresearch.db import models

    with st.expander("Checkpoints written by the engine", expanded=False):
        rows = common.read_rows(session, models.CheckpointRecord, project.id, order="id", limit=300)
        if not rows:
            st.caption("No checkpoint rows: nothing has been checkpointed for this project.")
            return
        table = [{"id": c.id, "scope": c.scope, "key": c.key, "version": c.version,
                  "current": common.cell(c.is_current), "created": c.created_at,
                  "payload_keys": ", ".join(list((c.payload or {}).keys())[:12])} for c in rows]
        common.show_table(table, ["scope", "key", "version", "current", "created", "payload_keys"])
        st.caption(f"{len(rows)} checkpoint row(s). Retention is governed by `LRP_CHECKPOINT_KEEP_VERSIONS` "
                   f"(currently {common.settings().checkpoint_keep_versions}).")
