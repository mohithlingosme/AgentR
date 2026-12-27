"""Cost control: budget state, ledger history, the pre-run cost preview, manual costs.

The allow/decline decision in the preview is produced by
``CostController.precheck`` itself. The UI only sums the per-step estimates the
orchestration layer already stored on the task rows; it never does its own
budget gating arithmetic.
"""
from __future__ import annotations

from typing import Any

import streamlit as st

from legalresearch.domain.enums import ApprovalGate, CostClass
from legalresearch.ui import common


def _controller(session, project):
    from legalresearch.cost.ledger import CostController

    return CostController(session, project.id)


def budget_metrics(session, project) -> dict[str, Any]:
    ctrl = _controller(session, project)
    ok, err = True, ""
    try:
        summary = ctrl.summary().as_dict()
    except Exception as exc:  # noqa: BLE001
        summary, ok, err = {}, False, common.exception_text(exc)
    if err:
        st.error(f"Budget summary unavailable: {err}")
    return {"ok": ok, "summary": summary}


def budget_row(session, project) -> dict[str, Any]:
    """Compact budget numbers for metric strips; never raises."""
    try:
        return _controller(session, project).summary().as_dict()
    except Exception:  # noqa: BLE001
        return {}


def render_budget_block(session, project) -> None:
    s = common.settings()
    summary = budget_row(session, project)
    if not summary:
        common.empty_state(
            "Cost ledger unavailable",
            "CostController could not read this project's ledger. Nothing is invented here.",
            "Check that the database is initialised (sidebar ‣ Re-open database).",
        )
        return
    cur = summary.get("currency") or s.currency
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Spent", common.money(summary.get("spent_inr"), cur))
    c2.metric("Committed + estimated", common.money(summary.get("committed_inr"), cur))
    c3.metric("Remaining", common.money(summary.get("remaining_inr"), cur),
              delta=None if not summary.get("warning") else "at warning threshold",
              delta_color="inverse" if summary.get("warning") else "normal")
    c4.metric("Ceiling", common.money(summary.get("budget_max_inr"), cur))
    c5.metric("Paid-API spend", common.money(summary.get("paid_api_spent_inr"), cur),
              delta=f"of {common.money(summary.get('paid_api_budget_inr'), cur)}", delta_color="off")
    if summary.get("warning"):
        st.warning(
            f"Spend has passed the warning threshold "
            f"({s.spend_warning_threshold * 100:.0f}% of ceiling). Remaining: "
            f"{common.money(summary.get('remaining_inr'), cur)}."
        )
    st.caption(
        f"{summary.get('entry_count', 0)} cost entries · {summary.get('api_call_count', 0)} logged provider calls · "
        f"paid APIs globally allowed: {common.cell(bool(s.allow_paid_apis))} · allowed for this project: "
        f"{common.cell(bool(summary.get('paid_apis_enabled')))} · per-call ceiling "
        f"{common.money(s.max_single_paid_call_inr, cur)}."
    )


def render_history(session, project) -> None:
    ctrl = _controller(session, project)
    hist, err = common.attempt("CostController.history", ctrl.history, limit=200, default=[])
    st.markdown("#### Cost entries (estimated vs actual)")
    if err:
        st.error(f"Cost history unavailable: {err}")
    elif not hist:
        st.caption("No cost entries: nothing has been charged to this project.")
    else:
        common.show_table(
            hist,
            ["entry_code", "occurred_at", "direction", "provider", "item", "purpose", "cost_class",
             "amount_inr", "approved_by", "receipt_or_reference", "notes"],
            empty_note="No cost entries.",
        )
        common.download_csv(hist, ["entry_code", "occurred_at", "direction", "provider", "item", "purpose",
                                   "cost_class", "amount_inr", "approved_by", "receipt_or_reference", "notes"],
                            f"cost_entries_project_{project.id}.csv")
    calls, err2 = common.attempt("CostController.api_history", ctrl.api_history, limit=200, default=[])
    st.markdown("#### Per-call history (provider attempts, including blocked ones)")
    if err2:
        st.error(f"API history unavailable: {err2}")
    elif not calls:
        st.caption("No provider calls recorded.")
    else:
        common.show_table(
            calls,
            ["occurred_at", "provider", "endpoint", "status", "status_code", "cache_hit",
             "records_returned", "cost_inr", "cost_class", "blocked", "block_reason"],
            empty_note="No provider calls recorded.",
        )
        common.download_csv(calls, ["occurred_at", "provider", "endpoint", "status", "status_code", "cache_hit",
                                    "records_returned", "cost_inr", "cost_class", "blocked", "block_reason"],
                            f"api_calls_project_{project.id}.csv")


