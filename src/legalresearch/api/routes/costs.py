"""Budget and spend: the money ledger, and the three switches a paid call needs.

This area is read-mostly on purpose. The platform cannot pay for anything, so the only
money write it offers is a **human declaring money they already spent elsewhere**.

* ``GET /costs`` reports ``cost.ledger.CostController.summary()`` untouched, plus the paid-API
  controls that produced it: ``LRP_ALLOW_PAID_APIS`` (process-wide), ``project.paid_api_approved``
  (set by a human outside this API) and an **APPROVED** ``PAID_API_SPEND`` approval record
  covering the amount. All three are needed; the summary states which are missing.
* ``GET /costs/precheck`` is a dry run: it passes ``create_approval=False``, so a refusal
  never opens an approval gate. It does still write a blocked ``ApiUsage`` row, because the
  ledger records refusals — that is said in the payload rather than hidden.
* ``POST /costs/manual`` needs a named human (403 otherwise), a positive amount below a sane
  ceiling, and returns an entry labelled ``api_call_recorded: false``: the platform is
  recording a fact the researcher asserts, not charging anyone.
* ``POST /costs/budget`` changes the *total* ceiling only. Asking it to enable paid APIs is
  refused with **409** and points at the separate global switch, because a route that flipped
  ``paid_api_approved`` while also setting a budget would be a one-call path to spending money.
* ``GET /costs/summary`` is the cross-project view with no authentication, so it returns
  budgets and totals only — never claims, quotes or document text.
"""
from __future__ import annotations

import math
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from legalresearch.api import deps
from legalresearch.config import Settings
from legalresearch.cost.ledger import CostController, assert_budget_allows
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, CostClass
from legalresearch.domain.timeutils import parse_iso
from legalresearch.services import projects as project_service

router = APIRouter(tags=["costs"])

#: One human-declared expense cannot be larger than this (INR). Above it, the researcher is
#: describing a contract or a conference fee, which belongs in the finance system, not here.
MANUAL_ENTRY_CEILING_INR = 100_000.0
#: A project ceiling may not be set above this (INR) through the API, whatever the caller says.
BUDGET_CEILING_INR = 1_000_000.0

#: The permanent answer to "will this platform pay for something?".
NO_PAYMENT_TEXT = (
    "This platform never pays, never buys, and never authorises a charge. It records spend that "
    "already happened and refuses spend it cannot gate. A cost row written through this API is "
    "the researcher's own declaration."
)


def budget_default_policy() -> dict:
    """Record the unresolved 200/500 default conflict wherever a budget is surfaced."""
    compiled = float(Settings.model_fields["default_project_budget_inr"].default)
    return {
        "status": "pending_owner_decision",
        "reference": "DEC-006 / DISC-011",
        "compiled_default_project_budget_inr": compiled,
        "env_example_default_project_budget_inr": 500.0,
        "note": "the compiled fallback is 200 INR while .env.example sets "
                "LRP_DEFAULT_PROJECT_BUDGET_INR=500; the effective value above is whatever the "
                "running environment configured, and nothing widens a budget automatically",
    }


class ManualCostBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: str = Field(min_length=2, max_length=240,
                      description="what was paid for, e.g. 'ILRR copy of 12 law reports pages'")
    amount_inr: float = Field(gt=0, description="the amount actually paid, in INR")
    purpose: str = Field(default="", max_length=600)
    provider: str = Field(default="", max_length=120,
                          description="who was paid, if it has a name")
    receipt: str = Field(default="", max_length=200,
                         description="receipt number or payment reference")
    cost_class: str = Field(default=CostClass.PAID.value)
    category: str = Field(default="MANUAL", max_length=48)
    occurred_on: str = Field(default="", max_length=40,
                             description="optional date the money left, for the notes column")
    actor: str = Field(min_length=1,
                       description="the named human who paid and is declaring it — required")


class BudgetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_max_inr: float | None = Field(
        default=None, ge=0, le=BUDGET_CEILING_INR,
        description="the new total ceiling for this project, in INR")
    reason: str = Field(default="", max_length=600)
    actor: str = Field(min_length=1, description="the named human raising or replacing it")
    paid_api_approved: bool | None = Field(
        default=None,
        description="accepted only when it is false-or-absent; enabling paid APIs is refused "
                    "with 409 because LRP_ALLOW_PAID_APIS is a separate global switch")
    paid_api_budget_inr: float | None = Field(
        default=None, description="not writable here; refused with 409")


