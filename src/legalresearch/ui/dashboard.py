"""Dashboard: project-wide state, the metrics the brief asks for, and cost control."""
from __future__ import annotations

from typing import Any

import streamlit as st

from legalresearch.ui import common, costs


def render_dashboard(session, project) -> None:
    st.subheader("Dashboard")
    counts = _counts(session, project)

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Active projects", counts["projects"],
              delta=f"{counts['projectsWithStage']} with a stage set" if counts["projects"] else None, delta_color="off")
    m2.metric("Literature collected", counts["papers"],
              delta=f"{counts['screened']} screened", delta_color="off")
    m3.metric("Verified legal authorities", counts["authoritiesVerified"],
              delta=f"{counts['authorities']} on file", delta_color="off")
    m4.metric("Completed tasks", counts["tasksDone"], delta=f"of {counts['tasksTotal']} planned", delta_color="off")
    m5.metric("Pending approvals", counts["approvals"],
              delta="needs a human" if counts["approvals"] else "none waiting", delta_color="inverse" if counts["approvals"] else "off")
    m6.metric("Outstanding gaps", counts["gapsOpen"], delta=f"{counts['claimsWithoutEvidence']} claims unevidenced", delta_color="off")

    if project is not None:
        stage_row = common.status_phrase(project.current_stage)
        spend = common.money(counts["spent"], counts["currency"])
        remaining = common.money(counts["remaining"], counts["currency"])
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Current stage", stage_row)
        c2.metric("Current spending", spend)
        c3.metric("Remaining budget", remaining, delta="warning" if counts["warning"] else None, delta_color="inverse")
        c4.metric("Publication readiness", f"{counts['readiness']}/100", delta="UI-derived", delta_color="off")
    else:
        st.info("No project selected — the per-project numbers below are unavailable. Nothing is estimated in their place.")

    _projects_table(session)
    st.markdown("---")
    _approvals_section(session, project)
    _gaps_section(session, project)
    st.markdown("---")
    _cost_section(session, project)
    if project is not None:
        _readiness_detail(session, project, counts)


def _counts(session, project) -> dict[str, Any]:
    from sqlalchemy import func, select

    from legalresearch.cost.ledger import CostController
    from legalresearch.db import models
    from legalresearch.domain.enums import ApprovalState, TaskStatus, VerificationStatus
    from legalresearch.services import projects as project_svc

    out: dict[str, Any] = {
        "projects": 0, "projectsWithStage": 0, "papers": 0, "screened": 0, "authorities": 0,
        "authoritiesVerified": 0, "tasksTotal": 0, "tasksDone": 0, "approvals": 0, "gapsOpen": 0,
        "claimsWithoutEvidence": 0, "spent": 0.0, "remaining": 0.0, "warning": False,
        "currency": common.settings().currency, "readiness": 0, "pid": getattr(project, "id", None),
    }

    def scalar(stmt, default=0):
        try:
            return int(session.scalar(stmt) if session.scalar(stmt) is not None else default)
        except Exception:  # noqa: BLE001
            return default

    out["projects"] = scalar(select(func.count(models.ResearchProject.id)))
    try:
        rows = project_svc.list_projects(session, limit=200)
        out["projectsWithStage"] = sum(1 for r in rows if getattr(r, "current_stage", ""))
    except Exception:  # noqa: BLE001
        pass

    if project is None:
        return out

    pid = project.id
    out["papers"] = scalar(select(func.count(models.AcademicPaper.id)).where(models.AcademicPaper.project_id == pid))
    out["screened"] = scalar(select(func.count(models.AcademicPaper.id)).where(
        models.AcademicPaper.project_id == pid, models.AcademicPaper.screening_decision.isnot(None),
        models.AcademicPaper.screening_decision != ""))
    out["authorities"] = scalar(select(func.count(models.LegalAuthority.id)).where(models.LegalAuthority.project_id == pid))
    out["authoritiesVerified"] = scalar(select(func.count(models.LegalAuthority.id)).where(
        models.LegalAuthority.project_id == pid, models.LegalAuthority.verification_status == VerificationStatus.VERIFIED.value))
    out["tasksTotal"] = scalar(select(func.count(models.ResearchTask.id)).where(models.ResearchTask.project_id == pid))
    out["tasksDone"] = scalar(select(func.count(models.ResearchTask.id)).where(
        models.ResearchTask.project_id == pid, models.ResearchTask.status == TaskStatus.COMPLETED.value))
    out["gapsOpen"] = scalar(select(func.count(models.ResearchGap.id)).where(
        models.ResearchGap.project_id == pid, models.ResearchGap.unresolved.is_(True)))

    try:
        pending = project_svc.pending_approvals(session, pid)
        out["approvals"] = len([p for p in pending if getattr(p, "state", None) == ApprovalState.PENDING.value])
    except Exception:  # noqa: BLE001
        out["approvals"] = 0

    try:
        from legalresearch.evidence import harvest

        gaps = harvest.claim_gaps(session, pid)
        out["claimsWithoutEvidence"] = len(gaps.get("without_supporting_evidence") or [])
    except Exception:  # noqa: BLE001
        pass

    try:
        summary = CostController(session, pid).summary().as_dict()
        out["spent"] = float(summary.get("spent_inr") or 0.0)
        out["remaining"] = float(summary.get("remaining_inr") or 0.0)
        out["warning"] = bool(summary.get("warning"))
        out["currency"] = summary.get("currency") or out["currency"]
    except Exception:  # noqa: BLE001
        pass

    try:
        out["readiness"] = common.readiness(session, project).score
    except Exception:  # noqa: BLE001
        out["readiness"] = 0
    return out