def provider_matrix() -> list[dict[str, Any]]:
    """Registry status is a pure settings read - no network."""
    from legalresearch.providers.registry import provider_status

    rows, err = common.attempt("provider_status", provider_status, default=[])
    if err:
        st.error(f"Provider registry could not be read: {err}")
        return []
    return rows


def render_cost_preview(session, project) -> None:
    st.markdown("#### What would this run cost?")
    s = common.settings()
    st.caption(
        "Two parts: (1) the providers the workflow would touch and what `CostController.precheck` "
        "says about them right now; (2) a hypothetical paid call you can price. The decision text is "
        "the service's own; the UI does no budget arithmetic."
    )
    rows = provider_matrix()
    if rows:
        common.show_table(
            rows,
            ["id", "label", "enabled", "cost_class", "requires_key", "key_configured", "note"],
            empty_note="No providers registered.",
        )

    planned = _planned_by_provider(session, project)
    st.markdown("##### Stored estimates on pending steps")
    if not planned:
        st.caption("No pending step carries a stored estimate. Either everything is done, or the "
                   "orchestration layer recorded no cost for these steps.")
    else:
        ctrl = _controller(session, project)
        preview_rows = []
        for provider, info in planned.items():
            decision, err = common.attempt(
                "precheck", ctrl.precheck, provider,
                cost_class=info["cost_class"], estimated_inr=info["amount"],
                purpose="dashboard pre-run preview", create_approval=False,
                dry_run=True, default=None,
            )
            preview_rows.append({
                "provider": provider,
                "cost_class": info["cost_class"],
                "stored_estimates_inr": round(info["amount"], 4),
                "steps": ", ".join(info["steps"][:12]) + ("…" if len(info["steps"]) > 12 else ""),
                "precheck_allowed": common.cell(decision.allowed) if decision else "error",
                "precheck_reason": (decision.reason if decision else err) or "",
                "needs_approval": common.cell(decision.requires_approval) if decision else "",
                "remaining_after": common.money(decision.remaining_inr) if decision else "",
            })
        common.show_table(preview_rows, ["provider", "cost_class", "stored_estimates_inr", "steps",
                                         "precheck_allowed", "precheck_reason", "needs_approval", "remaining_after"])
        session.rollback()
        st.caption("The ledger is rolled back after the preview: blocked-attempt rows created by "
                   "`precheck` are not kept, and no approval record was opened (create_approval=False).")

    st.markdown("##### Price a hypothetical paid call")
    with st.form("cost_probe_form"):
        c1, c2, c3 = st.columns(3)
        probe_provider = c1.text_input("Provider id", value="crossref", key="probe_provider")
        probe_class = c2.selectbox("Cost class", [c.value for c in CostClass],
                                   index=[c.value for c in CostClass].index(CostClass.PAID.value),
                                   key="probe_class")
        probe_amount = c3.number_input("Estimated cost (INR)", min_value=0.0, value=float(s.max_single_paid_call_inr or 10.0),
                                       step=1.0, key="probe_amount")
        submit_probe = st.form_submit_button("Run precheck", help="Calls CostController.precheck with create_approval=False.")
    if submit_probe:
        ctrl = _controller(session, project)
        decision, err = common.attempt(
            "precheck", ctrl.precheck, probe_provider.strip() or "unknown",
            cost_class=probe_class, estimated_inr=float(probe_amount),
            purpose="dashboard interactive precheck", create_approval=False,
            dry_run=True, default=None,
        )
        if err:
            st.error(f"precheck failed: {err}")
        else:
            st.markdown(f"**Allowed:** {common.cell(decision.allowed)}")
            st.markdown(f"**Reason (from the service):** {decision.reason}")
            st.markdown(
                f"**Requires approval:** {common.cell(decision.requires_approval)} · "
                f"**Estimated:** {common.money(decision.estimated_inr)} · "
                f"**Remaining according to precheck:** {common.money(decision.remaining_inr)}"
            )
            if decision.approval_id:
                st.markdown(f"**Approval opened:** #{decision.approval_id}")
        session.rollback()
        st.caption("Rolled back — this probe does not write to the ledger.")

    st.warning(
        "Nothing in this UI enables a paid API. If `LRP_ALLOW_PAID_APIS` is set, the banner above shows "
        f"that state, and a paid call still requires a PENDING ‣ APPROVED gate ({ApprovalGate.PAID_API_SPEND.value}) "
        "and a project paid-API budget before any request is sent."
    )