# --------------------------------------------------------------------- serialisation

def _iso(value: Any) -> str:
    return "" if value is None else (value.isoformat() if hasattr(value, "isoformat") else str(value))


def approved_spend_approvals(session: Session, project_id: int) -> list[models.ApprovalRecord]:
    """Live APPROVED ``PAID_API_SPEND`` records — the third gate a chargeable call needs.

    ``CostController._find_covering_approval`` additionally requires the approval's estimated
    amount to cover the call and the provider name to match (or be blank). This is the same
    query minus the amount, so a caller can see whether *any* spend approval exists.
    """
    from legalresearch.domain.timeutils import utc_now

    now = utc_now()
    stmt = select(models.ApprovalRecord).where(
        models.ApprovalRecord.project_id == project_id,
        models.ApprovalRecord.gate == ApprovalGate.PAID_API_SPEND,
        models.ApprovalRecord.state == ApprovalState.APPROVED,
    ).order_by(models.ApprovalRecord.decided_at.desc())
    return [a for a in session.scalars(stmt) if not (a.expires_at and a.expires_at < now)]


def approval_summaries(approvals: list[models.ApprovalRecord]) -> list[dict]:
    return [{"id": a.id, "provider": a.subject_id, "state": str(a.state),
             "estimated_cost_inr": float(a.estimated_cost_inr or 0),
             "decided_by": a.decided_by, "decided_at": _iso(a.decided_at),
             "expires_at": _iso(a.expires_at)} for a in approvals[:20]]


def paid_api_controls(project: models.ResearchProject, controller: CostController,
                      request_settings: Settings) -> dict:
    """Every gate a chargeable call must clear, with the value each one currently has.

    The amounts shown are the ones ``CostController`` enforces, which are read from the
    process-wide settings object it built — not necessarily the object this request was
    configured with. Saying so is the difference between a control panel and a guess.
    """
    cfg = getattr(controller, "settings", None) or request_settings
    enabled_globally = bool(getattr(cfg, "allow_paid_apis", False))
    approved_on_project = bool(project.paid_api_approved)
    ceiling = float(getattr(cfg, "max_single_paid_call_inr", 0.0) or 0.0)
    covering = approved_spend_approvals(controller.session, project.id)
    return {
        "switch_1_global": {
            "name": "LRP_ALLOW_PAID_APIS", "value": enabled_globally,
            "meaning": "process-wide permission for anything chargeable; off means no paid "
                       "provider call can be made by any project",
        },
        "switch_2_project": {
            "name": "project.paid_api_approved", "value": approved_on_project,
            "project_paid_budget_inr": float(project.paid_api_budget_inr or 0),
            "meaning": "a human decision about this project, set outside this API. No endpoint "
                       "here turns it on — POST /projects/{ident}/costs/budget answers 409",
        },
        "switch_3_approval_record": {
            "gate": ApprovalGate.PAID_API_SPEND.value,
            "state_required": ApprovalState.APPROVED.value,
            "live_approved_records": len(covering),
            "records": approval_summaries(covering),
            "meaning": "an APPROVED approval record for this provider whose estimated cost "
                       "covers the call amount; a PENDING gate does not authorise a request",
        },
        "per_call_ceiling_inr": ceiling,
        "max_run_spend_inr": float(getattr(cfg, "max_run_spend_inr", 0.0) or 0.0),
        "global_spend_ceiling_inr": float(getattr(cfg, "global_spend_ceiling_inr", 0.0) or 0.0),
        "paid_apis_enabled_now": bool(approved_on_project and enabled_globally),
        "blocking_now": [
            reason for reason, cleared in (
                ("LRP_ALLOW_PAID_APIS is false", enabled_globally),
                ("project.paid_api_approved is false", approved_on_project),
                ("no live APPROVED PAID_API_SPEND record exists for this project", bool(covering)),
            ) if not cleared
        ],
        "settings_source": "the settings object CostController enforces (process-wide LRP_*)",
        "matches_request_settings": cfg is request_settings,
    }


def entry_tally(session: Session, project_id: int) -> dict:
    rows = session.execute(
        select(models.CostEntry.direction, func.count(models.CostEntry.id),
               func.coalesce(func.sum(models.CostEntry.amount_inr), 0.0))
        .where(models.CostEntry.project_id == project_id)
        .group_by(models.CostEntry.direction)
    ).all()
    return {str(r[0] or ""): {"entries": int(r[1]), "amount_inr": round(float(r[2] or 0), 4)}
            for r in rows}