def _projects_table(session) -> None:
    from legalresearch.services import projects as project_svc

    st.markdown("### Projects")
    rows, err = common.attempt("list_projects", project_svc.list_projects, session, limit=200, default=[])
    if err:
        st.error(f"Projects could not be listed: {err}")
        return
    if not rows:
        common.empty_state(
            "This database holds no projects.",
            "Every view below needs a project. Create one from the sidebar; a seeded sample project is also "
            "available through the sample-data loader, which is marked as sample data wherever it appears.",
            "Sidebar ‣ New project ‣ Create project.",
        )
        return
    data = []
    for r in rows:
        data.append({
            "code": r.code,
            "title": common.clip(r.title, 70),
            "status": common.status_phrase(r.status),
            "stage": common.status_phrase(r.current_stage),
            "jurisdiction": r.jurisdiction,
            "currency": r.currency,
            "budget_max_inr": r.budget_max_inr,
            "budget_spent_inr": round(float(r.budget_spent_inr or 0.0), 4),
            "budget_remaining_inr": round(float(r.budget_remaining_inr or 0.0), 4),
            "paid_api_approved": r.paid_api_approved,
            "allow_network": r.allow_network,
            "selected": common.cell(st.session_state.get(common.PROJECT_KEY) == r.id),
        })
    common.show_table(data, ["code", "title", "status", "stage", "jurisdiction", "budget_spent_inr",
                             "budget_max_inr", "budget_remaining_inr", "paid_api_approved", "allow_network", "selected"])
    common.download_csv(data, ["code", "title", "status", "stage", "jurisdiction", "budget_spent_inr",
                               "budget_max_inr", "budget_remaining_inr", "paid_api_approved", "allow_network"],
                        "projects.csv", "Download all projects (CSV)")
    st.caption("Select a project in the sidebar to drive the workspace tabs. `budget_spent_inr` / `budget_remaining_inr` "
               "are the model's own properties, not UI arithmetic.")


def _approvals_section(session, project) -> None:
    from legalresearch.ui import approvals

    st.markdown("### Pending approvals")
    if project is None:
        st.caption("No project selected.")
        return
    approvals.render_approvals(session, project, title="", limit=25, scope="dashboard")


def _gaps_section(session, project) -> None:
    st.markdown("### Outstanding gaps")
    if project is None:
        st.caption("No project selected.")
        return
    from legalresearch.db import models
    from legalresearch.evidence import harvest

    gaps = common.read_rows(session, models.ResearchGap, project.id, order="id", limit=200)
    if not gaps:
        st.caption("No research gaps have been recorded for this project: the gap assessment step has not run, "
                   "or it found nothing it could defend.")
    else:
        rows = [{
            "id": g.id, "title": common.clip(g.title, 80), "gap_type": g.gap_type,
            "confidence": g.confidence, "unresolved": g.unresolved,
            "requires_human_review": g.requires_human_review, "status": common.status_phrase(g.status),
            "addressed_by_question": g.addressed_by_question,
            "description": common.clip(g.description, 160),
        } for g in gaps]
        common.show_table(rows, ["id", "title", "gap_type", "confidence", "unresolved", "requires_human_review",
                                 "status", "addressed_by_question", "description"])
        st.caption("Gaps are machine proposals. `requires_human_review` is set by the service; a gap is only closed by you.")

    claim_gaps, err = common.attempt("claim_gaps", harvest.claim_gaps, session, project.id, default={})
    if err:
        st.error(f"Claim gap report unavailable: {err}")
    elif claim_gaps:
        c1, c2, c3 = st.columns(3)
        c1.metric("Claims", claim_gaps.get("claims", 0))
        c2.metric("Rows in ledger", claim_gaps.get("ledger_rows", 0))
        c3.metric("Without supporting evidence", len(claim_gaps.get("without_supporting_evidence") or []))
        for label, items in (("Claims with no supporting evidence", claim_gaps.get("without_supporting_evidence")),
                             ("Support without a locator", claim_gaps.get("without_locator")),
                             ("Backed only by commentary", claim_gaps.get("commentary_backed_only"))):
            items = items or []
            if items:
                with st.expander(f"{label}: {len(items)}"):
                    common.show_table(items if isinstance(items[0], dict) else [{"item": x} for x in items])


def _cost_section(session, project) -> None:
    st.markdown("### Cost control")
    if project is None:
        st.caption("Select a project to see its ledger.")
        return
    with st.expander("Budget summary and manual cost entry", expanded=True):
        costs.render_budget_block(session, project)
        costs.manual_cost_form(session, project, key="dashboard")
    with st.expander("Estimated vs actual, per call"):
        costs.render_history(session, project)
    with st.expander("Pre-run cost preview (uses CostController.precheck)", expanded=False):
        costs.render_cost_preview(session, project)


def _readiness_detail(session, project, counts: dict[str, Any]) -> None:
    st.markdown("### Publication readiness")
    try:
        report = common.readiness(session, project)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Readiness could not be computed: {common.exception_text(exc)}")
        return
    rows = [{"component": c.name, "weight": c.weight, "met": common.cell(c.met), "evidence": c.detail} for c in report.checks]
    common.show_table(rows, ["component", "weight", "met", "evidence"])
    st.progress(min(1.0, report.score / 100.0))
    st.caption(
        f"Score {report.score}/100. This is computed here from the ledger, approval records and step outputs listed "
        f"above — it is a working-draft gauge, not a claim of publishability. The stored column "
        f"`ResearchProject.publication_readiness` currently reads {getattr(project, 'publication_readiness', None)!r}; "
        "no service in this codebase writes it, so the UI does not present it as authoritative."
    )
    if counts.get("approvals"):
        st.caption(f"{counts['approvals']} approval(s) are waiting on a named human (see Pending approvals).")