def _planned_by_provider(session, project) -> dict[str, dict[str, Any]]:
    """Sum the per-step estimates the orchestrator already stored, grouped by provider."""
    from legalresearch.orchestration.engine import Orchestrator
    from legalresearch.orchestration.workflow import build_workflow

    try:
        orch = Orchestrator(session, project.id, build_workflow(), halt_on_block=False)
        out: dict[str, dict[str, Any]] = {}
        for step in orch.plan():
            task = orch.task(step.code)
            if task is None or task.status in ("COMPLETED", "SKIPPED"):
                continue
            amount = float(getattr(task, "estimated_cost_inr", 0.0) or 0.0)
            provider = (getattr(task, "provider", "") or "").strip() or "unspecified"
            cls = CostClass.coerce(getattr(task, "cost_class", CostClass.FREE), CostClass.FREE)
            bucket = out.setdefault(provider, {"amount": 0.0, "cost_class": cls.value, "steps": []})
            bucket["amount"] += amount
            bucket["steps"].append(step.code)
            if cls in (CostClass.PAID, CostClass.OPTIONAL_PAID):
                bucket["cost_class"] = cls.value
        return out
    except Exception as exc:  # noqa: BLE001
        st.caption(f"Pending-step estimates could not be read: {common.exception_text(exc)}")
        return {}


def manual_cost_form(session, project, key: str = "dash") -> None:
    from legalresearch.services import projects as project_svc

    st.markdown("##### Record a cost a human already paid (off-ledger fee)")
    st.caption(
        "`CostController.record_manual_cost` requires a named human for any non-zero amount; the platform "
        f"never pays anything itself. Budget ceiling for this project: {common.money(project.budget_max_inr, project.currency)}."
    )
    with st.form(f"manual_cost_{key}"):
        c1, c2, c3 = st.columns(3)
        item = c1.text_input("Item", key=f"mc_item_{key}", placeholder="e.g. library scan fee")
        amount = c2.number_input("Amount", min_value=0.0, value=0.0, step=1.0, key=f"mc_amt_{key}")
        provider = c3.text_input("Provider / vendor", key=f"mc_prov_{key}", value="")
        purpose = st.text_input("Purpose", key=f"mc_purpose_{key}")
        cls = st.selectbox("Cost class", [c.value for c in CostClass],
                           index=[c.value for c in CostClass].index(CostClass.PAID.value), key=f"mc_class_{key}")
        receipt = st.text_input("Receipt or reference", key=f"mc_receipt_{key}")
        actor = common.human_actor(f"{key}_mc", "Your name (the human who authorises this entry)")
        submitted = st.form_submit_button("Record cost")
    if submitted:
        if float(amount) <= 0:
            st.error("Enter an amount above zero, or use the ledger's own refund/reversal path via a service call.")
            return
        if not actor:
            st.error("A named human is required before any cost may be booked.")
            return
        try:
            entry = _controller(session, project).record_manual_cost(
                item=item.strip() or "manual cost",
                amount_inr=float(amount),
                purpose=purpose.strip(),
                approved_by=actor,
                provider=provider.strip(),
                receipt=receipt.strip(),
                cost_class=cls,
            )
            project_svc.audit(session, project.id, "cost.manual_record", entity_type="CostEntry",
                              entity_id=entry.entry_code, after={"amount_inr": float(amount), "by": actor},
                              actor=actor, actor_kind="USER", note="operator-declared cost")
            ok, err = common.commit(session)
            (st.success if ok else st.error)(f"Recorded {entry.entry_code}: {common.money(amount)}" if ok else err)
            if ok:
                st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(f"Cost not recorded: {common.exception_text(exc)}")
            try:
                session.rollback()
            except Exception:
                pass
