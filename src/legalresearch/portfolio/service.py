"""Verified portfolio records and typed value estimates.

A portfolio item becomes a ``VERIFIED_RECORD`` only when a named human records the reference
that verifies it (for example a DOI, a publication URL or a grant letter on file). Value
estimates are always typed; summary totals are reported per type and hypothetical/estimated
amounts are never added into actual or confirmed totals.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch.db import models
from legalresearch.db.models_growth import (
    PORTFOLIO_ITEM_STATES,  # noqa: F401 — the portfolio route reads the vocabulary from here
    PORTFOLIO_ITEM_TYPES, VALUE_ESTIMATE_TYPES,
)

DEFAULT_PORTFOLIO = "Verified research portfolio"


class PortfolioError(ValueError):
    pass


class VerificationRefused(PermissionError):
    pass


def ensure_default_portfolio(session: Session, *, actor: str = "") -> models.Portfolio:
    row = session.scalar(select(models.Portfolio).where(
        models.Portfolio.name == DEFAULT_PORTFOLIO))
    if row is not None:
        return row
    row = models.Portfolio(name=DEFAULT_PORTFOLIO, is_default=True, owner=actor[:120],
                           description="Records a named human has verified; estimates are typed.",
                           created_by=actor[:120])
    session.add(row)
    session.flush()
    return row


def create_portfolio(session: Session, payload: dict[str, Any], *, actor: str = "") -> models.Portfolio:
    name = " ".join(str(payload.get("name") or "").split())
    if not name:
        raise PortfolioError("portfolio name is required")
    if session.scalar(select(models.Portfolio).where(models.Portfolio.name == name)):
        raise PortfolioError(f"a portfolio named {name!r} already exists")
    row = models.Portfolio(
        name=name[:160], description=str(payload.get("description") or ""),
        owner=str(payload.get("owner") or actor)[:120], is_default=False, created_by=actor[:120],
    )
    session.add(row)
    session.flush()
    return row


def portfolio_view(session: Session, row: models.Portfolio) -> dict[str, Any]:
    items = session.scalars(select(models.PortfolioItem).where(
        models.PortfolioItem.portfolio_id == row.id).order_by(models.PortfolioItem.id)).all()
    return {"id": row.id, "name": row.name, "description": row.description, "owner": row.owner,
            "is_default": row.is_default, "created_at": row.created_at,
            "items": [item_view(i) for i in items],
            "verified_count": sum(1 for i in items if i.status == "VERIFIED_RECORD"),
            "pending_count": sum(1 for i in items if i.status == "PENDING_VERIFICATION")}


def item_view(row: models.PortfolioItem) -> dict[str, Any]:
    return {"id": row.id, "portfolio_id": row.portfolio_id, "project_id": row.project_id,
            "item_type": row.item_type, "title": row.title, "status": row.status,
            "verification_ref": row.verification_ref, "verified_by": row.verified_by,
            "verified_by_kind": row.verified_by_kind, "verified_at": row.verified_at,
            "metadata": row.metadata_json, "notes": row.notes, "created_at": row.created_at}


def add_item(session: Session, portfolio_id: int, payload: dict[str, Any], *, actor: str = ""
             ) -> models.PortfolioItem:
    if session.get(models.Portfolio, portfolio_id) is None:
        raise PortfolioError(f"portfolio {portfolio_id} does not exist")
    title = " ".join(str(payload.get("title") or "").split())
    if not title:
        raise PortfolioError("portfolio item title is required")
    item_type = str(payload.get("item_type") or "RESEARCH_RECORD").upper()
    if item_type not in PORTFOLIO_ITEM_TYPES:
        raise PortfolioError(f"item_type must be one of {', '.join(PORTFOLIO_ITEM_TYPES)}")
    project_id = payload.get("project_id")
    if project_id is not None and session.get(models.ResearchProject, int(project_id)) is None:
        raise PortfolioError(f"project {project_id} does not exist")
    row = models.PortfolioItem(
        portfolio_id=portfolio_id, project_id=project_id, item_type=item_type,
        title=title[:500], status="PENDING_VERIFICATION",
        metadata_json=dict(payload.get("metadata") or {}), notes=str(payload.get("notes") or ""),
    )
    session.add(row)
    session.flush()
    return row


def verify_item(session: Session, item_id: int, *, actor: str, actor_kind: str,
                verification_ref: str) -> models.PortfolioItem:
    """Human verification only. The reference must be recorded; it is what makes the item verified."""
    if str(actor_kind).upper() != "USER" or not str(actor).strip():
        raise VerificationRefused("a portfolio record is verified only by a named human")
    row = session.get(models.PortfolioItem, item_id)
    if row is None:
        raise PortfolioError(f"portfolio item {item_id} does not exist")
    ref = str(verification_ref or "").strip()
    if not ref:
        raise PortfolioError("verification_ref is required: the record that proves the item")
    row.status = "VERIFIED_RECORD"
    row.verification_ref = ref[:512]
    row.verified_by = actor[:120]
    row.verified_by_kind = "USER"
    from legalresearch.domain.timeutils import utc_now

    row.verified_at = utc_now()
    session.flush()
    return row


def add_value_estimate(session: Session, payload: dict[str, Any], *, actor: str = "",
                       actor_kind: str = "") -> models.ValueEstimate:
    """Record one figure. ACTUAL and CONFIRMED are the two kinds a machine may not assert.

    Both feed ``realised_inr``, so they need a human name behind them and a document reference,
    the same pair of conditions that guards :func:`verify_item`. PENDING, ESTIMATED and
    HYPOTHETICAL stay in the pipeline total and accept any actor.
    """
    estimate_type = str(payload.get("estimate_type") or "HYPOTHETICAL").upper()
    if estimate_type not in VALUE_ESTIMATE_TYPES:
        raise PortfolioError(f"estimate_type must be one of {', '.join(VALUE_ESTIMATE_TYPES)}")
    try:
        amount = float(payload.get("amount_inr") or 0.0)
    except (TypeError, ValueError) as exc:
        raise PortfolioError("amount_inr must be a number") from exc
    if amount < 0:
        raise PortfolioError("amount_inr cannot be negative")
    if estimate_type in ("ACTUAL", "CONFIRMED"):
        if not str(payload.get("source_ref") or "").strip():
            raise PortfolioError(f"{estimate_type} amounts need a source_ref (invoice, award letter, receipt)")
        if str(actor_kind).upper() != "USER" or not str(actor).strip():
            raise VerificationRefused(
                f"{estimate_type} amounts count as realised money, so only a named human may enter one")
    expected = payload.get("expected_date")
    if isinstance(expected, str) and expected.strip():
        try:
            expected = date.fromisoformat(expected.strip()[:10])
        except ValueError as exc:
            raise PortfolioError("expected_date must be YYYY-MM-DD") from exc
    elif not hasattr(expected, "year"):
        expected = None
    row = models.ValueEstimate(
        portfolio_id=payload.get("portfolio_id"), portfolio_item_id=payload.get("portfolio_item_id"),
        opportunity_id=payload.get("opportunity_id"),
        label=str(payload.get("label") or "")[:200], amount_inr=round(amount, 2),
        estimate_type=estimate_type, basis=str(payload.get("basis") or ""),
        source_ref=str(payload.get("source_ref") or "")[:512],
        confidence=str(payload.get("confidence") or "LOW").upper()[:16],
        expected_date=expected, created_by=actor[:120],
    )
    session.add(row)
    session.flush()
    return row


def estimate_view(row: models.ValueEstimate) -> dict[str, Any]:
    return {"id": row.id, "portfolio_id": row.portfolio_id,
            "portfolio_item_id": row.portfolio_item_id, "opportunity_id": row.opportunity_id,
            "label": row.label, "amount_inr": row.amount_inr, "estimate_type": row.estimate_type,
            "basis": row.basis, "source_ref": row.source_ref, "confidence": row.confidence,
            "expected_date": row.expected_date.isoformat() if row.expected_date else None,
            "created_by": row.created_by, "created_at": row.created_at}


def value_summary(session: Session, portfolio_id: int | None = None) -> dict[str, Any]:
    q = select(models.ValueEstimate)
    if portfolio_id is not None:
        q = q.where(models.ValueEstimate.portfolio_id == portfolio_id)
    rows = session.scalars(q).all()
    totals = {t: 0.0 for t in VALUE_ESTIMATE_TYPES}
    counts = {t: 0 for t in VALUE_ESTIMATE_TYPES}
    for row in rows:
        totals[row.estimate_type] = round(totals.get(row.estimate_type, 0.0) + row.amount_inr, 2)
        counts[row.estimate_type] = counts.get(row.estimate_type, 0) + 1
    return {
        "totals_inr": totals, "counts": counts,
        "realised_inr": round(totals["ACTUAL"] + totals["CONFIRMED"], 2),
        "pipeline_inr": round(totals["PENDING"] + totals["ESTIMATED"] + totals["HYPOTHETICAL"], 2),
        "note": ("realised = ACTUAL + CONFIRMED only; PENDING, ESTIMATED and HYPOTHETICAL are "
                 "reported separately and never presented as realised value"),
    }


def monitoring_summary(session: Session, portfolio_id: int) -> dict[str, Any]:
    """Opt-in, bounded view: counts only. Nothing is polled or fetched by this call."""
    items = session.scalars(select(models.PortfolioItem).where(
        models.PortfolioItem.portfolio_id == portfolio_id)).all()
    return {"monitoring": "opt_in_bounded", "external_calls_made": 0,
            "verified_records": sum(1 for i in items if i.status == "VERIFIED_RECORD"),
            "unverified_records": sum(1 for i in items if i.status != "VERIFIED_RECORD")}
