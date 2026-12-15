"""Global research-cost controller.

This is the only gate through which a potentially billable call may pass. Rules:

* project budget (default INR 200) is enforced on **committed** spend, not settled
  spend, so in-flight estimates are counted;
* paid-API budget defaults to INR 0 and a paid provider needs three independent things
  before a request goes out: the environment switch, the project flag, and a human
  approval record that covers the amount;
* refusals are recorded, so the audit trail shows what the platform declined to do.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from legalresearch.config import get_settings
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, ApprovalState, CostClass
from legalresearch.domain.timeutils import utc_now

log = logging.getLogger(__name__)

PAID_CLASSES = {CostClass.PAID, CostClass.OPTIONAL_PAID}


def _scope_covers(approval_scope: dict | None, requested: dict | None) -> bool:
    """A scoped approval covers only the exact scope it names; unscoped covers any request."""
    if not approval_scope:
        return True
    if not requested:
        return False
    return all(requested.get(key) == value for key, value in approval_scope.items())


@dataclass
class SpendDecision:
    allowed: bool
    reason: str = ""
    approval_id: int | None = None
    estimated_inr: float = 0.0
    remaining_inr: float = 0.0
    requires_approval: bool = False
    audit: dict[str, Any] = field(default_factory=dict)


@dataclass
class BudgetSummary:
    project_id: int
    currency: str
    budget_max_inr: float
    spent_inr: float
    committed_inr: float
    estimated_inr: float
    remaining_inr: float
    paid_api_budget_inr: float
    paid_api_spent_inr: float
    paid_api_remaining_inr: float
    paid_apis_enabled: bool
    entries: int
    calls: int
    warning: bool = False

    def as_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "currency": self.currency,
            "budget_max_inr": round(self.budget_max_inr, 2),
            "spent_inr": round(self.spent_inr, 4),
            "committed_inr": round(self.committed_inr, 4),
            "estimated_inr": round(self.estimated_inr, 4),
            "remaining_inr": round(self.remaining_inr, 4),
            "paid_api_budget_inr": round(self.paid_api_budget_inr, 2),
            "paid_api_spent_inr": round(self.paid_api_spent_inr, 4),
            "paid_api_remaining_inr": round(self.paid_api_remaining_inr, 4),
            "paid_apis_enabled": self.paid_apis_enabled,
            "entry_count": self.entries,
            "api_call_count": self.calls,
            "warning": self.warning,
        }


class CostController:
    """Budget enforcement and ledger bookkeeping for one project."""

    def __init__(self, session: Session, project_id: int):
        self.session = session
        self.project_id = project_id
        self.settings = get_settings()

    # --------------------------------------------------------------- queries

    def project(self) -> models.ResearchProject:
        project = self.session.get(models.ResearchProject, self.project_id)
        if project is None:
            raise ValueError(f"project {self.project_id} not found")
        return project

    def _totals(self) -> dict[str, float]:
        rows = self.session.execute(
            select(models.CostEntry.direction, func.coalesce(func.sum(models.CostEntry.amount_inr), 0.0))
            .where(models.CostEntry.project_id == self.project_id)
            .group_by(models.CostEntry.direction)
        ).all()
        buckets = {r[0]: float(r[1] or 0.0) for r in rows}
        spend = buckets.get("SPEND", 0.0) + buckets.get("COMMIT", 0.0)
        refunds = buckets.get("REFUND", 0.0) + buckets.get("REVERSAL", 0.0)
        return {
            "spent": max(0.0, spend - refunds),
            "committed": buckets.get("COMMIT", 0.0),
            "estimated": buckets.get("ESTIMATE", 0.0),
            "refunded": refunds,
        }

    def paid_spent(self) -> float:
        stmt = select(func.coalesce(func.sum(models.CostEntry.amount_inr), 0.0)).where(
            models.CostEntry.project_id == self.project_id,
            models.CostEntry.cost_class.in_([CostClass.PAID, CostClass.OPTIONAL_PAID]),
            models.CostEntry.direction.in_(["SPEND", "COMMIT"]),
        )
        return float(self.session.execute(stmt).scalar() or 0.0)

    def summary(self) -> BudgetSummary:
        project = self.project()
        totals = self._totals()
        committed = totals["committed"] + totals["estimated"]
        spent = totals["spent"]
        remaining = project.budget_max_inr - spent - committed
        paid_spent = self.paid_spent()
        entry_count = int(
            self.session.execute(
                select(func.count(models.CostEntry.id)).where(
                    models.CostEntry.project_id == self.project_id
                )
            ).scalar()
            or 0
        )
        call_count = int(
            self.session.execute(
                select(func.count(models.ApiUsage.id)).where(
                    models.ApiUsage.project_id == self.project_id
                )
            ).scalar()
            or 0
        )
        warning = remaining <= project.budget_max_inr * (1 - self.settings.spend_warning_threshold)
        return BudgetSummary(
            project_id=project.id,
            currency=project.currency,
            budget_max_inr=project.budget_max_inr,
            spent_inr=spent,
            committed_inr=committed,
            estimated_inr=totals["estimated"],
            remaining_inr=remaining,
            paid_api_budget_inr=project.paid_api_budget_inr,
            paid_api_spent_inr=paid_spent,
            paid_api_remaining_inr=project.paid_api_budget_inr - paid_spent,
            paid_apis_enabled=bool(project.paid_api_approved and self.settings.allow_paid_apis),
            entries=entry_count,
            calls=call_count,
            warning=warning,
        )

    # ---------------------------------------------------------------- gates

    def precheck(
        self,
        provider: str,
        *,
        cost_class: CostClass | str = CostClass.FREE,
        estimated_inr: float = 0.0,
        purpose: str = "",
        scope: dict | None = None,
        create_approval: bool = True,
    ) -> SpendDecision:
        """Decide whether an outbound call may proceed. Never raises for budget."""
        project = self.project()
        cls = CostClass.coerce(cost_class, CostClass.FREE) or CostClass.FREE
        estimate = max(0.0, float(estimated_inr or 0.0))
        summary = self.summary()

        if self.settings.offline_mode:
            return SpendDecision(False, "offline_mode enabled — all network calls blocked",
                                 estimated_inr=estimate, remaining_inr=summary.remaining_inr)
        if not project.allow_network:
            return SpendDecision(False, "project has network access disabled",
                                 estimated_inr=estimate, remaining_inr=summary.remaining_inr)
        if cls == CostClass.LOCAL or cls == CostClass.HUMAN:
            return SpendDecision(True, "local/human work has no cash cost",
                                 estimated_inr=0.0, remaining_inr=summary.remaining_inr)

        if summary.remaining_inr <= 0:
            self._log_block(provider, cls, estimate, purpose, "project budget exhausted")
            return SpendDecision(
                False,
                f"project budget exhausted ({summary.currency} {summary.spent_inr:,.2f} of "
                f"{summary.budget_max_inr:,.2f} used)",
                estimated_inr=estimate, remaining_inr=max(0.0, summary.remaining_inr),
            )

        if cls not in PAID_CLASSES:
            return SpendDecision(True, "free provider within budget", estimated_inr=estimate,
                                 remaining_inr=summary.remaining_inr)

        # ---------------- anything that could incur charges ----------------
        if not self.settings.allow_paid_apis:
            self._log_block(provider, cls, estimate, purpose, "paid APIs disabled globally")
            return SpendDecision(False,
                                 "paid APIs are disabled (LRP_ALLOW_PAID_APIS is false)",
                                 estimated_inr=estimate, remaining_inr=summary.remaining_inr,
                                 requires_approval=True)
        if not project.paid_api_approved:
            self._log_block(provider, cls, estimate, purpose, "project paid-API budget not approved")
            return SpendDecision(False, "project has not approved any paid API spend",
                                 estimated_inr=estimate, remaining_inr=summary.remaining_inr,
                                 requires_approval=True)
        if summary.paid_api_remaining_inr <= 0:
            # An approval authorises one call; it cannot conjure an envelope that is zero.
            self._log_block(provider, cls, estimate, purpose, "paid-API budget is zero")
            return SpendDecision(
                False,
                "paid-API budget is zero — a human approval cannot fund it; raise the "
                "project's paid-API budget first",
                estimated_inr=estimate, remaining_inr=summary.remaining_inr,
                requires_approval=False,
            )
        if estimate > self.settings.max_single_paid_call_inr:
            self._log_block(provider, cls, estimate, purpose, "single-call ceiling exceeded")
            return SpendDecision(
                False,
                f"estimated cost {estimate:,.2f} exceeds the per-call ceiling "
                f"{self.settings.max_single_paid_call_inr:,.2f}",
                estimated_inr=estimate, remaining_inr=summary.remaining_inr, requires_approval=True,
            )
        if estimate > summary.paid_api_remaining_inr:
            self._log_block(provider, cls, estimate, purpose, "paid-API budget insufficient")
            approval_id = None
            if create_approval:
                approval = self._request_approval(provider, cls, estimate, purpose, scope=scope)
                approval_id = approval.id
            return SpendDecision(
                False,
                f"paid-API budget insufficient: {estimate:,.2f} requested, "
                f"{summary.paid_api_remaining_inr:,.2f} available",
                approval_id=approval_id, estimated_inr=estimate,
                remaining_inr=summary.remaining_inr, requires_approval=True,
            )

        approval = self._find_covering_approval(provider, estimate, scope=scope)
        if approval is None:
            self._log_block(provider, cls, estimate, purpose, "no human approval for paid call")
            created = (self._request_approval(provider, cls, estimate, purpose, scope=scope)
                       if create_approval else None)
            return SpendDecision(
                False,
                "paid call needs explicit human approval before any request is sent",
                approval_id=created.id if created else None,
                estimated_inr=estimate, remaining_inr=summary.remaining_inr,
                requires_approval=True,
            )
        return SpendDecision(True, f"approved paid spend under approval #{approval.id}",
                             approval_id=approval.id, estimated_inr=estimate,
                             remaining_inr=summary.remaining_inr)

    # -------------------------------------------------------------- ledger

    def record_estimate(self, provider: str, amount_inr: float, *, purpose: str = "",
                        cost_class: CostClass | str = CostClass.FREE,
                        api_usage_id: int | None = None, task_id: int | None = None,
                        approval_id: int | None = None) -> models.CostEntry:
        return self._entry(
            "ESTIMATE", amount_inr, provider=provider, purpose=purpose, cost_class=cost_class,
            api_usage_id=api_usage_id, task_id=task_id, approval_id=approval_id,
            item=f"estimate:{provider}",
        )

    def record_spend(self, provider: str, amount_inr: float, *, purpose: str = "",
                     cost_class: CostClass | str = CostClass.FREE, receipt: str = "",
                     api_usage_id: int | None = None, task_id: int | None = None,
                     approved_by: str = "", approval_id: int | None = None) -> models.CostEntry:
        amount = max(0.0, float(amount_inr or 0.0))
        cls = CostClass.coerce(cost_class, CostClass.FREE) or CostClass.FREE
        if amount > 0 and cls in PAID_CLASSES and not approved_by:
            # A paid spend may never be booked as a fait accompli.
            raise PermissionError(
                "paid spend requires an approver; no charge may be recorded without approval"
            )
        self._settle_estimates(provider, amount)
        return self._entry(
            "SPEND", amount, provider=provider, purpose=purpose, cost_class=cls,
            api_usage_id=api_usage_id, task_id=task_id, approval_id=approval_id,
            approved_by=approved_by, receipt=receipt, item=f"spend:{provider}",
        )

    def record_manual_cost(self, *, item: str, amount_inr: float, purpose: str = "",
                           approved_by: str, provider: str = "", receipt: str = "",
                           cost_class: CostClass | str = CostClass.PAID,
                           category: str = "MANUAL") -> models.CostEntry:
        """Operator-entered cost (e.g. a library scan fee they already paid)."""
        if float(amount_inr or 0.0) > 0 and not approved_by:
            raise PermissionError("manual costs must name the approving researcher")
        return self._entry(
            "SPEND", float(amount_inr or 0.0), provider=provider, purpose=purpose,
            cost_class=cost_class, approved_by=approved_by, receipt=receipt, item=item,
            category=category,
        )

    def _settle_estimates(self, provider: str, actual: float) -> None:
        open_estimates = self.session.scalars(
            select(models.CostEntry).where(
                models.CostEntry.project_id == self.project_id,
                models.CostEntry.provider == provider,
                models.CostEntry.direction == "ESTIMATE",
                models.CostEntry.settled.is_(False),
            )
        ).all()
        for est in open_estimates:
            est.settled = True
            est.notes = (est.notes + " | settled").strip()

    def _entry(self, direction: str, amount: float, **kw) -> models.CostEntry:
        # Callers say ``receipt``; the column is ``receipt_or_reference`` because a manual
        # entry usually carries a receipt number and an API entry only a reference.
        if "receipt" in kw:
            kw["receipt_or_reference"] = kw.pop("receipt")
        entry = models.CostEntry(
            project_id=self.project_id,
            entry_code=f"COST-{uuid.uuid4().hex[:10].upper()}",
            direction=direction,
            amount_inr=float(amount or 0.0),
            currency=self.project().currency,
            occurred_at=utc_now(),
            provider=kw.pop("provider", ""),
            purpose=kw.pop("purpose", ""),
            cost_class=CostClass.coerce(kw.pop("cost_class", CostClass.FREE), CostClass.FREE),
            category=kw.pop("category", "RESEARCH_DISCOVERY"),
            item=kw.pop("item", ""),
            notes=kw.pop("notes", ""),
            is_sample_data=kw.pop("is_sample_data", False),
            **kw,
        )
        self.session.add(entry)
        self.session.flush()
        return entry

    # ------------------------------------------------------------- approvals

    def _request_approval(self, provider: str, cls: CostClass, estimate: float,
                          purpose: str, *, scope: dict | None = None) -> models.ApprovalRecord:
        scope_json = dict(scope) if scope else None
        approval = models.ApprovalRecord(
            project_id=self.project_id,
            gate=ApprovalGate.PAID_API_SPEND,
            subject_type="provider",
            subject_id=provider,
            title=f"Paid API spend approval — {provider}",
            detail=(
                f"{provider} is a {cls.value} provider. Requested estimate: "
                f"{self.project().currency} {estimate:,.2f}. Purpose: {purpose or 'unspecified'}.\n"
                "No request has been sent. Approving authorises this spend only."
            ),
            payload={"provider": provider, "estimate_inr": estimate, "purpose": purpose,
                     "scope": scope_json or {}},
            state=ApprovalState.PENDING,
            requested_by="cost_controller",
            estimated_cost_inr=estimate,
            scope_json=scope_json,
        )
        self.session.add(approval)
        self.session.flush()
        self.audit("cost.approval_requested", "approval_record", approval.id,
                   after={"provider": provider, "estimate_inr": estimate, "scope": scope_json})
        return approval

    def _find_covering_approval(self, provider: str, amount: float, *,
                                scope: dict | None = None) -> models.ApprovalRecord | None:
        """Claim one unconsumed approval that covers this provider, amount and scope.

        The claim is a conditional UPDATE (``consumed_at IS NULL``), so two calls racing for the
        same approval cannot both succeed: SQLite serialises the writers and only the first sees
        ``rowcount == 1``. An approval is a single authorisation, not a reusable ceiling.
        """
        stmt = select(models.ApprovalRecord).where(
            models.ApprovalRecord.project_id == self.project_id,
            models.ApprovalRecord.gate == ApprovalGate.PAID_API_SPEND,
            models.ApprovalRecord.state == ApprovalState.APPROVED,
            models.ApprovalRecord.consumed_at.is_(None),
        ).order_by(models.ApprovalRecord.decided_at.desc())
        for approval in self.session.scalars(stmt):
            if approval.subject_id and approval.subject_id != provider:
                continue
            if approval.expires_at and approval.expires_at < utc_now():
                continue
            if not _scope_covers(approval.scope_json, scope):
                continue
            if (approval.estimated_cost_inr or 0.0) < amount:
                continue
            claimed = self.session.execute(
                update(models.ApprovalRecord)
                .where(
                    models.ApprovalRecord.id == approval.id,
                    models.ApprovalRecord.state == ApprovalState.APPROVED,
                    models.ApprovalRecord.consumed_at.is_(None),
                )
                .values(consumed_at=utc_now())
            )
            if claimed.rowcount != 1:
                continue
            self.audit("cost.approval_consumed", "approval_record", approval.id,
                       after={"provider": provider, "estimate_inr": amount,
                              "scope": scope or {}})
            return approval
        return None

    # ----------------------------------------------------------------- audit

    def audit(self, action: str, entity_type: str = "", entity_id: Any = "",
              before: dict | None = None, after: dict | None = None,
              note: str = "", actor: str = "cost_controller",
              actor_kind: str = "SYSTEM") -> None:
        self.session.add(
            models.AuditLog(
                project_id=self.project_id,
                actor=actor,
                actor_kind=actor_kind,
                action=action,
                entity_type=entity_type,
                entity_id=str(entity_id or ""),
                before=before or {},
                after=after or {},
                note=note,
            )
        )
        self.session.flush()

    def _log_block(self, provider: str, cls: CostClass, amount: float, purpose: str,
                   reason: str) -> None:
        self.session.add(
            models.ApiUsage(
                project_id=self.project_id,
                provider=provider,
                endpoint="",
                status="BLOCKED",
                cost_class=cls,
                cost_inr=0.0,
                blocked=True,
                block_reason=reason,
                request_summary={"purpose": purpose, "estimated_inr": amount},
                occurred_at=utc_now(),
            )
        )
        self.audit("cost.request_blocked", "provider", provider,
                   after={"reason": reason, "cost_class": cls.value, "estimate_inr": amount},
                   note=purpose)
        self.session.flush()

    # ------------------------------------------------------------- history

    def history(self, limit: int = 200) -> list[dict]:
        rows = self.session.scalars(
            select(models.CostEntry)
            .where(models.CostEntry.project_id == self.project_id)
            .order_by(models.CostEntry.occurred_at.desc())
            .limit(limit)
        ).all()
        return [
            {
                "entry_code": r.entry_code,
                "occurred_at": r.occurred_at.isoformat() if r.occurred_at else None,
                "direction": r.direction,
                "provider": r.provider,
                "item": r.item,
                "purpose": r.purpose,
                "cost_class": str(r.cost_class),
                "amount_inr": round(r.amount_inr, 4),
                "approved_by": r.approved_by,
                "receipt_or_reference": r.receipt_or_reference,
                "notes": r.notes,
            }
            for r in rows
        ]

    def api_history(self, limit: int = 200) -> list[dict]:
        rows = self.session.scalars(
            select(models.ApiUsage)
            .where(models.ApiUsage.project_id == self.project_id)
            .order_by(models.ApiUsage.occurred_at.desc())
            .limit(limit)
        ).all()
        return [
            {
                "provider": r.provider,
                "endpoint": r.endpoint,
                "status": r.status,
                "status_code": r.status_code,
                "cache_hit": r.cache_hit,
                "records_returned": r.records_returned,
                "cost_inr": round(r.cost_inr, 4),
                "cost_class": str(r.cost_class),
                "blocked": r.blocked,
                "block_reason": r.block_reason,
                "occurred_at": r.occurred_at.isoformat() if r.occurred_at else None,
            }
            for r in rows
        ]


def assert_budget_allows(session: Session, project_id: int, amount_inr: float = 0.0) -> None:
    """Raise if a workflow step may not proceed on budget grounds."""
    decision = CostController(session, project_id).precheck(
        "workflow", cost_class=CostClass.FREE, estimated_inr=amount_inr,
        purpose="workflow step", create_approval=False,
    )
    if not decision.allowed:
        raise PermissionError(f"budget gate refused this step: {decision.reason}")
