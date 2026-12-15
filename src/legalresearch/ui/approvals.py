"""Approval gates: the only place a human can change a trust state.

`projects.decide_approval` refuses any caller whose actor_kind is not USER, and the
UI additionally refuses to submit a decision with an empty actor name.
"""
from __future__ import annotations

from typing import Any, Sequence

import streamlit as st

from legalresearch.ui import common


def _gate_value(row) -> str:
    gate = getattr(row, "gate", "")
    return str(getattr(gate, "value", gate) or "")


def decider_label(row) -> str:
    """Who signed the gate, as a name. The FK column is empty for most researchers."""
    payload = dict(getattr(row, "payload", None) or {})
    name = str(payload.get("decided_by_name") or "").strip()
    if name:
        return name
    return f"user #{row.decided_by_user_id}" if row.decided_by_user_id else "—"


def pending(session, project, gates: Sequence[str] | None = None) -> list[Any]:
    from legalresearch.services import projects as project_svc

    rows, err = common.attempt("pending_approvals", project_svc.pending_approvals, session, project.id, default=[])
    if err:
        st.error(f"Pending approvals could not be read: {err}")
        return []
    if gates:
        wanted = {str(getattr(g, "value", g)) for g in gates}
        return [r for r in rows if _gate_value(r) in wanted]
    return rows


def render_approvals(session, project, *, title: str = "Waiting on a named human",
                     gates: Sequence[str] | None = None, limit: int = 20, scope: str = "") -> None:
    rows = pending(session, project, gates)
    if title:
        st.markdown(f"**{title}**")
    if not rows:
        st.caption("Nothing is waiting on an approval for this project.")
        if gates:
            st.caption("Gates not yet opened: " + ", ".join(str(getattr(g, "value", g)) for g in gates))
        return
    table = []
    for a in rows[:limit]:
        table.append({
            "id": a.id,
            "gate": _gate_value(a),
            "title": common.clip(a.title, 70),
            "subject": f"{a.subject_type or ''}{'#' + str(a.subject_id) if a.subject_id else ''}".strip() or "—",
            "estimated_cost_inr": a.estimated_cost_inr,
            "requested_by": a.requested_by,
            "created_at": a.created_at,
            "expires_at": a.expires_at,
            "task_id": a.task_id,
            "detail": common.clip(a.detail, 140),
        })
    common.show_table(table, ["id", "gate", "title", "subject", "estimated_cost_inr", "requested_by",
                              "created_at", "expires_at", "task_id", "detail"])
    if len(rows) > limit:
        st.caption(f"{len(rows) - limit} further pending record(s) not shown.")
    for a in rows[:limit]:
        with st.expander(f"Approval #{a.id} · {_gate_value(a)} · {common.clip(a.title, 60)}", expanded=False):
            st.markdown(f"**Detail:** {a.detail or '—'}")
            if a.payload:
                common.json_block(a.payload, label="Payload")
            decision = render_decision_form(session, a, scope=scope)
            if decision:
                st.rerun()


def render_decision_form(session, approval, *, scope: str = "") -> bool:
    """Returns True when a decision was written.

    `scope` keeps widget keys distinct when the same pending approval is offered
    for decision in more than one place in a single run; without it Streamlit
    aborts the whole view. It changes nothing about what is recorded.
    """
    from legalresearch.services import projects as project_svc

    tag = f"{scope}_{approval.id}" if scope else str(approval.id)
    actor = common.human_actor(f"approval_{tag}", "Your name (required to resolve this gate)")
    note = st.text_input("Note recorded with the decision", key=f"approval_note_{tag}",
                         value="", placeholder="Why: what you checked, against what source.")
    c1, c2 = st.columns(2)
    approve = c1.button("Approve", key=f"approve_{tag}", type="primary",
                        help="Writes APPROVED as this named human.")
    reject = c2.button("Reject", key=f"reject_{tag}",
                       help="Writes REJECTED; the dependent step stays blocked.")
    if not (approve or reject):
        return False
    if not actor:
        st.error("A named human is required. Type your name above — the platform will not resolve a gate anonymously.")
        return False
    text = f"{note} | decided by {actor}".strip(" |") if note else f"decided by {actor}"
    result, err = common.attempt(
        "decide_approval", project_svc.decide_approval, session, approval.id,
        approve=bool(approve), decided_by=actor, note=text, actor_kind="USER", default=None,
    )
    if err:
        st.error(f"Decision refused: {err}")
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        return False
    ok, cerr = common.commit(session)
    if not ok:
        st.error(f"Decision not persisted: {cerr}")
        return False
    st.success(f"Approval #{approval.id} → {approval.state}. Recorded against {actor}.")
    st.caption("The ApprovalRecord has no free-text decided_by column, so the name is carried in "
               "the payload (`decided_by_name`), in decision_note and in the audit log "
               "(actor_kind=USER). Any sibling request for the same gate is resolved too, each with "
               "its own audit row, so one decision cannot leave the pipeline waiting on a copy.")
    return True