# ------------------------------------------------------------------------------- routes

@router.get("/projects/{ident}/costs", summary="Budget, spend and the controls that gate it")
def project_costs(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``CostController.summary()`` plus the paid-API switch state, per project."""
    deps.stamp_project(request, project.id)
    controller = CostController(session, project.id)
    summary = controller.summary().as_dict()
    return {
        "status": "ok",
        "project": project.code,
        "project_id": project.id,
        "budget": summary,
        "tally_by_direction": entry_tally(session, project.id),
        "paid_api_controls": paid_api_controls(project, controller, settings),
        "network_allowed": bool(project.allow_network),
        "budget_default_policy": budget_default_policy(),
        "money_may_leave_this_platform": False,
        "guarantee": NO_PAYMENT_TEXT,
        "note": "spent_inr counts SPEND plus COMMIT rows net of REFUND/REVERSAL; "
                "paid_api_spent_inr counts every PAID/OPTIONAL_PAID row, which includes "
                "human-declared expenses, not only API charges",
    }


@router.get("/projects/{ident}/costs/history", summary="Cost ledger entries, newest first")
def cost_history(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=200, ge=1, le=1000),
) -> dict:
    """The entries a person or a workflow booked, with who approved each one."""
    deps.stamp_project(request, project.id)
    controller = CostController(session, project.id)
    rows = controller.history(limit=limit)
    signed = [r for r in rows if str(r.get("approved_by") or "").strip()]
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "entries": rows, "tally_by_direction": entry_tally(session, project.id),
        "entries_signed_by_a_person": len(signed),
        "currency": project.currency,
        "note": "every row states its own direction and approver; a row booked by this platform "
                "is an API charge, a row booked by POST /costs/manual is a human declaration",
    }


@router.get("/projects/{ident}/costs/api", summary="Provider calls made, and calls refused")
def api_usage_history(
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    limit: int = Query(default=200, ge=1, le=1000),
    blocked_only: bool = Query(default=False),
) -> dict:
    """``ApiUsage`` rows. Blocked rows are the interesting half: they show the gate holding."""
    deps.stamp_project(request, project.id)
    controller = CostController(session, project.id)
    rows = controller.api_history(limit=limit)
    if blocked_only:
        rows = [r for r in rows if r.get("blocked")]
    blocked = [r for r in rows if r.get("blocked")]
    charged = [r for r in rows if float(r.get("cost_inr") or 0) > 0]
    return {
        "status": "ok", "project": project.code, "count": len(rows),
        "calls": rows,
        "blocked_count": len(blocked),
        "charged_count": len(charged),
        "charged_total_inr": round(sum(float(r.get("cost_inr") or 0) for r in charged), 4),
        "block_reasons": sorted({str(r.get("block_reason") or "") for r in blocked if r.get("block_reason")}),
        "note": "a blocked call means no request left the machine; the row is the record of the "
                "refusal, not of a charge",
    }


@router.get("/projects/{ident}/costs/precheck", summary="Dry-run the budget gate for a named provider")
def precheck(
    request: Request,
    provider: str = Query(min_length=1, max_length=120,
                          description="the provider the caller is thinking about calling"),
    cost_class: str = Query(default=CostClass.FREE.value),
    estimated_inr: float = Query(default=0.0, ge=0, le=1_000_000),
    pricing_known: bool = Query(
        default=True,
        description="false means the price could not be established; the gate refuses it "
                    "rather than treating the cost as zero"),
    run_id: int | None = Query(default=None, ge=1,
                               description="optional run attribution for the per-run ceiling"),
    purpose: str = Query(default="", max_length=400),
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``CostController.precheck(..., create_approval=False, dry_run=True)``: no gate side effects.

    Two views of the same wall are reported: the provider-shaped ``SpendDecision`` and what
    ``assert_budget_allows`` would do to a workflow step (it raises ``PermissionError``).
    No HTTP request to any provider is made by asking this question, and a dry run does not
    consume a live approval record.
    """
    deps.stamp_project(request, project.id)
    cls = deps.coerce_or_400(cost_class, CostClass, "cost_class") or CostClass.FREE
    if not math.isfinite(float(estimated_inr)):
        return deps.refuse(400, "amount_not_finite", "estimated_inr must be a finite number")
    controller = CostController(session, project.id)
    probe_estimate = float(estimated_inr) if pricing_known else None
    decision = controller.precheck(provider, cost_class=cls, estimated_inr=probe_estimate,
                                   purpose=purpose, create_approval=False,
                                   run_id=run_id, dry_run=True)
    workflow_error = ""
    try:
        assert_budget_allows(session, project.id, float(estimated_inr))
    except PermissionError as exc:
        workflow_error = str(exc)
    summary = controller.summary().as_dict()
    return {
        "status": "ok", "project": project.code,
        "dry_run": True,
        "no_request_sent": True,
        "approval_gate_created": False,
        "approval_consumed": False,
        "asked": {"provider": provider, "cost_class": str(cls),
                  "estimated_inr": round(float(estimated_inr), 4),
                  "pricing_known": bool(pricing_known), "run_id": run_id,
                  "purpose": purpose},
        "decision": {
            "allowed": bool(decision.allowed),
            "reason": decision.reason,
            "requires_approval": bool(decision.requires_approval),
            "approval_id": decision.approval_id,
            "pricing_known": bool(decision.pricing_known),
            "estimated_inr": round(float(decision.estimated_inr), 4),
            "remaining_inr": round(float(decision.remaining_inr), 4),
            "audit": deps.redact(dict(decision.audit or {})),
        },
        "workflow_step_would": (
            {"allowed": True} if not workflow_error
            else {"allowed": False, "raises": "PermissionError", "message": workflow_error}),
        "budget": summary,
        "budget_default_policy": budget_default_policy(),
        "paid_api_controls": paid_api_controls(project, controller, settings),
        "note": "create_approval=False and dry_run=True, so a refusal here opens no approval gate "
                "and consumes no existing approval. It may still append a blocked ApiUsage row "
                "and a cost.request_blocked audit row, because the ledger records refusals.",
    }


@router.post("/projects/{ident}/costs/manual", status_code=201,
             summary="A named human declares money they already spent")
def record_manual_cost(
    body: ManualCostBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``CostController.record_manual_cost`` — the only money write this API allows.

    Refused with 403 unless a person is named, because an unsigned expense line in an evidence
    ledger is worthless. The row is a *declaration*: this platform neither charged nor verified
    the payment, and the response says so in those words.
    """
    deps.stamp_project(request, project.id)
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            "a cost entry may only be declared by a named human actor; got "
            f"{actor!r} (kind {actor_kind}). Money that this platform did not itself spend "
            "can only be recorded by the person who spent it.",
            control="project cost ledger", field="actor")

    amount = float(body.amount_inr)
    if not math.isfinite(amount):
        return deps.refuse(400, "amount_not_finite", "amount_inr must be a finite number")
    if amount <= 0:
        return deps.refuse(400, "amount_must_be_positive",
                           f"amount_inr must be greater than zero; got {amount}")
    if amount > MANUAL_ENTRY_CEILING_INR:
        return deps.refuse(
            400, "amount_above_ceiling",
            f"INR {amount:,.2f} is above the per-entry ceiling of "
            f"INR {MANUAL_ENTRY_CEILING_INR:,.2f} that this endpoint accepts. Keep bulk "
            "contracts in the finance system and record only the research-relevant portion "
            "here, itemised.",
            ceiling_inr=MANUAL_ENTRY_CEILING_INR)
    cls = deps.coerce_or_400(body.cost_class, CostClass, "cost_class") or CostClass.PAID
    declared_on = parse_iso(body.occurred_on)
    if body.occurred_on.strip() and declared_on is None:
        return deps.refuse(400, "occurred_on_unparseable",
                           f"occurred_on must be an ISO date or timestamp; got {body.occurred_on!r}")

    controller = CostController(session, project.id)
    before = controller.summary().as_dict()
    entry = controller.record_manual_cost(
        item=body.item.strip()[:240], amount_inr=amount, purpose=body.purpose,
        approved_by=actor, provider=body.provider, receipt=body.receipt,
        cost_class=cls, category=(body.category or "MANUAL").strip()[:48] or "MANUAL")
    if declared_on is not None:
        # The ledger stamps the booking time; the researcher's stated date is the incurred time.
        entry.notes = f"declared as incurred on {declared_on.date().isoformat()}"
    session.flush()
    after = controller.summary().as_dict()
    project_service.audit(
        session, project.id, "api.cost_declared_manually", "cost_entry", entry.id,
        before={"spent_inr": before["spent_inr"]},
        after={"entry_code": entry.entry_code, "amount_inr": round(amount, 4),
               "item": entry.item, "cost_class": str(entry.cost_class),
               "charged_by_this_platform": False},
        actor=actor, actor_kind="USER")
    return {
        "status": "recorded", "project": project.code,
        "entry": {
            "entry_code": entry.entry_code, "direction": entry.direction,
            "item": entry.item, "amount_inr": round(float(entry.amount_inr), 4),
            "currency": entry.currency, "cost_class": str(entry.cost_class),
            "category": str(entry.category or ""), "provider": entry.provider,
            "purpose": entry.purpose, "approved_by": entry.approved_by,
            "receipt_or_reference": entry.receipt_or_reference,
            "occurred_at": _iso(entry.occurred_at), "notes": entry.notes,
        },
        "declared_by": {"actor": actor, "actor_kind": actor_kind},
        "human_declared": True,
        "api_call_recorded": False,
        "charged_by_this_platform": False,
        "budget": after,
        "over_budget_now": bool(after["remaining_inr"] <= 0),
        "guarantee": NO_PAYMENT_TEXT,
        "note": "this is a human statement that INR "
                f"{amount:,.2f} was paid to someone outside this platform. No payment was made "
                "here, no receipt was verified against a provider, and no API was charged. "
                "PAID-class entries also move paid_api_spent_inr, which mixes declared "
                "expenses with real API charges — read it as 'money out for this project'.",
    }


@router.post("/projects/{ident}/costs/budget", summary="Raise or replace the total ceiling (human only)")
def set_budget(
    body: BudgetBody,
    request: Request,
    project: models.ResearchProject = Depends(deps.get_project),
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
) -> dict:
    """``project.budget_max_inr`` only. Paid-API fields are refused with 409.

    A budget ceiling is a spending *limit*, so a person may raise or lower it; turning on paid
    APIs is a different decision (``LRP_ALLOW_PAID_APIS`` plus an approved ``PAID_API_SPEND``
    gate) and is not bundled into any route that also moves money.
    """
    deps.stamp_project(request, project.id)
    data = body.model_dump(exclude_unset=True)
    if "paid_api_approved" in data or "paid_api_budget_inr" in data:
        return deps.refuse(
            409, "paid_api_switch_not_here",
            "this route sets the total research budget only. Enabling paid API spend is refused: "
            "it needs the process-wide switch LRP_ALLOW_PAID_APIS to be true, the project column "
            "paid_api_approved set by a human outside the API, and an APPROVED PAID_API_SPEND "
            "approval record covering each call. No endpoint in this API turns any of those on.",
            fields=[f for f in ("paid_api_approved", "paid_api_budget_inr") if f in data],
            global_switch="LRP_ALLOW_PAID_APIS",
            global_switch_value=bool(settings.allow_paid_apis),
            gate=ApprovalGate.PAID_API_SPEND.value,
            read_only_state=paid_api_controls(
                project, CostController(session, project.id), settings))
    if body.budget_max_inr is None:
        return deps.refuse(400, "budget_max_inr_required",
                           "send budget_max_inr (a number in INR) — this route changes the total "
                           "ceiling and nothing else")
    actor, actor_kind = deps.human_signature(body.actor, request)
    if actor_kind != "USER":
        return deps.refuse(
            403, "human_actor_required",
            f"changing the budget ceiling needs a named human actor; got {actor!r} "
            f"(kind {actor_kind})",
            control="project.budget_max_inr")

    controller = CostController(session, project.id)
    before_value = float(project.budget_max_inr or 0)
    new_value = float(body.budget_max_inr)
    if not math.isfinite(new_value):
        return deps.refuse(400, "budget_not_finite", "budget_max_inr must be a finite number")
    if new_value > BUDGET_CEILING_INR:
        return deps.refuse(400, "budget_above_ceiling",
                           f"INR {new_value:,.2f} exceeds the ceiling of INR "
                           f"{BUDGET_CEILING_INR:,.2f} this API will accept for one project",
                           ceiling_inr=BUDGET_CEILING_INR)

    project.budget_max_inr = new_value
    session.flush()
    after_summary = controller.summary().as_dict()
    project_service.audit(
        session, project.id, "api.budget_set", "research_project", project.id,
        before={"budget_max_inr": before_value},
        after={"budget_max_inr": new_value, "reason": body.reason[:500],
               "paid_api_budget_inr": float(project.paid_api_budget_inr or 0),
               "paid_api_approved": bool(project.paid_api_approved)},
        actor=actor, actor_kind="USER")
    warnings: list[str] = []
    if new_value < before_value:
        warnings.append("the ceiling was lowered; any committed or estimated spend above the new "
                        "ceiling is refused by the precheck from now on")
    if after_summary["remaining_inr"] <= 0:
        warnings.append(
            f"remaining budget is INR {after_summary['remaining_inr']:,.2f}, so "
            "CostController.precheck refuses every non-local provider call until spend is "
            "reversed or the ceiling is raised again")
    return {
        "status": "updated", "project": project.code,
        "before_inr": round(before_value, 2), "after_inr": round(new_value, 2),
        "changed": "budget_max_inr",
        "by": {"actor": actor, "actor_kind": "USER", "reason": body.reason},
        "budget": after_summary,
        "paid_api_fields_touched": False,
        "paid_api_controls": paid_api_controls(project, controller, settings),
        "warnings": warnings,
        "guarantee": NO_PAYMENT_TEXT,
    }


@router.get("/costs/summary", summary="Budget and spend across every project")
def costs_summary(
    session: Session = Depends(deps.db_session),
    settings: Settings = Depends(deps.settings_dep),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict:
    """One budget row per project, plus the platform-wide truth about paid APIs.

    Aggregate numbers only. Nothing here exposes claim text, quotes, sources or documents, so
    the route is reachable without naming a project.
    """
    projects = session.scalars(
        select(models.ResearchProject)
        .order_by(models.ResearchProject.updated_at.desc(), models.ResearchProject.id.desc())
        .limit(limit)
    ).all()
    rows: list[dict] = []
    for project in projects:
        summary = CostController(session, project.id).summary().as_dict()
        rows.append({
            "project_id": project.id, "code": project.code, "title": project.title[:240],
            "status": str(project.status or ""), "currency": project.currency,
            "budget_max_inr": summary["budget_max_inr"],
            "spent_inr": summary["spent_inr"],
            "committed_inr": summary["committed_inr"],
            "remaining_inr": summary["remaining_inr"],
            "warning": bool(summary["warning"]),
            "paid_api_budget_inr": summary["paid_api_budget_inr"],
            "paid_api_spent_inr": summary["paid_api_spent_inr"],
            "paid_api_approved": bool(project.paid_api_approved),
            "paid_apis_enabled": bool(summary["paid_apis_enabled"]),
            "allow_network": bool(project.allow_network),
            "entry_count": summary["entry_count"],
            "api_call_count": summary["api_call_count"],
        })
    totals = {
        "projects": len(rows),
        "budget_max_inr": round(sum(r["budget_max_inr"] for r in rows), 2),
        "spent_inr": round(sum(r["spent_inr"] for r in rows), 2),
        "committed_inr": round(sum(r["committed_inr"] for r in rows), 2),
        "remaining_inr": round(sum(r["remaining_inr"] for r in rows), 2),
        "paid_api_spent_inr": round(sum(r["paid_api_spent_inr"] for r in rows), 4),
        "projects_with_paid_apis_enabled": sum(1 for r in rows if r["paid_apis_enabled"]),
        "projects_exhausted": sum(1 for r in rows if r["remaining_inr"] <= 0),
        "projects_warning": sum(1 for r in rows if r["warning"]),
    }
    blocked_calls = int(session.execute(
        select(func.count(models.ApiUsage.id)).where(models.ApiUsage.blocked.is_(True))
    ).scalar() or 0)
    return {
        "status": "ok", "currency": "INR",
        "global_allow_paid_apis": bool(settings.allow_paid_apis),
        "global_offline_mode": bool(settings.offline_mode),
        "per_call_ceiling_inr": float(settings.max_single_paid_call_inr),
        "max_run_spend_inr": float(getattr(settings, "max_run_spend_inr", 0.0) or 0.0),
        "global_spend_ceiling_inr": float(getattr(settings, "global_spend_ceiling_inr", 0.0) or 0.0),
        "default_project_budget_inr": float(settings.default_project_budget_inr),
        "budget_default_policy": budget_default_policy(),
        "spend_warning_threshold": float(settings.spend_warning_threshold),
        "blocked_api_calls_recorded": blocked_calls,
        "totals": totals, "projects": rows,
        "money_may_leave_this_platform": False,
        "guarantee": NO_PAYMENT_TEXT,
        "note": "budgets are ceilings the platform enforces before a provider call; the paid-API "
                "columns are gated by LRP_ALLOW_PAID_APIS independently of any figure here",
    }