def render_decided(session, project, limit: int = 60) -> None:
    from legalresearch.db import models

    rows = [a for a in common.read_rows(session, models.ApprovalRecord, project.id, order="created_at", limit=500)
            if str(a.state) != "PENDING"]
    rows = sorted(rows, key=lambda a: str(a.created_at or ""), reverse=True)[:limit]
    if not rows:
        st.caption("No approval has been decided yet: every gate on this project is still untouched.")
        return
    table = [{
        "id": a.id, "gate": _gate_value(a), "state": str(a.state), "title": common.clip(a.title, 60),
        "decided_at": a.decided_at, "decision_note": common.clip(a.decision_note, 160),
        "decided_by": decider_label(a), "subject": a.subject_id,
    } for a in rows]
    common.show_table(table, ["id", "gate", "state", "title", "decided_at", "decision_note", "decided_by", "subject"])
    common.download_csv(table, ["id", "gate", "state", "title", "decided_at", "decision_note"], f"approvals_project_{project.id}.csv",
                        "Download approvals (CSV)")


def open_gate(session, project, gate: str, *, title: str, detail: str, estimated_cost_inr: float = 0.0,
              subject_type: str = "", subject_id: object = "", payload: dict | None = None,
              requested_by: str = "researcher") -> tuple[Any, str]:
    from legalresearch.services import projects as project_svc

    return common.attempt(
        "request_approval", project_svc.request_approval, session, project.id, gate,
        title=title, detail=detail, subject_type=subject_type, subject_id=subject_id,
        payload=payload, requested_by=requested_by, estimated_cost_inr=estimated_cost_inr, default=None,
    )


def decided_row(session, project, gate: str):
    """The approval record that carries a settled decision for this gate, newest first."""
    from legalresearch.db import models
    from legalresearch.domain.enums import ApprovalState

    wanted = str(getattr(gate, "value", gate))
    rows, err = common.attempt("decided_row", common.read_rows, session, models.ApprovalRecord,
                               project.id, order="decided_at", limit=500, default=[])
    if err:
        return None
    hits = [a for a in rows if _gate_value(a) == wanted
            and str(a.state) in {ApprovalState.APPROVED.value, ApprovalState.REJECTED.value}]
    return hits[-1] if hits else None


def gate_status(session, project, gate: str) -> str:
    """APPROVED / PENDING / REJECTED / NOT_OPENED, read from the ledger of records."""
    from legalresearch.db import models
    from legalresearch.services import projects as project_svc

    try:
        if project_svc.is_approved(session, project.id, gate):
            return "APPROVED"
    except Exception:  # noqa: BLE001
        pass
    try:
        rows = common.read_rows(session, models.ApprovalRecord, project.id, order="id", limit=500)
    except Exception:  # noqa: BLE001
        return "UNKNOWN"
    wanted = str(getattr(gate, "value", gate))
    seen = [a for a in rows if _gate_value(a) == wanted]
    if not seen:
        return "NOT_OPENED"
    if any(str(a.state) == "PENDING" for a in seen):
        return "PENDING"
    if any(str(a.state) == "REJECTED" for a in seen):
        return "REJECTED"
    return "UNKNOWN"
